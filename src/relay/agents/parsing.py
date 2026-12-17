"""Read agent CLI screens: the prompt, transcript, footer, colors and scrollback.

Text handling only, with no widgets. Shared by sessions and the live view."""
from dataclasses import dataclass
import html as _html
import re
from gi.repository import GLib
from relay.agents import antigravity, approvals
from relay.agents.activity import (VOICE_KEYS, infer, parse_thinking_line, strip_interrupt,
                                   voice_control_row, voice_status)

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

_FRAME_RULE = re.compile(r'^(\s*[─━]{8,})(?:\s+(.{1,80}))?$')
# At narrow widths Claude folds the companion into one right-aligned row
# above the prompt: its face, name and a collapse toggle.
_COMPACT_BUDDY = re.compile(r'^\s{12,}\S.{0,48}\s\[[-+]\]$')


def _cut(row,width,gutter=1):
    """Drop what follows terminal column `width`, only where at least
    `gutter` blank columns separate it. Counts double-width CJK text."""
    pos = 0
    for k,char in enumerate(row):
        if pos>=width:
            if row[max(0,k-gutter+1):k+1].isspace():
                return row[:k].rstrip()
            return row
        pos += 0 if GLib.unichar_iszerowidth(char) else 2 if GLib.unichar_iswide(char) else 1
    return row


def prompt_frame(screen,cursor):
    """Exclude Claude's companion (/buddy) from around a framed prompt.

    Beside a wide prompt it shares rows with the input, the status line
    above and the footer below. The dividers' own width marks where it
    starts. Never trim by whitespace or the content of a draft alone.
    """
    if '❯' not in screen or ('─' not in screen and '━' not in screen):
        return screen,cursor
    rows = screen.splitlines()
    for i in range(len(rows)-2,0,-1):
        if not rows[i].lstrip().startswith('❯'):
            continue
        top = _FRAME_RULE.fullmatch(rows[i-1].rstrip())
        if not top:
            continue
        end = next((j for j in range(i+1,len(rows)) if _FRAME_RULE.fullmatch(rows[j].rstrip())),None)
        if end is None:
            continue
        bottom = _FRAME_RULE.fullmatch(rows[end].rstrip())
        width = min(len(top[1]),len(bottom[1]))
        beside = (top[2] or '')+' '+(bottom[2] or '')
        if not beside.strip():
            compact = [j for j in range(max(0,i-4),i-1) if _COMPACT_BUDDY.fullmatch(rows[j].rstrip())
                       and len(rows[j].rstrip())>=width-3]
            for j in compact:
                rows[j] = ''
            return ('\n'.join(rows) if compact else screen),cursor
        if not re.search(r'[^\w\s]',beside):
            continue
        for j in range(max(0,i-3),min(len(rows),end+3)):
            old = rows[j]
            if j in (i-1,end):
                rows[j] = '─'*width
            elif i<=j<end:
                rows[j] = _cut(old,width)
            elif len(old)-len(old.lstrip())>=width:
                rows[j] = ''
            else:
                # Status and footer text past the dividers only beside a clear gutter.
                rows[j] = _cut(old,width,gutter=2)
            if cursor and j>=i and cursor[1].strip()==old.strip():
                cursor = cursor[0],rows[j]
        return '\n'.join(rows),cursor
    return screen,cursor


def prompt_row(screen,cursor=None):
    """Find the bottom prompt without interpreting model/status rows as a draft."""
    screen,cursor = prompt_frame(screen,cursor)
    if antigravity.needs_terminal(screen):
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
            if antigravity.is_placeholder(line,cursor):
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


# Interactive screens say which keys drive them: "esc to close",
# "←/→ to choose", "↑↓ to navigate · Enter to select", "press q to quit".
_KEY_HINT = re.compile(r'(?:\b(?:esc|escape|enter|return|tab|space|ctrl\+\w|q)\s+(?:to|for)\s+\w'
                       r'|[←→↑↓](?:\s*/?\s*[←→↑↓])*\s+(?:to\s+)?\w'
                       r'|\bpress\s+\S+\s+to\s+\w)',re.I)


def cli_owns_screen(screen,cursor,brand):
    """An agent CLI is showing its own interactive screen, such as Claude's
    /buddy picker or /config, with no prompt or menu that Relay can drive.
    Its keys belong to the real terminal until the prompt returns.

    A reply printed between turns also lacks a prompt, so the screen must
    name its own keys."""
    if not brand or brand==GENERIC or antigravity.needs_terminal(screen):
        return False
    rows = [line.strip() for line in screen.splitlines() if line.strip()]
    if len(rows)<3:
        return False    # A blank or clearing frame between redraws.
    if not any(_KEY_HINT.search(line) for line in rows[:3]+rows[-8:]):
        return False
    if prompt_row(screen,cursor)[0] is not None or approvals.parse(screen):
        return False
    return infer(screen) not in ('working','approval')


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
        if not cursor or not cursor[1].strip() or antigravity.needs_terminal(screen):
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
    if antigravity.needs_terminal(screen):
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
