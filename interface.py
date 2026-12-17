"""Shared presentation for interactive terminal agents, with no process control."""
from dataclasses import dataclass
import re
import math
import time
import attachments
from dictation import Voice
import agy_prompt
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse,unquote
import gi
gi.require_version('Gtk','4.0')
from gi.repository import Gtk, Gdk, GLib, Pango, GdkPixbuf
from preview import IMAGES
import actions
import approvals
from activity import VOICE_KEYS, parse_thinking_line, strip_interrupt, interrupt_footer, voice_control_row, voice_status
import fx
import html as _html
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
_FOOTER = re.compile(r'^(?:\? for shortcuts|esc to interrupt|ctrl\+c to interrupt|shift\+tab to cycle|[◐◑◒◓○●]\s+\w+\s+·\s+/effort$|[⏵▶]+ .*?mode on|← for .*?shortcuts|(?:gpt-|o[1-9]-|codex-|claude-|gemini-).*?[·•]|\d+% context left)',re.I)
_ART = re.compile(r'[\u2580-\u259f]{2,}|[╭╮╰╯┌┐└┘│]')
_PASTE_CHIP = re.compile(r'\[Pasted\s+(?:text|content|image|clipboard)[^\]]*\]',re.I)

_FRAME_RULE = re.compile(r'^(\s*[─━]{8,})\s{1,}(.{1,36})$')


def prompt_frame(screen,cursor):
    """Exclude Claude's right-hand companion only inside a framed prompt.

    The decorations share terminal rows with the editable input. Use the
    width of both dividers, never whitespace or the content of a draft alone.
    """
    if '❯' not in screen or ('─' not in screen and '━' not in screen):
        return screen,cursor
    rows = screen.splitlines()
    for i in range(len(rows)-2,0,-1):
        if not rows[i].lstrip().startswith('❯'):
            continue
        top = _FRAME_RULE.fullmatch(rows[i-1].rstrip())
        if not top or not top[2].strip():
            continue
        end = next((j for j in range(i+1,len(rows)) if _FRAME_RULE.fullmatch(rows[j].rstrip())),None)
        if end is None:
            continue
        bottom = _FRAME_RULE.fullmatch(rows[end].rstrip())
        width = min(len(top[1]),len(bottom[1]))
        if not re.search(r'[^\w\s]',top[2]+bottom[2]):
            continue
        for j in range(max(0,i-3),end+1):
            old = rows[j]
            if j in (i-1,end):
                rows[j] = '─'*width
            elif j<i-1:
                if len(old)-len(old.lstrip())>=width:
                    rows[j] = ''
            elif len(old)>width or not old.isascii():
                # Slice in terminal columns, including double-width CJK text.
                pos = 0
                for k,char in enumerate(old):
                    if pos>=width:
                        if char.isspace():
                            rows[j] = old[:k].rstrip()
                        break
                    pos += 0 if GLib.unichar_iszerowidth(char) else 2 if GLib.unichar_iswide(char) else 1
            if cursor and j>=i and cursor[1].strip()==old.strip():
                cursor = cursor[0],rows[j]
        return '\n'.join(rows),cursor
    return screen,cursor


def prompt_row(screen,cursor=None):
    """Find the bottom prompt without interpreting model/status rows as a draft."""
    screen,cursor = prompt_frame(screen,cursor)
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
    screen,cursor = prompt_frame(screen,cursor)
    row,value = prompt_row(screen,cursor)
    lines = screen.splitlines()
    return bool(value and row and row+1<len(lines) and lines[row].strip()==cursor[1].strip()
                and lines[row].strip().startswith('❯') and _RULE.fullmatch(lines[row-1])
                and _RULE.fullmatch(lines[row+1]))


def prompt_is_empty(screen,cursor,brand):
    val = prompt_value(screen,cursor)
    return val == '' or claude_suggestion(screen,cursor,brand)


def echoed(screen,cursor,expected,allow_chip=True):
    """Match a single-line or multiline draft, including wraps and CLI paste chips."""
    screen,cursor = prompt_frame(screen,cursor)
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
    # A paste chip in an earlier turn must never submit a different draft.
    for i in range(len(lines)-1,-1,-1):
        m = _PROMPT.fullmatch(lines[i].strip())
        if not m:
            continue
        block = [m[1].strip()]
        for line in lines[i+1:]:
            if _RULE.fullmatch(line.strip()) or _FOOTER.match(line.strip()):
                break
            if line.strip():
                block.append(line.strip())
        if allow_chip and len(block)==1 and _PASTE_CHIP.fullmatch(block[0]):
            return True
        return re.sub(r'\s+','',''.join(block))==re.sub(r'\s+','',expected)
    return False


def mask_images(text,refs):
    if not refs or '"' not in text:
        return text
    # Terminal applications can insert line breaks into long file references.
    def replace(match):
        ref = re.sub(r'\n[ \t]*','',match[0])
        return '[image]' if ref in refs else match[0]
    return re.sub(r'"(?:[^"\\]|\\.)*"',replace,text)


_LIMIT = re.compile(r'^(?:[⚠!△]\ufe0f?\s*)?(?:(?:you(?:[\x27’]ve| have)?\s+)?(?:hit |reached |approaching )?(?:your |the )?(?:usage |rate |weekly |daily |session |5h |[0-9]+[- ]hour )?limits?\b|(?:less than |under )?\d+%\s+(?:of |context |left|remaining)|(?:context|tokens?|weekly|5h)\s*[:·]?\s*\d+%)',re.I)
_META = re.compile(r'^(?:[─━ ·✻✳✽✶*]+)?(?:worked for|baked for|brewed for|cooked for|churned for|thought for|elapsed|finished in|completed in|compacted conversation|context compacted|background terminal|ran \d+ commands?|explored \d+ files?)\b',re.I)


def finished_turn(screen):
    for row in reversed(screen.rstrip().splitlines()[-8:]):
        if re.match(r'^[❯›]\s+\S',row.strip()):
            return False
        if re.match(r'^[─━ ·✻✳✽✶*]*(?:worked|brewed|baked|cooked|thought|churned) for\b',row.strip(),re.I):
            return True
    return False


def parse_screen(text,cursor=None):
    """Separate transcript, pinned CLI footer, and active thinking metadata."""
    text,cursor = prompt_frame(text,cursor)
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
        elif thinking and line in ('●','⏺'):
            lines.pop()
        else:
            break
    pinned = []
    voice = any(voice_status(provider,text) for provider in VOICE_KEYS) if footer else False
    for raw in footer:
        line = raw.strip()
        if not line or _RULE.fullmatch(line) or voice and voice_control_row(line):
            continue
        if (info := parse_thinking_line(line)) is not None:
            thinking = thinking or info
            continue
        line = strip_interrupt(line)
        line = re.sub(r'^(?:← for .*?·\s*)?\? for shortcuts\s*','',line,flags=re.I)
        if line and not line.lower().startswith(('esc to interrupt','ctrl+c to interrupt','shift+tab to cycle')) and line not in pinned:
            pinned.append(line)
    cleaned = transcript_lines(lines)
    if not thinking and len(cleaned)<len(lines):
        thinking = next((info for raw in reversed(lines[-8:]) if (info:=parse_thinking_line(raw))),None)
    return '\n'.join(cleaned).strip('\n'),'   ·   '.join(pinned),thinking


def transcript_lines(lines):
    cleaned = []
    fence = None
    # Strip any live thinking spinner lines near the bottom of the screen too.
    tail_floor = max(0,len(lines)-8)
    for idx,raw in enumerate(lines):
        line = raw.rstrip()
        if line and raw.endswith('  '):
            line += '  '
        if fence:
            if line.strip().startswith(fence):
                fence = None
        else:
            if idx>=tail_floor and parse_thinking_line(line):
                continue
            if _RULE.fullmatch(line) and not _ART.search(line):
                line = ''
            is_list = line.startswith('• ') and any(lines[j].startswith('• ')
                     for j in (idx-1,idx+1) if 0<=j<len(lines))
            if not is_list:
                line = re.sub(r'^[⏺●•]\ufe0f?\s+', '',line)
            if line.strip().startswith(('```','~~~')):
                fence = line.strip()[:3]
        cleaned.append(line)
    return cleaned


def split_screen(text,cursor=None):
    """Separate pinned CLI status from transcript text before tracking scrollback."""
    body,pinned,_ = parse_screen(text,cursor)
    return body,pinned


def response(text,cursor=None):
    return split_screen(text,cursor)[0]


def input_field(screen,cursor):
    """Extract the live editable prompt without duplicating any previous turns."""
    screen,cursor = prompt_frame(screen,cursor)
    rows = screen.rstrip().splitlines()
    for i in range(len(rows)-1,-1,-1):
        if _PROMPT.fullmatch(rows[i].strip()):
            field = [rows[i].strip()]
            for line in rows[i+1:]:
                if _RULE.fullmatch(line.strip()) or _FOOTER.match(line.strip()):
                    break
                field.append(line.rstrip())
            return '\n'.join(field).rstrip()
    return ''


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
    wrap_at = max(16,(columns or 80)-6)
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

    for index,line in enumerate(lines):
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
            # Only the last physical row can be evidence of a hard wrap.
            # A growing merged paragraph otherwise swallows every newline.
            physical = lines[index-1]
            near_edge = len(physical.rstrip())+min(14,len(first_word))+1>=wrap_at
            if near_edge and not physical.endswith('  '):
                hyphen = ps.endswith('-') and len(ps)>=2 and ps[-2].isalpha() and cs[0].islower()
                url = (len(physical.rstrip())>=(columns or 80)-1 and re.search(r'https?://\S+$',ps))
                merged = ps+cs if hyphen or url else ps+' '+cs
                propagate_color(prev,line,merged)
                out[-1] = merged
                continue
        out.append(line)
    return '\n'.join(out)


_TOKEN = re.compile(r'<(/?)(\w+)([^>]*)>|([^<]+)')
_FONT = re.compile(r'color="?(#[0-9a-fA-F]{6})')
_BG = re.compile(r'background-color:\s*(#[0-9a-fA-F]{6})',re.I)
_BULLET = re.compile(r'^\s*[⏺●•]\ufe0f?\s+')


def line_key(line):
    return _BULLET.sub('',line).strip()


def status_color(line,colors):
    key = line_key(line)
    if key in colors:
        return colors[key]
    if _LIMIT.match(key) and re.search(r'limit|quota',key,re.I):
        return '#f4ad70'
    return None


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


def line_styles(markup,spans=None):
    """Extract per-line foreground colors and non-default background markers from VTE HTML."""
    fg_out = {}
    bg_out = set()
    fgs,bgs = [],[]
    chars,fg_counts,bg_chars,total_chars = [],{},0,0
    bold = italic = offset = 0
    ranges = []

    def finish():
        nonlocal bg_chars,total_chars,offset
        raw = ''.join(chars)
        text = line_key(raw)
        if spans is not None and text and ranges:
            margin = raw.find(text)
            runs = [(max(0,a-margin),min(len(text),b-margin),tag) for a,b,tag in ranges
                    if b>margin and a<margin+len(text)]
            if runs:
                spans[text] = runs
        offset = 0
        ranges.clear()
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
                if spans is not None and part.strip():
                    if bold:
                        ranges.append((offset,offset+len(part),'bold'))
                    if italic:
                        ranges.append((offset,offset+len(part),'italic'))
                    if fg and (ink:=normalize_color(fg)):
                        ranges.append((offset,offset+len(part),ink))
                offset += len(part)
                weight = sum(1 for c in part if not c.isspace())
                if weight:
                    fg_counts[fg] = fg_counts.get(fg,0)+weight
                    total_chars += weight
                    if bg and bg.lower() not in ('#111111','#000000'):
                        bg_chars += weight
        elif m[2] in ('b','strong'):
            bold = max(0,bold+(-1 if m[1] else 1))
        elif m[2] in ('i','em'):
            italic = max(0,italic+(-1 if m[1] else 1))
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


class Scrollback:
    """Keep lines pushed off an agent screen, ignoring full-screen repaints."""
    def __init__(self):
        self.previous = []
        self.history = []
        self.discarded = 0
        self.columns = None
        self.position = None
        self.top = self.checked = None

    def capture(self,text,columns,displaced=None):
        lines = text.splitlines()
        old = self.previous
        if displaced is not None:
            # The normal screen provides exact displaced rows, even if two
            # successive visible screens do not overlap at all.
            self.history.extend(displaced)
        elif not lines:
            return
        elif columns==self.columns and old and lines!=old:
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
                    break
            else:
                # A fresh user turn can replace the entire alternate screen.
                if (old[0].lstrip().startswith(('❯ ','› ','> ')) and lines[0].lstrip().startswith(('❯ ','› ','> ')) and lines[0] not in old
                        and not any(line in old for line in lines if line.strip())):
                    self.history.extend(old)
        self.trim()
        self.previous,self.columns = lines,columns

    def trim(self):
        if len(self.history)>50000:
            self.discarded += len(self.history)-50000
            self.history = self.history[-50000:]

    def recover_codex(self,reply):
        """Restore a lost prefix only when the visible grid matches the final reply."""
        if not reply or not self.previous:
            return False
        rows = self.previous.copy()
        while rows and (not rows[-1].strip() or _META.match(rows[-1].strip())):
            rows.pop()
        # Ignore presentation-only differences such as wrapping or Markdown
        # emphasis. A short/common ending is insufficient to identify a reply.
        def key(text):
            return re.sub(r'[\s`*#•]+','',text)
        suffix = key('\n'.join(rows))
        source = key(reply)
        if len(suffix)<128 or len(source)<=len(suffix) or not source.endswith(suffix):
            return False
        missing = source[:-len(suffix)]
        prior = key('\n'.join(self.history[-len(reply.splitlines())-4:]))
        if prior.endswith(missing) or source.count(suffix)>1:
            return False
        # Only insert whole missing rows. Don't splice words from the log
        # into the middle of a live, partially wrapped terminal row.
        head = []
        size = 0
        for line in reply.splitlines():
            size += len(key(line))
            if size>len(missing):
                break
            head.append(line)
        if not head:
            return False
        # The beginning may already have scrolled into Relay's own history.
        common = 0
        for i,line in enumerate(reversed(self.history[-len(head):]),1):
            if key(line)==key(head[0]) and key('\n'.join(self.history[-i:]))==key('\n'.join(head[:i])):
                common = i
        if common>=len(head):
            return False
        self.history.extend(head[common:])
        self.trim()
        return True


    def update(self,text,columns):
        self.capture(text,columns)
        return '\n'.join(self.history+text.splitlines())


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
        self.started_work = 0
        self.sent_until = 0
        self.thinking_info = None
        # A transcription can outlive the tab's previous set of widgets.
        self.voice = session.dictation or Voice(self)
        self.voice.view = self
        header.append(self.status)
        self.call_bar = Gtk.Box(spacing=10,visible=False,halign=Gtk.Align.CENTER)
        self.call_bar.add_css_class('call-bar')
        self.orb = fx.VoiceOrb(self.brand.provider)
        self.call_bar.append(self.orb)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2,valign=Gtk.Align.CENTER)
        self.call_label = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END,width_chars=19)
        self.call_label.add_css_class('call-status')
        details.append(self.call_label)
        self.call_detail = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END)
        self.call_detail.add_css_class('call-detail')
        details.append(self.call_detail)
        self.call_bar.append(details)
        self.call_mute = fx.icon_control(Gtk.Button(focus_on_click=False))
        self.call_mute.add_css_class('mute-btn')
        self.call_mute.connect('clicked',lambda *_: window.voice_action('mute'))
        self.call_bar.append(self.call_mute)
        end = fx.icon_control(Gtk.Button(tooltip_text='End voice call',focus_on_click=False))
        end.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons/hangup.svg')))
        end.add_css_class('stop-btn')
        end.connect('clicked',lambda *_: window.voice_action('end'))
        self.call_bar.append(end)
        def control(text,fn):
            b = Gtk.Button(label=text,focus_on_click=False)
            b.set_tooltip_text('Zoom in' if text=='+' else 'Zoom out')
            fx.icon_control(b,compact=True)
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
        self.output = Gtk.TextView(editable=False,cursor_visible=False,wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                   pixels_above_lines=4,pixels_below_lines=3,pixels_inside_wrap=4,
                                   left_margin=6,right_margin=10,top_margin=10,bottom_margin=10)
        self.output.add_css_class('transcript')
        self.buf = self.output.get_buffer()
        self.end_mark = self.buf.create_mark('end',self.buf.get_end_iter(),False)
        self.buf.create_tag('grid',family='monospace',pixels_above_lines=1,pixels_below_lines=1,
                            wrap_mode=Gtk.WrapMode.NONE,foreground=self.brand.accent)
        self.heading_tag = self.buf.create_tag('heading',weight=700,foreground=self.brand.accent,pixels_above_lines=9,pixels_below_lines=4)
        self.code_tag = self.buf.create_tag('code',family='monospace',foreground='#c3d9e8',paragraph_background='#1c2127',left_margin=10,pixels_above_lines=2,pixels_below_lines=2)
        self.buf.create_tag('added',foreground='#a3dbad',paragraph_background='#1b3224')
        self.buf.create_tag('removed',foreground='#f3aaa8',paragraph_background='#392323')
        self.buf.create_tag('hunk',foreground='#9fc6f9',paragraph_background='#1f2c3d')
        self.images,self.cache,self.pending = [],{},{}
        self.buf.create_tag('user',paragraph_background='#292c30',foreground='#fafafa',
                            left_margin=10,right_margin=10,pixels_above_lines=2,pixels_below_lines=2)
        self.buf.create_tag('user_first',pixels_above_lines=7)
        self.buf.create_tag('user_last',pixels_below_lines=7)
        self.buf.create_tag('bold',weight=700)
        self.buf.create_tag('inline',family='monospace',foreground='#f0cc99',background='#2c2a29')
        self.buf.create_tag('bullet',foreground=self.brand.accent,weight=700)
        self.buf.create_tag('gap',scale=.55,pixels_above_lines=1,pixels_below_lines=1)
        self.buf.create_tag('italic',style=Pango.Style.ITALIC)
        self.buf.create_tag('link',underline=Pango.Underline.SINGLE,foreground='#92cafa')
        self.links = {}
        link_click = Gtk.GestureClick(button=1)
        link_click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        link_click.connect('pressed',self.link_pressed)
        link_click.connect('released',self.link_released)
        self.output.add_controller(link_click)
        hover = Gtk.EventControllerMotion()
        hover.connect('motion',self.link_motion)
        self.output.add_controller(hover)
        self.pressed_link = self.hover_link = None
        self.buf.create_tag('muted',foreground='#adadad')
        self.meta_tag = self.buf.create_tag('meta',foreground='#a1a4aa',pixels_above_lines=5,pixels_below_lines=5)
        self.scroll = Gtk.ScrolledWindow(child=self.output,vexpand=True,hscrollbar_policy=Gtk.PolicyType.NEVER)
        pane.append(self.scroll)
        self.history = session.scrollback
        self.follow = self.history.position is None
        self.scroll_revision = 0
        self.wheel_tick = None
        self._updating = False
        self._programmatic_scroll = False
        self.scroll_input_until = 0
        self.dragging_scrollbar = False
        adj = self.scroll.get_vadjustment()
        self.pin_tick = None
        self.smooth_until = self.scroll_frame = 0
        self.repaint_timer = None
        self.repaint_deadline = None
        adj.connect('value-changed',self.scrolled)
        adj.connect('changed',self.bounds_changed)
        # A layout change (an attachment, menu, pill or font change) can move
        # the adjustment just like a scroll. Only user input changes follow mode.
        drag = Gtk.GestureClick(button=0)
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.connect('pressed',lambda *_: setattr(self,'dragging_scrollbar',True))
        for signal in ('released','cancel','stopped'):
            drag.connect(signal,lambda *_: setattr(self,'dragging_scrollbar',False))
        self.scroll.get_vscrollbar().add_controller(drag)
        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect('scroll',self.wheel)
        self.scroll.add_controller(wheel)
        pill = Gtk.Box(spacing=11,halign=Gtk.Align.START)
        pill.add_css_class('thinking')
        self.pill_loader = fx.Loader(self.brand.provider,30,valign=Gtk.Align.CENTER)
        pill.append(self.pill_loader)
        self.pill_text = Gtk.Label(xalign=0,margin_end=3)
        self.pill_text.add_css_class('shimmer')
        pill.append(self.pill_text)
        self.waveform = fx.Waveform(self.brand.provider)
        pill.append(self.waveform)
        self.pill_meta = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END,margin_end=3)
        self.pill_meta.add_css_class('pill-meta')
        pill.append(self.pill_meta)
        self.pill = fx.Slide(pill,vertical=True,duration=.24,shown=False,overshoot=0.9,travel_cap=18)
        pane.append(self.pill)
        pane.append(self.call_bar)
        self.shimmer_tick = None
        self.pill_words = ''
        self.menu_label = Gtk.Label(xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR,selectable=True)
        self.panel = Gtk.ScrolledWindow(child=self.menu_label,visible=False,min_content_height=44,
                       propagate_natural_height=True,max_content_height=160,hscrollbar_policy=Gtk.PolicyType.NEVER)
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
        self.slash_grace = None
        self.slash_retry = None
        # Queued follow-up messages waiting for the current turn.
        self.queue_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,visible=False)
        self.queue_box.add_css_class('queue-strip')
        pane.append(self.choice)
        pane.append(self.slash_box)
        pane.append(self.panel)
        self.queue_scroll = Gtk.ScrolledWindow(child=self.queue_box,propagate_natural_height=True,
                              max_content_height=128,hscrollbar_policy=Gtk.PolicyType.NEVER)
        pane.append(self.queue_scroll)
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
        self.voice_preview = Gtk.Label(xalign=0,visible=False,ellipsize=Pango.EllipsizeMode.START)
        self.voice_preview.add_css_class('voice-preview')
        bottom.append(self.voice_preview)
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
        self.mic = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER)
        fx.icon_control(self.mic)
        self.mic.add_css_class('mic')
        self.mic.connect('clicked',self.voice.toggle)
        self.mic_state = ''
        line.append(self.mic)
        self.call_start = None
        if self.brand.provider in VOICE_KEYS:
            key = 'F8' if self.brand.provider=='codex' else 'F6'
            self.call_start = fx.icon_control(Gtk.Button(focus_on_click=False,
                tooltip_text=f'Start a voice call with {self.brand.name}  {key} · Audio handled by the provider'))
            self.call_start.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons/call-start.svg')))
            self.call_start.add_css_class('send-btn')
            self.call_start.connect('clicked',lambda *_: window.voice_action('start'))
            line.append(self.call_start)
        self.stop_btn = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER,visible=False,
                                   tooltip_text='Stop task  Esc')
        self.stop_btn.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons'/'stop.svg')))
        fx.icon_control(self.stop_btn)
        self.stop_btn.add_css_class('stop-btn')
        self.stop_btn.connect('clicked',lambda *_: window.stop_live())
        line.append(self.stop_btn)
        self.insert = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER,
                                 tooltip_text='Send  Enter')
        self.insert.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons'/'send.svg')))
        fx.icon_control(self.insert)
        self.insert.add_css_class('send-btn')
        self.insert.connect('clicked',lambda *_: window.send_live())
        line.append(self.insert)
        self.footer = Gtk.Label(xalign=0,visible=False,ellipsize=Pango.EllipsizeMode.END)
        self.footer.add_css_class('agent-footer')
        pane.append(self.footer)
        self.last = ''
        self.rendered_lines = []
        self.render_states = [(False,False,False)]
        self.reflow_prefix = ''
        self.reflow_start = 0
        self.reflow_key = None
        self.tick = self.timer = None
        self.running = False
        self.sending = session.sending
        self.editor.set_editable(not self.sending)
        self.attachments.set_sensitive(not self.sending)
        self.fade = None
        self.fresh = self.buf.create_tag('fresh',foreground='#ababab')
        self.render_queue()

    def start(self):
        self.running = True
        self.signal = self.session.term.connect('contents-changed',self.changed)
        self.refresh()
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
        self.queue_scroll.set_visible(bool(queue))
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
                resume = Gtk.Button(icon_name='media-playback-start-symbolic',focus_on_click=False,tooltip_text='Resume sending queued messages')
                fx.icon_control(resume,compact=True)
                resume.connect('clicked',lambda *_: self.window.resume_queue(self.session))
                row.append(resume)
            cancel = Gtk.Button(icon_name='window-close-symbolic',focus_on_click=False,tooltip_text='Cancel queued message')
            fx.icon_control(cancel,compact=True)
            cancel.add_css_class('queue-cancel')
            cancel.connect('clicked',lambda *_,qid=item['id']: self.window.cancel_queued(self.session,qid))
            row.append(cancel)
            self.queue_box.append(row)

    def render_slash(self,parsed):
        key = (parsed.signature,parsed.selected_index)
        if key==self.slash_key:
            return
        self.slash_key = key
        if not hasattr(self,'slash_listing'):
            self.slash_query = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END)
            self.slash_query.add_css_class('slash-query')
            self.slash_box.append(self.slash_query)
            self.slash_listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
            self.slash_scroll = Gtk.ScrolledWindow(child=self.slash_listing,propagate_natural_height=True,
                    max_content_height=256,hscrollbar_policy=Gtk.PolicyType.NEVER)
            self.slash_box.append(self.slash_scroll)
            self.window.reveal_choice(self.slash_scroll,self.slash_listing)
            hint = Gtk.Label(label='↑ ↓  choose     Tab  complete     Enter  run     Esc  cancel',xalign=0,
                             ellipsize=Pango.EllipsizeMode.END)
            hint.add_css_class('hint')
            self.slash_box.append(hint)
        marker = {'claude':'❯','codex':'›'}.get(self.brand.provider,'>')
        self.slash_query.set_text(f'{marker}  {parsed.query}')
        # A moving CLI completion window may replace all its rows on each
        # keystroke. Reuse the same viewport and buttons across repaints.
        listing = self.slash_listing
        buttons = list(listing)
        for idx,item in enumerate(parsed.items):
            if idx>=len(buttons):
                b = Gtk.Button(focus_on_click=False)
                b.add_css_class('flat')
                b.add_css_class('slash-item')
                row = Gtk.Box(spacing=12)
                b.cmd = Gtk.Label(xalign=0,max_width_chars=35,ellipsize=Pango.EllipsizeMode.END)
                b.cmd.add_css_class('slash-cmd')
                b.desc = Gtk.Label(xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
                b.desc.add_css_class('slash-desc')
                row.append(b.cmd)
                row.append(b.desc)
                b.set_child(row)
                b.connect('clicked',lambda button,target=idx: self.window.choose_slash(
                    self.session,target,button.signature))
                listing.append(b)
            else:
                b = buttons[idx]
            b.signature = parsed.signature
            b.cmd.set_text(item.command)
            b.desc.set_text(item.description)
            b.set_tooltip_text(item.description or item.command)
            if item.selected:
                b.add_css_class('selected')
            else:
                b.remove_css_class('selected')
        for b in buttons[len(parsed.items):]:
            listing.remove(b)
        self.slash_scroll.set_visible(bool(parsed.items))
        self.slash_scroll.reveal_selected()

    def retry_slash(self):
        self.slash_retry = None
        self.changed()
        return False

    def show_panel(self,mode,screen,cursor):
        was_following = self.follow
        if mode and self.voice.recording:
            self.voice.stop()
        self.session.direct = mode
        self.bottom.set_visible(not mode)
        menu = approvals.parse(screen) if mode=='choice' else None
        if mode=='slash':
            self.session.capture_colors()
        slash = approvals.parse_slash(screen,cursor,self.session.live_bg,self.session.live_colors) if mode=='slash' else None
        self.current_menu = menu
        self.current_slash = slash
        if not slash:
            self.slash_key = None
        self.choice.set_visible(bool(menu))
        self.slash_box.set_visible(bool(slash))
        self.panel.set_visible(False)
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
            # Show only the editable field here. Unknown CLI screens stay in
            # the normal transcript so their instructions remain accessible.
            field = input_field(screen,cursor) if mode=='input' else ''
            self.menu_label.set_text(mask_images(field,self.session.image_refs))
            self.panel.set_visible(bool(field))
            if field:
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
        self.stop_wheel()
        self.history.position = None if self.follow else self.scroll.get_vadjustment().get_value()
        self.running = False
        if self.repaint_timer:
            GLib.source_remove(self.repaint_timer)
            self.repaint_timer = None
        if self.slash_retry:
            GLib.source_remove(self.slash_retry)
            self.slash_retry = None
        if self.pin_tick is not None:
            self.remove_tick_callback(self.pin_tick)
            self.pin_tick = None
        self.attachments.stop()
        self.voice.stop()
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
        if not self.session.animate or not fx.animations(self):
            return
        self.bottom.add_css_class('sent')
        GLib.timeout_add(260,lambda: self.bottom.remove_css_class('sent') or False)

    def call_indicator(self,animate):
        call = self.session.voice_call
        connected = bool(call.state or call.pending)
        self.call_bar.set_visible(connected)
        self.mic.set_visible(not connected)
        if not connected:
            self.orb.show_state(None,False)
            return
        muted = call.state=='Muted'
        title = call.label
        if muted and call.paused and not call.pending:
            title = 'Muted on switch'
        elif title=='Live':
            title = 'Voice connected'
        elif title=='Heard':
            title = 'Heard you'
        self.orb.show_state('Check mic' if call.warning else call.label,animate)
        elapsed = max(0,int(time.monotonic()-call.since)) if call.state else 0
        detail = f'{self.brand.name}  ·  {elapsed//60:02d}:{elapsed%60:02d}'
        if self.call_label.get_text()!=title:
            self.call_label.set_text(title)
        if self.call_detail.get_text()!=detail:
            self.call_detail.set_text(detail)
        mute = 'Unmute microphone' if muted else 'Mute microphone'
        if self.call_mute.get_tooltip_text()!=mute:
            icon = 'mic-muted.svg' if muted else 'mic.svg'
            self.call_mute.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons'/icon)))
            self.call_mute.set_tooltip_text(mute)
            self.call_mute.update_property([Gtk.AccessibleProperty.LABEL],[mute])
        self.call_bar.set_tooltip_text('Muted when you switched away. Unmute to resume.' if call.paused and muted
            else 'Voice state reported by '+self.brand.name+'. Switching away requests mute.')
        self.call_bar.set_sensitive(not self.session.direct and not call.pending and
                                    not self.sending and self.session.state!='approval')

    def indicator(self):
        now = GLib.get_monotonic_time()
        state = self.session.state
        working = state=='working'
        animate = self.session.animate and self.get_settings().get_property('gtk-enable-animations')
        self.symbol.set_text(self.brand.mark)
        self.pill_loader.set_visible(animate and not self.voice.recording)
        self.waveform.set_visible(self.voice.recording)
        self.started_work = (self.started_work or now) if working else 0
        if not working and self.session.state in ('completed','failed','shell','approval'):
            self.thinking_info = None
        voice = self.voice.state
        if working or state!='unknown' or self.session.direct:
            self.sent_until = 0
        delivering = self.sending or now<self.sent_until
        pill = voice or (working or delivering) and state not in ('approval','failed')
        pill = bool(pill) and not self.session.direct
        self.pill.set_shown(pill,animate)
        if voice=='listening':
            words,meta = 'Listening',self.voice.status()
        elif voice=='transcribing':
            words,meta = 'Transcribing',''
        elif delivering:
            words,meta = 'Sending',''
        else:
            seconds = (now-self.started_work)//1000000 if self.started_work else 0
            words = self.thinking_info.verb if self.thinking_info and self.thinking_info.verb else 'Thinking'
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
        self.pill_meta.set_tooltip_text(meta or None)
        if words!=self.pill_words or not animate:
            self.pill_words = words
            self.pill_text.set_text(words)
        if pill and animate and self.shimmer_tick is None:
            self.shimmer_tick = self.pill_text.add_tick_callback(self.shimmer)
        elif not (pill and animate) and self.shimmer_tick is not None:
            self.pill_text.remove_tick_callback(self.shimmer_tick)
            self.shimmer_tick = None
        if voice!=self.mic_state:
            self.mic_state = voice
            recording = self.voice.recording
            if recording:
                self.waveform.set_levels(())
                self.mic.add_css_class('recording')
            else:
                self.mic.remove_css_class('recording')
            icon = 'stop.svg' if recording else 'mic.svg'
            self.mic.set_child(Gtk.Image.new_from_file(str(_ROOT/'icons'/icon)))
            self.mic.update_property([Gtk.AccessibleProperty.LABEL],['Stop and transcribe' if recording else 'Dictate locally'])
            self.mic.set_tooltip_text('Stop and transcribe  Ctrl Shift D' if recording else
                                      'Dictate locally  Ctrl Shift D')
        if self.voice_preview.get_text()!=self.voice.preview:
            self.voice_preview.set_text(self.voice.preview)
        self.voice_preview.set_visible(bool(self.voice.preview))
        call = self.session.call
        pending = self.session.call_pending
        self.mic.set_sensitive(not self.sending and voice!='transcribing' and not call and not pending)
        self.call_indicator(animate)
        # The pill is the only place for live status, tokens and elapsed time.
        self.status.set_text(self.session.voice_call.warning if self.session.voice_call.warning and not call else
                             {'failed':'Failed','waiting':'Waiting for input',
                              'completed':'Completed'}.get(state,''))
        self.stop_btn.set_visible(working and state!='approval')
        has_draft = bool(self.session.draft.get_char_count() or self.session.dropped)
        if self.call_start:
            offer = not (has_draft or call or pending or voice or self.sending or self.attachments.pending)
            self.call_start.set_visible(offer)
            self.call_start.set_sensitive(not pending and state!='approval')
            self.insert.set_visible(not offer and (has_draft or not (call or pending)))
        action = 'Queue message' if working else 'Send'
        if self.insert.get_tooltip_text()!=action+'  Enter':
            self.insert.set_tooltip_text(action+'  Enter')
            self.insert.update_property([Gtk.AccessibleProperty.LABEL],[action])
        self.insert.set_sensitive(not self.sending and not self.attachments.pending
                                  and not voice and state!='approval' and has_draft)
        if (self.session.queue and not self.session.queue_paused and not self.sending
                and not self.session.direct and state not in ('working','approval')):
            self.window.drain_queue(self.session)
        return True

    def scrolled(self,adj):
        if self._updating or self._programmatic_scroll:
            return
        if self.dragging_scrollbar or GLib.get_monotonic_time()<self.scroll_input_until:
            self.scroll_revision += 1
            self.follow = adj.get_value()+adj.get_page_size()>=adj.get_upper()-2
        elif self.follow and adj.get_value()+adj.get_page_size()<adj.get_upper()-1:
            self.bounds_changed(adj)

    def bounds_changed(self,adj):
        if self.running and self.follow and not self.dragging_scrollbar:
            # GTK can revise the page size again while the pill or a picture
            # is being allocated. Idle callbacks may starve during animation.
            self.pin_frames = 3
            if self.pin_tick is None:
                self.pin_tick = self.add_tick_callback(self.pin_after_layout)

    def pin_after_layout(self,widget,clock):
        if self.running and self.follow and not self.dragging_scrollbar:
            self.pin_frames -= 1
            adj = self.scroll.get_vadjustment()
            now = clock.get_frame_time()
            gap = adj.get_upper()-adj.get_page_size()-adj.get_value()
            # Follow short bursts with a single moving target. Starting a new
            # GTK scroll animation per token can chase stale end positions.
            if now<self.smooth_until and 1<gap<=self.session.read_size*8:
                dt = min(32000,now-self.scroll_frame) if self.scroll_frame else 16000
                self.scroll_frame = now
                self.pin_bottom(gap*math.exp(-dt/23500))
                return True
            self.pin_bottom()
            if self.pin_frames>0:
                return True
        self.pin_tick = None
        self.scroll_frame = 0
        return False

    def stop_wheel(self):
        if self.wheel_tick is not None:
            self.remove_tick_callback(self.wheel_tick)
            self.wheel_tick = None

    def wheel_frame(self,widget,clock):
        adj = self.scroll.get_vadjustment()
        if self.running and not self.dragging_scrollbar:
            phase = min(1,max(0,(clock.get_frame_time()-self.wheel_start)/95000))
            adj.set_value(self.wheel_target+(self.wheel_from-self.wheel_target)*(1-phase)**3)
            if phase<1:
                return True
            self.follow = adj.get_value()+adj.get_page_size()>=adj.get_upper()-2
        self.wheel_tick = None
        return False

    def wheel(self,controller,dx,dy):
        adj = self.scroll.get_vadjustment()
        self.scroll_revision += 1
        if controller.get_unit()!=Gdk.ScrollUnit.WHEEL:
            self.stop_wheel()
            if dy<0 and adj.get_value()>0:
                self.follow = False
            self.scroll_input_until = GLib.get_monotonic_time()+450000
            return False
        # Accumulate high-speed wheel notches. Touchpads retain GTK inertia.
        distance = max(1,self.session.term.get_row_count()//10)*self.session.term.get_char_height()
        limit = max(0.,adj.get_upper()-adj.get_page_size())
        current = adj.get_value()
        base = self.wheel_target if self.wheel_tick is not None else current
        if (base-current)*dy<0:
            base = current
        self.wheel_target = max(0.,min(limit,base+dy*distance))
        self.stop_wheel()
        if current!=self.wheel_target and self.session.animate and fx.animations(self):
            self.follow = False
            self.wheel_from = current
            self.wheel_start = GLib.get_monotonic_time()
            self.wheel_tick = self.add_tick_callback(self.wheel_frame)
        else:
            self.follow = self.wheel_target>=limit-2
            adj.set_value(self.wheel_target)
        return True

    def page(self,down):
        self.stop_wheel()
        adj = self.scroll.get_vadjustment()
        self.scroll_revision += 1
        if not down and adj.get_value()>0:
            self.follow = False
        target = max(0.0,min(max(0.0,adj.get_upper()-adj.get_page_size()),adj.get_value()+adj.get_page_size()*(.9 if down else -.9)))
        adj.set_value(target)
        if down and target + adj.get_page_size() >= adj.get_upper() - 24:
            self.follow = True

    def changed(self,*_):
        if self.running and self.tick is None:
            self.tick = self.add_tick_callback(self.refresh)

    def retry_repaint(self):
        self.repaint_timer = None
        self.changed()
        return False

    def incomplete_repaint(self,text):
        # Hold only a disappearing tail. New output, changed replies and
        # interactive controls must be presented immediately. Limit the wait
        # from the first incomplete frame so a real clear always wins.
        prior = getattr(self,'last_screen','')
        if prior and (not text or prior.startswith(text+'\n')):
            now = GLib.get_monotonic_time()
            if self.repaint_deadline is None:
                self.repaint_deadline = now+150000
                self.repaint_timer = GLib.timeout_add(151,self.retry_repaint)
            if now<self.repaint_deadline:
                return True
        if self.repaint_timer:
            GLib.source_remove(self.repaint_timer)
            self.repaint_timer = None
        self.repaint_deadline = None
        return False

    def refresh(self,*_):
        self.tick = None
        if self.sending or not self.running:
            return False
        screen,cursor = self.window.visible_text(),self.session.cursor_line()
        mode = self.session.direct
        detected_menu = approvals.parse(screen)
        if mode=='slash':
            screen,cursor = prompt_frame(screen,cursor)
        palette = approvals.parse_slash(screen,cursor) if mode=='slash' else None
        if mode=='slash' and not palette and not detected_menu and not agy_prompt.needs_terminal(screen):
            # Start the grace period on the missing frame, even if the user
            # paused for a long time before pressing the next arrow.
            now = GLib.get_monotonic_time()
            if self.slash_grace is None:
                self.slash_grace = now+220000
            if now<self.slash_grace:
                if not self.slash_retry:
                    self.slash_retry = GLib.timeout_add((self.slash_grace-now)//1000+1,self.retry_slash)
                return False
        if self.slash_retry:
            GLib.source_remove(self.slash_retry)
            self.slash_retry = None
        if palette and (palette.items or not detected_menu):
            self.slash_grace = None
        elif detected_menu is not None or agy_prompt.needs_terminal(screen):
            mode = 'choice'
        elif mode=='slash':
            mode = None if prompt_is_empty(screen,cursor,self.brand) else 'input'
        elif mode=='choice' and prompt_is_empty(screen,cursor,self.brand):
            mode = None
        elif self.session.state=='approval' and not prompt_is_empty(screen,cursor,self.brand):
            mode = 'choice'
        elif (mode and prompt_is_empty(screen,cursor,self.brand)
              and not (mode=='input' and GLib.get_monotonic_time()-getattr(self.session,'input_since',0)<1500000)):
            mode = None
        if mode or self.session.direct:
            widget = self.show_panel(mode,screen,cursor)
            if mode and not isinstance(widget,approvals.Menu):
                if isinstance(widget,approvals.SlashMenu):
                    # Completion lists temporarily push transcript lines off
                    # the PTY. Preserve the last stable transcript and scroll.
                    if self.last:
                        return False
                    screen,cursor = '\n'.join(screen.rstrip().splitlines()[:widget.start]),None
                elif mode=='input':
                    field = input_field(screen,cursor)
                    if field:
                        rows = screen.rstrip().splitlines()
                        start = next((i for i in reversed(range(len(rows))) if _PROMPT.fullmatch(rows[i].strip())),len(rows))
                        screen,cursor = '\n'.join(rows[:start]),None
            elif isinstance(widget,approvals.Menu):
                # The card shows the approval/choice. Keep the conversation above it, without a duplicate.
                screen,cursor = '\n'.join(screen.rstrip().splitlines()[:widget.start]),None
        text,footer,thinking = parse_screen(screen,cursor)
        # The spinner can be the only change on a redraw. Sample the live
        # session on its leading edge so the pill, Stop and queue agree even
        # before the next periodic poll. Never infer work over a menu.
        if (not mode and self.brand.provider=='claude' and self.session.state=='unknown'
                and (thinking or any(interrupt_footer(l) for l in screen.rstrip().splitlines()[-5:]))
                and self.session.update()):
            GLib.idle_add(self.window.app.refresh)
        if thinking or self.session.state!='working':
            self.thinking_info = thinking
        self.indicator()
        if not mode and self.incomplete_repaint(text):
            return False
        if footer!=getattr(self,'last_footer',None) or text!=getattr(self,'last_screen',None):
            # Serializing colors is costly. Only do it when the screen text changed.
            self.session.capture_colors()
            self.last_footer,self.last_screen = footer,text
        colors = self.session.colors
        self.footer.set_markup('   ·   '.join(
            f'<span foreground="{color}">{GLib.markup_escape_text(part)}</span>'
            if (color:=status_color(part,colors)) else GLib.markup_escape_text(part)
            for part in footer.split('   ·   ')) if footer else '')
        if not mode:
            self.session.last_footer_text = footer
        self.footer.set_tooltip_text(footer or None)
        self.footer.set_visible(bool(footer) and not mode)
        text = mask_images(text,self.session.image_refs)
        cols = self.session.term.get_column_count()
        if self.brand!=GENERIC:
            history = self.session.scrollback
            if not mode:
                self.session.capture_transcript(text)
            # Only reflow the live tail. A frozen prefix ends at a paragraph
            # boundary outside fenced code and survives subsequent repaints.
            key = (cols,history.discarded)
            if self.reflow_key!=key:
                self.reflow_start,self.reflow_prefix,self.reflow_key = 0,'',key
            def flow(value):
                return reflow_prose(value,cols,self.brand.provider,self.session.colors,self.session.bg_lines)
            if len(history.history)-self.reflow_start>320:
                fence = False
                boundary = self.reflow_start
                for i in range(self.reflow_start,len(history.history)-64):
                    line = history.history[i]
                    if line.lstrip().startswith(('~~~','```')):
                        fence = not fence
                    if not fence and not line.strip():
                        boundary = i+1
                if boundary>self.reflow_start:
                    self.reflow_prefix += flow('\n'.join(history.history[self.reflow_start:boundary]))+'\n'
                    self.reflow_start = boundary
            text = self.reflow_prefix+flow('\n'.join(history.history[self.reflow_start:]+text.splitlines()))
        if text==self.last:
            return False
        adj = self.scroll.get_vadjustment()
        follow = self.follow
        position = self.history.position if self.history.position is not None else adj.get_value()
        self.history.position = None
        old_size = self.buf.get_char_count()
        append = self.last and text.startswith(self.last)
        # Repaint just the changed lines. VTE may rewrite a line instead of appending.
        lines = text.split('\n')
        old = self.rendered_lines
        common = 0
        for a,b in zip(old,lines):
            if a!=b:
                break
            common += 1
        # Preserve complete paragraphs (and embedded images) above the
        # changing line. Rebuilding them per token invalidates GTK layout.
        if common==len(lines) and common:
            common -= 1
        while common and self.render_states[common][2]:
            common -= 1
        code,diff,_ = self.render_states[common]
        del self.render_states[common+1:]
        tail = lines[common:]
        user_flags = self._classify_user_lines(tail,code)
        self.rendered_lines = lines
        self._updating = True
        try:
            if common and common==len(old):
                self.buf.insert(self.buf.get_end_iter(),'\n')
            else:
                _,start = self.buf.get_iter_at_line(common)
                first_changed = start.get_offset()
                while self.links and next(reversed(self.links))>=first_changed:
                    self.links.popitem()
                self.buf.delete(start,self.buf.get_end_iter())
            self.images = [(a,w) for a,w in self.images if not a.get_deleted()]
            for n,line in enumerate(tail):
                fence = not user_flags[n] and line.lstrip().startswith(('```','~~~'))
                if fence:
                    code = not code
                    diff = code and line.strip()[3:].strip().lower() in ('diff','patch')
                elif not code:
                    if line.startswith(('diff --git ','@@ ','--- ')):
                        diff = True
                    elif diff and not line.startswith(('+','-',' ','@@','index ','\\')):
                        diff = False
                self.render_states.append((code,diff,user_flags[n]))
                if n:
                    self.write('\n','gap' if not tail[n-1].strip() and not code else None)
                if user_flags[n]:
                    first = n==0 or not user_flags[n-1]
                    last = n==len(tail)-1 or not user_flags[n+1]
                    self._write_user_line(line,first,last)
                elif diff and not fence and line.startswith(('+','-','@@')):
                    self.write(line,{'-':'removed','+':'added','@':'hunk'}[line[0]])
                else:
                    self.format_line(line,code,fence)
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
            if (append or (common>0 and common>=len(old)-2 and len(lines)>=len(old))) and self.session.animate and fx.animations(self):
                self.smooth_until = GLib.get_monotonic_time()+150000
                self.bounds_changed(adj)
            else:
                self.to_bottom()
        else:
            revision = self.scroll_revision
            def restore():
                if self.running and not self.follow and revision==self.scroll_revision:
                    a = self.scroll.get_vadjustment()
                    self._programmatic_scroll = True
                    try:
                        a.set_value(min(position,max(0.0,a.get_upper()-a.get_page_size())))
                    finally:
                        self._programmatic_scroll = False
                return False
            self._programmatic_scroll = True
            try:
                adj.set_value(min(position,max(0.0,adj.get_upper()-adj.get_page_size())))
            finally:
                self._programmatic_scroll = False
            GLib.idle_add(restore)
        return False

    def _classify_user_lines(self,lines,code=False):
        """Identify full single-line and multiline user prompt blocks."""
        flags = [False]*len(lines)
        in_user = False
        bg_lines = self.session.bg_lines
        sent_lines = self.session.sent_lines
        for i,line in enumerate(lines):
            if in_user and line.strip() and (line.strip() in sent_lines or line_key(line) in bg_lines):
                flags[i] = True
                continue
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
                    j = i+1
                    while j<len(lines) and not lines[j].strip():
                        j += 1
                    if j<len(lines):
                        nxt = lines[j]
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
        text = line.strip() if first else (line if line.startswith(('  ','\t')) else '  '+line.lstrip())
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
        color = None if code or fence or _PROMPT.match(line.strip()) else status_color(line,self.session.colors)
        start = self.buf.get_char_count()
        self.format_plain(line,code,fence)
        key = line_key(line)
        runs = self.session.ansi.get(key) if not code and not fence else None
        if runs:
            # Offsets refer to terminal text. Never apply them to a line
            # whose Markdown delimiters have been replaced by GTK styling.
            plain = self.buf.get_slice(self.buf.get_iter_at_offset(start),self.buf.get_end_iter(),True)
            margin = plain.find(key)
            if margin>=0:
                for a,b,style in runs:
                    self.style_range(style,start+margin+a,start+margin+b)
                return
        if color:
            self.style_range(color,start,self.buf.get_char_count())

    def style_range(self,style,start,end):
        name = 'fg'+style if style.startswith('#') else style
        tag = self.buf.get_tag_table().lookup(name)
        if tag is None:
            tag = self.buf.create_tag(name,foreground=style)
        self.buf.apply_tag(tag,self.buf.get_iter_at_offset(start),self.buf.get_iter_at_offset(end))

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
        heading = re.match(r'^\s*#{1,6} +(.+)',line)
        start = self.buf.get_char_count()
        if heading:
            line = heading[1]
        bullet = re.match(r'^(\s*)([-*•]|\d+[.)])\s+(.+)',line)
        if bullet:
            self.write(bullet[1]+('•' if len(bullet[2])==1 else bullet[2])+' ','bullet')
            line = bullet[3]
        if line.startswith('> '):
            self.write('│  ','bullet')
            line = line[2:]
        if line.startswith('◇ ') and line.endswith(' ◀') and self.image(line[2:-2]):
            return
        end = 0
        for m in _INLINE.finditer(line):
            self.write_urls(line[end:m.start()])
            end = m.end()
            if m[1]:
                self.write(m[1],'bold')
            elif m[2]:
                if m[2].startswith(('https://','http://')):
                    self.write_link(m[2],m[2])
                else:
                    self.write(m[2],'inline')
            elif m[3]:
                self.write(m[3],'italic')
            elif m[4]=='!' and self.image(m[6]):
                continue
            else:
                self.write_link(m[5] or m[6],m[6])
        self.write_urls(line[end:])
        if heading:
            self.buf.apply_tag_by_name('heading',self.buf.get_iter_at_offset(start),self.buf.get_end_iter())

    def write_urls(self,text):
        end = 0
        for m in re.finditer(r'https?://[^\s<>"\x60]+',text):
            url = m[0].rstrip('.,;:!?\'’”')
            for left,right in (('(',')'),('[',']'),('{','}')):
                while url.endswith(right) and url.count(right)>url.count(left):
                    url = url[:-1]
            self.write(text[end:m.start()])
            self.write_link(url,url)
            end = m.start()+len(url)
        self.write(text[end:])

    def write_link(self,caption,target):
        try:
            uri = urlparse(target)
        except ValueError:
            return self.write(caption)
        if ((uri.scheme and (uri.scheme not in ('http','https') or not uri.hostname))
                or not uri.scheme and (uri.netloc or not uri.path)):
            return self.write(caption)
        start = self.buf.get_char_count()
        self.links[start] = (start+len(caption),target)
        self.write(caption,'link')

    def link_at(self,x,y):
        x,y = self.output.window_to_buffer_coords(Gtk.TextWindowType.WIDGET,int(x),int(y))
        inside,it = self.output.get_iter_at_location(x,y)
        if not inside or not it.has_tag(self.buf.get_tag_table().lookup('link')):
            return None
        pos = it.get_offset()
        for start in reversed(self.links):
            if start<=pos:
                end,uri = self.links[start]
                return uri if pos<end else None

    def link_motion(self,controller,x,y):
        uri = self.link_at(x,y)
        if uri!=self.hover_link:
            self.hover_link = uri
            self.output.set_cursor_from_name('pointer' if uri else 'text')
            self.output.set_tooltip_text(uri)

    def link_pressed(self,gesture,count,x,y):
        self.pressed_link = self.link_at(x,y) if count==1 else None

    def link_released(self,gesture,count,x,y):
        uri,self.pressed_link = self.pressed_link,None
        if uri and self.link_at(x,y)==uri and not self.buf.get_has_selection():
            self.open_link(uri)

    def open_link(self,target):
        try:
            uri = urlparse(target)
            if uri.scheme in ('http','https') and uri.hostname:
                Gtk.UriLauncher(uri=target).launch(self.window,None,None)
                return
            if not uri.scheme and not uri.netloc:
                root = self.session.directory().resolve()
                path = (root/re.sub(r':\d+(?::\d+)?$','',unquote(uri.path))).resolve()
                if path.is_relative_to(root) and path.is_file():
                    self.window.show_file(path)
                    return
        except (OSError,RuntimeError,ValueError,GLib.Error):
            pass
        self.window.notice('Link unavailable. Local links must be files in this project.')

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
                    info,width,height = GdkPixbuf.Pixbuf.get_file_info(str(path))
                    pix = (GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path),min(width,580),min(height,260),True)
                           if info and width*height<=40_000_000 else None)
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

    def pin_bottom(self,remaining=0):
        adj = self.scroll.get_vadjustment()
        self._programmatic_scroll = True
        try:
            adj.set_value(max(0.0,adj.get_upper()-adj.get_page_size()-remaining))
        finally:
            self._programmatic_scroll = False

    def to_bottom(self):
        if self.running and self.follow:
            self.stop_wheel()
            self.smooth_until = 0
            # A TextView lays out long transcripts lazily. Targeting the end
            # mark validates the last paragraph before the final frame pin.
            self.output.scroll_to_mark(self.end_mark,0.0,True,0.0,1.0)
            self.pin_bottom()
            self.bounds_changed(self.scroll.get_vadjustment())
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
        size = self.session.read_size
        self.meta_tag.props.scale = max(10,round(size*.86))/size
        self.heading_tag.props.scale = round(size*1.07)/size
        self.code_tag.props.scale = round(size*.95)/size
        self.editor_scroll.set_min_content_height(max(44,size*2+18))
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
        self.window.read_response()
