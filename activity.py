from pathlib import Path
import re
import approvals
from dataclasses import dataclass

ATTENTION = {'approval', 'waiting', 'failed'}
COLORS = {'working': '#86baff', 'approval': '#ffbe77', 'waiting': '#ebd58d',
          'failed': '#ff868c', 'completed': '#75d6ac', 'unknown': '#a79acb',
          'shell': '#819098', 'starting': '#819098'}
AGENTS = {'codex': 'Codex', 'claude': 'Claude Code', 'gemini': 'Gemini',
          'opencode': 'OpenCode', 'aider': 'Aider', 'agy': 'Antigravity'}

# Default terminal function-key sequences. The provider owns the audio, the
# conversation and the actual call state. No slash command is auto-submitted.
VOICE_KEYS = {
    'codex': {'start': b'\x1b[19~', 'mute': b'\x1b[20~', 'end': b'\x1b[19~'},
    'agy': {'start': b'\x1b[17~', 'mute': b'\x1b[17~', 'end': b'\x1b'},
}


def voice_status(provider,screen):
    """Read live controls, never a past 'conversation started' transcript message."""
    if provider not in VOICE_KEYS:
        return None
    rows = [line.strip().lower() for line in screen.splitlines() if line.strip()][-7:]
    # Use only the area below the last prompt. Some narrow layouts omit it.
    start = next((i+1 for i in reversed(range(len(rows))) if rows[i][0] in '›❯>'),None)
    footer = ' '.join(rows[start:] if start is not None else rows[-2:])
    if provider=='agy':
        if not (re.search(r'\blive\s+\d+:\d+',footer) and
                re.search(r'\b(?:f6\s+(?:un)?mute|esc\s+hang up)\b',footer)):
            return None
    elif not (re.search(r'\bvoice\s+(?:[●◉○•]\s*)?(?:listen|muted|heard|connect|speaking|thinking|live|mic)',footer)
              or re.search(r'(?:f9\s+(?:un)?mute|(?:un)?mute\s+.*?/voice stop)',footer)
              or start is not None and '/voice stop' in footer):
        return None
    if re.search(r'\b(?:muted|unmute)\b',footer):
        return 'Muted'
    for word in ('connecting','speaking','thinking','listening','listen','heard'):
        if re.search(r'\b'+word+r'\b',footer):
            return 'Listening' if word=='listen' else word.capitalize()
    return 'Live'

def foreground(pid):
    stat = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
    group = int(stat[5])
    proc = Path(f'/proc/{group}')
    name = (proc / 'comm').read_text().strip()
    if name.startswith('.') and name.endswith('-wrapped'):
        name = name[1:-8]
    if name in ('node', 'python', 'python3', 'bash'):
        args = (proc / 'cmdline').read_bytes().split(b'\0')[:3]
        for arg in args:
            candidate = Path(arg.decode(errors='replace')).stem
            if candidate in AGENTS:
                name = candidate
                break
    return name, AGENTS.get(name)

# Structural matcher for live CLI thinking/spinner lines across harnesses.
_SPINNER_CHARS = r'✻✳✽✶✢·•◦⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏◐◓◑◒◜◝◞◟●○◌◍◎✴✵✷✸✹✺✼✾✿❀❁❂❃❇❈❉❊❋'
_THINKING_LINE = re.compile(
    rf'^\s*[{_SPINNER_CHARS}*∗]\ufe0f?\s+'
    r'(?:(?P<verb>[A-Za-z][A-Za-z0-9\s-]{1,36})(?:…|\.{3})(?:\s*\((?P<meta1>[^)]*)\))?'
    r'|(?P<verb2>[^(\n]{1,42}?)\s*\((?P<meta2>[^)]*(?:\d+[ms]\b|tokens?|esc|interrupt|cancel|thinking)[^)]*)\))\s*$',
    re.I,
)
_TOKENS_RE = re.compile(r'(?:[↑↓]\s*)?(\d+(?:\.\d+)?\s*[kKmM]?\s*tokens?)',re.I)
_ELAPSED_RE = re.compile(r'\b(\d+h\s*\d+m|\d+m\s*\d+s|\d+s)\b',re.I)
_STOP_HINT = re.compile(r'^(?:press\s+)?(?:esc(?:ape)?|ctrl\+c)\s+(?:to\s+)?(interrupt|stop|cancel)\b')
_INTERRUPT = re.compile(r'(?:^|\s+[·•]\s+)esc to interrupt(?=$|\s+[·•]\s+)',re.I)


def interrupt_footer(line):
    """Claude combines the stop hint with mode and navigation controls."""
    line = line.strip()
    return bool(_INTERRUPT.search(line) and
                (line.lower().startswith('esc to interrupt') or
                 re.match(r'^(?:[⏵▶]+ |← for |.*?\(shift\+tab to cycle\))',line,re.I)))


def strip_interrupt(line):
    return _INTERRUPT.sub('',line).lstrip(' ·•') if interrupt_footer(line) else line


@dataclass(frozen=True)
class ThinkingInfo:
    verb: str = ''
    elapsed: str = ''
    tokens: str = ''


def parse_thinking_line(line):
    """If `line` is a live CLI spinner/thinking status row, return ThinkingInfo."""
    line = line.strip()
    m = _THINKING_LINE.match(line)
    if not m:
        return None
    meta = m.group('meta1') or m.group('meta2') or ''
    tok = _TOKENS_RE.search(meta)
    el = _ELAPSED_RE.search(meta)
    tokens = re.sub(r'\s+', ' ', tok[1].strip()) if tok else ''
    elapsed = re.sub(r'\s+', ' ', el[1].strip()) if el else ''
    verb = (m.group('verb') or m.group('verb2') or '').strip().rstrip('.…')
    if line[0]=='*' and not meta and not verb.lower().endswith('ing'):
        return None
    # Ordinary bullets with durations are common in test reports. Require a
    # stronger indication of live activity before hiding a line of output.
    if (line[0] in '*•·●○' and not m.group('verb') and not tok
            and not re.search(r'\b(?:esc(?:ape)?|interrupt|cancel)\b',meta,re.I)
            and not re.match(r'^(?:working|thinking|reasoning|planning|processing|generating)\b',verb,re.I)):
        return None
    return ThinkingInfo(verb=verb,elapsed=elapsed,tokens=tokens)


def infer(screen):
    # Inspect only current bottom controls. Never infer success from inactivity.
    # Box frames vary between CLI versions, so strip them before matching.
    lines = [re.sub(r'^[│┃║|]\s*|\s*[│┃║|]$','',line.strip()).strip().lower()
             for line in screen.splitlines() if line.strip()][-9:]
    menu = approvals.parse(screen)
    if menu:
        # Pickers also offer “Esc to cancel”. They aren't running a task.
        return 'approval' if menu.kind=='approval' else 'unknown'
    # Truncated popups may contain only the first option. Don't revive an
    # earlier question after a new input prompt appears below the choices.
    start = next((i+1 for i in reversed(range(len(lines)))
                  if re.match(r'^[❯›>](?:\s|$)(?!\s*\d+[.)]\s)',lines[i])),0)
    controls = lines[start:]
    if any(re.search(r'^(?:would you like to (?:run|make|proceed)|do you want to (?:allow|proceed|make))', s)
           for s in controls) and any(re.search(r'^(?:[❯›>]\s*)?1\.\s*yes', s) for s in controls):
        return 'approval'
    for i in range(max(0,len(lines)-5),len(lines)):
        hint = _STOP_HINT.match(lines[i])
        if (hint and (hint[1]!='cancel' or i>=start)) or interrupt_footer(lines[i]):
            return 'working'
    raw_tail = [re.sub(r'^[│┃║|]\s*|\s*[│┃║|]$', '', l.strip()).strip()
                for l in screen.splitlines() if l.strip()][-6:]
    if any(parse_thinking_line(s) for s in raw_tail):
        return 'working'
    return 'unknown'
