"""Read local usage and rate-limit data across Claude Code, Codex and Antigravity.

Provider data is read-only. Relay caches numeric Antigravity quota readings locally.
Schema changes or missing files degrade gracefully to partial stats.
"""
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time

from relay.data import chats


@dataclass(frozen=True)
class Meter:
    label: str
    percent: float
    reset_text: str = ''
    severity: str = 'normal'  # normal | warn | crit
    # The window reset after this reading, so the percentage no longer applies.
    stale: bool = False
    reset_at: float = 0

    def percent_labels(self):
        # Avoid implying a reset or exhaustion just because a value rounded.
        if 0 < self.percent < 1:
            return '<1% used', '>99% left'
        if 99 < self.percent < 100:
            return '>99% used', '<1% left'
        used = round(max(0.,min(100.,self.percent)))
        return f'{used}% used', f'{100-used}% left'


@dataclass
class HarnessUsage:
    provider: str
    name: str
    meters: list = field(default_factory=list)
    today_label: str = ''
    week_label: str = ''
    total_label: str = ''
    plan: str = ''
    note: str = ''
    live_tabs: int = 0


def format_count(n):
    if n is None:
        return '—'
    n = float(n)
    if n >= 1_000_000_000:
        return f'{n / 1_000_000_000:.2f}B'
    if n >= 1_000_000:
        return f'{n / 1_000_000:.1f}M'
    if n >= 1_000:
        return f'{n / 1_000:.1f}k'
    return str(int(n))


def format_reset(target_ts, now=None):
    if not target_ts:
        return ''
    now = time.time() if now is None else now
    delta = target_ts - now
    if delta <= 0:
        return 'reset time passed'
    if delta < 3600:
        mins = max(1, int(delta // 60))
        return f'resets in {mins}m'
    if delta < 86400:
        hrs = int(delta // 3600)
        mins = int((delta % 3600) // 60)
        return f'resets in {hrs}h {mins}m' if mins else f'resets in {hrs}h'
    dt = datetime.fromtimestamp(target_ts).astimezone()
    return dt.strftime('resets %a %H:%M')


def _parse_iso(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def _severity(pct):
    if pct >= 90:
        return 'crit'
    if pct >= 75:
        return 'warn'
    return 'normal'


def _meter(label, pct, reset_ts, now):
    """A quota meter. A reading taken before its window reset is marked stale."""
    if reset_ts and reset_ts <= now:
        return Meter(label, pct, 'Reset since this reading', 'normal', True, reset_ts)
    return Meter(label, pct, format_reset(reset_ts, now), _severity(pct), False, reset_ts or 0)


def _window_label(minutes):
    if not minutes:
        return 'Window'
    if minutes <= 360:
        return f'{int(round(minutes / 60))}-hour session'
    if minutes >= 10000:
        return f'{int(round(minutes / 1440))}-day weekly'
    if minutes >= 1440:
        return f'{int(round(minutes / 1440))}-day window'
    return f'{minutes}m window'


def read_claude(home=None, now=None):
    home = home or Path.home()
    now = time.time() if now is None else now
    root = Path(os.getenv('CLAUDE_CONFIG_DIR', home / '.claude'))
    usage = HarnessUsage('claude', 'Claude Code')

    # 1. Rate-limit utilization from ~/.claude.json
    state_file = home / '.claude.json'
    if state_file.is_file():
        try:
            data = json.loads(state_file.read_text(errors='replace'))
            cached = data.get('cachedUsageUtilization') or {}
            util = cached.get('utilization') or {}
            five = util.get('five_hour')
            if isinstance(five, dict):
                val = five.get('utilization_precise')
                if val is None:
                    val = five.get('utilization')
                if val is not None:
                    pct = float(val)
                    usage.meters.append(_meter('5-hour session', pct, _parse_iso(five.get('resets_at')), now))
            seven = util.get('seven_day')
            if isinstance(seven, dict):
                val = seven.get('utilization_precise')
                if val is None:
                    val = seven.get('utilization')
                if val is not None:
                    pct = float(val)
                    usage.meters.append(_meter('7-day window', pct, _parse_iso(seven.get('resets_at')), now))
            extra = util.get('extra_usage')
            if isinstance(extra, dict) and extra.get('is_enabled'):
                used = extra.get('used_credits') or 0
                limit = extra.get('monthly_limit') or 0
                if limit:
                    usage.note = f'Extra usage: ${used / 100:.2f} / ${limit / 100:.2f}'
            fetched = cached.get('fetchedAtMs')
            if fetched and not usage.note:
                age_m = max(0, int((now - fetched / 1000) // 60))
                if age_m < 60:
                    usage.note = f'Limits synced {age_m}m ago' if age_m else 'Limits synced just now'
                elif age_m < 1440:
                    usage.note = f'Limits synced {age_m // 60}h ago'
                else:
                    usage.note = f'Limits synced {age_m // 1440}d ago'
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass

    # 2. Recent session/token activity from JSONL logs (bounded to last 7 days & newest 60 files)
    day_cut = now - 86400
    week_cut = now - 7 * 86400
    today_tok = week_tok = 0
    today_sess = week_sess = 0
    projects_dir = root / 'projects'
    if projects_dir.is_dir():
        try:
            files = []
            for p in projects_dir.glob('*/*.jsonl'):
                if p.is_symlink():
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_mtime >= week_cut:
                    files.append((st.st_mtime, p))
            files.sort(reverse=True)
            for mtime, p in files:
                # Count all active chats. Token samples are bounded for fast opening.
                week_sess += 1
                is_today = mtime >= day_cut
                if is_today:
                    today_sess += 1
                if week_sess>60:
                    continue
                try:
                    for rec in chats.records(p, tail=True, limit=256_000):
                        msg = rec.get('message')
                        if not isinstance(msg, dict):
                            continue
                        u = msg.get('usage')
                        if not isinstance(u, dict):
                            continue
                        tok = (int(u.get('input_tokens') or 0)
                               + int(u.get('output_tokens') or 0)
                               + int(u.get('cache_creation_input_tokens') or 0)
                               + int(u.get('cache_read_input_tokens') or 0))
                        ts = _parse_iso(rec.get('timestamp')) or mtime
                        if ts >= week_cut:
                            week_tok += tok
                        if ts >= day_cut:
                            today_tok += tok
                except OSError:
                    continue
        except OSError:
            pass
    usage.today_label = f'{today_sess} chats · {format_count(today_tok)} tokens' if today_sess or today_tok else 'No activity in 24h'
    usage.week_label = f'{week_sess} chats · {format_count(week_tok)} tokens' if week_sess or week_tok else 'No activity in 7d'

    if week_sess:
        usage.note = ' · '.join(filter(None,(usage.note,'Token estimates from recent log entries')))
    # 3. Lifetime stats cache if available
    stats_file = root / 'stats-cache.json'
    if stats_file.is_file():
        try:
            sc = json.loads(stats_file.read_text(errors='replace'))
            mu = sc.get('modelUsage') or {}
            total = sum(
                int(v.get('inputTokens') or 0) + int(v.get('outputTokens') or 0)
                + int(v.get('cacheReadInputTokens') or 0) + int(v.get('cacheCreationInputTokens') or 0)
                for v in mu.values() if isinstance(v, dict)
            )
            if total:
                usage.total_label = f'{format_count(total)} tokens all time'
        except (OSError, ValueError, TypeError):
            pass
    return usage


def read_codex(home=None, now=None):
    home = home or Path.home()
    now = time.time() if now is None else now
    root = Path(os.getenv('CODEX_HOME', home / '.codex'))
    usage = HarnessUsage('codex', 'Codex')

    # 1. Latest rate_limits from newest rollout JSONL files
    sessions_dir = root / 'sessions'
    if sessions_dir.is_dir():
        try:
            files = []
            for p in sessions_dir.rglob('*.jsonl'):
                if p.is_symlink():
                    continue
                try:
                    files.append((p.stat().st_mtime, p))
                except OSError:
                    continue
            files.sort(reverse=True)
            found_rl = None
            found_ts = None
            for mtime, p in files[:6]:
                try:
                    for rec in reversed(list(chats.records(p, tail=True, limit=256_000))):
                        if rec.get('type') == 'event_msg':
                            pl = rec.get('payload') or {}
                            if pl.get('type') == 'token_count' and isinstance(pl.get('rate_limits'), dict):
                                rl = pl['rate_limits']
                                if isinstance(rl.get('primary'), dict) or isinstance(rl.get('secondary'), dict):
                                    found_rl = rl
                                    found_ts = _parse_iso(rec.get('timestamp')) or mtime
                                    break
                except OSError:
                    continue
                if found_rl:
                    break
            if found_rl:
                if found_rl.get('plan_type'):
                    usage.plan = str(found_rl['plan_type']).capitalize()
                for key in ('primary', 'secondary'):
                    bucket = found_rl.get(key)
                    if isinstance(bucket, dict) and bucket.get('used_percent') is not None:
                        pct = float(bucket['used_percent'])
                        label = _window_label(bucket.get('window_minutes'))
                        usage.meters.append(_meter(label, pct, bucket.get('resets_at'), now))
                if found_ts:
                    age_m = max(0, int((now - found_ts) // 60))
                    usage.note = (f'Limits synced {age_m}m ago' if age_m < 60
                                  else f'Limits synced {age_m // 60}h ago' if age_m < 1440
                                  else f'Limits synced {age_m // 1440}d ago')
        except (OSError,ValueError,TypeError,AttributeError,OverflowError):
            pass

    # 2. Aggregate tokens & chats from state_*.sqlite
    try:
        dbs = sorted(root.glob('state_[0-9]*.sqlite'), key=lambda p: p.stat().st_mtime)
        if dbs:
            with closing(chats.readonly(dbs[-1])) as db:
                usage.note = ' · '.join(filter(None,(usage.note,'Token totals for chats active in each period')))
                day_cut = int(now - 86400)
                week_cut = int(now - 7 * 86400)
                d_cnt, d_tok = db.execute(
                    'select count(*), coalesce(sum(tokens_used),0) from threads where updated_at>=?', (day_cut,)
                ).fetchone()
                w_cnt, w_tok = db.execute(
                    'select count(*), coalesce(sum(tokens_used),0) from threads where updated_at>=?', (week_cut,)
                ).fetchone()
                t_cnt, t_tok = db.execute(
                    'select count(*), coalesce(sum(tokens_used),0) from threads'
                ).fetchone()
                usage.today_label = f'{d_cnt} chats · {format_count(d_tok)} tokens' if d_cnt else 'No activity in 24h'
                usage.week_label = f'{w_cnt} chats · {format_count(w_tok)} tokens' if w_cnt else 'No activity in 7d'
                usage.total_label = f'{t_cnt} chats · {format_count(t_tok)} tokens total' if t_cnt else ''
    except (OSError, sqlite3.Error, ValueError):
        pass
    return usage


# Antigravity shows quota only in its status line, and only with the opt-in
# Usage Indicators setting: a bar glyph, the percentage *remaining* and an
# optional time to reset, such as "▄ 43%(3d)".
_AGY_QUOTA = re.compile(r'([▁▂▃▄▅▆▇█])\s?(\d{1,3})%(?:\((\d+[dhms](?:\s?\d+[hms]){0,2})\))?')
_AGY_MODEL = re.compile(r'(?:gemini|claude|gpt|gemma)(?:[ -](?:\d+(?:\.\d+)?|neon|flash|pro|lite|opus|sonnet|haiku|preview)){1,5}', re.I)
_DURATION = re.compile(r'(\d+)\s?([dhms])')
_AGY_EXHAUSTED = re.compile(r'^E(\d\d)(\d\d) (\d\d):(\d\d):(\d\d)\.\d+ .*?quota reached.*?Resets in ((?:\d+[hms])+)', re.I)
_AGY_ENABLE = ("Turn on Model quota and Quota reset time under Usage Indicators "
               "in Antigravity's /config to see its quota here.")


def _seconds(text):
    units = {'d': 86400, 'h': 3600, 'm': 60, 's': 1}
    return sum(int(n) * units[u] for n, u in _DURATION.findall(text or ''))


def agy_quota(footer, now=None, previous=None):
    """Read an Antigravity status line into a reading, or None.

    Returns remaining percent, seconds to reset (None if not shown), model name
    and the time of the reading."""
    if not footer:
        return None
    found = _AGY_QUOTA.search(footer)
    if not found:
        return None
    remaining = int(found.group(2))
    if remaining>100:
        return None
    reset = _seconds(found.group(3)) if found.group(3) else None
    parts = [p.strip() for p in re.split(r'\s+·\s+', footer)]
    model = next((p for p in parts if _AGY_MODEL.fullmatch(p)), '')
    if previous and (previous['remaining'],previous['reset'],previous['model'])==(remaining,reset,model):
        return previous
    return {'remaining': remaining, 'reset': reset, 'model': model,
            'seen': time.time() if now is None else now}


def _state_file():
    return Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state')) / 'relay' / 'agy-quota.json'


def _remember_agy(reading):
    path = _state_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False) as tmp:
            json.dump(reading,tmp)
        os.replace(tmp.name,path)
    except OSError:
        pass


def _remembered_agy():
    try:
        data = json.loads(_state_file().read_text())
        if (isinstance(data,dict) and type(data.get('remaining')) is int and 0<=data['remaining']<=100
                and isinstance(data.get('seen'),(int,float)) and 0<data['seen']<1e11
                and (data.get('reset') is None or type(data['reset']) is int and 0<=data['reset']<1e9)):
            model = data.get('model')
            return dict(remaining=data['remaining'],seen=data['seen'],reset=data.get('reset'),
                        model=model if isinstance(model,str) and _AGY_MODEL.fullmatch(model) else '')
    except (OSError, ValueError):
        pass
    return None


def _agy_exhausted(root, now):
    """The reset time of a quota error in Antigravity's newest logs, if still ahead."""
    logs = sorted((root / 'log').glob('cli-*.log'))[-3:]
    for path in reversed(logs):
        try:
            date = datetime.strptime(path.name[4:12], '%Y%m%d')
            size = path.stat().st_size
            with path.open('rb') as f:
                f.seek(max(0, size - 512_000))
                lines = f.read().decode(errors='replace').splitlines()
        except (OSError, ValueError):
            continue
        for line in reversed(lines):
            found = _AGY_EXHAUSTED.match(line)
            if not found:
                continue
            month, day, hh, mm, ss = (int(found.group(i)) for i in range(1, 6))
            year = date.year + (1 if month < date.month else 0)
            try:
                at = datetime(year, month, day, hh, mm, ss).timestamp()
            except ValueError:
                return None
            reset = at + _seconds(found.group(6))
            if at<=now<reset:
                return at,reset
    return None


AGY_WINDOWS = {'5h':'5-hour session','weekly':'7-day weekly'}


def agy_account(run=None, timeout=20):
    """Antigravity's own quota report, from `agy usage --json`: no chat and no
    prompt. A list of (label, remaining fraction, reset timestamp or None)."""
    if run is None:
        exe = shutil.which('agy')
        if not exe:
            return None
        def run():
            out = subprocess.run([exe,'--log-file',os.devnull,'usage','--json'],capture_output=True,text=True,
                                 timeout=timeout,stdin=subprocess.DEVNULL,env={**os.environ,'NO_COLOR':'1'})
            return out.stdout if out.returncode==0 else ''
    try:
        data = json.loads(run() or 'null')
        groups = data['command']['data']['groups']
    except (OSError,subprocess.SubprocessError,ValueError,TypeError,KeyError):
        return None
    found = []
    for group in groups if isinstance(groups,list) else ():
        name = re.sub(r'(?i)\s+models?$','',str(group.get('name') or '')).strip() if isinstance(group,dict) else ''
        buckets = [b for b in group.get('buckets') or () if isinstance(b,dict)] if name else []
        for bucket in sorted(buckets,key=lambda b: list(AGY_WINDOWS).index(b.get('window'))
                             if b.get('window') in AGY_WINDOWS else 9):
            left = bucket.get('remaining_fraction')
            if not isinstance(left,(int,float)) or not 0<=left<=1:
                continue
            window = AGY_WINDOWS.get(bucket.get('window'),str(bucket.get('name') or 'Limit'))
            found.append((f'{name} · {window}',float(left),_parse_iso(bucket.get('reset_time'))))
    return found or None


def _account_file():
    return _state_file().with_name('agy-account.json')


def _remember_account(meters, now):
    try:
        path = _account_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False) as tmp:
            json.dump({'seen':now,'meters':meters},tmp)
        os.replace(tmp.name,path)
    except OSError:
        pass


def _remembered_account():
    try:
        data = json.loads(_account_file().read_text())
        meters = [(str(l),float(f),float(r) if r is not None else None) for l,f,r in data['meters']]
        return float(data['seen']),meters
    except (OSError,ValueError,TypeError,KeyError):
        return None


def read_agy(home=None, now=None, readings=(), account=None):
    home = home or Path.home()
    now = time.time() if now is None else now
    root = home / '.gemini/antigravity-cli'
    usage = HarnessUsage('agy', 'Antigravity')
    db_path = root / 'conversation_summaries.db'
    if db_path.is_file():
        try:
            with closing(chats.readonly(db_path)) as db:
                day_cut = now - 86400
                week_cut = now - 7 * 86400
                d_cnt = w_cnt = t_cnt = 0
                d_steps = w_steps = t_steps = 0
                for row in db.execute(
                    'select step_count, last_modified_time from conversation_summaries where nesting_depth=0'
                ):
                    steps = int(row['step_count'] or 0)
                    ts = _parse_iso(row['last_modified_time']) or 0
                    t_cnt += 1
                    t_steps += steps
                    if ts >= week_cut:
                        w_cnt += 1
                        w_steps += steps
                    if ts >= day_cut:
                        d_cnt += 1
                        d_steps += steps
                usage.today_label = f'{d_cnt} chats · {format_count(d_steps)} steps' if d_cnt else 'No activity in 24h'
                usage.week_label = f'{w_cnt} chats · {format_count(w_steps)} steps' if w_cnt else 'No activity in 7d'
                usage.total_label = f'{t_cnt} chats · {format_count(t_steps)} steps total' if t_cnt else ''
                usage.note = 'Lifetime steps for chats active in each period'
        except (OSError, sqlite3.Error, ValueError):
            pass
    else:
        usage.today_label = 'No local history found'

    # Antigravity's own report, when Relay may ask for it: every model group.
    if account is not None:
        meters = account()
        seen = now
        if meters:
            _remember_account(meters,now)
        else:
            kept = _remembered_account()
            seen,meters = kept if kept else (now,None)
        if meters:
            for label,left,reset_ts in meters:
                usage.meters.append(_meter(label,(1-left)*100,reset_ts,now))
            age = int((now-seen)//60)
            source = ('Quota from Antigravity' if age<1 else
                      f'Quota from Antigravity, {age}m ago' if age<60 else
                      f'Quota from Antigravity, {age//60}h ago' if age<1440 else
                      f'Quota from Antigravity, {age//1440}d ago')
            usage.note = ' · '.join(filter(None,(source,usage.note)))
            return usage

    # Observation time belongs to the CLI update, never the Usage button.
    live = max(filter(None,readings),key=lambda r:r['seen'],default=None)
    reading = _remembered_agy()
    if live and (not reading or live['seen']>reading['seen']):
        _remember_agy(live)
        reading = live
    source = ''
    if reading:
        used = 100 - float(reading['remaining'])
        label = f"{reading['model']} quota" if reading.get('model') else 'Model quota'
        reset_ts = reading['seen'] + reading['reset'] if reading.get('reset') is not None else None
        meter = _meter(label, used, reset_ts, now)
        if reset_ts and not meter.stale and reading['reset'] >= 86400:
            # Antigravity rounds a long reset to whole days. Don't imply a clock time.
            meter = Meter(meter.label, meter.percent, f'resets in about {max(1, round((reset_ts - now) / 86400))}d',
                          meter.severity, False, reset_ts)
        usage.meters.append(meter)
        if reading==live and now-reading['seen']<60:
            source = 'Quota from an open Antigravity tab'
        else:
            age_m = max(0, int((now - reading['seen']) // 60))
            ago = (f'{age_m}m ago' if age_m < 60 else f'{age_m // 60}h ago' if age_m < 1440
                   else f'{age_m // 1440}d ago')
            source = f'Quota last seen {ago} in an Antigravity tab'
    exhausted = _agy_exhausted(root, now)
    if exhausted and (not reading or exhausted[0]>reading['seen']):
        usage.meters[:] = [Meter('Model quota', 100., format_reset(exhausted[1], now), 'crit')]
        source = 'Quota reached, from Antigravity’s log'
    if not usage.meters:
        source = _AGY_ENABLE
    # The how-to stands on its own line; a source reads as part of the note.
    usage.note = ('\n' if source == _AGY_ENABLE else ' · ').join(filter(None, (source, usage.note)))
    return usage


def collect(live_sessions=(), home=None, now=None, fetch=True):
    """Collect unified usage across all supported harnesses plus live Relay tabs."""
    items = {}
    readings = {}
    for s in live_sessions:
        brand = getattr(s, 'brand', None)
        if brand and brand.provider in ('claude', 'codex', 'agy'):
            readings.setdefault(brand.provider, []).append(getattr(s,'quota_reading',None))
    for provider,name,read in (('claude','Claude Code',read_claude),('codex','Codex',read_codex),
                               ('agy','Antigravity',read_agy)):
        try:
            # Not fetching: Antigravity's last report stands, so the page shows at once.
            account = (agy_account if fetch else lambda: None) if home is None else None
            card = (read(home, now, readings.get('agy', ()),account)
                    if provider == 'agy' else read(home, now))
        except (OSError,ValueError,TypeError,AttributeError,KeyError,OverflowError,sqlite3.Error):
            card = HarnessUsage(provider,name,note='Local usage data unavailable')
        if not (card.meters or card.note or card.today_label or card.total_label):
            card.note = 'No local usage data found'
        card.live_tabs = len(readings.get(provider, ()))
        items[provider] = card
    return [items['claude'], items['codex'], items['agy']]


NEAR_AT = 95        # percent of a limit used when Relay offers to hand off


def agy_model():
    """The model Antigravity starts with, from its settings."""
    try:
        data = json.loads((Path.home()/'.gemini/antigravity-cli/settings.json').read_text())
        return str(data.get('model') or '')
    except (OSError,ValueError,AttributeError):
        return ''


def limits(provider, agy_fetch=False):
    """The limit meters of one harness, for the handoff offer. Claude Code
    and Codex are read from local files; Antigravity only when asked, since
    its report goes over the network."""
    now = time.time()
    if provider=='claude':
        return read_claude(None, now).meters
    if provider=='codex':
        return read_codex(None, now).meters
    if provider=='agy' and agy_fetch:
        found = agy_account()
        if found:
            _remember_account(found,now)
        return [_meter(label,(1-left)*100,reset,now) for label,left,reset in found] if found else None
    return None


def nearest(meters, model=''):
    """The fullest current limit at or past NEAR_AT, or None. For Antigravity,
    only the group the chat's model is in counts."""
    best = None
    for m in meters or ():
        group = m.label.split(' · ')[0] if ' · ' in m.label else ''
        if group and model and not any(w.lower() in model.lower() for w in re.split(r'\s+and\s+', group)):
            continue
        if not m.stale and m.percent>=NEAR_AT and (best is None or m.percent>best.percent):
            best = m
    return best
