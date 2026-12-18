import json
import os
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from relay.data import insights


def write(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as f:
        for r in records:
            f.write(json.dumps(r)+'\n')


def reply(mid, model='claude-opus-5-5', out=10, text=None, tool=False, at='2026-12-17T10:00:00Z'):
    content = [{'type': 'tool_use', 'id': 't'+mid, 'name': 'Bash'}] if tool else [{'type': 'text', 'text': text or 'ok'}]
    return {'type': 'assistant', 'timestamp': at,
            'message': {'id': mid, 'model': model, 'content': content,
                        'usage': {'input_tokens': 100, 'output_tokens': out,
                                  'cache_creation_input_tokens': 1000, 'cache_read_input_tokens': 10000}}}


def prompt(text, at='2026-12-17T09:59:00Z'):
    return {'type': 'user', 'timestamp': at, 'message': {'role': 'user', 'content': text}}


class PriceTests(unittest.TestCase):
    def test_longer_names_win_and_unknown_models_have_no_price(self):
        self.assertEqual(insights.price('claude-opus-5-5'), (4, 20, .20))
        self.assertEqual(insights.price('claude-opus-5-20261001'), (5, 25, .50))
        self.assertEqual(insights.price('claude-sonnet-4-6'), (3, 15, .30))
        self.assertIsNone(insights.price('gpt-6.3-astra'))
        self.assertIsNone(insights.cost('gpt-6.3-astra', {'input_tokens': 5}))

    def test_cache_writes_cost_more_for_an_hour(self):
        five = insights.cost('claude-opus-5-5', {'cache_creation_input_tokens': 1_000_000})
        hour = insights.cost('claude-opus-5-5', {'cache_creation_input_tokens': 1_000_000,
                                                 'cache_creation': {'ephemeral_1h_input_tokens': 1_000_000}})
        self.assertAlmostEqual(five, 5.0)
        self.assertAlmostEqual(hour, 8.0)


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_reply_written_as_several_records_counts_once(self):
        log = self.root/'a.jsonl'
        write(log, [prompt('fix it'), reply('m1', out=5, tool=True), reply('m1', out=40),
                    {'type': 'user', 'isMeta': True, 'message': {'content': 'meta'}},
                    prompt('<task-notification>done</task-notification>')])
        e = insights.scan(log, 'claude')
        self.assertEqual(e['prompts'], 1)
        self.assertEqual(e['tools'], 1)
        self.assertEqual(e['output'], 40)
        self.assertEqual(e['input'], 100)
        self.assertEqual(e['cache_read'], 10000)
        self.assertAlmostEqual(e['cost'], (100*4+40*20+10000*.2+1000*5)/1e6)
        self.assertEqual(e['days'], {date.fromtimestamp(insights._stamp(prompt('x'))).strftime('%Y-%m-%d'): 1})

    def test_reading_on_adds_only_what_was_appended(self):
        log = self.root/'a.jsonl'
        write(log, [prompt('one'), reply('m1')])
        first = insights.scan(log, 'claude')
        write(log, [prompt('two'), reply('m2')])
        with mock.patch.object(insights, '_claude_record', wraps=insights._claude_record) as seen:
            again = insights.scan(log, 'claude', json.loads(json.dumps(first)))
        self.assertEqual(seen.call_count, 2)
        self.assertEqual(again['prompts'], 2)
        self.assertEqual(again['output'], 20)
        # A half-written last line waits for the rest.
        with log.open('a') as f:
            f.write('{"type": "user"')
        self.assertEqual(insights.scan(log, 'claude', again)['offset'], again['offset'])

    def test_codex_keeps_its_running_total_and_has_no_price(self):
        log = self.root/'r.jsonl'
        user = {'type': 'response_item', 'timestamp': '2026-12-17T10:00:00Z',
                'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'go'}]}}
        context = {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user',
                   'content': [{'type': 'input_text', 'text': '<environment_context>x</environment_context>'}]}}
        def total(i, c, o):
            return {'type': 'event_msg', 'timestamp': '2026-12-17T10:01:00Z',
                    'payload': {'type': 'token_count', 'info': {'total_token_usage':
                                {'input_tokens': i, 'cached_input_tokens': c, 'output_tokens': o}}}}
        write(log, [{'type': 'turn_context', 'payload': {'model': 'gpt-x'}}, context, user,
                    {'type': 'response_item', 'payload': {'type': 'custom_tool_call'}},
                    total(100, 60, 5), total(300, 200, 9)])
        e = insights.scan(log, 'codex')
        self.assertEqual((e['prompts'], e['tools']), (1, 1))
        self.assertEqual((e['input'], e['cache_read'], e['output']), (100, 200, 9))
        self.assertEqual(e['cost'], 0)
        self.assertEqual(e['unpriced'], 309)
        self.assertEqual(e['models'], {'gpt-x': 309})


class CollectTests(unittest.TestCase):
    def test_a_project_adds_up_across_its_chats_and_their_subagents(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, project = Path(tmp)/'home', Path(tmp)/'proj'
            project.mkdir()
            folder = home/'.claude/projects'/re.sub('[^a-zA-Z0-9]', '-', str(project))
            ident = '11111111-2222-3333-4444-555555555555'
            meta = {'cwd': str(project), 'sessionId': ident}
            write(folder/f'{ident}.jsonl', [{**prompt('hello'), **meta}, {**reply('m1'), **meta}])
            write(folder/ident/'subagents'/'agent-a.jsonl', [prompt('sub task'), reply('s1', model='claude-haiku-5-5')])
            env = {'XDG_STATE_HOME': str(Path(tmp)/'state'), 'CLAUDE_CONFIG_DIR': str(home/'.claude'),
                   'CODEX_HOME': str(home/'.codex')}
            with mock.patch.dict(os.environ, env):
                found = insights.collect(project, home=home, store=None)
                self.assertTrue((Path(tmp)/'state/relay/insights.json').is_file())
            [claude] = found.harnesses
            self.assertEqual((claude.chats, claude.prompts), (1, 1))
            self.assertEqual(claude.output, 20)
            self.assertEqual(set(claude.models), {'claude-opus-5-5', 'claude-haiku-5-5'})
            self.assertGreater(claude.cost, 0)
            self.assertEqual(found.active_days, 1)

    def test_the_chart_covers_two_to_eight_weeks(self):
        today = date(2026, 12, 18)
        young = SimpleNamespace(first=0, days={}, commit_days={})
        self.assertEqual(insights.span(young, today), 14)
        old = SimpleNamespace(first=1.0, days={}, commit_days={})
        self.assertEqual(insights.span(old, today), insights.DAYS)
        days = insights.recent_days(young, today=today)
        self.assertEqual(len(days), 14)
        self.assertEqual(days[-1][0], '2026-12-18')


if __name__ == '__main__':
    unittest.main()
