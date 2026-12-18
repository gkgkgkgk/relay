"""Questions sent as messages while the normal composer stays visible."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace as NS

from relay.agents import approvals, parsing
from relay.data import chats, questions

TITLE = 'How does this question look in Relay after the relaunch?'
OPTIONS = ['The card and all buttons are visible','The card is cut off','I see raw terminal text']
KEY = ('codex','thread-1')


def event(**changes):
    item = dict(type='AgentMessage',id='call_1',delivery='async',
                questions=[dict(title=TITLE,options=OPTIONS)])
    item.update(changes)
    return json.dumps(dict(type='event_msg',payload=dict(type='item_completed',thread_id=KEY[1],item=item)))+'\n'


class Questions(unittest.TestCase):
    def test_actual_async_delivery_has_no_terminal_menu(self):
        self.assertIsNone(approvals.parse('Previous reply\n› '))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'session.jsonl'
            path.write_text(event())
            reader = questions.CodexEvents()
            with patch.object(chats,'live_key',return_value=KEY), patch.object(chats,'codex',
                    return_value=[NS(id=KEY[1],log=path)]):
                q = reader.read(11,Path(tmp))
                self.assertEqual(q.questions,((TITLE,tuple(OPTIONS)),))
                with path.open('a') as f:
                    f.write('{"type":"event_msg","payload":{"type":"token_count"}}\n')
                    f.write(event(id='second')[:-4])
                self.assertEqual(reader.read(11,Path(tmp)),q)
                with path.open('a') as f:
                    f.write(event(id='second')[-4:])
                self.assertNotEqual(reader.read(11,Path(tmp)),q)
                with path.open('a') as f:
                    f.write('{"type":"event_msg","payload":{"type":"item_completed","item":{"type":"UserMessage"}}}\n')
                self.assertIsNone(reader.read(11,Path(tmp)))

    def test_only_live_turn_holds_activity_across_background_waits(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'session.jsonl'
            reader = questions.CodexEvents()
            def write(kind,turn,age=0):
                with path.open('a') as f:
                    f.write(json.dumps(dict(type='event_msg',payload=dict(type=kind,turn_id=turn,
                                       started_at=reader.since-age)))+'\n')
                reader.read(11,Path(tmp))
                return reader.turn
            with patch.object(chats,'live_key',return_value=KEY), patch.object(chats,'codex',
                    return_value=[NS(id=KEY[1],log=path)]):
                self.assertIsNone(write('task_started','old',3600))
                self.assertEqual(write('task_started','now'),'now')
                self.assertEqual(write('item_completed','now'),'now')
                self.assertEqual(write('task_complete','old'),'now')
                self.assertIsNone(write('task_complete','now'))
                self.assertEqual(write('task_started','next'),'next')
                self.assertIsNone(write('turn_aborted','next'))

    def test_other_threads_and_plain_output_cannot_inject_questions(self):
        for record in (event(delivery='normal'),event(questions=[]),event(type='CommandExecution'),
                       event().replace('thread-1','thread-2'),event(questions=[dict(title='?',options=['bad\nline'])])):
            self.assertIsNone(questions.question_event(json.loads(record),KEY[1],None))

    def test_reply_lists_in_all_harnesses(self):
        for provider,marker in [('codex','›'),('claude','❯'),('agy','>')]:
            with self.subTest(provider=provider):
                screen = 'Which one?\n\n1. First\n2. Second\n'+marker+' '
                body = parsing.response(screen,(2,marker+' '))
                self.assertEqual(questions.reply_choices(body).questions,(('Which one?',('First','Second')),))
        for text in ('Steps:\n1. Run\n2. Stop','Which?\n1. One\n3. Three','What?\n- Run\n- Stop\nDone',
                     '› What?\n- Run\n- Stop','```\nWhich?\n1. Run\n2. Stop'):
            self.assertIsNone(questions.reply_choices(text))

    def test_a_question_mid_turn_waits_until_the_turn_ends(self):
        from relay.ui.live_view import LiveView
        from relay.agents.parsing import BRANDS
        shown = []
        card = NS(set_visible=lambda v: shown.append(v),show_request=lambda r: None)
        screen = 'Which one?\n\n1. First\n2. Second\n❯ '
        text = parsing.response(screen,(4,'❯ '))
        for state,want in (('working',False),('completed',True)):
            view = NS(session=NS(state=state,question=None,dismissed_question=None),passive=False,
                      brand=BRANDS['claude'],reply_card=card)
            LiveView.render_question(view,None,screen,(4,'❯ '),text)
            self.assertEqual(shown[-1],want,state)

    def test_reply_during_work_requires_same_thread_and_echo_and_keeps_draft(self):
        from unittest.mock import Mock
        from relay.app import Project, GLib
        request = questions.Request(KEY[1],'call_1',((TITLE,tuple(OPTIONS)),))
        term = Mock()
        term.get_vadjustment.return_value = NS(get_upper=lambda:20,get_page_size=lambda:20,get_value=lambda:0)
        frame = '› '
        s = NS(pid=123,brand=parsing.BRANDS['codex'],question=request,direct=None,state='working',
               screen=lambda:frame,cursor_line=lambda:(len(frame),frame),agent_active=lambda:True,
               term=term,sending=False,draft=Mock(),image_refs=[],queue=[])
        w = NS(composer=None,notice=Mock(),_record_sent=Mock())
        text = 'My answer: '+OPTIONS[2]
        with patch.object(chats,'live_key',return_value=('codex','other')) as key, patch.object(GLib,'timeout_add') as timer:
            Project._submit_payload(w,None,s,text,text,[],reply=request)
            term.paste_text.assert_not_called()
            key.return_value = KEY
            Project._submit_payload(w,None,s,text,text,[],reply=request)
            term.paste_text.assert_called_once_with(text)
            confirm = timer.call_args.args[1]
            self.assertTrue(confirm())
            term.feed_child.assert_not_called()
            frame = '› '+text
            self.assertFalse(confirm())
            term.feed_child.assert_called_once_with(b'\r')
            self.assertEqual(s.dismissed_question,request)
            s.draft.set_text.assert_not_called()
            self.assertFalse(s.queue)
