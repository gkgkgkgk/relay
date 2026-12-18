import base64
import json
import tempfile
import unittest
from pathlib import Path

from relay.agents.parsing import SEEN_LINE, mark_seen
from relay.data import seen

# The smallest PNG: one transparent pixel.
PIXEL = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA'
         '60e6kgAAAABJRU5ErkJggg==')


def claude_look(call, path, said):
    return [
        {'type':'assistant','message':{'role':'assistant','content':[
            {'type':'text','text':said},
            {'type':'tool_use','id':call,'name':'Read','input':{'file_path':path}}]}},
        {'type':'user','message':{'role':'user','content':[
            {'type':'tool_result','tool_use_id':call,'content':[
                {'type':'image','source':{'type':'base64','media_type':'image/png','data':PIXEL}}]}]},
         'timestamp':'2026-12-18T20:10:06.000Z'},
    ]


class Reader(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.log = Path(self.dir.name)/'chat.jsonl'
        self.reader = seen.Reader(Path(self.dir.name)/'seen')

    def tearDown(self):
        self.dir.cleanup()

    def write(self, records, mode='a'):
        with self.log.open(mode) as f:
            for r in records:
                f.write(json.dumps(r)+'\n')

    def test_claude_images_come_with_what_was_said_before_them(self):
        self.write([{'type':'user','message':{'role':'user','content':'Check the usage window'}}]
                   +claude_look('toolu_1','/tmp/shots/usage.png','Let me look at the screenshot.'))
        items = self.reader.read(self.log)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual((item['title'], item['source'], item['anchor']),
                         ('usage.png', '/tmp/shots/usage.png', 'Let me look at the screenshot.'))
        self.assertEqual(Path(item['path']).read_bytes(), base64.b64decode(PIXEL))
        self.assertEqual(Path(item['path']).stat().st_mode & 0o777, 0o600)
        self.assertGreater(item['at'], 1.7e9)

    def test_only_what_the_log_gained_is_read(self):
        self.write(claude_look('toolu_1','/tmp/a.png','First look.'))
        first = self.reader.read(self.log)
        self.assertIs(self.reader.read(self.log), first)
        # Half a line: the CLI is still writing it.
        line = json.dumps(claude_look('toolu_2','/tmp/b.png','Second look.')[0])+'\n'
        rest = json.dumps(claude_look('toolu_2','/tmp/b.png','Second look.')[1])+'\n'
        with self.log.open('a') as f:
            f.write(line[:40])
        self.assertIs(self.reader.read(self.log), first)
        with self.log.open('a') as f:
            f.write(line[40:]+rest)
        second = self.reader.read(self.log)
        self.assertIsNot(second, first)
        self.assertEqual([i['title'] for i in first], ['a.png'])
        self.assertEqual([(i['title'], i['anchor']) for i in second], [('a.png','First look.'), ('b.png','Second look.')])
        self.assertEqual(second[0]['next'], 'Second look.')
        self.assertNotIn('next', second[1])
        # What the agent says after looking comes later: a new list, so it's placed again.
        self.write([{'type':'assistant','message':{'role':'assistant','content':[{'type':'text','text':'Both fit.'}]}}])
        third = self.reader.read(self.log)
        self.assertIsNot(third, second)
        self.assertEqual(third[1]['next'], 'Both fit.')
        self.assertNotIn('next', second[1])

    def test_a_pasted_image_and_a_subagent_are_not_the_agent_looking(self):
        self.write([{'type':'user','message':{'role':'user','content':[
                        {'type':'text','text':'what is this?'},
                        {'type':'image','source':{'type':'base64','media_type':'image/png','data':PIXEL}}]}}]
                   +[dict(r, isSidechain=True) for r in claude_look('toolu_9','/tmp/x.png','Sub.')])
        self.assertEqual(self.reader.read(self.log), [])

    def test_codex_images_take_their_paths_from_the_call(self):
        call = ('const r = await Promise.all([tools.view_image({path:"/tmp/live.png"}),'
                'tools.view_image({path:"/tmp/play back.png"})]);')
        url = 'data:image/png;base64,'+PIXEL
        self.write([
            {'type':'response_item','payload':{'type':'message','role':'user','content':[
                {'type':'input_text','text':'<environment_context>…</environment_context>'}]}},
            {'type':'response_item','payload':{'type':'message','role':'assistant','content':[
                {'type':'output_text','text':'I’ll check both camera pages.'}]}},
            {'type':'response_item','payload':{'type':'custom_tool_call','call_id':'call_1','name':'exec','input':call}},
            {'type':'response_item','timestamp':'2026-10-01T02:46:29.470Z','payload':{
                'type':'custom_tool_call_output','call_id':'call_1','output':[
                    {'type':'input_text','text':'Script completed'},
                    {'type':'input_image','image_url':url},{'type':'input_image','image_url':url}]}},
        ])
        items = self.reader.read(self.log)
        self.assertEqual([(i['title'], i['anchor']) for i in items],
                         [('live.png','I’ll check both camera pages.'), ('play back.png','I’ll check both camera pages.')])

    def test_a_screenshot_without_a_file_is_named_for_its_tool(self):
        records = claude_look('toolu_1','/tmp/a.png','Taking a screenshot.')
        records[0]['message']['content'][1] = {'type':'tool_use','id':'toolu_1','name':'mcp__browser__screenshot',
                                               'input':{'tab':3}}
        self.write(records)
        self.assertEqual(self.reader.read(self.log)[0]['title'], 'Screenshot')

    def test_old_images_are_let_go(self):
        for n in range(seen.KEEP+3):
            self.write(claude_look(f'toolu_{n}',f'/tmp/{n}.png',f'Look {n}.'))
        items = self.reader.read(self.log)
        self.assertEqual(len(items), seen.KEEP)
        self.assertEqual(items[0]['title'], '3.png')
        self.assertEqual(len(list((Path(self.dir.name)/'seen').iterdir())), seen.KEEP)

    def test_a_rewritten_log_starts_over(self):
        self.write(claude_look('toolu_1','/tmp/a.png','First look.'))
        path = self.reader.read(self.log)[0]['path']
        self.write([{'type':'user','message':{'role':'user','content':'hi'}}], mode='w')
        self.assertEqual(self.reader.read(self.log), [])
        self.assertFalse(Path(path).exists())


def marks(text):
    return [(n, SEEN_LINE.match(row)[1]) for n, row in enumerate(text.split('\n')) if SEEN_LINE.match(row)]


class Placement(unittest.TestCase):
    CLAUDE = '\n'.join([
        '❯ Take a screenshot of the usage window and check it', '',
        '● Let me look at the screenshot, and at the', '  project page too.', '',
        '  Read 2 files', '',
        '● The Project page renders correctly.', '',
        '● Now the narrow layout.', '',
        '● Bash(python3 shot.py --narrow)', '  ⎿  saved narrow.png', '',
        '● All three fit.',
    ])

    def test_under_the_tool_row_after_what_was_said(self):
        items = [{'anchor':'Let me look at the screenshot, and at the project page too.'}]*2
        items.append({'anchor':'Now the narrow layout.'})
        text = mark_seen(self.CLAUDE, items)
        rows = text.split('\n')
        self.assertEqual(marks(text), [(6, '0,1'), (14, '2')])
        self.assertEqual(rows[5], '  Read 2 files')
        self.assertEqual(rows[13], '  ⎿  saved narrow.png')

    def test_the_prompt_can_be_what_was_said(self):
        screen = '\n'.join(['❯ Take a screenshot of the usage window and check it', '', '  Read 1 file', '',
                            '● It renders correctly.'])
        text = mark_seen(screen, [{'anchor':'Take a screenshot of the **usage** window and check it'}])
        self.assertEqual(marks(text), [(3, '0')])

    def test_nothing_where_what_was_said_is_not_on_screen(self):
        self.assertEqual(mark_seen(self.CLAUDE, [{'anchor':'Something said long ago, scrolled away.'}]), self.CLAUDE)
        self.assertEqual(mark_seen(self.CLAUDE, [{'anchor':None}]), self.CLAUDE)

    def test_the_same_words_twice_go_to_the_newest_first(self):
        screen = '\n'.join(['● Checking it.', '', '  Read 1 file', '', '● Checking it.', '', '  Read 1 file', ''])
        text = mark_seen(screen, [{'anchor':'Checking it.'}, {'anchor':'Fixed the margin.'}, {'anchor':'Checking it.'}])
        self.assertEqual(marks(text), [(3, '0'), (8, '2')])

    def test_between_what_was_said_when_there_is_no_tool_row(self):
        # Earlier turns Relay drew from the log: prose only.
        screen = '\n'.join(['Let me look at the screenshot.', '', 'The Project page renders correctly.', '',
                            'Now the narrow layout.', '', 'All three fit.', ''])
        items = [{'anchor':'Let me look at the screenshot.','next':'The Project page renders correctly.'},
                 {'anchor':'Now the narrow layout.','next':'All three fit.'}]
        self.assertEqual(marks(mark_seen(screen, items)), [(1, '0'), (6, '1')])
        # With the tool row on screen, under it, and never past what was said next.
        items = [{'anchor':'Let me look at the screenshot, and at the project page too.',
                  'next':'The Project page renders correctly.'}]
        self.assertEqual(marks(mark_seen(self.CLAUDE, items)), [(6, '0')])

    def test_next_words_that_start_a_newer_look(self):
        screen = '\n'.join(['Testing with it disabled:', '', 'That override didn’t take. Checking plain GTK:', '',
                            'Plain GTK doesn’t reproduce it.', '', '✻ Compacted conversation', '',
                            'Checking the build.', '', '  Ran 2 commands', '', '✻ Sautéed for 2s', ''])
        items = [{'anchor':'Testing with it disabled:','next':'That override didn’t take. Checking plain GTK:'},
                 {'anchor':'That override didn’t take. Checking plain GTK:','next':'Plain GTK doesn’t reproduce it.'},
                 {'anchor':'Plain GTK doesn’t reproduce it.','next':'Something after the summary, not on screen.'},
                 {'anchor':'Checking the build.'}]
        self.assertEqual(marks(mark_seen(screen, items)), [(1, '0'), (4, '1'), (7, '2'), (14, '3')])

    def test_codex_rows(self):
        screen = '\n'.join(['• I’ll check both camera pages.', '', '• Viewed Image', '  └ /tmp/live.png', '',
                            '• Both pages load.'])
        text = mark_seen(screen, [{'anchor':'I’ll check both camera pages.'}])
        self.assertEqual(marks(text), [(4, '0')])


if __name__ == '__main__':
    unittest.main()
