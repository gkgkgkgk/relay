"""What agents have done in one project, read from every harness's own logs
and from git. Read only. A small cache keeps the totals of each log and how
far it was read, so reopening reads only what was added since."""
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import time

from relay.data import chats

# Anthropic's API prices in dollars per million tokens: input, output, cache
# read. Writing to the cache costs 1.25 times input for five minutes, twice
# input for an hour. Longer names first, so claude-opus-5-5 is not taken for
# claude-opus-5. A model not listed has no estimate rather than a wrong one.
PRICES = (
    ('claude-fable-5-2', 8, 40, .20), ('claude-mythos-5-2', 8, 40, .20),
    ('claude-fable-5-1', 10, 50, .25), ('claude-mythos-5-1', 10, 50, .25),
    ('claude-fable-5', 10, 50, 1), ('claude-mythos-5', 10, 50, 1),
    ('claude-opus-5-5', 4, 20, .20), ('claude-opus-5', 5, 25, .50),
    ('claude-opus-4-8', 5, 25, .50), ('claude-opus-4-7', 5, 25, .50),
    ('claude-opus-4-6', 5, 25, .50), ('claude-opus-4-5', 5, 25, .50),
    ('claude-opus-4', 15, 75, 1.50), ('claude-3-opus', 15, 75, 1.50),
    ('claude-sonnet-5-5', 2, 10, .10), ('claude-sonnet-5', 2, 10, .20),
    ('claude-sonnet-4', 3, 15, .30), ('claude-3-7-sonnet', 3, 15, .30), ('claude-3-5-sonnet', 3, 15, .30),
    ('claude-haiku-5-5', .10, .50, .01), ('claude-haiku-4-5', 1, 5, .10), ('claude-3-5-haiku', .80, 4, .08),
)
VERSION = 1
DAYS = 56


def price(model):
    model = (model or '').lower()
    return next((p[1:] for p in PRICES if model.startswith(p[0])), None)


def cost(model, usage):
    """Dollars for one Claude reply at API prices, or None for an unknown model."""
    p = price(model)
    if p is None:
        return None
    rate_in, rate_out, rate_read = p
    made = usage.get('cache_creation') if isinstance(usage.get('cache_creation'), dict) else {}
    hour = int(made.get('ephemeral_1h_input_tokens') or 0)
    write = int(usage.get('cache_creation_input_tokens') or 0)
    return (int(usage.get('input_tokens') or 0)*rate_in + int(usage.get('output_tokens') or 0)*rate_out
            + int(usage.get('cache_read_input_tokens') or 0)*rate_read
            + max(0, write-hour)*rate_in*1.25 + hour*rate_in*2)/1e6


def _cache_file():
    return Path(os.environ.get('XDG_STATE_HOME', Path.home()/'.local/state'))/'relay'/'insights.json'


def _load_cache():
    try:
        data = json.loads(_cache_file().read_text())
        return data['logs'] if data.get('version') == VERSION else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _save_cache(logs):
    path = _cache_file()
    logs = {k: v for k, v in logs.items() if Path(k).exists()}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'version': VERSION, 'logs': logs}))
        tmp.replace(path)
    except OSError:
        pass


def _blank():
    return {'offset': 0, 'prompts': 0, 'tools': 0, 'input': 0, 'output': 0, 'cache_write': 0,
            'cache_read': 0, 'cost': 0.0, 'unpriced': 0, 'days': {}, 'first': 0, 'last': 0,
            'models': {}, 'last_id': '', 'last_usage': {}, 'model': '', 'total': {}}


def _stamp(record):
    text = record.get('timestamp')
    if not isinstance(text, str):
        return 0
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0


def _when(entry, at, prompt=False):
    if not at:
        return
    entry['first'] = min(entry['first'] or at, at)
    entry['last'] = max(entry['last'], at)
    if prompt:
        day = datetime.fromtimestamp(at).strftime('%Y-%m-%d')
        entry['days'][day] = entry['days'].get(day, 0)+1


def _usage_tokens(u):
    return {k: int(u.get(k) or 0) for k in ('input_tokens', 'output_tokens',
                                            'cache_creation_input_tokens', 'cache_read_input_tokens')}


def _claude_record(entry, r, prompts):
    at = _stamp(r)
    if r.get('type') == 'assistant' and isinstance(msg := r.get('message'), dict):
        for block in msg.get('content') or ():
            if isinstance(block, dict) and block.get('type') == 'tool_use':
                entry['tools'] += 1
        u = msg.get('usage')
        model = msg.get('model') or ''
        if not isinstance(u, dict) or model.startswith('<'):
            return
        # One reply is written as several records, one per block, each with
        # the reply's usage so far: count the reply once, at its largest.
        now = _usage_tokens(u)
        before = entry['last_usage'] if msg.get('id') and msg.get('id') == entry['last_id'] else {}
        delta = {k: max(0, now[k]-before.get(k, 0)) for k in now}
        if before and not any(delta.values()):
            return
        entry['last_id'], entry['last_usage'] = msg.get('id') or '', now
        entry['input'] += delta['input_tokens']
        entry['output'] += delta['output_tokens']
        entry['cache_write'] += delta['cache_creation_input_tokens']
        entry['cache_read'] += delta['cache_read_input_tokens']
        spent = cost(model, {**delta, 'cache_creation': u.get('cache_creation') if not before else {}})
        tokens = sum(delta.values())
        if spent is None:
            entry['unpriced'] += tokens
        else:
            entry['cost'] += spent
        entry['models'][model] = entry['models'].get(model, 0)+tokens
        _when(entry, at)
    elif prompts and r.get('type') == 'user' and not r.get('isCompactSummary'):
        item = chats.message(r)
        if item and item[0] == 'user' and not item[1].startswith('<task-notification>'):
            entry['prompts'] += 1
            _when(entry, at, True)


def _codex_record(entry, r):
    at = _stamp(r)
    kind = r.get('type')
    data = r.get('payload') if isinstance(r.get('payload'), dict) else {}
    if kind == 'turn_context' and data.get('model'):
        entry['model'] = data['model']
    elif kind == 'event_msg' and data.get('type') == 'token_count':
        total = (data.get('info') or {}).get('total_token_usage')
        if isinstance(total, dict):
            # A running total for the whole chat: the latest one is all of it.
            entry['total'] = {k: int(total.get(k) or 0) for k in
                              ('input_tokens', 'cached_input_tokens', 'output_tokens')}
            _when(entry, at)
    elif kind == 'response_item' and data.get('type') == 'message' and data.get('role') == 'user':
        # Codex writes its own context as user messages too: message() leaves those out.
        if (item := chats.message(r)) and item[0] == 'user':
            entry['prompts'] += 1
            _when(entry, at, True)
    elif kind == 'response_item' and data.get('type') in ('function_call', 'custom_tool_call', 'local_shell_call'):
        entry['tools'] += 1


def scan(log, provider, cached=None, prompts=True):
    """The totals of one log, read on from where the cached totals stopped."""
    try:
        st = log.stat()
    except OSError:
        return cached
    entry = cached if cached and cached.get('offset', 0) <= st.st_size and \
        cached.get('provider') == provider else {**_blank(), 'provider': provider}
    if entry['offset'] == st.st_size:
        return entry
    try:
        with log.open('rb') as f:
            f.seek(entry['offset'])
            data = f.read()
    except (OSError, MemoryError):
        return entry
    end = data.rfind(b'\n')
    if end < 0:
        return entry
    for line in data[:end].split(b'\n'):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        if provider == 'claude':
            _claude_record(entry, r, prompts)
        else:
            _codex_record(entry, r)
    entry['offset'] += end+1
    if provider == 'codex':
        t = entry['total']
        entry['input'] = max(0, t.get('input_tokens', 0)-t.get('cached_input_tokens', 0))
        entry['cache_read'] = t.get('cached_input_tokens', 0)
        entry['output'] = t.get('output_tokens', 0)
        entry['unpriced'] = entry['input']+entry['cache_read']+entry['output']
        if entry['model']:
            entry['models'] = {entry['model']: entry['unpriced']}
    return entry


def agy_prompts(ids, root):
    """Prompts per Antigravity chat, from its search index of user steps."""
    path = root/'conversation_summaries.db'
    out = Counter()
    if not ids or not path.is_file():
        return out
    from contextlib import closing
    try:
        with closing(chats.readonly(path)) as db:
            marks = ','.join('?'*len(ids))
            for cid, steps in db.execute('select conversation_id,user_step_byte_offsets from conversations_fts '
                                         f'where chunk_index>=0 and conversation_id in ({marks})', list(ids)):
                try:
                    out[cid] += len(json.loads(steps or '[]'))
                except (ValueError, TypeError):
                    continue
    except sqlite3.Error:
        pass
    return out


@dataclass
class Harness:
    provider: str
    name: str
    chats: int = 0
    prompts: int = 0
    tools: int = 0
    input: int = 0
    output: int = 0
    cache_write: int = 0
    cache_read: int = 0
    cost: float = 0.0
    unpriced: int = 0
    first: float = 0
    last: float = 0
    models: Counter = field(default_factory=Counter)

    @property
    def tokens(self):
        return self.input+self.output+self.cache_write+self.cache_read


@dataclass
class Commit:
    sha: str
    at: float
    subject: str


@dataclass
class Insights:
    project: Path
    harnesses: list = field(default_factory=list)
    days: dict = field(default_factory=dict)        # 'YYYY-MM-DD' -> {provider: prompts}
    commit_days: Counter = field(default_factory=Counter)
    commits: int = 0
    first_commit: float = 0
    recent: list = field(default_factory=list)
    files: list = field(default_factory=list)       # (path, commits that touched it)
    added: int = 0
    removed: int = 0
    uncommitted: int = 0
    branch: str = ''
    tracks: list = field(default_factory=list)
    decisions: list = field(default_factory=list)   # (Entry, Track)
    chats: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    def total(self, name):
        return sum(getattr(h, name) for h in self.harnesses)

    @property
    def first(self):
        return min([h.first for h in self.harnesses if h.first]+([self.first_commit] if self.first_commit else []),
                   default=0)

    @property
    def active_days(self):
        return len([d for d, v in self.days.items() if sum(v.values())])


def _git(project, *args, timeout=4):
    from relay.data import tracks
    return tracks.git(project, *args, timeout=timeout)


def read_git(found):
    project = found.project
    if _git(project, 'rev-parse', '--git-dir') is None:
        return
    found.branch = (_git(project, 'branch', '--show-current') or '').strip()
    stamps = (_git(project, 'log', '--format=%at') or '').split()
    found.commits = len(stamps)
    for s in stamps:
        try:
            at = int(s)
        except ValueError:
            continue
        found.first_commit = min(found.first_commit or at, at)
        found.commit_days[datetime.fromtimestamp(at).strftime('%Y-%m-%d')] += 1
    for line in (_git(project, 'log', '-n', '8', '--format=%h%x09%at%x09%s') or '').splitlines():
        sha, _, rest = line.partition('\t')
        at, _, subject = rest.partition('\t')
        try:
            found.recent.append(Commit(sha, int(at), subject))
        except ValueError:
            continue
    touched = Counter()
    for line in (_git(project, 'log', '-n', '400', '--numstat', '--format=') or '').splitlines():
        parts = line.split('\t')
        if len(parts) != 3:
            continue
        touched[parts[2]] += 1
        if parts[0].isdigit():
            found.added += int(parts[0])
        if parts[1].isdigit():
            found.removed += int(parts[1])
    found.files = [(p, n) for p, n in touched.most_common(40) if (project/p).exists()][:8]
    status = _git(project, 'status', '--porcelain')
    found.uncommitted = len((status or '').splitlines())


def read_tracks(found, store):
    if store is None:
        return
    try:
        every = store.all(found.project, settled=True)
    except (sqlite3.Error, OSError):
        return
    found.tracks = every
    decisions = [(e, t) for t in every for e in t.entries if e.kind == 'decision' and e.open]
    found.decisions = sorted(decisions, key=lambda d: d[0].at, reverse=True)[:6]


def collect(project, home=None, store=None, now=None):
    project = Path(project).resolve()
    home = home or Path.home()
    now = time.time() if now is None else now
    found = Insights(project)
    listed, found.errors = chats.history(project, home)
    found.chats = listed
    logs = _load_cache()
    by = {p: Harness(p, n) for p, n in chats.PROVIDERS.items()}
    days = {}

    def add(h, entry, count_chat=True):
        for k in ('prompts', 'tools', 'input', 'output', 'cache_write', 'cache_read', 'cost', 'unpriced'):
            setattr(h, k, getattr(h, k)+entry[k])
        h.models.update(entry['models'])
        if entry['first']:
            h.first = min(h.first or entry['first'], entry['first'])
        h.last = max(h.last, entry['last'])
        for day, n in entry['days'].items():
            days.setdefault(day, Counter())[h.provider] += n

    agy_counts = agy_prompts([c.id for c in listed if c.provider == 'agy'], home/'.gemini/antigravity-cli')
    for chat in listed:
        h = by[chat.provider]
        h.chats += 1
        if chat.provider == 'agy':
            # Antigravity keeps no per-prompt times: its prompts are dated by
            # the chat's last activity.
            n = agy_counts.get(chat.id, 0)
            h.prompts += n
            h.first = min(h.first or chat.updated, chat.updated)
            h.last = max(h.last, chat.updated)
            if n:
                days.setdefault(datetime.fromtimestamp(chat.updated).strftime('%Y-%m-%d'), Counter())['agy'] += n
            continue
        if not chat.log:
            continue
        key = str(chat.log)
        entry = scan(chat.log, chat.provider, logs.get(key))
        if entry is None:
            continue
        logs[key] = entry
        add(h, entry)
        if chat.provider == 'claude':
            # Subagents a chat started keep their own logs beside it: their
            # tokens are the chat's, their prompts are not yours.
            for sub in sorted((chat.log.parent/chat.log.stem/'subagents').glob('*.jsonl')):
                if sub.is_symlink():
                    continue
                part = scan(sub, 'claude', logs.get(str(sub)), prompts=False)
                if part is not None:
                    logs[str(sub)] = part
                    add(h, part)
    _save_cache(logs)
    found.harnesses = [h for h in by.values() if h.chats]
    found.days = days
    read_git(found)
    read_tracks(found, store)
    return found


def span(found, today=None):
    """How many days to chart: back to the first work, two weeks at least and eight at most."""
    today = today or datetime.now().date()
    first = found.first
    age = (today-datetime.fromtimestamp(first).date()).days+1 if first else 0
    return max(14, min(DAYS, age))


def recent_days(found, count=None, today=None):
    """The last count days, oldest first: (date, {provider: prompts}, commits)."""
    today = today or datetime.now().date()
    count = count or span(found, today)
    out = []
    for back in range(count-1, -1, -1):
        day = (today-timedelta(days=back)).strftime('%Y-%m-%d')
        out.append((day, dict(found.days.get(day, {})), found.commit_days.get(day, 0)))
    return out


def money(dollars):
    if dollars >= 1000:
        return f'${dollars/1000:.1f}k'
    if dollars >= 100:
        return f'${dollars:.0f}'
    return f'${dollars:.2f}'


def since(at, now=None):
    """When something began, as a short date."""
    if not at:
        return ''
    when = datetime.fromtimestamp(at)
    now = datetime.fromtimestamp(now or time.time())
    return when.strftime('%b %-d' if when.year == now.year else '%b %-d, %Y')
