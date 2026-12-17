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

            with patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(home / '.claude'), 'CODEX_HOME': str(home / '.codex')}):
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
