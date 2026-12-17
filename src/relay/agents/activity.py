from pathlib import Path
import re
from relay.agents import approvals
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


_VOICE_END = re.compile(
    r'^[^\w>›❯]*(?:stopped voice chat|voice (?:chat|conversation|call) (?:ended|stopped|disconnected))\b',re.I)
_AGY_CLOCK = re.compile(r'\blive\s+\d+:\d+(?::\d+)?\b',re.I)
_KEY_GAP = r'(?:\s+|\s*[:·–—-]\s*|\]\s*)(?:to\s+)?'
_AGY_KEYS = re.compile(rf'\b(?:f6{_KEY_GAP}(?:un)?mute|esc{_KEY_GAP}hang\s*up)\b',re.I)
_CODEX_KEYS = re.compile(rf'\bf9{_KEY_GAP}(?:un)?mute\b',re.I)


def voice_end(screen):
    return next((line.strip() for line in reversed(screen.splitlines()[-12:])
                 if _VOICE_END.match(line)),None)


def voice_control_row(line):
    return bool(_AGY_CLOCK.search(line) or _AGY_KEYS.search(line) or _CODEX_KEYS.search(line)
                or re.match(r'^(?:voice\s+[●◉○•]|/voice stop\s*$)',line,re.I))


def voice_status(provider,screen):
    """Read live controls, never a past 'conversation started' transcript message."""
    if provider not in VOICE_KEYS:
        return None
    rows = [line.strip().lower() for line in screen.splitlines() if line.strip()][-7:]
    # Use only the area below the last prompt. Some narrow layouts omit it.
    start = next((i+1 for i in reversed(range(len(rows))) if rows[i][0] in '›❯>'),None)
    tail = rows[start:] if start is not None else rows[-2:]
    # A terminal repaint can leave the old controls above the end event.
    last_end = next((i for i in reversed(range(len(tail))) if _VOICE_END.match(tail[i])),-1)
    footer = ' '.join(tail[last_end+1:])
    if provider=='agy':
        if not (_AGY_CLOCK.search(footer) and _AGY_KEYS.search(footer)):
            return None
    elif not ((_CODEX_KEYS.search(footer) or re.search(r'\bvoice\s+[●◉○•].*?/voice stop\b',footer))
              and (start is not None or re.match(r'^voice\b',footer))):
        return None
    if re.search(r'\b(?:muted|unmute)\b',footer):
        return 'Muted'
    for word in ('connecting','speaking','thinking','listening','listen','heard'):
        if re.search(r'\b'+word+r'\b',footer):
            return 'Listening' if word=='listen' else word.capitalize()
    return 'Mic on' if re.search(rf'\bf[69]{_KEY_GAP}mute\b',footer) else 'Live'


@dataclass
class VoiceCall:
    """A native call survives its widgets. Confirm toggles from subsequent PTY frames."""
    state: str | None = None
    pending: str | None = None
    since: float = 0
    deadline: float = 0
    paused: bool = False
    warning: str = ''
    last_end: str | None = None
    last_clock: str | None = None
    stale: str | None = None
    missing: float | None = None
    started_here: bool = False
    controls_visible: bool = False

    @property
    def label(self):
        return self.warning or {'start':'Connecting…','mute':'Muting…','unmute':'Unmuting…',
                                'end':'Ending…'}.get(self.pending,self.state)

    def request(self,action,now,automatic=False):
        self.pending = action
        self.deadline = now+3
        self.warning = ''
        if action=='start':
            self.stale = None
            self.started_here = True
        if action=='end':
            self.started_here = False
        if action=='mute':
            self.paused = automatic

    def observe(self,provider,screen,now,obscured=False):
        live = voice_status(provider,screen)
        ended = voice_end(screen)
        clocks = _AGY_CLOCK.findall(screen.lower()) if provider=='agy' and live else []
        stamp = clocks[-1] if clocks else None
        stopped = ended and ended!=self.last_end
        if stopped and (self.state or self.pending=='end'):
            # AGY prints its stop message *above* the prompt, sometimes
            # retaining a final timer row underneath it for several frames.
            self.stale = stamp or self.last_clock
            live = None
            obscured = False
        elif live and self.stale and stamp==self.stale:
            live = None
        elif live:
            self.stale = None
        if ended or not obscured:
            self.last_end = ended
        # Stale display state can bridge a repaint, microphone permission cannot.
        self.controls_visible = bool(live and not obscured)
        if live:
            self.last_clock = stamp
            if not self.state:
                self.since = now
            self.state = live
            self.missing = None
            if (self.pending=='start' or self.pending=='mute' and live=='Muted'
                    or self.pending=='unmute' and live not in ('Muted','Connecting')):
                self.pending = None
            if ((live=='Muted' and self.warning=='Mute unconfirmed')
                    or (live not in ('Muted','Connecting') and self.warning=='Unmute unconfirmed')
                    or self.warning=='Start unconfirmed'):
                self.warning = ''
            if live!='Muted' and self.pending!='mute' and not self.warning:
                self.paused = False
        elif self.state and not obscured:
            if self.missing is None:
                self.missing = now
            if stopped or self.pending=='end' or now-self.missing>=1:
                if self.pending=='end' and not self.stale:
                    self.stale = self.last_clock
                self.state = self.pending = None
                self.started_here = False
                self.paused = False
                self.warning = ''
        if self.pending and now>=self.deadline:
            if self.pending=='start':
                self.started_here = False
            self.warning = {'mute':'Mute unconfirmed','unmute':'Unmute unconfirmed',
                            'end':'End unconfirmed','start':'Start unconfirmed'}[self.pending]
            self.pending = None
            self.paused = False

    def needs_mute(self):
        return (self.state not in (None,'Muted','Connecting','Live') and not self.pending
                and self.warning!='Mute unconfirmed')

    def needs_resume(self):
        """Only a mute Relay made on a switch is undone, and never retried."""
        return self.state=='Muted' and self.paused and not self.pending and not self.warning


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
