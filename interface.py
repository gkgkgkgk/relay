"""Shared presentation for interactive terminal agents, with no process control."""
from dataclasses import dataclass
import re
import math
import attachments
import agy_prompt
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse,unquote
import gi
gi.require_version('Gtk','4.0')
gi.require_version('Graphene','1.0')
from gi.repository import Gtk, Gdk, GLib, Pango, GdkPixbuf, Graphene
from preview import IMAGES
import actions
import approvals
import fx
import html as _html
import json
import os
from pathlib import Path

_DECODER = ThreadPoolExecutor(max_workers=2,thread_name_prefix='relay-preview')
_INLINE = re.compile(r'\*\*([^*]+)\*\*|`([^`]+)`|\*([^*]+)\*|(!?)\[([^\]]*)\]\(([^)]+)\)')
_ROOT = Path(__file__).resolve().parent

@dataclass(frozen=True)
class Identity:
    provider: str
    name: str
    mark: str
    accent: str

BRANDS = {
    'codex': Identity('codex','Codex','⬡','#a5dccc'),
    'claude': Identity('claude','Claude Code','✳','#f0a77c'),
    'agy': Identity('agy','Antigravity','◒','#abbdff'),
}
GENERIC = Identity('terminal','Terminal','›_','#c6c6c6')
BY_NAME = {b.name:b for b in BRANDS.values()}

_RULE = re.compile(r'^[─━═╭╰╮╯┌└┐┘\s]{5,}$')
_PROMPT = re.compile(r'^[❯›>]\s*(.*)$')
_HINT = re.compile(r'^(?:Try ["“\']|Ask Codex\b|Type (?:a |your |/)|Press |Implement \{|Explain this codebase|Find and fix a bug|Write tests for |Summarize recent commits|Improve documentation in |Run /review\b)',re.I)
_FOOTER = re.compile(r'^(?:\? for shortcuts|esc to interrupt|ctrl\+c to interrupt|shift\+tab to cycle|[⏵▶]+ .*?mode on|← for .*?shortcuts|(?:gpt-|o[1-9]-|codex-|claude-|gemini-).*?[·•]|\d+% context left)',re.I)
_ART = re.compile(r'[\u2580-\u259f]{2,}|[╭╮╰╯┌┐└┘│]')
_PASTE_CHIP = re.compile(r'\[Pasted\s+(?:text|content|image|clipboard)[^\]]*\]',re.I)

# Structural matcher for live CLI thinking/spinner lines across harnesses.
_SPINNER_CHARS = r'✻✳✽✶✢·•◦⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏◐◓◑◒◜◝◞◟●○◌◍◎✴✵✷✸✹✺✼✾✿❀❁❂❃❇❈❉❊❋'
_THINKING_LINE = re.compile(
    rf'^\s*[{_SPINNER_CHARS}]\s+'
    r'(?:(?P<verb>[A-Za-z][A-Za-z0-9\s-]{1,36})(?:…|\.{3})(?:\s*\((?P<meta1>[^)]*)\))?'
    r'|(?P<verb2>[^(\n]{1,42}?)\s*\((?P<meta2>[^)]*(?:\d+[ms]\b|tokens?|esc|interrupt|cancel|thinking)[^)]*)\))\s*$',
    re.I,
)
_TOKENS_RE = re.compile(r'(?:[↑↓]\s*)?(\d+(?:\.\d+)?\s*[kKmM]?\s*tokens?)',re.I)
_ELAPSED_RE = re.compile(r'\b(\d+h\s*\d+m|\d+m\s*\d+s|\d+s)\b',re.I)


@dataclass(frozen=True)
class ThinkingInfo:
    elapsed: str = ''
    tokens: str = ''


def parse_thinking_line(line):
    """If `line` is a live CLI spinner/thinking status row, return ThinkingInfo."""
    m = _THINKING_LINE.match(line.strip())
    if not m:
        return None
    meta = m.group('meta1') or m.group('meta2') or ''
    tok = _TOKENS_RE.search(meta)
    el = _ELAPSED_RE.search(meta)
    tokens = re.sub(r'\s+', ' ', tok[1].strip()) if tok else ''
    elapsed = re.sub(r'\s+', ' ', el[1].strip()) if el else ''
    return ThinkingInfo(elapsed=elapsed, tokens=tokens)


def prompt_row(screen,cursor=None):
    """Find the bottom prompt without interpreting model/status rows as a draft."""
    if agy_prompt.needs_terminal(screen):
        return None,None
    lines = screen.splitlines()
    indexes = [n for n,line in enumerate(lines) if line.strip()]
    for n in reversed(indexes[-7:]):
        line = lines[n].strip()
        if _FOOTER.match(line) or _RULE.fullmatch(line):
            continue
        m = _PROMPT.fullmatch(line)
        if m:
            value = m[1].replace('\xa0',' ')
            if agy_prompt.is_placeholder(line,cursor):
                value = ""
            if cursor is not None and cursor[0]==2 and cursor[1].strip()==line and _HINT.match(value):
                value = ''
            return n,value
        if cursor is None:
            break
        # A custom status line can contain arbitrary text. Only trust a
        # candidate above it if VTE also locates the cursor on that prompt.
        if not _PROMPT.fullmatch(cursor[1].strip()):
            break
        if line==cursor[1].strip():
            break
    return None,None


def prompt_value(screen,cursor=None):
    return prompt_row(screen,cursor)[1]


def claude_suggestion(screen,cursor,brand):
    """Claude can replace its initial hint with a generated next-step suggestion."""
    if not brand or brand.provider!='claude' or not cursor or cursor[0]!=2:
        return False
    row,value = prompt_row(screen,cursor)
    lines = screen.splitlines()
    return bool(value and row and row+1<len(lines) and lines[row].strip()==cursor[1].strip()
                and lines[row].strip().startswith('❯') and _RULE.fullmatch(lines[row-1])
                and _RULE.fullmatch(lines[row+1]))


def prompt_is_empty(screen,cursor,brand):
    val = prompt_value(screen,cursor)
    return val == '' or claude_suggestion(screen,cursor,brand)


def echoed(screen,cursor,expected):
    """Match a single-line or multiline draft, including wraps and CLI paste chips."""
    expected = expected.strip()
    if not expected:
        return False
    if '\n' not in expected:
        if prompt_value(screen,cursor)==expected:
            return True
        if not cursor or not cursor[1].strip() or agy_prompt.needs_terminal(screen):
            return False
        lines = [line.replace('\xa0',' ').rstrip() for line in screen.splitlines()]
        tail = cursor[1].replace('\xa0',' ').strip()
        for last in range(len(lines)-1,max(-1,len(lines)-12),-1):
            if lines[last].strip()!=tail:
                continue
            for first in range(last-1,max(-1,last-16),-1):
                m = _PROMPT.fullmatch(lines[first].strip())
                if m:
                    value = m[1]
                    for line in lines[first+1:last+1]:
                        more = line.lstrip()
                        if not more:
                            return False
                        if expected.startswith(value+more):
                            value += more
                        elif expected.startswith(value+' '+more):
                            value += ' '+more
                        else:
                            return False
                    return value==expected
            break
        return False
    # Multiline draft: match either a CLI paste summary chip or the echoed prompt lines.
    if agy_prompt.needs_terminal(screen):
        return False
    lines = [line.replace('\xa0',' ').rstrip() for line in screen.splitlines()]
    bottom = '\n'.join(lines[-24:])
    if _PASTE_CHIP.search(bottom):
        return True
    # Locate the last prompt block and check that all non-empty expected lines appear in order.
    prompt_idx = None
    for i in range(len(lines)-1,max(-1,len(lines)-24),-1):
        if _PROMPT.fullmatch(lines[i].strip()):
            prompt_idx = i
            break
    if prompt_idx is None:
        return False
    block = []
    m0 = _PROMPT.fullmatch(lines[prompt_idx].strip())
    if m0 and m0[1].strip():
        block.append(m0[1].strip())
    for line in lines[prompt_idx+1:]:
        s = line.strip()
        if not s or _RULE.fullmatch(s) or _FOOTER.match(s):
            break
        block.append(s)
    joined = ' '.join(block)
    wanted = [part.strip() for part in expected.splitlines() if part.strip()]
    pos = 0
    for part in wanted:
        idx = joined.find(part,pos)
        if idx==-1:
            # Tolerate hard-wrapped whitespace inside long lines.
            compact_joined = re.sub(r'\s+','',joined[pos:])
            compact_part = re.sub(r'\s+','',part)
            if compact_part not in compact_joined:
                return False
            pos += max(1,len(part)//2)
        else:
            pos = idx+len(part)
    return bool(wanted)


def mask_images(text,refs):
    if not refs or '"' not in text:
        return text
    # Terminal applications can insert line breaks into long file references.
    def replace(match):
        ref = re.sub(r'\n[ \t]*','',match[0])
        return '[image]' if ref in refs else match[0]
    return re.sub(r'"(?:[^"\\]|\\.)*"',replace,text)


_LIMIT = re.compile(r'^(?:[⚠!△]\ufe0f?\s*)?(?:(?:you(?:\x27ve| have)?\s+)?(?:hit |reached |approaching )?(?:your |the )?(?:usage |rate |weekly |daily |session |5h |[0-9]+[- ]hour )?limits?\b|(?:less than |under )?\d+%\s+(?:of |context |left|remaining)|(?:context|tokens?|weekly|5h)\s*[:·]?\s*\d+%)',re.I)
_META = re.compile(r'^(?:[─━ ·✻✳✽✶*]+)?(?:worked for|baked for|brewed for|cooked for|churned for|thought for|elapsed|finished in|completed in|compacted conversation|context compacted|background terminal|ran \d+ commands?|explored \d+ files?)\b',re.I)
_CHOICE = re.compile(r'(?:↑/↓|↑↓|↵|enter to (?:select|confirm|submit)|esc to (?:cancel|go back)|space to toggle)',re.I)


def parse_screen(text,cursor=None):
    """Separate transcript, pinned CLI footer, and active thinking metadata."""
    lines = text.rstrip().splitlines()
    row,value = prompt_row(text,cursor)
    footer = []
    if row is not None and (not value or cursor and cursor[1].strip()==lines[row].strip()):
        footer = lines[row+1:]
        lines = lines[:row]
    thinking = None
    while lines:
        line = lines[-1].strip()
        if not line or _RULE.fullmatch(line) and not _ART.search(line):
            lines.pop()
        elif _FOOTER.match(line) or _LIMIT.match(line) and (footer or row is not None or '%' in line):
            footer.insert(0,lines.pop())
        elif (info := parse_thinking_line(line)) is not None:
            thinking = thinking or info
            lines.pop()
        else:
            break
    pinned = []
    for raw in footer:
        line = raw.strip()
        if not line or _RULE.fullmatch(line):
            continue
        if (info := parse_thinking_line(line)) is not None:
            thinking = thinking or info
            continue
        line = re.sub(r'^(?:← for .*?·\s*)?\? for shortcuts\s*','',line,flags=re.I)
        if line and not line.lower().startswith(('esc to interrupt','ctrl+c to interrupt','shift+tab to cycle')) and line not in pinned:
            pinned.append(line)
    cleaned = []
    fence = None
    # Strip any live thinking spinner lines near the bottom of the screen too.
    tail_floor = max(0,len(lines)-8)
    for idx,raw in enumerate(lines):
        line = raw.rstrip()
        if fence:
            if line.strip().startswith(fence):
                fence = None
        else:
            if idx>=tail_floor and (info := parse_thinking_line(line)) is not None:
                thinking = thinking or info
                continue
            if _RULE.fullmatch(line) and not _ART.search(line):
                line = ''
            line = re.sub(r'^\s*[⏺●•]\ufe0f?\s+', '',line)
            if line.strip().startswith(('```','~~~')):
                fence = line.strip()[:3]
        cleaned.append(line)
    return '\n'.join(cleaned).strip('\n'),'   ·   '.join(pinned),thinking


def split_screen(text,cursor=None):
    """Separate pinned CLI status from transcript text before tracking scrollback."""
    body,pinned,_ = parse_screen(text,cursor)
    return body,pinned


def response(text,cursor=None):
    return split_screen(text,cursor)[0]


def command_panel(screen,cursor):
    # Kept for compatibility; LiveView prefers structured `approvals.parse_slash`.
    parsed = approvals.parse_slash(screen,cursor)
    if not parsed:
        return '',screen.strip()
    if not parsed.items:
        return '› '+parsed.query,''
    rows = []
    for item in parsed.items:
        prefix = '❯ ' if item.selected else '  '
        rows.append(f'{prefix}{item.command}  {item.description}'.rstrip())
    return '› '+parsed.query,'\n'.join(rows)


_LIST_START = re.compile(r'^\s*(?:[-*•]\s+|\d+[.)]\s+|#{1,6}\s+|>\s|```|~~~|\||[❯›]\s|⎿|Bash\(|Read\(|Edit\(|Write\(|Update\(|Search\(|Task\(|[!$▶]\s|◇\s)')
_TABLE_OR_BOX = re.compile(r'[│┃║╭╮╰╯┌┐└┘├┤┬┴┼─━═]|^\s*\|.*\|\s*$')


def reflow_prose(text,columns=80,provider=None,colors=None,bg_lines=None):
    """Unwrap hard-wrapped terminal prose lines while preserving structured blocks.

    Code fences, diffs, ASCII art, tables, headings, list starts, tool lines,
    meta summaries and user prompt blocks keep their exact line breaks.
    """
    if not text or '\n' not in text:
        return text
    lines = text.split('\n')
    wrap_at = max(48,min(columns-8,76)) if columns and columns>=56 else 56
    out = []
    code = False
    diff = False
    in_user = False

    def is_user_start(line):
        if provider=='agy' and line.lstrip().startswith('> '):
            return True
        return bool(re.match(r'^\s*[❯›]\s+\S',line))

    def is_special(line):
        s = line.strip()
        if not s:
            return True
        if _ART.search(line) or _TABLE_OR_BOX.search(line) or _RULE.fullmatch(s) or _META.match(s):
            return True
        if _LIST_START.match(line):
            return True
        return False

    def propagate_color(a,b,merged):
        if not colors:
            return
        ka,kb,km = line_key(a),line_key(b),line_key(merged)
        if km not in colors:
            c = colors.get(ka) or colors.get(kb)
            if c:
                colors[km] = c

    for line in lines:
        fence = line.lstrip().startswith(('```','~~~'))
        if fence:
            code = not code
            diff = code and line.strip()[3:].strip().lower() in ('diff','patch')
            in_user = False
            out.append(line)
            continue
        if code:
            out.append(line)
            continue
        if line.startswith(('diff --git ','@@ ','--- ')):
            diff = True
            in_user = False
            out.append(line)
            continue
        if diff:
            if line.startswith(('+','-',' ','@@','index ','\\')):
                out.append(line)
                continue
            diff = False
        if is_user_start(line):
            in_user = True
            out.append(line)
            continue
        if in_user:
            # Keep user multiline lines untouched so user-entered breaks remain crisp.
            if line.strip() and (line.startswith(('  ','\t')) or (bg_lines and line_key(line) in bg_lines)) and not is_special(line):
                out.append(line)
                continue
            in_user = False
        if not out:
            out.append(line)
            continue
        prev = out[-1]
        ps = prev.rstrip()
        cs = line.strip()
        # Decide whether `line` is a hard-wrapped continuation of `prev`.
        can_join = (
            bool(ps.strip()) and bool(cs)
            and not is_special(line)
            and not _ART.search(prev) and not _TABLE_OR_BOX.search(prev)
            and not _RULE.fullmatch(ps.strip()) and not _META.match(ps.strip())
            and not re.match(r'^#{1,6}\s+',ps.lstrip())
            and not ps.lstrip().startswith(('! ','$ ','▶ ','Bash(','⎿','> ','◇ '))
            and not is_user_start(prev)
            and not ps.endswith(('  ',':'))
        )
        if can_join:
            first_word = cs.split(None,1)[0]
            near_edge = len(ps)+1+len(first_word)>=wrap_at
            mid_sentence = (
                len(ps.strip())>=40
                and (ps[-1] in ',;—–-' or ps[-1].isalpha())
                and cs[0].islower()
            )
            if near_edge or mid_sentence:
                merged = ps+cs if ps.endswith('-') and len(ps)>=2 and ps[-2].isalpha() and cs[0].islower() else ps+' '+cs
                propagate_color(prev,line,merged)
                out[-1] = merged
                continue
        out.append(line)
    return '\n'.join(out)


_TOKEN = re.compile(r'<(/?)(\w+)([^>]*)>|([^<]+)')
_FONT = re.compile(r'color="?(#[0-9a-fA-F]{6})')
_BG = re.compile(r'background-color:\s*(#[0-9a-fA-F]{6})',re.I)
_BULLET = re.compile(r'^\s*[⏺●•]\ufe0f?\s+')
_LEVELS = re.compile(r'^[\u2580-\u259f\s]*$')


def line_key(line):
    return _BULLET.sub('',line).strip()


def normalize_color(hexcode):
    """Ensure preserved CLI colors remain legible on dark glass without dropping warm hues."""
    r,g,b = (int(hexcode[i:i+2],16)/255 for i in (1,3,5))
    lum = .2126*r+.7152*g+.0722*b
    sat = max(r,g,b)-min(r,g,b)
    if hexcode.lower() in ('#eeeeee','#ffffff','#d6dce5','#f5f7fc','#111111','#000000'):
        return None
    if lum < .16 and sat < .25:
        return None
    if lum < .32:
        # Lift dark reds/oranges slightly so warnings pop clearly on dark glass.
        boost = .34 / max(lum,.12)
        r,g,b = (min(1.0,v*min(boost,1.65)) for v in (r,g,b))
        return f'#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}'
    return hexcode.lower()


def readable(hexcode):
    return normalize_color(hexcode) is not None


def line_styles(markup):
    """Extract per-line foreground colors and non-default background markers from VTE HTML."""
    fg_out = {}
    bg_out = set()
    fgs,bgs = [],[]
    chars,fg_counts,bg_chars,total_chars = [],{},0,0

    def finish():
        nonlocal bg_chars,total_chars
        text = line_key(''.join(chars))
        total = sum(fg_counts.values())
        if len(text)>=3 and total:
            color,count = max(fg_counts.items(),key=lambda kv:kv[1])
            if color and count>=.5*total:
                norm = normalize_color(color)
                if norm:
                    fg_out[text] = norm
        if len(text)>=1 and total_chars and bg_chars>=.5*total_chars:
            bg_out.add(text)
        chars.clear()
        fg_counts.clear()
        bg_chars = total_chars = 0

    for m in _TOKEN.finditer(markup):
        if m[4] is not None:
            fg = next((c for c in reversed(fgs) if c),None)
            bg = next((c for c in reversed(bgs) if c),None)
            for part in re.split(r'(\n)',_html.unescape(m[4])):
                if part=='\n':
                    finish()
                    continue
                chars.append(part)
                weight = sum(1 for c in part if not c.isspace())
                if weight:
                    fg_counts[fg] = fg_counts.get(fg,0)+weight
                    total_chars += weight
                    if bg and bg.lower() not in ('#111111','#000000'):
                        bg_chars += weight
        elif m[2] in ('font','span'):
            if m[1]:
                if m[2]=='font' and fgs:
                    fgs.pop()
                elif m[2]=='span' and bgs:
                    bgs.pop()
            else:
                if m[2]=='font':
                    found = _FONT.search(m[3])
                    fgs.append(found[1] if found else None)
                else:
                    found = _BG.search(m[3])
                    bgs.append(found[1] if found else None)
    finish()
    return fg_out,bg_out


def line_colors(markup):
    """Map each mostly single-colored screen line to its foreground color."""
    return line_styles(markup)[0]


_VOICE = {'mtime':None,'enabled':False,'mode':'hold'}


def claude_voice_config():
    """Read Claude Code's voice settings (enabled + hold/toggle mode)."""
    path = Path(os.getenv('CLAUDE_CONFIG_DIR',Path.home()/'.claude'))/'settings.json'
    try:
        mtime = path.stat().st_mtime_ns
        if mtime!=_VOICE['mtime']:
            data = json.loads(path.read_text())
            voice = data.get('voice') if isinstance(data.get('voice'),dict) else {}
            enabled = bool(voice.get('enabled',data.get('voiceEnabled')))
            mode = str(voice.get('mode') or 'hold').lower()
            _VOICE.update(mtime=mtime,enabled=enabled,mode=mode)
    except (OSError,ValueError,AttributeError):
        _VOICE.update(mtime=None,enabled=False,mode='hold')
    return _VOICE['enabled'],_VOICE['mode']


def claude_voice():
    return claude_voice_config()[0]


def prompt_text(screen,cursor=None):
    """The whole agent draft, including continuation rows of a wrapped prompt."""
    row,value = prompt_row(screen,cursor)
    if row is None or not value:
        return value
    lines = screen.splitlines()
    for line in lines[row+1:]:
        if not line.strip() or _RULE.fullmatch(line.strip()) or _FOOTER.match(line.strip()):
            break
        if line.startswith('  ') or line.startswith('\t'):
            value += ' '+line.strip()
        else:
            break
    return value


class Voice:
    """Dictation through the CLI itself: Relay streams a held Space and collects the text."""
    def __init__(self,view):
        self.view = view
        self.holding = False
        self.presses = 0
        self.state = None
        self.repeat = None
        self.poll = None
        self.toggled = False
        self.started = 0
        self.last = None
        self.stable = 0
        self.quiet = 0

    @property
    def session(self):
        return self.view.session

    def available(self):
        s = self.session
        return (self.view.brand.provider=='claude' and bool(s.pid) and not s.direct
                and s.state not in ('approval','working') and claude_voice())

    def _ready_prompt(self):
        screen = self.view.window.visible_text()
        cursor = self.session.cursor_line()
        return prompt_is_empty(screen,cursor,self.view.brand)

    def _tick_space(self):
        if not self.holding:
            self.repeat = None
            return False
        self.presses += 1
        self.session.term.feed_child(b' ')
        return True

    def hold(self,from_key=False):
        if not self.holding:
            if not self.available() or not self._ready_prompt():
                return False
            self.stop_poll()
            self.holding,self.presses,self.state = True,0,'listening'
            self.view.indicator()
            self.presses += 1
            self.session.term.feed_child(b' ')
            # Stream spaces on our own cadence so dictation activates immediately without waiting for OS key-repeat delay.
            if self.repeat is None:
                self.repeat = GLib.timeout_add(33,self._tick_space)
            return True
        # Deduplicate OS key-repeat events while our own repeat timer is driving the hold.
        if not from_key:
            self.presses += 1
            self.session.term.feed_child(b' ')
        return True

    def release(self):
        if self.repeat:
            GLib.source_remove(self.repeat)
            self.repeat = None
        if not self.holding:
            return
        self.holding = False
        if self.presses<3:
            # A tap, not a hold. Remove the stray space from the CLI.
            self.session.term.feed_child(b'\x7f'*self.presses)
            self.state = None
            self.view.indicator()
            return
        self.begin_poll()

    def begin_poll(self):
        self.stop_poll()
        self.state = 'transcribing'
        self.started = GLib.get_monotonic_time()
        self.last,self.stable,self.quiet = None,0,0
        self.poll = GLib.timeout_add(120,self.check)
        self.view.indicator()

    def button_down(self,*_):
        if self.view.brand.provider=='codex':
            return
        enabled,mode = claude_voice_config()
        if not enabled:
            self.view.window.notice('Turn on dictation in Claude with /voice, then hold the mic or Space.')
            return
        if not self.available():
            self.view.window.notice('Wait for Claude to finish before dictating.')
            return
        if mode=='toggle':
            if self.toggled:
                self.toggled = False
                self.session.term.feed_child(b' ')
                self.begin_poll()
            elif self._ready_prompt():
                self.toggled = True
                self.state = 'listening'
                self.session.term.feed_child(b' ')
                self.view.indicator()
            else:
                self.view.window.notice('Clear the Claude prompt before starting dictation.')
            return
        if not self.hold():
            self.view.window.notice('Wait for an empty Claude prompt to dictate.')

    def button_up(self,*_):
        if self.view.brand.provider=='codex':
            s = self.session
            screen = self.view.window.visible_text()
            if self.state=='listening':
                # Second click stops Codex voice and collects the transcript.
                s.term.feed_child(b'\r')
                self.begin_poll()
                return
            if s.pid and s.state not in ('working','approval') and prompt_is_empty(screen,s.cursor_line(),self.view.brand):
                self.state = 'listening'
                self.view.indicator()
                s.term.feed_child(b'/voice')
                GLib.timeout_add(180,lambda: (s.term.feed_child(b'\r'),self.begin_poll()) and False)
            else:
                self.view.window.notice('Wait for the Codex prompt to start voice.')
            return
        _,mode = claude_voice_config()
        if mode=='toggle':
            return
        self.release()

    def stop_poll(self):
        if self.poll:
            GLib.source_remove(self.poll)
            self.poll = None

    def finish(self,message=None):
        self.poll = None
        self.state = None
        self.toggled = False
        self.view.indicator()
        if message:
            self.view.window.notice(message)
        return False

    def check(self):
        if not self.view.running:
            self.poll = None
            return False
        screen = self.view.window.visible_text()
        cursor = self.session.cursor_line()
        tail = '\n'.join(screen.rstrip().splitlines()[-10:]).lower()
        elapsed = (GLib.get_monotonic_time()-self.started)/1e6
        text = '' if claude_suggestion(screen,cursor,self.view.brand) else (prompt_text(screen,cursor) or '')
        if (_LEVELS.fullmatch(text) or 'listening' in tail or 'recording' in tail
                or re.fullmatch(r'[\s\u2580-\u259f●○🎤\d:.-]*',text)):
            text = ''
        if text:
            self.stable = self.stable+1 if text==self.last else 0
            self.last = text
            if self.stable>=3:
                self.take(text)
                return self.finish()
            return True
        self.quiet += 1
        if elapsed>25 or (elapsed>5 and 'listening' not in tail and 'transcrib' not in tail and 'recording' not in tail):
            return self.finish('No speech detected.' if 'no speech' in tail else None)
        return True

    def take(self,text):
        # Move the transcript into Relay's draft and clear the CLI input.
        buf = self.session.draft
        end = buf.get_end_iter()
        existing = buf.get_text(buf.get_start_iter(),end,True)
        buf.insert(end,(' ' if existing and not existing.endswith((' ','\n')) else '')+text)
        term = self.session.term
        term.feed_child(b'\x15')
        tries = [0]
        def verify():
            if prompt_is_empty(self.view.window.visible_text(),self.session.cursor_line(),self.view.brand):
                return False
            tries[0] += 1
            term.feed_child(b'\x15')
            return tries[0]<3
        GLib.timeout_add(260,verify)
        self.view.editor.grab_focus()


FRAMES = {'claude':('✳','✻','✽','✶'), 'codex':('◜','◝','◞','◟'), 'agy':('◐','◓','◑','◒')}


class Scrollback:
    """Keep lines pushed off an agent screen, ignoring full-screen repaints."""
    def __init__(self):
        self.previous = []
        self.history = []
        self.columns = None

    def capture(self,text,columns):
        lines = text.splitlines()
        old = self.previous
        if not lines:
            return
        if columns==self.columns and old and lines!=old:
            # Use the longest stable overlap, tolerating blanks and a changing tail.
            for offset in range(len(old)):
                if old[offset]!=lines[0]:
                    continue
                n = 0
                while n<min(len(old)-offset,len(lines)) and lines[n]==old[offset+n]:
                    n += 1
                if (n>=2 and any(s.strip() for s in lines[:n]) or
                        n==1 and len(lines[0].strip())>=12 and offset==len(old)-1):
                    self.history.extend(old[:offset])
                    if len(self.history)>1500:
                        self.history = self.history[-1500:]
                    break
            else:
                # A fresh user turn can replace the entire alternate screen.
                if (old[0].lstrip().startswith(('❯ ','› ','> ')) and lines[0].lstrip().startswith(('❯ ','› ','> ')) and lines[0] not in old
                        and not any(line in old for line in lines if line.strip())):
                    self.history.extend(old)
                    if len(self.history)>1500:
                        self.history = self.history[-1500:]
        self.previous,self.columns = lines,columns

    def update(self,text,columns):
        self.capture(text,columns)
        return '\n'.join(self.history+text.splitlines())


class Transcript(Gtk.TextView):
    """Keep a partial row from peeking through at the top without chopping ascenders.

    GTK repaints only where render nodes changed, measured by each line's text
    bounds. When text or scroll changes, an invisible full-size seal forces a
    clean repaint. When the top visual line is scrolled partway out, clip cleanly
    above the next visual line's ascenders (with 2px headroom) so glyph tops are
    never shaved off.
    """
    _SEAL = (Gdk.RGBA(red=0,green=0,blue=0,alpha=.0011),Gdk.RGBA(red=0,green=0,blue=0,alpha=.0012))

    def do_snapshot(self,snapshot):
        visible = self.get_visible_rect()
        buf = self.get_buffer()
        key = (getattr(buf,'generation',0),visible.y,visible.height,visible.width)
        if key!=getattr(self,'seal_key',None):
            self.seal_key = key
            self.seal = 1-getattr(self,'seal',0)
        snapshot.append_color(self._SEAL[getattr(self,'seal',0)],Graphene.Rect().init(0,0,self.get_width(),self.get_height()))
        _,it = self.get_iter_at_location(visible.x+1,visible.y)
        rect = self.get_iter_location(it)
        cut = rect.y+rect.height-visible.y
        if rect.y<visible.y-2 and 0<cut<64 and rect.height<80:
            nxt = it.copy()
            clip_buf_y = rect.y+rect.height
            if self.forward_display_line(nxt):
                nrect = self.get_iter_location(nxt)
                if nrect.y > rect.y:
                    # Leave 2px headroom above the next line's glyph ascenders.
                    clip_buf_y = max(rect.y+rect.height, nrect.y-2)
            _,y = self.buffer_to_window_coords(Gtk.TextWindowType.WIDGET,0,clip_buf_y)
            y = max(0,y)
            snapshot.push_clip(Graphene.Rect().init(0,y,self.get_width(),max(0,self.get_height()-y)))
            Gtk.TextView.do_snapshot(self,snapshot)
            snapshot.pop()
        else:
            Gtk.TextView.do_snapshot(self,snapshot)


class PromptEditor(Gtk.TextView):
    def do_size_allocate(self,width,height,baseline):
        Gtk.TextView.do_size_allocate(self,width,height,baseline)
        # GTK can retain the old viewport after a multiline draft grows.
        adj = self.get_vadjustment()
        if height>0 and adj.get_page_size()!=height:
            offset = min(adj.get_value(),max(0,adj.get_upper()-height))
            adj.configure(offset,0,adj.get_upper(),adj.get_step_increment(),height*.9,height)


class LiveView(Gtk.Box):
    """A transient view of the actual PTY. No model requests or provider credentials."""
    def __init__(self,session,window,focus):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.session,self.window,self.brand = session,window,session.brand or GENERIC
        self.focus_editor = focus
        self.set_hexpand(True)
        self.set_vexpand(True)
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,vexpand=True)
        self.append(pane)
        pane.add_css_class('live')
        pane.add_css_class('live-'+self.brand.provider)
        header = Gtk.Box(spacing=10)
        pane.append(header)
        self.symbol = Gtk.Label()
        self.symbol.add_css_class('signature')
        header.append(self.symbol)
        title = Gtk.Label(label=self.brand.name)
        title.add_css_class('title')
        header.append(title)
        self.status = Gtk.Label(xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
        self.status.add_css_class('small')
        self.wave = fx.Loader(self.brand.provider,22,valign=Gtk.Align.CENTER,visible=False)
        self.started_work = 0
        self.thinking_info = None
        self.voice = Voice(self)
        header.append(self.wave)
        header.append(self.status)
        def control(text,fn):
            b = Gtk.Button(label=text,focus_on_click=False)
            b.add_css_class('flat')
            b.connect('clicked',lambda *_:fn())
            return b
        menu = Gtk.MenuButton(label='Aa',tooltip_text='Text and animation',has_frame=False)
        pop = Gtk.Popover()
        settings = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10)
        settings.add_css_class('appearance')
        pop.set_child(settings)
        menu.set_popover(pop)
        header.append(menu)
        self.appearance = menu
        size_controls = Gtk.Box(spacing=8)
        size_controls.append(control('−',lambda:self.zoom('minus')))
        self.size_label = Gtk.Label(label=f'{session.read_size} px',hexpand=True)
        size_controls.append(self.size_label)
        size_controls.append(control('+',lambda:self.zoom('plus')))
        settings.append(size_controls)
        family = Gtk.DropDown.new_from_strings(['System sans','Monospace','Serif'])
        family.set_selected(session.read_family)
        def set_family(widget,*_):
            session.read_family = widget.get_selected()
            self.apply_font()
        family.connect('notify::selected',set_family)
        settings.append(family)
        motion = Gtk.CheckButton(label='Animate responses',active=session.animate)
        motion.connect('toggled',lambda b:setattr(session,'animate',b.get_active()))
        settings.append(motion)
        settings.append(control('Actions   Ctrl ↵',self.actions))
        settings.append(control('Read   Ctrl Shift M',self.read))
        self.output = Transcript(editable=False,cursor_visible=False,wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                   pixels_above_lines=3,pixels_below_lines=3,pixels_inside_wrap=3,
                                   left_margin=6,right_margin=10,top_margin=10,bottom_margin=10)
        self.output.add_css_class('transcript')
        self.buf = self.output.get_buffer()
        self.buf.generation = 0
        self.buf.connect('changed',lambda buf: setattr(buf,'generation',buf.generation+1))
        self.end_mark = self.buf.create_mark('end',self.buf.get_end_iter(),False)
        self.buf.create_tag('grid',family='monospace',pixels_above_lines=0,pixels_below_lines=0,
                            wrap_mode=Gtk.WrapMode.NONE,foreground=self.brand.accent)
        self.buf.create_tag('heading',scale=1.04,weight=700,foreground=self.brand.accent)
        self.buf.create_tag('code',family='monospace',scale=.93,foreground=self.brand.accent)
        self.buf.create_tag('added',foreground='#a3dbad',paragraph_background='#1b3224')
        self.buf.create_tag('removed',foreground='#f3aaa8',paragraph_background='#392323')
        self.buf.create_tag('hunk',foreground='#9fc6f9',paragraph_background='#1f2c3d')
        self.images,self.cache,self.pending = [],{},{}
        self.buf.create_tag('user',paragraph_background='#292c30',foreground='#fafafa',
                            left_margin=10,right_margin=10,pixels_above_lines=2,pixels_below_lines=2)
        self.buf.create_tag('user_first',pixels_above_lines=7)
        self.buf.create_tag('user_last',pixels_below_lines=7)
        self.buf.create_tag('bold',weight=700)
        self.buf.create_tag('inline',family='monospace',background='#303030',foreground=self.brand.accent)
        self.buf.create_tag('italic',style=Pango.Style.ITALIC)
        self.buf.create_tag('link',underline=Pango.Underline.SINGLE,foreground=self.brand.accent)
        self.buf.create_tag('muted',foreground='#adadad')
        self.buf.create_tag('meta',foreground='#9a9da3',scale=.84,pixels_above_lines=5,pixels_below_lines=5)
        self.scroll = Gtk.ScrolledWindow(child=self.output,vexpand=True,hscrollbar_policy=Gtk.PolicyType.NEVER)
        pane.append(self.scroll)
        self.follow = True
        self._updating = False
        self._programmatic_scroll = False
        self._last_scroll_value = 0.0
        adj = self.scroll.get_vadjustment()
        self.pin_idle = None
        self.metrics = (adj.get_upper(),adj.get_page_size())
        adj.connect('value-changed',self.scrolled)
        adj.connect('changed',self.bounds_changed)
        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect('scroll',self.wheel)
        self.scroll.add_controller(wheel)
        pill = Gtk.Box(spacing=11,halign=Gtk.Align.START)
        pill.add_css_class('thinking')
        self.pill_loader = fx.Loader(self.brand.provider,30,valign=Gtk.Align.CENTER)
        pill.append(self.pill_loader)
        self.pill_text = Gtk.Label(xalign=0)
        self.pill_text.add_css_class('shimmer')
        pill.append(self.pill_text)
        self.pill_meta = Gtk.Label(xalign=0)
        self.pill_meta.add_css_class('pill-meta')
        pill.append(self.pill_meta)
        self.pill = fx.Slide(pill,vertical=True,duration=.24,shown=False,overshoot=0.9,travel_cap=18)
        pane.append(self.pill)
        self.shimmer_tick = None
        self.pill_words = ''
        self.menu_label = Gtk.Label(xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.panel = Gtk.ScrolledWindow(child=self.menu_label,visible=False,min_content_height=44,
                       propagate_natural_height=True,max_content_height=420,hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.panel.add_css_class('agent-panel')
        # Unified native card for approvals, pickers and multi-choice/forms.
        self.choice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6,visible=False)
        self.choice.add_css_class('choice-area')
        self.choice_key = None
        self.current_menu = None
        # Native slash command palette above the input bar.
        self.slash_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,visible=False)
        self.slash_box.add_css_class('slash-menu')
        self.slash_key = None
        self.current_slash = None
        # Queued follow-up messages waiting for the current turn.
        self.queue_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,visible=False)
        self.queue_box.add_css_class('queue-strip')
        pane.append(self.choice)
        pane.append(self.slash_box)
        pane.append(self.panel)
        pane.append(self.queue_box)
        self.bottom = bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
        bottom.add_css_class('draft')
        pane.append(bottom)
        self.editor = PromptEditor(buffer=session.draft,wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                   accepts_tab=False,top_margin=8,bottom_margin=8,
                                   pixels_above_lines=2,pixels_below_lines=2,pixels_inside_wrap=2)
        self.editor.add_css_class('prompt')
        self.font = Gtk.CssProvider()
        for widget in (self.output,self.editor):
            widget.get_style_context().add_provider(self.font,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+1)
        self.attachments = attachments.Attachments(self)
        bottom.append(self.attachments)
        line = Gtk.Box(spacing=8)
        line.add_css_class("prompt-line")
        prefix = Gtk.Label(label={'claude':'❯','codex':'›'}.get(self.brand.provider,'>'),valign=Gtk.Align.START)
        prefix.add_css_class('signature')
        prefix.set_margin_top(8)
        line.append(prefix)
        self.editor_scroll = Gtk.ScrolledWindow(child=self.editor,max_content_height=166,
                          hexpand=True,propagate_natural_height=True,hscrollbar_policy=Gtk.PolicyType.NEVER)
        line.append(self.editor_scroll)
        self.apply_font()
        bottom.append(line)
        self.mic = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER,
                              visible=self.brand.provider in ('claude','codex'),
                              tooltip_text='Hold to dictate · or hold Space in an empty draft'
                              if self.brand.provider=='claude' else 'Start Codex voice (/voice)')
        self.mic.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons'/'mic.svg')))
        self.mic.add_css_class('flat')
        self.mic.add_css_class('mic')
        press = Gtk.GestureClick(button=1)
        press.connect('pressed',self.voice.button_down)
        press.connect('released',self.voice.button_up)
        press.connect('cancel',lambda *_: self.voice.release())
        self.mic.add_controller(press)
        line.append(self.mic)
        self.stop_btn = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER,visible=False,
                                   tooltip_text='Stop task  Esc')
        self.stop_btn.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons'/'stop.svg')))
        self.stop_btn.add_css_class('flat')
        self.stop_btn.add_css_class('stop-btn')
        self.stop_btn.connect('clicked',lambda *_: window.stop_live())
        line.append(self.stop_btn)
        self.insert = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER,
                                 tooltip_text='Send  Enter')
        self.insert.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons'/'send.svg')))
        self.insert.add_css_class('flat')
        self.insert.add_css_class('send-btn')
        self.insert.connect('clicked',lambda *_: window.send_live())
        line.append(self.insert)
        self.footer = Gtk.Label(xalign=0,visible=False,ellipsize=Pango.EllipsizeMode.END)
        self.footer.add_css_class('agent-footer')
        pane.append(self.footer)
        self.last = ''
        self.tick = self.timer = None
        self.changed_at = 0
        self.running = False
        self.sending = False
        self.follow = True
        self.fade = None
        self.fresh = self.buf.create_tag('fresh',foreground='#ababab')
        self.render_queue()

    def start(self):
        self.running = True
        self.signal = self.session.term.connect('contents-changed',self.changed)
        self.refresh()
        self.changed_at = 0
        self.indicator()
        self.timer = GLib.timeout_add(140,self.indicator)
        self.focus_input()

    def focus_input(self):
        (self.session.term if self.session.direct else self.editor).grab_focus()

    def render_queue(self):
        while child := self.queue_box.get_first_child():
            self.queue_box.remove(child)
        queue = self.session.queue
        self.queue_box.set_visible(bool(queue))
        if not queue:
            return
        paused = self.session.queue_paused
        for idx,item in enumerate(queue):
            row = Gtk.Box(spacing=8)
            row.add_css_class('queue-item')
            badge = Gtk.Label(label='Paused' if paused else (f'Queued #{idx+1}' if len(queue)>1 else 'Queued'))
            badge.add_css_class('queue-badge')
            if paused:
                badge.add_css_class('paused')
            row.append(badge)
            preview = Gtk.Label(label=item['preview'],xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
            preview.add_css_class('queue-preview')
            preview.set_tooltip_text(item['text'])
            row.append(preview)
            if paused and idx==0:
                resume = Gtk.Button(label='Send',focus_on_click=False,tooltip_text='Resume sending queued messages')
                resume.add_css_class('flat')
                resume.connect('clicked',lambda *_: self.window.resume_queue(self.session))
                row.append(resume)
            cancel = Gtk.Button(label='×',focus_on_click=False,tooltip_text='Cancel queued message')
            cancel.add_css_class('flat')
            cancel.add_css_class('queue-cancel')
            cancel.connect('clicked',lambda *_,qid=item['id']: self.window.cancel_queued(self.session,qid))
            row.append(cancel)
            self.queue_box.append(row)

    def render_slash(self,parsed):
        key = (parsed.signature,parsed.selected_index)
        if key==self.slash_key:
            return
        self.slash_key = key
        while child := self.slash_box.get_first_child():
            self.slash_box.remove(child)
        qbar = Gtk.Label(label=f'❯  {parsed.query}',xalign=0,ellipsize=Pango.EllipsizeMode.END)
        qbar.add_css_class('slash-query')
        self.slash_box.append(qbar)
        if parsed.items:
            listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
            for idx,item in enumerate(parsed.items):
                b = Gtk.Button(focus_on_click=False)
                b.add_css_class('flat')
                b.add_css_class('slash-item')
                if item.selected:
                    b.add_css_class('selected')
                row = Gtk.Box(spacing=12)
                cmd = Gtk.Label(label=item.command,xalign=0)
                cmd.add_css_class('slash-cmd')
                row.append(cmd)
                if item.description:
                    desc = Gtk.Label(label=item.description,xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
                    desc.add_css_class('slash-desc')
                    row.append(desc)
                b.set_child(row)
                b.connect('clicked',lambda *_,target=idx,sig=parsed.signature: self.window.choose_slash(self.session,target,sig))
                listing.append(b)
            scroll = Gtk.ScrolledWindow(child=listing,propagate_natural_height=True,max_content_height=260,
                                        hscrollbar_policy=Gtk.PolicyType.NEVER)
            self.slash_box.append(scroll)
        hint = Gtk.Label(label='↑ ↓  choose     Tab  complete     Enter  run     Esc  cancel',xalign=0)
        hint.add_css_class('hint')
        self.slash_box.append(hint)

    def show_panel(self,mode,screen,cursor):
        was_following = self.follow
        self.session.direct = mode
        self.bottom.set_visible(not mode)
        menu = approvals.parse(screen) if mode=='choice' else None
        slash = approvals.parse_slash(screen,cursor,self.session.bg_lines) if mode=='slash' else None
        self.current_menu = menu
        self.current_slash = slash
        self.choice.set_visible(bool(menu))
        self.slash_box.set_visible(bool(slash))
        self.panel.set_visible(bool(mode) and not menu and not slash)
        if menu:
            # Keys go to the CLI; its own selection is the source of truth. Rebuild only on change.
            key = (menu.signature,menu.selected.number if menu.selected else None,tuple(o.checked for o in menu.options),menu.tabs)
            if key!=self.choice_key:
                self.choice_key = key
                while child := self.choice.get_first_child():
                    self.choice.remove(child)
                self.choice.append(self.window.approval_card(self.session,menu=menu))
                parts = ['↑ ↓  choose']
                if menu.multi:
                    parts.append('Space  toggle')
                if menu.tabs:
                    parts.append('← →  section')
                parts.extend(['Enter  confirm','Esc  cancel','or click'])
                hint = Gtk.Label(label='     '.join(parts),xalign=0)
                hint.add_css_class('hint')
                self.choice.append(hint)
            self.footer.hide()
            self.follow = was_following
            if was_following:
                self.to_bottom()
            self.focus_input()
            return menu
        self.choice_key = None
        if slash:
            self.render_slash(slash)
            self.footer.hide()
            self.follow = was_following
            if was_following:
                self.to_bottom()
            self.focus_input()
            return slash
        self.slash_key = None
        if mode:
            # Fallback for unknown interactive CLI screens.
            lines = [l.rstrip() for l in mask_images(screen,self.session.image_refs).splitlines()]
            while lines and not lines[-1].strip():
                lines.pop()
            self.menu_label.set_text('\n'.join(lines[-24:]).strip('\n'))
            GLib.idle_add(self.panel_to_bottom)
            self.footer.hide()
        else:
            self.follow = was_following
            if was_following:
                self.to_bottom()
        self.focus_input()
        return None

    def panel_to_bottom(self):
        adj = self.panel.get_vadjustment()
        adj.set_value(adj.get_upper()-adj.get_page_size())
        return False

    def stop(self):
        self.running = False
        self.attachments.stop()
        self.voice.release()
        self.voice.stop_poll()
        if self.shimmer_tick is not None:
            self.pill_text.remove_tick_callback(self.shimmer_tick)
            self.shimmer_tick = None
        self.session.term.disconnect(self.signal)
        if self.tick:
            self.remove_tick_callback(self.tick)
        if self.timer:
            GLib.source_remove(self.timer)
        if self.fade:
            self.remove_tick_callback(self.fade)

    def shimmer(self,widget,clock):
        # A light band sweeps across the status words, like a glint on glass.
        t = clock.get_frame_time()/1e6
        words = self.pill_words
        n = max(1,len(words))
        center = (t*.9 % 1.6 - .3)*n
        accent = fx.rgb(self.brand.accent)
        out = []
        for i,ch in enumerate(words):
            k = max(0.0,1-abs(i-center)/4.5)
            r,g,b = fx.mix((.62,.63,.66),fx.mix(accent,(1,1,1),.55),k)
            out.append(f'<span foreground="#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}">'
                       f'{GLib.markup_escape_text(ch)}</span>')
        widget.set_markup(''.join(out))
        return True

    def pulse_sent(self):
        """A crisp, subtle confirmation rim when the user sends a prompt."""
        if not self.running:
            return
        self.bottom.add_css_class('sent')
        GLib.timeout_add(260,lambda: self.bottom.remove_css_class('sent') or False)

    def indicator(self):
        now = GLib.get_monotonic_time()
        state = self.session.state
        streaming = now-self.changed_at < 650000 and self.changed_at!=0
        working = state=='working'
        busy = (working or streaming or self.sending) and state not in ('approval','failed')
        animate = self.session.animate and self.get_settings().get_property('gtk-enable-animations')
        self.symbol.set_text(self.brand.mark)
        self.wave.set_visible(busy and animate)
        self.started_work = (self.started_work or now) if working else 0
        if not working:
            self.thinking_info = None
        voice = self.voice.state
        pill = (working or self.sending or voice) and state not in ('approval','failed')
        self.pill.set_shown(bool(pill),animate)
        if voice=='listening':
            words,meta = 'Listening','release to transcribe'
        elif voice=='transcribing':
            words,meta = 'Transcribing',''
        elif self.sending:
            words,meta = 'Sending',''
        else:
            seconds = (now-self.started_work)//1000000 if self.started_work else 0
            words = 'Thinking'
            parts = []
            if self.thinking_info and self.thinking_info.elapsed:
                parts.append(self.thinking_info.elapsed)
            elif seconds:
                parts.append(f'{seconds//60}:{seconds%60:02d}')
            if self.thinking_info and self.thinking_info.tokens:
                parts.append(self.thinking_info.tokens)
            parts.append('Esc to stop')
            meta = '  ·  '.join(parts)
        self.pill_meta.set_text(meta)
        if words!=self.pill_words or not animate:
            self.pill_words = words
            self.pill_text.set_text(words)
        if pill and animate and self.shimmer_tick is None:
            self.shimmer_tick = self.pill_text.add_tick_callback(self.shimmer)
        elif not (pill and animate) and self.shimmer_tick is not None:
            self.pill_text.remove_tick_callback(self.shimmer_tick)
            self.shimmer_tick = None
        if voice:
            self.mic.add_css_class('recording')
        else:
            self.mic.remove_css_class('recording')
        status = {'approval':'Approval requested', 'failed':'Failed',
                  'waiting':'Waiting for input','completed':'Completed'}.get(state,'Live terminal')
        if voice:
            status = 'Listening' if voice=='listening' else 'Transcribing'
        elif working:
            seconds = (now-self.started_work)//1000000
            status = 'Thinking' + (f'  {seconds//60}:{seconds%60:02d}' if seconds else '')
        elif self.sending:
            status = 'Sending'
        elif busy:
            status = 'Receiving output'
        elif self.brand==GENERIC:
            status = 'Read only · No supported agent detected'
        self.status.set_text(status)
        self.stop_btn.set_visible(working and state!='approval')
        has_draft = bool(self.session.draft.get_char_count() or self.session.dropped)
        self.insert.set_tooltip_text('Queue message  Enter' if working else 'Send  Enter')
        self.insert.set_sensitive(not self.sending and not self.attachments.pending
                                  and state!='approval' and has_draft)
        if (self.session.queue and not self.session.queue_paused and not self.sending
                and not self.session.direct and state not in ('working','approval')):
            self.window.drain_queue(self.session)
        return True

    def scrolled(self,adj):
        val = adj.get_value()
        page = adj.get_page_size()
        upper = adj.get_upper()
        at_bottom = val + page >= upper - 24
        if self._updating or self._programmatic_scroll or self.pin_idle is not None:
            self._last_scroll_value = val
            return
        if (upper,page)!=self.metrics:
            self._last_scroll_value = val
            return
        if at_bottom:
            self.follow = True
        elif val < self._last_scroll_value - 1:
            self.follow = False
        self._last_scroll_value = val

    def bounds_changed(self,adj):
        self.metrics = (adj.get_upper(),adj.get_page_size())
        if self.follow and not self.pin_idle:
            self.pin_idle = GLib.idle_add(self.pin_after_layout)

    def pin_after_layout(self):
        self.pin_idle = None
        if self.running and self.follow:
            adj = self.scroll.get_vadjustment()
            target = max(0.0,adj.get_upper()-adj.get_page_size())
            self._programmatic_scroll = True
            try:
                adj.set_value(target)
                self._last_scroll_value = adj.get_value()
                self.output.scroll_mark_onscreen(self.end_mark)
            finally:
                self._programmatic_scroll = False
        return False

    def wheel(self,controller,dx,dy):
        if dy < 0:
            self.follow = False
        if controller.get_unit()!=Gdk.ScrollUnit.WHEEL:
            return False
        # A physical wheel notch moves one tenth of the grid, as in VTE.
        adj = self.scroll.get_vadjustment()
        step = max(1,self.session.term.get_row_count()//10)
        height = self.session.term.get_char_height()
        target = max(0.0,min(max(0.0,adj.get_upper()-adj.get_page_size()),adj.get_value()+dy*step*height))
        adj.set_value(target)
        if dy > 0 and target + adj.get_page_size() >= adj.get_upper() - 24:
            self.follow = True
        return True

    def page(self,down):
        if not down:
            self.follow = False
        adj = self.scroll.get_vadjustment()
        target = max(0.0,min(max(0.0,adj.get_upper()-adj.get_page_size()),adj.get_value()+adj.get_page_size()*(.9 if down else -.9)))
        adj.set_value(target)
        if down and target + adj.get_page_size() >= adj.get_upper() - 24:
            self.follow = True

    def changed(self,*_):
        if self.running and self.tick is None:
            self.tick = self.add_tick_callback(self.refresh)

    def refresh(self,*_):
        self.tick = None
        if self.sending:
            return False
        screen,cursor = self.window.visible_text(),self.session.cursor_line()
        mode = self.session.direct
        detected_menu = approvals.parse(screen)
        if self.session.state=='approval' or agy_prompt.needs_terminal(screen) or detected_menu is not None:
            mode = 'choice'
        elif (mode and prompt_is_empty(screen,cursor,self.brand) and not _CHOICE.search(screen[-280:])
              and not (mode=='input' and GLib.get_monotonic_time()-getattr(self.session,'input_since',0)<1500000)):
            mode = None
        if mode or self.session.direct:
            widget = self.show_panel(mode,screen,cursor)
            if mode and not isinstance(widget,approvals.Menu):
                if isinstance(widget,approvals.SlashMenu):
                    # Keep conversation visible above the slash command palette.
                    screen,cursor = '\n'.join(screen.rstrip().splitlines()[:widget.start]),None
                else:
                    return False
            elif isinstance(widget,approvals.Menu):
                # The card shows the approval/choice. Keep the conversation above it, without a duplicate.
                screen,cursor = '\n'.join(screen.rstrip().splitlines()[:widget.start]),None
        text,footer,thinking = parse_screen(screen,cursor)
        if thinking:
            self.thinking_info = thinking
        if footer!=getattr(self,'last_footer',None) or text!=getattr(self,'last_screen',None):
            # Serializing colors is costly. Only do it when the screen text changed.
            self.session.capture_colors()
            self.last_footer,self.last_screen = footer,text
        colors = self.session.colors
        self.footer.set_markup('   ·   '.join(
            f'<span foreground="{colors[line_key(part)]}">{GLib.markup_escape_text(part)}</span>'
            if line_key(part) in colors else GLib.markup_escape_text(part)
            for part in footer.split('   ·   ')) if footer else '')
        self.session.last_footer_text = footer
        self.footer.set_tooltip_text(footer or None)
        self.footer.set_visible(bool(footer))
        text = mask_images(text,self.session.image_refs)
        cols = self.session.term.get_column_count()
        if self.brand!=GENERIC:
            text = self.session.scrollback.update(text,cols)
            text = reflow_prose(text,cols,self.brand.provider,self.session.colors,self.session.bg_lines)
        if text==self.last:
            return False
        self.changed_at = GLib.get_monotonic_time()
        self.indicator()
        adj = self.scroll.get_vadjustment()
        follow = self.follow
        position = adj.get_value()
        old_size = self.buf.get_char_count()
        append = self.last and text.startswith(self.last)
        # Repaint just the changed lines. VTE may rewrite a line instead of appending.
        lines = text.split('\n')
        old = self.last.split('\n')
        user_flags = self._classify_user_lines(lines)
        common = 0
        for a,b in zip(old,lines):
            if a!=b:
                break
            common += 1
        common = min(common,len(old)-1,len(lines)-1)
        # If the boundary sits inside a user block, back up one line so user_last/user_first tags update cleanly.
        while common > 0 and user_flags[common]:
            common -= 1
        self._updating = True
        try:
            _,start = self.buf.get_iter_at_line(common)
            self.buf.delete(start,self.buf.get_end_iter())
            self.images = [(a,w) for a,w in self.images if not a.get_deleted()]
            code = False
            diff = False
            for n,line in enumerate(lines):
                fence = line.lstrip().startswith(('```','~~~'))
                if fence:
                    code = not code
                    diff = code and line.strip()[3:].strip().lower() in ('diff','patch')
                elif not code:
                    if line.startswith(('diff --git ','@@ ','--- ')):
                        diff = True
                    elif diff and not line.startswith(('+','-',' ','@@','index ','\\')):
                        diff = False
                if n<common:
                    continue
                if n>common:
                    self.buf.insert(self.buf.get_end_iter(),'\n')
                if user_flags[n]:
                    first = n==0 or not user_flags[n-1]
                    last = n==len(lines)-1 or not user_flags[n+1]
                    self._write_user_line(line,first,last)
                elif diff and not fence and line.startswith(('+','-','@@')):
                    self.write(line,{'-':'removed','+':'added','@':'hunk'}[line[0]])
                else:
                    self.format_line(line,code,fence)
            self.buf.move_mark(self.end_mark,self.buf.get_end_iter())
        finally:
            self._updating = False
        self.last = text
        if append and self.session.animate and self.buf.get_char_count()>old_size and self.get_settings().get_property('gtk-enable-animations'):
            self.buf.remove_tag(self.fresh,*self.buf.get_bounds())
            self.buf.apply_tag(self.fresh,self.buf.get_iter_at_offset(old_size),self.buf.get_end_iter())
            self.fade_start = GLib.get_monotonic_time()
            if self.fade is None:
                self.fade = self.add_tick_callback(self.brighten)
        self.follow = follow
        if follow:
            self.to_bottom()
        else:
            def restore():
                if self.running and not self.follow:
                    a = self.scroll.get_vadjustment()
                    self._programmatic_scroll = True
                    try:
                        a.set_value(min(position,max(0.0,a.get_upper()-a.get_page_size())))
                        self._last_scroll_value = a.get_value()
                    finally:
                        self._programmatic_scroll = False
                return False
            self._programmatic_scroll = True
            try:
                adj.set_value(min(position,max(0.0,adj.get_upper()-adj.get_page_size())))
                self._last_scroll_value = adj.get_value()
            finally:
                self._programmatic_scroll = False
            GLib.idle_add(restore)
        return False

    def _classify_user_lines(self,lines):
        """Identify full single-line and multiline user prompt blocks."""
        flags = [False]*len(lines)
        code = False
        in_user = False
        bg_lines = self.session.bg_lines
        sent_lines = self.session.sent_lines
        for i,line in enumerate(lines):
            if line.lstrip().startswith(('```','~~~')):
                code = not code
                in_user = False
                continue
            if code:
                continue
            s = line.strip()
            starts_user = (
                (self.brand.provider=='agy' and line.lstrip().startswith('> '))
                or bool(re.match(r'^\s*[❯›]\s+\S',line))
            )
            if starts_user:
                flags[i] = True
                in_user = True
                continue
            if in_user:
                if not s:
                    # Keep blank line inside a multiline user message only if the next line also belongs to it.
                    if i+1<len(lines):
                        nxt = lines[i+1]
                        ns = nxt.strip()
                        if ns and ((bg_lines and line_key(nxt) in bg_lines) or ns in sent_lines):
                            flags[i] = True
                            continue
                    in_user = False
                    continue
                if (_ART.search(line) or _META.match(s) or _RULE.fullmatch(s)
                        or s.startswith(('⏺','●','•','⎿','Bash(','Read(','Edit(','Write(','Update(','Search(','Task(','! ','$ ','▶ ','◇ ','#'))):
                    in_user = False
                    continue
                if line.startswith(('  ','\t')) or (bg_lines and line_key(line) in bg_lines) or s in sent_lines:
                    flags[i] = True
                    continue
                in_user = False
        return flags

    def _write_user_line(self,line,first,last):
        tags = ['user']
        if first:
            tags.append('user_first')
        if last:
            tags.append('user_last')
        text = line.strip() if first else ('  ' + line.strip() if line.strip() else '')
        self.buf.insert_with_tags_by_name(self.buf.get_end_iter(),text,*tags)

    def brighten(self,_,clock):
        phase = max(0,(clock.get_frame_time()-self.fade_start)/90000)
        if phase>=1:
            self.buf.remove_tag(self.fresh,*self.buf.get_bounds())
            self.fade = None
            return False
        gray = int(178+47*(1-(1-phase)**2))
        self.fresh.set_property('foreground','#'+f'{gray:02x}'*3)
        return True

    def write(self,text,tag=None):
        if tag:
            self.buf.insert_with_tags_by_name(self.buf.get_end_iter(),text,tag)
        else:
            self.buf.insert(self.buf.get_end_iter(),text)

    def format_line(self,line,code,fence):
        color = None if code or fence or _PROMPT.match(line.strip()) else self.session.colors.get(line_key(line))
        start = self.buf.get_char_count()
        self.format_plain(line,code,fence)
        if color:
            tag = self.buf.get_tag_table().lookup('fg'+color)
            if tag is None:
                tag = self.buf.create_tag('fg'+color,foreground=color)
            self.buf.apply_tag(tag,self.buf.get_iter_at_offset(start),self.buf.get_end_iter())

    def format_plain(self,line,code,fence):
        if not code and _META.match(line.strip()):
            self.write(line.strip().strip('─━ '),'meta')
            return
        if not code and _ART.search(line):
            self.write(line,'grid')
            return
        if fence:
            self.write(line.strip()[3:].strip().upper(),'muted')
            return
        if code or line.lstrip().startswith(('! ','$ ','▶ ','Bash(')):
            self.write(line,'code')
            return
        if line.lstrip().startswith('⎿'):
            self.write(line,'muted')
            return
        heading = re.match(r'^#{1,6} +(.+)',line)
        if heading:
            self.write(heading[1].replace('**',''),'heading')
            return
        if line.startswith(('- ','* ')):
            line = '• '+line[2:]
        if line.startswith('> '):
            self.write('│  '+line[2:],'muted')
            return
        if line.startswith('◇ ') and line.endswith(' ◀') and self.image(line[2:-2]):
            return
        end = 0
        for m in _INLINE.finditer(line):
            self.write(line[end:m.start()])
            end = m.end()
            if m[1]:
                self.write(m[1],'bold')
            elif m[2]:
                self.write(m[2],'inline')
            elif m[3]:
                self.write(m[3],'italic')
            elif m[4]=='!' and self.image(m[6]):
                continue
            else:
                self.write(m[5] or m[6],'link')
        self.write(line[end:])

    def image(self,url):
        try:
            uri = urlparse(url)
            if uri.scheme or uri.netloc or len(self.images)>=10:
                return False
            root = self.session.directory().resolve()
            path = (root/unquote(uri.path)).resolve()
            if not path.is_relative_to(root) or path.suffix.lower() not in IMAGES:
                return False
            if not path.is_file() or path.stat().st_size>20_000_000:
                return False
        except (ValueError,OSError,RuntimeError):
            return False
        anchor = self.buf.create_child_anchor(self.buf.get_end_iter())
        widget = Gtk.Picture(can_shrink=True,content_fit=Gtk.ContentFit.CONTAIN,
                             alternative_text=path.name,tooltip_text=path.name)
        self.output.add_child_at_anchor(widget,anchor)
        self.images.append((anchor,widget))
        if path in self.cache:
            self.attach(widget,self.cache[path])
        elif path in self.pending:
            self.pending[path].append(widget)
        else:
            self.pending[path] = [widget]
            def decode():
                try:
                    pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path),580,260,True)
                except GLib.Error:
                    pix = None
                GLib.idle_add(self.loaded,path,pix)
            _DECODER.submit(decode)
        return True

    def loaded(self,path,pix):
        widgets = self.pending.pop(path,[])
        if self.running:
            if len(self.cache)>=10:
                self.cache.pop(next(iter(self.cache)))
            self.cache[path] = pix
            for widget in widgets:
                if widget.get_parent():
                    self.attach(widget,pix)
            if self.follow:
                GLib.idle_add(self.to_bottom)
        return False

    def to_bottom(self):
        if self.running and self.follow:
            adj = self.scroll.get_vadjustment()
            self.metrics = (adj.get_upper(),adj.get_page_size())
            self._programmatic_scroll = True
            try:
                adj.set_value(max(0.0,adj.get_upper()-adj.get_page_size()))
                self._last_scroll_value = adj.get_value()
                self.output.scroll_mark_onscreen(self.end_mark)
            finally:
                self._programmatic_scroll = False
            if not self.pin_idle:
                self.pin_idle = GLib.idle_add(self.pin_after_layout)
        return False

    def attach(self,widget,pix):
        if pix:
            widget.set_paintable(Gdk.Texture.new_for_pixbuf(pix))
            width = min(pix.get_width(),max(160,self.output.get_width()-48))
            widget.set_size_request(width,round(pix.get_height()*width/pix.get_width()))
        else:
            widget.set_alternative_text('Preview unavailable')
            widget.set_size_request(32,32)

    def zoom(self,key):
        delta = -1 if key=='minus' else 1
        self.session.read_size = 15 if key=='0' else min(26,max(11,self.session.read_size+delta))
        self.apply_font()

    def apply_font(self):
        family = ('sans-serif','monospace','serif')[self.session.read_family]
        self.editor_scroll.set_min_content_height(max(42,self.session.read_size*2+18))
        self.size_label.set_text(f'{self.session.read_size} px')
        self.font.load_from_string(f'textview {{font-family: {family}; font-size: {self.session.read_size}px;}}')

    def actions(self):
        selected = self.buf.get_selection_bounds()
        text = self.buf.get_text(*selected,True) if selected else self.window.visible_text()
        if not selected:
            self.window.message_actions(text,self.session.directory(),review=True)
            return
        items = actions.parse(text,self.session.directory())
        if not items:
            self.window.notice('No commands or local files detected.')
            return
        self.window.choose_actions(items,self.session.directory(),review=True)

    def read(self):
        self.window.dismiss_compose()
        self.window.read_response()
