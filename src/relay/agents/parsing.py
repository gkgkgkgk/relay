"""Read agent CLI screens: the prompt, transcript, footer, colors and scrollback.

Text handling only, with no widgets. Shared by sessions and the live view."""
from dataclasses import dataclass
import html as _html
import re
from gi.repository import GLib
from relay.agents import antigravity, approvals
from relay.agents.activity import (codex_voice_strip, infer, parse_thinking_line, strip_interrupt,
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
_NAV_STRIP = re.compile(r'[↑↓]\s*(?:/\s*[↑↓]\s*)?(?:to\s+)?(?:navigate|move|select|scroll)|\bto navigate\b'
                        r'|\besc(?:ape)?\s+(?:to\s+)?(?:cancel|close|go back|exit)\b'
                        r'|\benter\s+(?:to\s+)?(?:confirm|select|save|view|expand|collapse|toggle)\b',re.I)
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
    screen,cursor = particle_frame(screen,cursor)
    lines = screen.splitlines()
    indexes = [n for n,line in enumerate(lines) if line.strip()]
    for n in reversed(indexes[-7:]):
        line = lines[n].strip()
        if _FOOTER.match(line) or _RULE.fullmatch(line):
            continue
        if line.startswith('▔'):
            # The top edge of a page or picker Claude drew over its input:
            # a "❯ /plugin" above it is the transcript, not the prompt.
            break
        if _NAV_STRIP.search(line) and hint_row(line):
            # Keys for moving through a list: what's above is a menu, and a
            # highlighted "❯ item" in it is not the CLI's input.
            break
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
# A lone braille dot is a particle in a CLI's animation; braille art comes in runs.
_DOTS = re.compile(r'(?<![\u2800-\u28ff])[\u2801-\u28ff]{1,2}(?![\u2800-\u28ff])')
_SPINNER = re.compile(r'^(\s*[\u2801-\u28ff]{1,2}\s+\w)')


def without_particles(text):
    """Drop the lone braille dots of a CLI's particle animation. Braille art
    comes in runs, and a spinner leads its line before a word: both stay."""
    out = []
    for line in text.split('\n'):
        lead = _SPINNER.match(line)
        cut = lead.end() if lead else 0
        out.append(line[:cut]+_DOTS.sub(' ',line[cut:]))
    return '\n'.join(out)


def particle_frame(screen,cursor):
    """Clean only Codex's scattered-dot overlay around a known idle prompt.

    A Braille character is valid user input, including inside code blocks.
    Require both a placeholder at the empty caret and a neighboring particle
    row. Never rewrite a transcript or a prompt with an active draft.
    """
    if not cursor or cursor[0]!=2 or not cursor[1].lstrip().startswith('›') or not _DOTS.search(cursor[1]):
        return screen,cursor
    clean = without_particles(cursor[1])
    if not _HINT.match(clean.strip()[1:].strip()):
        return screen,cursor
    lines = screen.splitlines()
    i = next((j for j in range(len(lines)-1,max(-1,len(lines)-9),-1)
              if lines[j].strip()==cursor[1].strip()),None)
    if i is None:
        return screen,cursor
    dots = [j for j in (i-1,i+1) if 0<=j<len(lines) and len(_DOTS.findall(lines[j]))>=3
            and not without_particles(lines[j]).strip()]
    if not dots:
        return screen,cursor
    for j in dots:
        lines[j] = ''
    lines[i] = clean
    return '\n'.join(lines),(2,clean)


_KEY_HINT = re.compile(r'(?:\b(?:esc|escape|enter|return|tab|space|ctrl\+\w|q)\s+(?:to|for)\s+\w'
                       r'|[←→↑↓](?:\s*/?\s*[←→↑↓])*\s+(?:to\s+)?\w'
                       r'|\bpress\s+\S+\s+to\s+\w)',re.I)


# Codex writes hints as "key action": "k keep & next · esc dismiss & close · ^o copy".
_KEY_ACTION = re.compile(r'^(?:esc|enter|tab|space|\^[a-z]|ctrl\+\w|shift\+tab|[a-z]|[←→↑↓]+(?:/(?:[←→↑↓]+|[a-z]))*)\s+[a-z]',re.I)

# "↓ 31 more": a list's scroll counter, not a key.
_SCROLL_COUNT = re.compile(r'^\s*[↑↓]\s*(?:\d+\s+more\b|$)')


def hint_parts(line):
    """A hint row's parts: "a · b", or Antigravity's "Keyboard: a  b"."""
    board = re.match(r'^\s*Keyboard:\s*(.*)$',line,re.I)
    parts = (re.split(r'\s{2,}',board[1].strip()) if board else
             re.split(r'\s+[·•|│]\s+',line.strip()))
    return [re.sub(r'^\[([^\]]{1,14})\](?=\s)',r'\1',p.strip()) for p in parts if p.strip()]


def hint_row(line):
    """A row that names the keys of the screen it belongs to."""
    if _SCROLL_COUNT.match(line):
        return False
    if _KEY_HINT.search(line):
        return True
    parts = hint_parts(line)
    return len(parts)>=2 and sum(bool(_KEY_ACTION.match(p)) for p in parts)>=2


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
    if brand.provider=='claude' and claude_page(screen):
        # Claude draws its pages and pickers in place of its input, under a
        # ▔ edge. One taller than the pane loses its key hints off the
        # bottom, but it's still open and still takes the keys.
        menu = approvals.parse(screen)
        if menu and not page_menu(menu,rows):
            return False
        return infer(screen) not in ('working','approval')
    # A sentence in a streamed answer can itself say "press Enter to ...".
    # Don't hand over the keyboard until we have a real navigation strip.
    edge = rows if len(rows)<=11 else rows[:3]+rows[-8:]
    controls = [part for line in edge if hint_row(line) for part in hint_parts(line)
                if _KEY_ACTION.match(part) or _KEY_HINT.match(part)]
    if len(controls)<2 and not any(re.match(r'^(?:esc(?:ape)?|q)\s+(?:to\s+)?(?:close|back|exit|quit|dismiss)\s*✕?$',p,re.I)
                                   for p in controls):
        return False
    if prompt_row(screen,cursor)[0] is not None:
        return False
    menu = approvals.parse(screen)
    if menu and not page_menu(menu,rows):
        return False
    return infer(screen) not in ('working','approval')


def claude_page(screen):
    """Claude Code has a page or picker open: under its last ▔ edge there is
    no input box, only the page."""
    lines = screen.rstrip().splitlines()
    edge = next((n for n in range(len(lines)-1, -1, -1) if lines[n].strip().startswith('▔')
                 and set(lines[n].strip())=={'▔'} and len(lines[n].strip())>=12), None)
    if edge is None:
        return False
    below = [l for l in lines[edge+1:] if l.strip()]
    return bool(below) and not any(_RULE.fullmatch(l.strip()) for l in below)


_PAGE_KEYS = re.compile(r'switch tabs|search|type to|to go back|to filter',re.I)


def page_menu(menu,rows):
    """A list that is really a CLI page, like Claude's /config: unnumbered
    rows under hints for tabs, search or going back. Relay draws it as the
    CLI's own screen, not as a question to answer."""
    return (menu.kind=='choice' and not any(o.explicit_number for o in menu.options)
            and any(hint_row(r) and _PAGE_KEYS.search(r) for r in rows[-4:]))


_SCREEN_RULE = re.compile(r'^\s*[─━═▔▁_]{12,}\s*$')


def new_rows(screen,before,limit=None):
    """The first row of screen below the transcript that before (the last
    screen with a prompt) showed above its prompt, or None. The CLI may have
    scrolled since, so look for before's last transcript rows, not their place."""
    if not before:
        return None
    old = before.splitlines()
    prow = prompt_row(before,None)[0]
    if prow is None:
        # Without the caret, look for the prompt among the bottom rows.
        filled = [n for n,line in enumerate(old) if line.strip()][-8:]
        prow = next((n for n in reversed(filled) if _PROMPT.fullmatch(old[n].strip())),None)
    if prow is None:
        return None
    rows = screen.splitlines()
    limit = len(rows) if limit is None else limit
    above = [r.rstrip() for r in old[:prow] if r.strip() and not _SCREEN_RULE.match(r) and not _RULE.match(r.strip())]
    for anchor in reversed(above[-4:]):
        hits = [i for i in range(limit) if rows[i].rstrip()==anchor]
        if hits:
            return hits[-1]+1
    return None

def cli_region(screen,before=None):
    """Which rows of a CLI's own screen to show, and whether it fills the screen.

    Returns (start, end, hints, full) over screen.splitlines(): rows start..end
    hold the CLI's content, hints..end its key hint rows. An inline picker sits
    under the CLI's own rule, below transcript rows that stay readable above
    it. A screen that names its keys in its first rows is a full page.

    Without a rule, rows unchanged since the last screen with a prompt
    (before) are transcript, and the CLI's screen starts after them."""
    rows = screen.splitlines()
    end = len(rows)
    while end and not rows[end-1].strip():
        end -= 1
    width = max((len(r.rstrip()) for r in rows[:end]),default=0)
    if end and not hint_row(rows[end-1]) and len(rows[end-1])-len(rows[end-1].lstrip())>width*.4:
        # A right-aligned status line under the page, like Antigravity's
        # "auto · Gemini 4 Neon · medium": the CLI's footer, not the page.
        end -= 1
        while end and not rows[end-1].strip():
            end -= 1
    hints = end
    while hints and (not rows[hints-1].strip() or hint_row(rows[hints-1])):
        hints -= 1
    while hints<end and not rows[hints].strip():
        hints += 1
    filled = [i for i in range(end) if rows[i].strip()]
    full = any(hint_row(rows[i]) for i in filled[:3])
    start = 0
    if not full:
        width = max((len(r.rstrip()) for r in rows[:end]),default=0)
        rule = next((i for i in reversed(range(hints)) if _SCREEN_RULE.match(rows[i])
                     and len(rows[i].strip())>=.6*width),None)
        if rule is not None:
            start = rule+1
        else:
            old = before.splitlines() if before else []
            same = next((i for i in range(min(len(old),hints)) if old[i].rstrip()!=rows[i].rstrip()),None)
            if not same:
                same = new_rows(screen,before,hints)
            if same:
                start = same
            else:
                full = True
    while start<hints and not rows[start].strip():
        start += 1
    return start,end,hints,full


def _styled_text(html):
    """Decode VTE styling once for both CLI cards and transcript spans."""
    fgs,bgs = [],[]
    bold = italic = underline = 0
    for m in _TOKEN.finditer(html):
        if m[4] is not None:
            fg = next((c for c in reversed(fgs) if c),None)
            bg = next((c for c in reversed(bgs) if c),None)
            yield _html.unescape(m[4]),fg,bg,bold,italic,underline
        elif m[2] in ('b','strong'):
            bold = max(0,bold+(-1 if m[1] else 1))
        elif m[2] in ('i','em'):
            italic = max(0,italic+(-1 if m[1] else 1))
        elif m[2]=='u':
            underline = max(0,underline+(-1 if m[1] else 1))
        elif m[2] in ('font','span'):
            stack,pattern = (fgs,_FONT) if m[2]=='font' else (bgs,_BG)
            if m[1]:
                if stack:
                    stack.pop()
            else:
                found = pattern.search(m[3])
                stack.append(found[1] if found else None)


def screen_runs(html):
    """The styled runs of each row of VTE's HTML export: [(text, attrs), ...].

    Colors pass through normalize_color so they stay legible on Relay's dark
    glass, and the terminal's own black background is dropped."""
    rows,row = [],[]
    for text,fg,bg,bold,italic,underline in _styled_text(html):
        attrs = []
        if fg and (ink:=normalize_color(fg)):
            attrs.append(f'foreground="{ink}"')
        if bg and normalize_color(bg):
            attrs.append(f'background="{bg.lower()}"')
        if bold:
            attrs.append('weight="bold"')
        if italic:
            attrs.append('style="italic"')
        if underline:
            attrs.append('underline="single"')
        for part in re.split(r'(\n)',text):
            if part=='\n':
                rows.append(row)
                row = []
            elif part:
                row.append((part,' '.join(attrs)))
    if row:
        rows.append(row)
    return rows


def runs_markup(runs,skip=0):
    """Pango markup for one row of runs, without its first skip characters."""
    out = []
    last = len(runs)-1
    for i,(text,attrs) in enumerate(runs):
        if skip:
            cut = min(skip,len(text))
            text,skip = text[cut:],skip-cut
        if not text:
            continue
        text = GLib.markup_escape_text(text.rstrip() if i==last else text)
        out.append(f'<span {attrs}>{text}</span>' if attrs and text else text)
    return ''.join(out)


_HINT_PART = re.compile(r'^(?P<key>.+?)\s+(?P<word>to|for)\s+(?P<action>.+)$',re.I)
_KEY_NAMES = {'esc':'Esc','escape':'Esc','enter':'Enter','return':'Enter','tab':'Tab','space':'Space',
              'shift':'Shift','ctrl':'Ctrl','alt':'Alt','backspace':'Backspace'}


def key_names(keys):
    """"←/→" as "← →", "esc" as "Esc", "^o" as "Ctrl O"; a lone "/" stays."""
    if re.fullmatch(r'\^[a-z]',keys,re.I):
        return 'Ctrl '+keys[1].upper()
    parts = re.split(r'(?<=\S)[+/](?=\S)',keys)
    return ' '.join(_KEY_NAMES.get(k.lower(),k.upper() if len(k)==1 and parts[0].lower() in ('ctrl','alt','shift') else k) for k in parts)


def relay_hints(lines):
    """Rewrite a CLI's key hints ("esc to cancel · ←/→ to adjust") in Relay's
    hint style ("Esc  cancel     ← →  adjust"), keeping unknown parts as is."""
    out = []
    for line in lines:
        for part in hint_parts(line.strip().strip('✕').strip()):
            part = part.strip()
            if not part:
                continue
            found = _HINT_PART.match(part)
            if not found or len(found['key'])>16:
                # Codex names keys without "to": "enter select", "←/→ tabs".
                bare = _KEY_ACTION.match(part) and re.match(r'(\S+)\s+(.+)',part)
                if bare and not part[:1].isdigit():
                    action = bare[2].lower() if bare[2].replace('/',' ').istitle() else bare[2]
                    out.append(f'{key_names(bare[1])}  {action}')
                else:
                    out.append(part)
                continue
            key = key_names(found['key'])
            action = found['action'] if found['word'].lower()=='to' else 'for '+found['action']
            out.append(f'{key}  {action}')
    return '     '.join(out)


# Keys a CLI's footer may advertise. Relay passes some straight to the CLI
# while its chat view has the keyboard, and keeps others for itself. A hint
# for any other key is dropped, so the footer never promises a dead key.
_FOOTER_KEY = re.compile(r'(?P<key>shift\+tab|ctrl\+[a-z]|f(?:1[0-2]|[1-9])|[←→↑↓](?:/[←→↑↓])?|\?'
                         r'|esc(?:ape)?|enter|return|tab|(?:hold\s+)?space)'
                         r'\s+(?:to|for)\s+[^·)]+?(?=\s*(?:\)|·|$))',re.I)
# Relay keeps these for itself: copy, paste, select all, cut, undo and redo.
_RELAY_CTRL = set('acvxyz')
_RELAY_KEYS = {'f6','f8','f9','up','down','up/down','esc to interrupt'}


def footer_hints(footer):
    """Split a CLI footer into what to show and the hinted keys Relay passes on.

    Returns (parts, keys): (original, shown) pairs for each footer part, with
    hints Relay can't honor removed, and key names such as 'shift+tab', 'f2',
    'ctrl+o' or 'esc' that Relay should pass to the CLI."""
    keys = set()
    arrows = {'←':'left','→':'right','↑':'up','↓':'down'}
    def keep(m):
        key = m['key'].lower().replace('escape','esc').replace('return','enter')
        name = '/'.join(arrows.get(k,k) for k in key.split('/')) if key[0] in arrows else key
        if name in _RELAY_KEYS or (name=='esc' and m[0].lower().split()[-1]=='interrupt'):
            return m[0]                  # Relay's own history, voice keys and Esc do this.
        if (name in ('shift+tab','esc') or name[:1]=='f' and name[1:].isdigit()
                or name.startswith('ctrl+') and name[-1] not in _RELAY_CTRL):
            keys.add(name)
            return m[0]
        return ''
    parts = []
    for part in footer.split('   ·   ') if footer else []:
        shown = _FOOTER_KEY.sub(keep,part)
        shown = re.sub(r'\(\s*\)','',shown)
        shown = re.sub(r'\s*·\s*(?:·\s*)+',' · ',shown)
        shown = re.sub(r'^\s*·\s*|\s*·\s*$','',shown).strip()
        if shown:
            parts.append((part,shown))
    return parts,keys


def cli_title(row):
    """Split a full page's top row into its title and its key hint, if any."""
    found = _KEY_HINT.search(row)
    if not found:
        return None,None
    return row[:found.start()].strip() or None,row[found.start():].strip()


def prompt_ready(screen,cursor,brand):
    # A prompt-shaped row in the transcript is not evidence that the active
    # caret is in an editor. Unknown layouts must never drain a queued paste.
    if not cursor or not _PROMPT.fullmatch(cursor[1].strip()):
        return False
    return prompt_is_empty(screen,cursor,brand)


def prompt_is_empty(screen,cursor,brand):
    """A visual transition may precede the caret. Sending requires prompt_ready."""
    val = prompt_value(screen,cursor)
    return val == '' or claude_suggestion(screen,cursor,brand)


def echoed(screen,cursor,expected,allow_chip=True):
    """Match a single-line or multiline draft, including wraps and CLI paste chips."""
    screen,cursor = prompt_frame(screen,cursor)
    expected = expected.strip()
    if not expected:
        return False
    if '\n' not in expected and single_echoed(screen,cursor,expected):
        return True
    # A long line can come back as a paste chip (Antigravity: "[Pasted text #1
    # 1009 chars]"), or with its tabs as spaces: compare as a block.
    return block_echoed(screen,expected,allow_chip)


def chip_fits(chip,expected):
    """A chip that states a size must match this draft, so an earlier paste
    can never stand in for it."""
    if m := re.search(r'(\d+)\s*chars?',chip,re.I):
        return abs(int(m[1])-len(expected))<=2
    if m := re.search(r'\+(\d+)\s*lines?',chip,re.I):
        return int(m[1]) in (expected.count('\n'),expected.count('\n')+1)
    return True


def single_echoed(screen,cursor,expected):
    if prompt_value(screen,cursor)==expected:
        return True
    if not cursor or not cursor[1].strip() or antigravity.needs_terminal(screen):
        return False
    # Count back from the last filled row: Antigravity keeps its input near
    # the top of a tall terminal, with empty rows below it.
    lines = [line.replace('\xa0',' ').rstrip() for line in screen.rstrip().splitlines()]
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


def block_echoed(screen,expected,allow_chip=True):
    """Match a CLI paste summary chip, or the echoed prompt lines ignoring
    whitespace (wraps, indents, tabs shown as spaces)."""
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
        if len(block)==1 and _PASTE_CHIP.fullmatch(block[0]):
            return allow_chip and chip_fits(block[0],expected)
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



# A line Relay adds under the tool row where an agent looked at images: the
# numbers are their places in the chat's list. Private-use marks, so no
# CLI's text can make one.
SEEN_LINE = re.compile('^  ⎿  \ue0a0([0-9]+(?:,[0-9]+)*)\ue0a1$')
_SEEN_KEYS = {}
_TURN_ENDED = re.compile(r'^[─━ ·✻✳✽✶*]*(?:\w+ed for \d|compacted conversation|context compacted)',re.I)


def _seen_key(text):
    """Letters and digits only, as both the log and the screen have them: the
    CLI draws Markdown without its marks and wraps lines where it likes."""
    key = _SEEN_KEYS.get(text)
    if key is None:
        if len(_SEEN_KEYS)>8192:
            _SEEN_KEYS.clear()
        key = _SEEN_KEYS[text] = re.sub(r'[\W_]+','',re.sub(r'!?\[([^\]]*)\]\([^)]*\)',r'\1',text)).lower()
    return key


def mark_seen(text,items):
    """Under the tool row where the agent looked at images, a line for them.
    The row is the first one after what the agent (or you) last said before
    looking; the newest are placed first, each above the one after it."""
    if not items:
        return text
    groups = []
    for n,item in enumerate(items):
        if groups and groups[-1][0]==item.get('anchor'):
            groups[-1][1].append(n)
        else:
            groups.append((item.get('anchor'),[n],item.get('next')))
    rows = text.split('\n')
    keys = [_seen_key(r) for r in rows]
    after,cursor = {},len(rows)
    for anchor,numbers,following in reversed(groups):
        said = _seen_key(anchor or '')
        then = _seen_key(following or '')
        if len(said)<4:
            continue
        for r in range(cursor-1,-1,-1):
            if not keys[r] or not said.endswith(keys[r]):
                continue
            # The end of what was said: enough of it to be sure.
            joined,top = keys[r],r
            while len(joined)<24 and len(joined)<len(said) and top>0 and keys[top-1] and said.endswith(keys[top-1]+joined):
                top -= 1
                joined = keys[top]+joined
            if len(joined)<min(24,len(said)):
                continue
            # What was said next, if it's on screen, closes the space to look in.
            # It may be where a newer look begins, so it can lie at the cursor.
            stop = next((j for j in range(r+1,min(len(rows),cursor+1)) if keys[j] and len(then)>=4
                         and then.startswith(keys[j]) and len(keys[j])>=min(12,len(then))),None)
            limit = cursor if stop is None else min(stop,cursor)
            tool = next((t for t in range(r+1,min(limit,r+4)) if rows[t].strip()),None)
            ended = tool is not None and bool(_TURN_ENDED.match(rows[tool].strip()))
            if ended:
                tool = None                     # "Worked for 2m", "Compacted": the turn ended there
            if tool is None and stop is None and not ended:
                continue
            end = r if tool is None else tool        # no tool row: the turn came from the log
            while tool is not None and end+1<limit and end-tool<12 and rows[end+1].strip() and rows[end+1][:1] in ' \t':
                end += 1
            after[end] = numbers
            cursor = top
            break
    if not after:
        return text
    out = []
    for n,row in enumerate(rows):
        out.append(row)
        if n in after:
            out.append('  ⎿  \ue0a0'+','.join(map(str,after[n]))+'\ue0a1')
    return '\n'.join(out)

_LIMIT = re.compile(r'^(?:[⚠!△]\ufe0f?\s*)?(?:(?:you(?:[\x27’]ve| have)?\s+)?(?:hit |reached |approaching )?(?:your |the )?(?:usage |rate |weekly |daily |session |5h |[0-9]+[- ]hour )?limits?\b|(?:less than |under )?\d+%\s+(?:of |context |left|remaining)|(?:context|tokens?|weekly|5h)\s*[:·]?\s*\d+%)',re.I)
_META = re.compile(r'^(?:[─━ ·✻✳✽✶*]+)?(?:worked for|baked for|brewed for|cooked for|churned for|thought for|elapsed|finished in|completed in|compacted conversation|context compacted|background terminal|ran \d+ commands?|explored \d+ files?|earlier in this chat|start of this chat)\b',re.I)


def finished_turn(screen):
    for row in reversed(screen.rstrip().splitlines()[-8:]):
        if re.match(r'^[❯›]\s+\S',row.strip()):
            return False
        if re.match(r'^[─━ ·✻✳✽✶*]*(?:worked|brewed|baked|cooked|thought|churned) for\b',row.strip(),re.I):
            return True
    return False


def parse_screen(text,cursor=None):
    """Separate transcript, pinned CLI footer, and active thinking metadata."""
    text,cursor = particle_frame(text,cursor)
    text,cursor = prompt_frame(text,cursor)
    if strip := codex_voice_strip(text):
        text = '\n'.join(line for i,line in enumerate(text.splitlines()) if i not in strip.rows)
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
    voice = voice_status('agy',text) if footer else None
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
                if _RULE.fullmatch(line.strip()) or _FOOTER.match(line.strip()) or voice_control_row(line):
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
    blanks = 0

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
        blanks = blanks+1 if provider=='codex' and not line.strip() else 0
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
        # Codex leaves the space occupied by a tall approval blank when
        # restoring its prompt. Compact padding in the display only.
        if blanks>=3:
            if blanks==3:
                out[-2:] = ['']
            continue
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


def line_styles(markup,spans=None,backgrounds=None):
    """Extract per-line foreground colors and non-default background markers from VTE HTML.
    With backgrounds, also each such line's main background color."""
    fg_out = {}
    bg_out = set()
    chars,fg_counts,bg_counts,bg_chars,total_chars = [],{},{},0,0
    offset = 0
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
            if backgrounds is not None:
                backgrounds[text] = max(bg_counts.items(),key=lambda kv:kv[1])[0].lower()
        chars.clear()
        fg_counts.clear()
        bg_counts.clear()
        bg_chars = total_chars = 0

    for text,fg,bg,bold,italic,underline in _styled_text(markup):
        for part in re.split(r'(\n)',text):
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
                    bg_counts[bg] = bg_counts.get(bg,0)+weight
    finish()
    return fg_out,bg_out


def diff_shade(color):
    """'added' or 'removed' for a line background a CLI paints green or red,
    as Claude Code does for the lines of an edit; else None."""
    found = re.fullmatch(r'#?([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})(?:[0-9a-fA-F]{2})?',color or '')
    if not found:
        return None
    r,g,b = (int(x,16) for x in found.groups())
    if r>=24 and r>1.4*g and r>1.3*b:
        return 'removed'
    if g>=24 and g>1.25*r and g>=.9*b:
        return 'added'
    return None


def line_colors(markup):
    """Map each mostly single-colored screen line to its foreground color."""
    return line_styles(markup)[0]


class Scrollback:
    """Keep lines pushed off an agent screen, ignoring full-screen repaints."""
    def __init__(self):
        self.previous = []
        self.history = []
        self.discarded = 0
        self.prepended = 0      # times earlier turns came from the log, above the rest
        self.columns = None
        self.position = None
        self.top = self.checked = None

    def prepend(self,lines):
        self.history[:0] = lines
        self.prepended += 1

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


_OPEN_FENCE = re.compile(r'^\s*(```+|~~~+)\s*([\w+#.-]*)')


def code_blocks(replies):
    """The fenced code blocks of an agent's replies, as Markdown has them:
    (language, lines). The CLIs draw them without their fences."""
    blocks = []
    for reply in replies:
        lang,fence,lines = None,None,[]
        for line in (reply or '').split('\n'):
            if fence is None:
                found = _OPEN_FENCE.match(line)
                if found:
                    fence,lang,lines = found[1],found[2].lower(),[]
                    indent = len(line)-len(line.lstrip())
            elif line.strip().startswith(fence[:3]) and not line.strip().strip(fence[0]):
                while lines and not lines[-1].strip():
                    lines.pop()
                while lines and not lines[0].strip():
                    lines.pop(0)
                if any(l.strip() for l in lines):
                    blocks.append((lang,lines))
                fence = None
            else:
                lines.append(line[indent:] if line[:indent].isspace() else line)
    return blocks


def _same(a,b):
    return a.split()==b.split()


def fence_code(text,blocks):
    """Put back the fences a CLI drew its code blocks without, around the
    lines that match a block of its reply line for line, so the view can tell
    code from prose. Text already fenced, and anything that doesn't match
    exactly, such as a block wrapped by a narrow terminal, stays as it is."""
    if not blocks or not text:
        return text
    starts = {}
    for lang,code in blocks:
        starts.setdefault(' '.join(code[0].split()),[]).append((lang,code))
    lines = text.split('\n')
    out = []
    fenced = False
    i = 0
    while i<len(lines):
        line = lines[i]
        if line.lstrip().startswith(('```','~~~')):
            fenced = not fenced
        match = None
        if not fenced and line.strip():
            for lang,code in sorted(starts.get(' '.join(line.split()),()),key=lambda b:-len(b[1])):
                part = lines[i:i+len(code)]
                if len(part)==len(code) and all(_same(a,b) for a,b in zip(part,code)):
                    match = lang,code
                    break
        if match:
            lang,code = match
            # Keep the screen's own indentation, less the margin every line shares.
            margin = min(len(l)-len(l.lstrip()) for l in lines[i:i+len(code)] if l.strip())
            out.append('```'+lang)
            out.extend(l[margin:] if l.strip() else '' for l in lines[i:i+len(code)])
            out.append('```')
            i += len(code)
            continue
        out.append(line)
        i += 1
    return '\n'.join(out)


_USER_LINE = re.compile(r'^\s*[❯›]\s+(\S.*)$')


def _plain(text):
    return re.sub(r'[\s`*#•_>|-]+','',text or '')


def earlier_turns(turns,shown,provider=None):
    """The turns of a conversation's log from before the oldest part of it on
    screen, or None if the screen can't be placed in the log for certain.

    The screen is placed by the run of prompts on it, matched in order to the
    newest place they appear in the log, and by the reply text above the first
    of them, if any: a resumed CLI may draw only its last reply."""
    marker = re.compile(r'^\s*>\s+(\S.*)$') if provider=='agy' else _USER_LINE
    first = next((n for n,line in enumerate(shown) if marker.match(line)),len(shown))
    prompts = [p for line in shown if (m:=marker.match(line)) and (p:=_plain(m[1]))]
    users = [(i,_plain(body.split('\n')[0])) for i,(role,body) in enumerate(turns) if role=='user' and body]
    end = len(turns)
    if prompts:
        # A long prompt wraps on screen: its first row starts the log's line.
        def fits(seen,logged):
            return bool(seen) and logged.startswith(seen[:max(8,len(seen)-2)])
        end = next((users[j][0] for j in reversed(range(len(users)))
                    if all(fits(seen,logged) for seen,(_,logged) in zip(prompts,users[j:j+len(prompts)]))),None)
        if end is None:
            return None
    # Reply text above the first prompt belongs to an earlier turn: start there.
    # A CLI's tool summaries aren't in its log, so try its first few lines of prose.
    above = [_plain(l) for l in shown[:first] if len(_plain(l))>=16 and not _META.match(l.strip())][:12]
    for line in above:
        for i in reversed(range(end)):
            role,body = turns[i]
            if role=='assistant' and line[:60] in _plain(body):
                return turns[:i]
    return turns[:end] if prompts else None


def render_turns(turns,provider=None):
    """Earlier turns as the CLI would show them: a prompt marker on each of
    your messages, the agent's replies as their Markdown."""
    marker = {'agy':'>','codex':'›'}.get(provider,'❯')
    out = []
    for role,body in turns:
        if role=='compact':
            out.extend(['✻ Compacted conversation',''])
            continue
        if role=='user':
            if body.lstrip().startswith('<task-notification>'):
                continue        # The CLI telling itself a background task ended.
            if body.startswith('[Request interrupted by user'):
                out.extend(['⎿  Interrupted',''])
                continue
            # Your pastes, without the wrapper the CLI put around them.
            body = re.sub(r'</?pasted_content[^>]*>\n?','',body).strip() or body
        lines = body.split('\n')
        if role=='user':
            out.append(f'{marker} {lines[0]}')
            out.extend('  '+l if l.strip() else '' for l in lines[1:])
        else:
            out.extend(lines)
        out.append('')
    return out
