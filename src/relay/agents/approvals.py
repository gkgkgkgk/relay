"""Read and answer interactive CLI menus (approvals, choices, forms, slash commands).

Nothing here is hardcoded to one CLI version. Detection relies on structural
terminal patterns:
  - Numbered `N. label` or cursor-marked `❯ label` choice blocks near the bottom
  - Optional checkbox markers `[ ]` / `[x]` / `☐` / `☑` for multi-select forms
  - Slash command completion lists rendered above or below an active `/` prompt

Answers step the CLI's selection one arrow key at a time and press Enter only
after re-reading the screen confirms the intended option is highlighted.
"""
from dataclasses import dataclass
import re

_MARKERS = r'❯›>▶→●▸'
_OPTION = re.compile(rf'^\s*(?:([{_MARKERS}])\s*)?(\d{{1,2}})[.)]\s+(\S.*?)\s*$')
# A row that opens or closes more options, such as Claude's "▸ More models".
_TOGGLE_ROW = re.compile(r'^\s*(?:([❯›>→●])\s*)?([▸▾▶▼])\s+(\S.*?)\s*$')
_CURSOR_OPT = re.compile(rf'^(\s*)([{_MARKERS}])\s+(\S.*?)\s*$')
_CHECKBOX = re.compile(r'^(?:\[([ xX✓✔●•])\]|([☐☑✓◯◉]))\s+(.*)$')
_HINT = re.compile(r'\s*\((?:esc|y|n|a|p|enter|shift\+tab|tab)[^)]*\)\s*$', re.I)
_CHROME = re.compile(r'^[\s─━═▔▁╭╰╮╯┌└┐┘╔╗╚╝│┃|]*$')
_FRAME = re.compile(r'^[│┃║|]\s?|\s?[│┃║|]$')
_NAV_HINT = re.compile(r'(?:↑/↓|↑↓|enter\s+(?:to\s+)?(?:select|confirm|submit)|space\s+to\s+toggle|esc\s+(?:to\s+)?(?:cancel|go\s+back)|tab\s+to\s+switch)', re.I)
_FREE_TEXT = re.compile(r'^(?:other\b|type\s+(?:something|here|your|a\s+custom)|custom\b|enter\s+custom)', re.I)
_SLASH_ROW = re.compile(rf'^\s*(?:([{_MARKERS}])\s*)?(/[\w:.-]+)(?:\s{{2,}}|\s+[-–—·]\s+|\s+)(.+?)\s*$|^\s*(?:([{_MARKERS}])\s*)?(/[\w:.-]+)\s*$')
_PROMPT_LINE = re.compile(r'^\s*[❯›>]\s*(/.*)$')
_TAB_BAR = re.compile(r'(?:←.*→|tab\b.*\bsubmit|\[\s*\d+\s*/\s*\d+\s*\])', re.I)

UP, DOWN, LEFT, RIGHT, ENTER, ESC, SPACE = (
    b'\x1b[A', b'\x1b[B', b'\x1b[D', b'\x1b[C', b'\r', b'\x1b', b' '
)


def _split_checkbox(label):
    m = _CHECKBOX.match(label)
    if not m:
        return None, label
    if m[1] is not None:
        return m[1].strip() != '', m[3].strip()
    return m[2] in ('☑', '✓', '◉'), m[3].strip()


@dataclass(frozen=True)
class Option:
    number: int
    label: str
    selected: bool
    checked: bool | None = None
    explicit_number: bool = True

    @property
    def short(self):
        """A compact button label: 'Yes', 'Always', 'No', or shortened option."""
        text = _HINT.sub('', self.label)
        if self.always and not self.negative:
            # "Yes, and don't ask again…" must not read as a second "Yes".
            return 'Always'
        head = re.split(r'[,(—–:]', text, maxsplit=1)[0].strip()
        if len(head) > 18:
            head = head[:17].rstrip() + '…'
        return head or text[:18]

    @property
    def negative(self):
        return bool(re.match(r'(?:no|deny|reject|cancel|decline|skip|abort|dismiss|exit|quit)\b', self.label, re.I))

    @property
    def always(self):
        return bool(re.search(r"don.?t ask again|always|for this session|remember|allow all", self.label, re.I))

    @property
    def affirmative(self):
        return bool(re.match(r'(?:yes|allow|approve|accept|proceed|continue|confirm|trust|run|ok)\b', self.label, re.I))

    @property
    def free_text(self):
        return bool(_FREE_TEXT.match(self.label)) or bool(re.search(r'tell .+ what to do|type (?:here|your|something)', self.label, re.I))


@dataclass(frozen=True)
class Menu:
    question: str
    context: str
    options: tuple
    start: int = 0  # First screen line of the menu block, for trimming the transcript.
    multi: bool = False
    tabs: str = ''
    kind: str = 'approval'  # approval, choice or question
    answer: str | None = None  # The CLI's active answer or notes field.
    command_header: tuple = ()  # Exact Codex command rows, independent of option scrolling.

    @property
    def selected(self):
        return next((o for o in self.options if o.selected), None)

    @property
    def signature(self):
        # A ticking deadline does not change which answer a click targets.
        tabs = self.tabs.split(' · auto-resolves in ')[0] if self.kind=='question' else self.tabs
        return (self.kind, self.question, self.context, tabs, self.answer, self.command_header,
                tuple((o.number, o.label, o.checked) for o in self.options))


@dataclass(frozen=True)
class SlashItem:
    command: str
    description: str
    selected: bool


@dataclass(frozen=True)
class SlashMenu:
    query: str
    items: tuple
    start: int = 0

    @property
    def selected_index(self):
        return next((i for i, item in enumerate(self.items) if item.selected), None)

    @property
    def signature(self):
        return (self.query, tuple((i.command, i.description) for i in self.items))


def _clean(line):
    return _FRAME.sub('', line.rstrip()).rstrip()


def _menu_kind(options, question):
    if any(o.checked is not None for o in options):
        return 'choice'
    if any(o.negative for o in options) and not all(o.negative for o in options):
        if any(o.affirmative or o.always for o in options) or re.search(
                r'proceed|allow|run|approve|permission|trust|confirm|want to|would you like', question, re.I):
            return 'approval'
    return 'choice'


def _extract_header(lines, raw, first):
    window_start = max(0, first - 18)
    # A Codex reason can itself end in a question mark. Keep the actual
    # prompt and all of the command together, even when the command wraps.
    if first and re.match(r'^\s*›?\s*1[.)]\s+Yes\b',lines[first],re.I):
        for i in range(first-1,max(-1,first-65),-1):
            title = lines[i].strip()
            if re.match(r'^(?:Would you like to (?:run|grant|send|make)|Do you want to approve)\b',title):
                return title,'\n'.join(l.strip() for l in lines[i+1:first] if l.strip()),i,''
            if _OPTION.match(lines[i]) or _CHROME.fullmatch(lines[i]) and lines[i].strip():
                break
    # Optional step/tab header in multi-question forms.
    tabs = ''
    q = next((i for i in range(first - 1, window_start - 1, -1)
              if lines[i].strip().endswith(('?', ':')) and not _NAV_HINT.search(lines[i])), None)
    if q is not None:
        # A question above the menu's own top edge is the transcript's, such
        # as the agent's last reply above Claude's /model picker.
        edge = next((i for i in range(first - 1, q, -1)
                     if raw[i].strip()[:1] in ('╭', '┌', '╔', '▔') and _CHROME.match(raw[i])), None)
        if edge is not None:
            q = None
    top = None
    for i in range((q if q is not None else first) - 1, window_start - 1, -1):
        mark = raw[i].strip()[:1]
        if mark in ('╭', '┌', '╔') or (mark in ('─', '━', '═', '▔') and _CHROME.match(raw[i])):
            top = i
            break
    def text(a, b):
        return [lines[i].strip() for i in range(a, b) if lines[i].strip() and not _CHROME.match(lines[i])]
    if q is None:
        inside = text(top + 1 if top is not None else max(window_start, first - 6), first)
        question, context = (inside[-1] if inside else ''), inside[:-1]
        if top is not None and raw[top].strip()[:1]=='▔' and len(inside)>1:
            # Claude's pickers open with a title, then a line about it.
            question, context = inside[0], inside[1:]
    else:
        question = lines[q].strip()
        # Claude puts the command above the question, Codex between it and the options.
        context = (text(top + 1, q) if top is not None else []) + text(q + 1, first)
        if not tabs:
            for i in range(q - 1, max(window_start - 1, q - 4), -1):
                if _TAB_BAR.search(lines[i]):
                    tabs = lines[i].strip()
                    break
    if not tabs and context and _TAB_BAR.search(context[0]):
        tabs = context.pop(0)
    start = top if top is not None else (q if q is not None else first)
    return question, '\n'.join(line for line in context if line!=tabs), start, tabs


_CODEX_CONFIRM = 'Press enter to confirm or esc to cancel'
_CODEX_RUN = 'Would you like to run the following command?'
_PREFIX_OPTION = "Yes, and don't ask again for commands that start with `"


def scrolled_approval(before,after,target):
    """Codex scrolls option 1 away to reveal more of a long option 2.
    Only accept that exact transition after our arrow, with the same command."""
    if (not before.command_header or before.command_header!=after.command_header
            or not after.selected or after.selected.number!=target
            or [o.number for o in before.options]!=[1,2]
            or [o.number for o in after.options]!=[2] or target!=2):
        return False
    old,new = before.options[1].label,after.selected.label
    if not old.startswith(_PREFIX_OPTION) or not new.startswith(old):
        return False
    # Every newly visible word of the permission prefix must be part of
    # the command that was already displayed, including any shell punctuation.
    command = before.context.partition('\n$ ')[2] if not before.context.startswith('$ ') else before.context[2:]
    prefix = new[len(_PREFIX_OPTION):]
    prefix = re.sub(r'` \([a-z]\)$','',prefix)
    return bool(command and prefix and command.replace('\n',' ').startswith(prefix))


def _parse_numbered(lines, raw, tail, offset):
    found = []
    for i, line in enumerate(tail):
        m = _OPTION.match(line)
        if m:
            found.append((i, m))
    if not found:
        return None
    # The last contiguous block of numbered rows (wrapped labels or blanks may sit between).
    block = [found[-1]]
    for item in reversed(found[:-1]):
        gap = tail[item[0]+1:block[0][0]]
        if int(block[0][1][2])==1 or (len(gap)>3 and not all(
                line.startswith('   ') and line.strip() and not _NAV_HINT.search(line) for line in gap)):
            break
        block.insert(0, item)
    numbers = [int(m[2]) for _, m in block]
    first = offset + block[0][0]
    header = ()
    if tail[-1].strip()==_CODEX_CONFIRM and any(m[1]=='›' for _,m in block):
        for i in range(first-1,-1,-1):
            if raw[i].strip()==_CODEX_RUN:
                if any(l.strip().startswith('$ ') for l in raw[i:first]):
                    header = tuple(l.rstrip() for l in raw[i:first])
                break
            if raw[i].strip()==_CODEX_CONFIRM or raw[i].lstrip().startswith('›'):
                break
    if numbers!=list(range(numbers[0],numbers[0]+len(numbers))):
        return None
    if (numbers[0]!=1 or len(numbers)<2) and not header:
        return None
    # Rows that open more options sit among the numbered ones, or just
    # below them: they're options too, numbered between their neighbours.
    toggles = {}
    for i in range(block[0][0], len(tail)):
        if i > block[-1][0]+1 and not toggles.get(i-1):
            break
        if (t := _TOGGLE_ROW.match(tail[i])) and not _OPTION.match(tail[i]):
            toggles[i] = t
    # Completed prompts left above a new composer aren't live approvals.
    if any(re.match(r'^\s*[❯›>]($|\s)',l) for n,l in enumerate(tail[block[-1][0]+1:],block[-1][0]+1)
           if n not in toggles):
        return None
    marked = [bool(m[1]) for _, m in block]+[bool(t[1]) for t in toggles.values()]
    if marked.count(True) != 1:
        return None
    options = []
    for n, (i, m) in enumerate(block):
        raw_label = m[3]
        end = len(tail) if header else min(len(tail),i+2)
        if n+1<len(block):
            end = block[n+1][0]
        for extra in tail[i + 1:end]:
            if (extra.strip() and not _CHROME.match(extra) and not _NAV_HINT.search(extra)
                    and extra.startswith('   ') and not _OPTION.match(extra)
                    and not extra.strip().startswith('▸')):
                raw_label += ' ' + extra.strip()
            else:
                break
        checked, label = _split_checkbox(raw_label.strip())
        options.append(Option(int(m[2]), label, bool(m[1]), checked=checked, explicit_number=True))
    if toggles:
        rows = [(i, o) for (i, _m), o in zip(block, options)]
        for i, t in toggles.items():
            before = [o.number for j, o in rows if j < i]
            rows.append((i, Option((max(before) if before else 0)+.5, f'{t[2]} {t[3]}', bool(t[1]),
                                   explicit_number=False)))
        options = [o for _i, o in sorted(rows, key=lambda r: r[0])]
    if header:
        context = '\n'.join(l.strip() for l in header[1:] if l.strip())
        return Menu(_CODEX_RUN,context,tuple(options),first-len(header),command_header=header)
    question, context, start, tabs = _extract_header(lines, raw, first)
    multi = any(o.checked is not None for o in options)
    return Menu(question, context, tuple(options), start, multi=multi, tabs=tabs,
                kind=_menu_kind(options, question))


def _parse_unnumbered(lines, raw, tail, offset):
    """Parse cursor-driven unnumbered choice/form menus (e.g., AGY or checkbox pickers).

    Requires either a navigation hint below the options or explicit checkboxes
    so ordinary prose/blockquotes are never mistaken for a menu.
    """
    has_nav = any(_NAV_HINT.search(l) for l in tail[-5:])
    marked = [(i, m) for i, l in enumerate(tail) if (m := _CURSOR_OPT.match(l)) and not _NAV_HINT.search(l)]
    if len(marked) > 1:
        # Above the menu's own top edge, "❯ /resume" is the transcript's echo.
        edge = max((i for i, l in enumerate(tail) if l.strip()[:1] in ('╭', '┌', '╔', '▔') and _CHROME.match(l)),
                   default=-1)
        marked = [(i, m) for i, m in marked if i > edge]
    if len(marked) != 1:
        return None
    sel_i, sel_m = marked[0]
    sel_indent = len(sel_m[1])
    # Collect sibling option lines above and below the selected row with matching text column.
    sel_text_col = sel_indent + len(sel_m[2]) + 1
    def is_sibling(line):
        if not line.strip() or _CHROME.match(line) or _NAV_HINT.search(line):
            return False
        if _CURSOR_OPT.match(line) or line.strip().endswith(('?', ':')):
            return False
        lead = len(line) - len(line.lstrip(' '))
        return abs(lead - sel_text_col) <= 2 and lead >= 1
    # Walk upward and downward from the marked row.
    rows = [(sel_i, sel_m[3].strip(), True)]
    i = sel_i - 1
    while i >= 0:
        if not tail[i].strip():
            break
        if is_sibling(tail[i]):
            rows.insert(0, (i, tail[i].strip(), False))
            i -= 1
        else:
            break
    i = sel_i + 1
    while i < len(tail):
        if not tail[i].strip() or _NAV_HINT.search(tail[i]) or _CHROME.match(tail[i]):
            break
        if is_sibling(tail[i]):
            rows.append((i, tail[i].strip(), False))
            i += 1
        else:
            break
    if len(rows) < 2 or any(re.match(r'^\s*[❯›>]($|\s)',l) for l in tail[rows[-1][0]+1:]):
        return None
    parsed_opts = []
    for idx, (_, raw_label, sel) in enumerate(rows, 1):
        checked, label = _split_checkbox(raw_label)
        parsed_opts.append(Option(idx, label, sel, checked=checked, explicit_number=False))
    multi = any(o.checked is not None for o in parsed_opts)
    if not has_nav and not multi:
        return None
    # Avoid matching slash command lists as choice menus.
    if all(o.label.startswith('/') for o in parsed_opts):
        return None
    first = offset + rows[0][0]
    question, context, start, tabs = _extract_header(lines, raw, first)
    return Menu(question, context, tuple(parsed_opts), start, multi=multi, tabs=tabs,
                kind=_menu_kind(parsed_opts, question))


_QUESTION = re.compile(r'^Question \d+/\d+(?: \(.*?\))?(?: · .*)?$')
_SUBMIT = re.compile(r'\benter to submit (?:answer|all)',re.I)


def _codex_question(lines):
    """A question has its own footer. Its second caret edits notes, and
    a question without choices has only the text caret."""
    if not any(_SUBMIT.search(l) for l in lines[-4:]):
        return None
    start = next((i for i in reversed(range(len(lines))) if _QUESTION.fullmatch(lines[i].strip())),None)
    if start is None:
        return None
    end = len(lines)
    while end>start+1 and (not lines[end-1].strip() or
            re.match(r'^(?:tab |enter |←/→ |esc |\| )',lines[end-1].strip(),re.I)):
        end -= 1
    if not any(_SUBMIT.search(l) for l in lines[end:]):
        return None
    first = next((i for i in range(start+1,end) if _OPTION.match(lines[i])
                  or lines[i].lstrip().startswith('›')),end)
    question = ' '.join(l.strip() for l in lines[start+1:first] if l.strip())
    if not question or first==end:
        return None
    field = next((i for i in range(first,end) if lines[i].lstrip().startswith('›')
                  and (not _OPTION.match(lines[i]) or i>first and not lines[i-1].strip()
                       and any(_OPTION.match(l) for l in lines[first:i]))),end)
    answer = None
    if field<end:
        answer = '\n'.join(l.strip() for l in lines[field:end]).removeprefix('›').lstrip()
    options = ()
    if field>first:
        menu = _parse_numbered(lines,lines,lines[first:field],first)
        if not menu:
            return None
        options = menu.options
    return Menu(question,'',options,start,tabs=lines[start].strip(),kind='question',answer=answer)


def parse(screen, window=28):
    """Return the bottom-most interactive choice/approval menu, or None."""
    raw = screen.rstrip().splitlines()
    if not raw:
        return None
    lines = [_clean(l) for l in raw]
    question = _codex_question(lines)
    if question:
        return question
    # Long command prefixes can wrap well beyond the normal menu window.
    # Only broaden the numbered search under a live confirmation footer.
    if any(re.search(r'press enter to confirm or esc to cancel',l,re.I) for l in lines[-2:]):
        window = len(lines)
    tail = lines[-window:]
    offset = len(lines) - len(tail)
    return _parse_numbered(lines, raw, tail, offset) or _parse_unnumbered(lines, raw, tail, offset)


def parse_slash(screen, cursor=None, bg_lines=None, colors=None):
    """Parse an active CLI slash-command popup rendered above or below the `/` prompt."""
    lines = screen.splitlines()
    if not lines:
        return None
    row = None
    if cursor and cursor[1].strip():
        target = cursor[1].strip()
        if re.match(r'^[❯›>](?:\s|$)',target) and not _PROMPT_LINE.match(target):
            return None
        row = next((i for i in range(len(lines) - 1, -1, -1)
                    if lines[i].strip() == target and _PROMPT_LINE.match(lines[i])), None)
        if row is None:
            # The caret is on another row, like a CLI page's search field. A
            # "❯ /help" higher up is the transcript's echo, not a palette.
            return None
    if row is None:
        for i in range(len(lines) - 1, -1, -1):
            if _PROMPT_LINE.match(lines[i]):
                row = i
                break
    if row is None:
        return None
    query = _PROMPT_LINE.match(lines[row])[1].strip()
    if not query.startswith('/'):
        return None

    # Scan outwards for the active block, then decode top to bottom so
    # wrapped descriptions belong to their command in either orientation.
    def collect(indices):
        matches = []
        for i in indices:
            line = _clean(lines[i])
            match = _SLASH_ROW.match(line)
            if match:
                matches.append((i,match))
            elif _CHROME.match(line) or _NAV_HINT.search(line):
                if matches:
                    break
            elif not line.startswith('   '):
                break
        matches.sort(key=lambda pair:pair[0])
        items,styles = [],[]
        for i,m in matches:
            key = _clean(lines[i]).strip()
            command = m[2] or m[5]
            desc = (m[3] or '').strip()
            for nxt in range(i+1,len(lines)):
                line = _clean(lines[nxt])
                if (not line.startswith('   ') or _SLASH_ROW.match(line) or _CHROME.match(line)
                        or _NAV_HINT.search(line) or len(line)-len(line.lstrip())>len(lines[i])-len(lines[i].lstrip())+48):
                    break
                desc = (desc+' '+line.strip()).strip()
            selected = bool(m[1] or m[4])
            items.append(SlashItem(command,desc,selected))
            styles.append((bool(bg_lines and key in bg_lines), (colors or {}).get(key)))
        if items and not any(item.selected for item in items):
            for indices in ([i for i,(bg,fg) in enumerate(styles) if bg],
                            [i for i,(bg,fg) in enumerate(styles) if fg]):
                if len(indices)==1 and (len(items)>1 or styles[indices[0]][0]):
                    idx = indices[0]
                    item = items[idx]
                    items[idx] = SlashItem(item.command,item.description,True)
                    break
        return items, min(row,matches[0][0]) if matches else row

    items,start = collect(range(row+1,len(lines)))
    if not items:
        items,start = collect(range(row-1,-1,-1))
    if not items:
        return SlashMenu(query, (), row)
    # Highlight and background can briefly disagree during a repaint.
    if sum(i.selected for i in items)>1:
        items = [SlashItem(i.command,i.description,False) for i in items]
    return SlashMenu(query, tuple(items), start)


def steps(menu, number):
    """Arrow keys from the current selection to `number`."""
    numbers = [o.number for o in menu.options]
    current, target = numbers.index(menu.selected.number), numbers.index(number)
    return [DOWN if target > current else UP] * abs(target - current)
