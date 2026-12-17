"""Antigravity's prompt hints and choice menus both start with a greater-than sign."""
import re

_HINTS = {
    'Auto mode: edits & safe commands auto-approved',
    'Plan mode: research & plan only',
    'Accept-edits mode: file edits auto-approved',
}
_NAVIGATION = re.compile(r'↑/↓\s+navigate\s*·\s*enter\s+(?:select|confirm)\b',re.I)


def is_placeholder(line,cursor):
    """Only an exact mode hint at the real input caret counts as an empty draft."""
    if cursor is None or cursor[0]!=2 or cursor[1].strip()!=line or not line.startswith('> '):
        return False
    hint = line[2:]
    suffix = ' (shift+tab to cycle)'
    if hint.removesuffix(suffix) in _HINTS:
        return True
    # Narrow terminals shorten the hint to the available grid width.
    if hint.endswith('...'):
        prefix = hint[:-3]
        return ': ' in prefix and any((mode+suffix).startswith(prefix) for mode in _HINTS)
    return False


def needs_terminal(screen):
    """Keep AGY login, trust and keyboard selection in the actual CLI."""
    lines = [s.strip() for s in screen.splitlines() if s.strip()][-12:]
    if not any(s.startswith('> ') for s in lines):
        return False
    if any(_NAVIGATION.match(s) for s in lines[-3:]):
        return True
    return any(s in ('Select login method:', 'Do you trust the contents of this project?')
               for s in lines) and not any(s.startswith('? for shortcuts') for s in lines[-2:])
