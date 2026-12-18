import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from relay.data import chats
from relay.data import usage


class UsageAndResumeTest(unittest.TestCase):
    def test_meter_reports_both_directions(self):
        for pct,used,left in [(0,'0%','100%'),(.3,'<1%','>99%'),(32.8,'33%','67%'),
                              (99.8,'>99%','<1%'),(100,'100%','0%')]:
            self.assertEqual(usage.Meter('session',pct).percent_labels(),
                             (used+' used',left+' left'))

    def test_usage_collects_all_harnesses(self):
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # Claude rate limits + project log
            (home / '.claude.json').write_text(json.dumps({
                'cachedUsageUtilization': {
                    'fetchedAtMs': int((now - 120) * 1000),
                    'utilization': {
                        'five_hour': {'utilization_precise': 42.5, 'resets_at': '2027-01-15T12:00:00+00:00'},
                        'seven_day': {'utilization_precise': 81.0, 'resets_at': '2027-01-20T12:00:00+00:00'},
                    },
                }
            }))
            cdir = home / '.claude/projects/-tmp-app'
            cdir.mkdir(parents=True)
            clog = cdir / '11111111-1111-4111-8111-111111111111.jsonl'
            clog.write_text(json.dumps({'message': {'usage': {'input_tokens': 1200, 'output_tokens': 300}}}) + '\n')
            os.utime(clog, (now - 60, now - 60))

            # Codex state db + rollouts (newest has null premium bucket; older has real codex rate limits)
            codex_sess = home / '.codex/sessions/2026'
            codex_sess.mkdir(parents=True)
            old_r = codex_sess / 'rollout-1.jsonl'
            old_r.write_text(json.dumps({
                'type': 'event_msg',
                'payload': {
                    'type': 'token_count',
                    'rate_limits': {
                        'limit_id': 'codex',
                        'plan_type': 'plus',
                        'primary': {'used_percent': 92.0, 'window_minutes': 300, 'resets_at': now + 3600},
                        'secondary': {'used_percent': 15.0, 'window_minutes': 10080, 'resets_at': now + 86400 * 3},
                    },
                },
            }) + '\n')
            os.utime(old_r, (now - 300, now - 300))
            new_r = codex_sess / 'rollout-2.jsonl'
            new_r.write_text(json.dumps({
                'type': 'event_msg',
                'payload': {'type': 'token_count', 'rate_limits': {'limit_id': 'premium', 'primary': None, 'secondary': None}},
            }) + '\n')
            os.utime(new_r, (now - 60, now - 60))
            db = sqlite3.connect(home / '.codex/state_5.sqlite')
            db.execute('create table threads (id text, updated_at int, tokens_used int)')
            db.execute('insert into threads values (?, ?, ?)', ('t1', int(now - 600), 25000))
            db.commit()
            db.close()

            # AGY summaries db
            agy_dir = home / '.gemini/antigravity-cli'
            agy_dir.mkdir(parents=True)
            adb = sqlite3.connect(agy_dir / 'conversation_summaries.db')
            adb.execute('create table conversation_summaries (step_count int, last_modified_time text, nesting_depth int)')
            adb.execute('insert into conversation_summaries values (42, ?, 0)', ('2027-01-15T07:55:00+00:00',))
            adb.commit()
            adb.close()

            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(home / '.claude'), 'CODEX_HOME': str(home / '.codex'),
                                         'XDG_STATE_HOME': str(home / 'state')}):
                items = usage.collect(home=home, now=now)
            by_p = {i.provider: i for i in items}
            self.assertEqual(len(by_p['claude'].meters), 2)
            self.assertEqual(by_p['claude'].meters[1].severity, 'warn')
            self.assertIn('1.5k tokens', by_p['claude'].today_label)
            self.assertEqual(by_p['codex'].plan, 'Plus')
            self.assertEqual(len(by_p['codex'].meters), 2)
            self.assertEqual(by_p['codex'].meters[0].severity, 'crit')
            self.assertIn('25.0k tokens', by_p['codex'].today_label)
            self.assertIn('42 steps', by_p['agy'].total_label)
            # Without its opt-in status line indicator, Antigravity has no quota to show.
            self.assertEqual(by_p['agy'].meters, [])
            self.assertIn('Usage Indicators', by_p['agy'].note)

    def test_stale_reading_after_its_reset(self):
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / '.claude.json').write_text(json.dumps({'cachedUsageUtilization': {'utilization': {
                'five_hour': {'utilization': 29.3, 'resets_at': '2020-01-01T00:00:00+00:00'}}}}))
            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(home / '.claude')}):
                meter = usage.read_claude(home, now).meters[0]
            self.assertTrue(meter.stale)
            self.assertEqual(meter.reset_text, 'Reset since this reading')

    def test_antigravity_status_line_quota(self):
        # Antigravity 1.5.29 with usageIndicators ["context","quota","reset"].
        footer = '? for shortcuts   ·   auto · Gemini 4 Neon · medium · ▄ 43%(3d)'
        reading = usage.agy_quota(footer, now=100.)
        self.assertEqual(reading, {'remaining': 43, 'reset': 3 * 86400, 'model': 'Gemini 4 Neon', 'seen': 100.})
        self.assertEqual(usage.agy_quota('auto · Gemini 4 Neon · medium · █ 100%')['reset'], None)
        self.assertEqual(usage.agy_quota('auto · Gemini 4 Neon · medium · ▁ 5%(2h30m)')['reset'], 9000)
        for plain in ('auto · Gemini 4 Neon · medium', 'ctx 20% used', ''):
            self.assertIsNone(usage.agy_quota(plain))

    def test_antigravity_quota_from_a_tab_is_remembered(self):
        now = 1_800_000_000.0
        class Tab:
            brand = type('Brand', (), {'provider': 'agy'})()
            quota_reading = usage.agy_quota('auto · Gemini 4 Neon · medium · ▄ 43%(3d)',now)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with patch.dict(os.environ, {'XDG_STATE_HOME': str(home / 'state')}):
                agy = usage.collect([Tab()], home=home, now=now)[2]
                self.assertEqual(agy.live_tabs, 1)
                meter, = agy.meters
                self.assertEqual((meter.label, meter.percent, meter.stale), ('Gemini 4 Neon quota', 57., False))
                self.assertEqual(meter.percent_labels(), ('57% used', '43% left'))
                self.assertEqual(meter.reset_text, 'resets in about 3d')
                self.assertIn('open Antigravity tab', agy.note)
                # With the tab closed, the last reading stays, labelled by age.
                later = usage.collect(home=home, now=now + 7200)[2]
                self.assertEqual(later.meters[0].percent, 57.)
                self.assertIn('last seen 2h ago', later.note)
                # Once its window resets, the reading no longer applies.
                gone = usage.collect(home=home, now=now + 4 * 86400)[2]
                self.assertTrue(gone.meters[0].stale)
                still_open = usage.collect([Tab()],home=home,now=now+4*86400)[2]
                self.assertTrue(still_open.meters[0].stale)
                newer = Tab()
                newer.quota_reading = usage.agy_quota('Gemini private text · ▄ 32%(3d)',now+60)
                latest = usage.collect([Tab(),newer],home=home,now=now+120)[2]
                self.assertEqual(latest.meters[0].percent,68.)
                self.assertNotIn('private text',usage._state_file().read_text())
                self.assertEqual(usage.agy_quota('▄ 32%(3d)',now+180,newer.quota_reading)['seen'],now+60)

    def test_antigravity_quota_error_in_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            log = home / '.gemini/antigravity-cli/log'
            log.mkdir(parents=True)
            (log / 'cli-20261214_121044.log').write_text(
                'I1214 12:10:44.900633     420 server_oauth.go:221] applyAuthResult: authMethod=consumer\n'
                'E1214 15:19:11.262227  156167 errorreport.go:282] agent executor error: transport error '
                '(ResourceExhausted, HTTP 429): Individual quota reached. Please upgrade your subscription '
                'to increase your limits. Resets in 1h4m22s.: RESOURCE_EXHAUSTED (code 429)\n')
            at = usage.datetime(2026, 12, 14, 15, 19, 11).timestamp()
            with patch.dict(os.environ, {'XDG_STATE_HOME': str(home / 'state')}):
                agy = usage.read_agy(home, at + 60)
                self.assertEqual(agy.meters[0].percent, 100.)
                self.assertEqual(agy.meters[0].severity, 'crit')
                self.assertEqual(agy.meters[0].reset_text, 'resets in 1h 3m')
                self.assertIn('Quota reached', agy.note)
                # After the reset there is nothing current to show.
                self.assertEqual(usage.read_agy(home, at + 3 * 3600).meters, [])
                old = usage.agy_quota('▄ 43%(3d)',at-60)
                self.assertEqual(usage.read_agy(home,at+60,[old]).meters[0].percent,100.)
                new = usage.agy_quota('▄ 30%(1h)',at+30)
                self.assertEqual(usage.read_agy(home,at+60,[new]).meters[0].percent,70.)

    def test_antigravity_quota_from_its_own_report(self):
        report = {'command':{'data':{'groups':[
            {'name':'Gemini Models','buckets':[
                {'window':'weekly','remaining_fraction':0.25,'reset_time':'2030-01-08T00:00:00Z'},
                {'window':'5h','remaining_fraction':0.9,'reset_time':'2030-01-01T05:00:00Z'}]},
            {'name':'Claude and GPT models','buckets':[{'window':'5h','remaining_fraction':1},
                                                       {'window':'weekly','remaining_fraction':'bad'}]}]}}}
        self.assertEqual(usage.agy_account(lambda: json.dumps(report)),
                         [('Gemini · 5-hour session',.9,usage._parse_iso('2030-01-01T05:00:00Z')),
                          ('Gemini · 7-day weekly',.25,usage._parse_iso('2030-01-08T00:00:00Z')),
                          ('Claude and GPT · 5-hour session',1.,None)])
        for broken in ('', 'not json', '{"command":{}}', '{"command":{"data":{"groups":[]}}}'):
            self.assertIsNone(usage.agy_account(lambda b=broken: b))
        now = usage._parse_iso('2030-01-01T00:00:00Z')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'XDG_STATE_HOME':tmp}):
            home = Path(tmp)
            agy = usage.read_agy(home,now,(),lambda: usage.agy_account(lambda: json.dumps(report)))
            self.assertEqual([round(m.percent) for m in agy.meters],[10,75,0])
            self.assertTrue(agy.note.startswith('Quota from Antigravity'))
            # Offline later: the last report stands, with its age.
            later = usage.read_agy(home,now+6*3600,(),lambda: None)
            self.assertEqual([round(m.percent) for m in later.meters],[10,75,0])
            self.assertTrue(later.meters[0].stale)
            self.assertIn('6h ago',later.note)

    def test_the_handoff_offer_picks_the_fullest_current_limit(self):
        M = usage.Meter
        meters = [M('5-hour session',96.,'',reset_at=10),M('7-day weekly',97.5,'',reset_at=20),
                  M('Old window',99.,'',stale=True)]
        self.assertEqual(usage.nearest(meters).label,'7-day weekly')
        self.assertIsNone(usage.nearest([M('5-hour session',94.9)]))
        agy = [M('Gemini · 5-hour session',98.),M('Claude and GPT · 5-hour session',10.)]
        self.assertEqual(usage.nearest(agy,'Gemini 4 Neon (Medium)').label,'Gemini · 5-hour session')
        self.assertIsNone(usage.nearest(agy,'Claude Opus 5.5'))
        self.assertEqual(usage.nearest(agy).percent,98.)

    def test_resume_picker_args_all_harnesses(self):
        self.assertTrue(chats.picker_args('claude', ['--resume']))
        self.assertTrue(chats.picker_args('claude', ['-r']))
        self.assertFalse(chats.picker_args('claude', ['--resume', '11111111-1111-4111-8111-111111111111']))
        self.assertTrue(chats.picker_args('codex', ['resume']))
        self.assertFalse(chats.picker_args('codex', ['resume', '--last']))
        self.assertTrue(chats.picker_args('agy', ['--conversation']))
        self.assertTrue(chats.picker_args('agy', ['--resume']))
        self.assertTrue(chats.picker_args('agy', ['-r']))


if __name__ == '__main__':
    unittest.main()
