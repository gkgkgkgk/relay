from pathlib import Path
import re
import approvals

ATTENTION = {'approval', 'waiting', 'failed'}
COLORS = {'working': '#86baff', 'approval': '#ffbe77', 'waiting': '#ebd58d',
          'failed': '#ff868c', 'completed': '#75d6ac', 'unknown': '#a79acb',
          'shell': '#819098', 'starting': '#819098'}
AGENTS = {'codex': 'Codex', 'claude': 'Claude Code', 'gemini': 'Gemini',
          'opencode': 'OpenCode', 'aider': 'Aider', 'agy': 'Antigravity'}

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

_THINKING_LINE = re.compile(
    r'^[✻✳✽✶✢·•◦⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏◐◓◑◒◜◝◞◟●○◌◍◎✴✵✷✸✹✺✼✾✿❀❁❂❃❇❈❉❊❋]\s+'
    r'(?:[A-Za-z][A-Za-z0-9\s-]{1,36}(?:…|\.{3})|\S.{0,40}\([^)]*(?:\d+[ms]\b|tokens?|esc|interrupt|cancel|thinking)[^)]*\))',
    re.I,
)


def infer(screen):
    # Inspect only current bottom controls. Never infer success from inactivity.
    # Box frames vary between CLI versions, so strip them before matching.
    lines = [re.sub(r'^[│┃║|]\s*|\s*[│┃║|]$','',line.strip()).strip().lower()
             for line in screen.splitlines() if line.strip()][-9:]
    menu = approvals.parse(screen)
    if menu and menu.kind == 'approval':
        # Any selectable yes/no menu at the bottom is a request for approval.
        return 'approval'
    if any(re.search(r'^(?:would you like to (?:run|make|proceed)|do you want to (?:allow|proceed|make))', s)
           for s in lines) and any(re.search(r'^(?:[❯›>]\s*)?1\.\s*yes', s) for s in lines):
        return 'approval'
    if any(re.search(r'\b(?:esc(?:ape)?|ctrl\+c)\s+(?:to\s+)?(?:interrupt|cancel|stop)\b', s) for s in lines[-5:]):
        return 'working'
    raw_tail = [re.sub(r'^[│┃║|]\s*|\s*[│┃║|]$', '', l.strip()).strip()
                for l in screen.splitlines() if l.strip()][-6:]
    if any(_THINKING_LINE.match(s) for s in raw_tail):
        return 'working'
    return 'unknown'
