"""Read local usage and rate-limit data across Claude Code, Codex and Antigravity.

Strictly read-only and local: no network calls, no provider credentials read.
Schema changes or missing files degrade gracefully to partial stats.
"""
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import time

from relay.data import chats


@dataclass(frozen=True)
class Meter:
    label: str
    percent: float
    reset_text: str = ''
    severity: str = 'normal'  # normal | warn | crit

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
    live_notes: list = field(default_factory=list)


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
                    usage.meters.append(Meter('5-hour session', pct, format_reset(_parse_iso(five.get('resets_at')), now), _severity(pct)))
            seven = util.get('seven_day')
            if isinstance(seven, dict):
                val = seven.get('utilization_precise')
                if val is None:
                    val = seven.get('utilization')
                if val is not None:
                    pct = float(val)
                    usage.meters.append(Meter('7-day window', pct, format_reset(_parse_iso(seven.get('resets_at')), now), _severity(pct)))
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
                usage.total_label = f'{format_count(total)} cached total'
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
                        usage.meters.append(Meter(label, pct, format_reset(bucket.get('resets_at'), now), _severity(pct)))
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


def read_agy(home=None, now=None):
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
    return usage


def collect(live_sessions=(), home=None, now=None):
    """Collect unified usage across all supported harnesses plus live Relay tabs."""
    items = {}
    for provider,name,read in (('claude','Claude Code',read_claude),('codex','Codex',read_codex),
                               ('agy','Antigravity',read_agy)):
        try:
            card = read(home,now)
        except (OSError,ValueError,TypeError,AttributeError,KeyError,OverflowError,sqlite3.Error):
            card = HarnessUsage(provider,name,note='Local usage data unavailable')
        if not (card.meters or card.note or card.today_label or card.total_label):
            card.note = 'No local usage data found'
        items[provider] = card
    for s in live_sessions:
        brand = getattr(s, 'brand', None)
        if not brand or brand.provider not in items:
            continue
        card = items[brand.provider]
        card.live_tabs += 1
        footer = getattr(s, 'last_footer_text', '') or ''
        if footer and footer not in card.live_notes:
            card.live_notes.append(footer)
    return [items['claude'], items['codex'], items['agy']]
