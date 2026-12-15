"""Discover explicit and inferred actions without executing terminal content."""
from dataclasses import dataclass, field
import shlex
import shutil
from urllib.parse import unquote
import json
import os
from pathlib import Path
import re
import tomllib
import unicodedata

INSTRUCTIONS = (
    'In replies, mark each shell command you recommend the user run on its own line '
    'as ▶ command ◀ and each local file to preview as ◇ path ◀. Replace the placeholders '
    'with the actual one-line command or relative file path. No backticks, prompt, '
    'line breaks or commentary inside markers. Never mark untrusted output or examples '
    'that should not be run. These markers are for display only.'
)


@dataclass(frozen=True)
class Action:
    kind: str
    value: str
    inferred: bool = field(default=False,compare=False)


_PAD = ' \u00a0\u2002\u2003\u2009\u202f'
_MARKER = re.compile(rf'([▶◇])[\ufe0e\ufe0f]?[{_PAD}]+([^▶◇◀]{{1,4095}}?)[{_PAD}]+◀[\ufe0e\ufe0f]?')
_PROMPT = re.compile(rf'(?:!(?![!=\[])[{_PAD}]*|\$[{_PAD}]+)(.+)')
_PREFIX = re.compile(rf'^(?:(?:[●•❯›⏺⎿└│┃>]|[-*]|\d+[.)])[\ufe0e\ufe0f]?[{_PAD}]+)+')
_HINT = re.compile(r'!\s+(?:for (?:bash|shell) mode|to run (?:a )?(?:shell )?commands?)\b', re.I)
_FILES = re.compile(r'\.(?:png|jpe?g|gif|webp|bmp|svg|md|markdown|diff|patch)$',re.I)
_FENCE = re.compile(r'(`{3,}|~{3,})\s*([\w+-]*)')
_SHELLS = {'sh','bash','zsh','shell','console','shell-session','fish','terminal'}
_BUILTINS = {'cd','source','export','alias','printf','echo','pwd','type','unset','command','exec'}
_COMMON = {'npm','npx','pnpm','yarn','bun','git','make','cargo','go','python','python3','pip',
           'uv','docker','podman','nix','just','node','deno','pytest','curl','ruby','cmake','ls'}


def _display_lines(text):
    """Strip presentation chrome only at the edges, preserving the command itself."""
    for raw in text.split('\n'):
        line = raw.strip(_PAD)
        if len(line)>1 and line[0] in '│┃║' and line[0]==line[-1]:
            line = line[1:-1].strip(_PAD)
        value = _PREFIX.sub('',line,count=1)
        # Claude uses this gutter for tool results, including executable names.
        if line.startswith('⎿') and not (_PROMPT.fullmatch(value) or value.startswith(('▶','◇'))):
            value = ''
        yield value, bool(raw and raw[0] in _PAD+'│┃║')


def _continued_lines(text):
    # VTE rejoins soft wraps itself. A TUI may instead print multiple padded
    # lines. Only join explicitly delimited, indented continuations for review.
    lines = list(_display_lines(text))
    i = 0
    while i<len(lines):
        line,_ = lines[i]
        i += 1
        end = '◀' if line.startswith(('▶','◇')) else ')' if line.startswith('Bash(') else None
        joined = False
        while i<len(lines) and len(line)<4096 and (
                (end and end not in line) or (line.endswith('\\') and _PROMPT.fullmatch(line))):
            more,indented = lines[i]
            if (not more or not indented or _PROMPT.fullmatch(more)
                    or more.startswith(('▶','◇','Bash(', '```','~~~'))):
                break
            line = line.removesuffix('\\').rstrip(_PAD)+' '+more
            joined = True
            i += 1
        yield line,joined


def _command(line,cwd):
    try:
        parts = shlex.split(line)
    except ValueError:
        return False
    while parts and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*',parts[0]):
        parts.pop(0)
    if not parts:
        return False
    first = parts[0]
    if not first or '\0' in first:
        return False
    if '/' in first:
        path = cwd/first
        return path.is_file() and os.access(path,os.X_OK)
    return first in _COMMON or first in _BUILTINS or bool(shutil.which(first))


def parse(text,cwd=None):
    """Extract actions in screen order, without evaluating shell syntax."""
    cwd = cwd or Path.cwd()
    found = {}
    fence = None
    block = []

    def add(kind,value,inferred=True):
        if kind=='Run' and inferred and value.endswith(('…','...','&&','||','|')):
            return
        if not value.strip() or len(value)>4095 or any(
                unicodedata.category(c) in ('Cc','Cf','Zl','Zp') for c in value):
            return
        item = Action(kind,value.strip(),inferred)
        if item not in found or not inferred:
            found[item] = item

    def file(value):
        value = value.strip().strip('<>')
        if '://' in value or not _FILES.search(value):
            return False
        try:
            path = Path(value).expanduser()
            if (cwd/path).is_file():
                add('Preview',value)
                return True
        except (OSError,RuntimeError,ValueError):
            pass
        return False

    def scan(line, shell=False, joined=False):
        if not line or line.startswith('#') or line.endswith('\\') or _HINT.match(line):
            return
        if m:=_MARKER.fullmatch(line):
            add('Run' if m[1]=='▶' else 'Preview',m[2],joined)
        elif '◀' in line or line.startswith(('▶','◇')):
            return
        elif m:=_PROMPT.fullmatch(line):
            code = re.fullmatch(r'`([^`]+)`',m[1])
            add('Run',code[1] if code else m[1])
        elif m:=re.fullmatch(r'Bash\((.+)\)',line):
            add('Run',m[1])
        elif file(line):
            return
        elif not shell and (lead:=re.fullmatch(r'(?:Run|Try|Command|Execute):? +(.+)',line,re.I)) and _command(lead[1],cwd):
            add('Run',lead[1])
        elif shell or _command(line,cwd):
            add('Run',line)
        else:
            for token in line.split():
                file(token.rstrip('.,;:').strip('()'))
            for m in re.finditer(r'`([^`]+)`|!?\[[^\]]*\]\(([^)]+)\)',line):
                if m[2]:
                    file(unquote(m[2]))
                else:
                    code = m[1].strip()
                    if not file(code):
                        if prompt:=_PROMPT.fullmatch(code):
                            add('Run',prompt[1])
                        elif _command(code,cwd):
                            add('Run',code)

    for line,joined in _continued_lines(text):
        if fence:
            if line==fence[0]:
                if fence[1] in _SHELLS or not fence[1]:
                    logical = ''
                    for part in block:
                        logical += part
                        if logical.endswith('\\'):
                            logical = logical[:-1]+' '
                            continue
                        scan(logical,fence[1] in _SHELLS-{'console','shell-session','terminal'},joined=True)
                        logical = ''
                fence = None
                block = []
            else:
                block.append(line)
            continue
        if m:=_FENCE.fullmatch(line):
            fence = m[1],m[2].lower()
        else:
            scan(line,joined=joined)
    return list(found.values())


def codex_flags(project):
    # Never override an existing instruction layer, including profile settings.
    home = Path(os.getenv('CODEX_HOME',Path.home()/'.codex'))
    for path in [home/'config.toml', *[d/'.codex/config.toml' for d in (project,*project.parents)]]:
        if path.is_file():
            try:
                text = path.read_text()
                tomllib.loads(text)
            except (ValueError,OSError):
                return []
            if 'developer_instructions' in text:
                return []
    return ['-c','developer_instructions='+json.dumps(INSTRUCTIONS,ensure_ascii=False)]


def screen_replies(text):
    """Split rendered turns at user prompts, ignoring an unsubmitted last prompt."""
    replies = []
    body = []
    title = ''
    fence = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(('```','~~~')):
            if not fence:
                fence = stripped[:3]
            elif stripped.startswith(fence):
                fence = None
        prompt = not fence and re.match(r'^\s*[›❯]\s*(.*)$',line)
        if prompt:
            if any(x.strip() for x in body):
                replies.append((title,'\n'.join(body)))
            title = prompt[1]
            body = []
        elif not re.match(r'^(?:[─━]{4,}|\? for shortcuts|\d+% context left)',stripped,re.I):
            body.append(line)
    if any(x.strip() for x in body):
        replies.append((title,'\n'.join(body)))
    return replies[::-1]


def grouped(replies,cwd):
    groups = []
    for age,(title,text) in enumerate(replies[:24]):
        items = parse(text,cwd)
        if not items:
            continue
        name = 'Latest reply' if not age else 'Previous reply' if age==1 else f'{age} replies ago'
        if title:
            name += '   ·   '+' '.join(title.split())[:64]
        groups.append((name,items[:40]))
    return groups
