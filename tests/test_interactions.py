"""PTY boundary regressions. No accounts, live agents or user input required."""
from pathlib import Path
from types import SimpleNamespace as NS
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from relay.app import Project, GLib, Gtk
from relay.session import Session
from relay.ui import live_view
from relay.agents.activity import VoiceCall
from relay.agents import approvals
from relay.ui import dictation
from relay.agents import parsing
from relay.data import usage


class InteractionTests(unittest.TestCase):
    def test_review_escape_verifies_end_before_clearing_and_restores_even_on_timeout(self):
        for partial in (False,True):
            draft = Gtk.TextBuffer()
            s = NS(leaving_input=False,inserted='abcdef',draft=draft,term=Mock(),
                   direct='input',screen=Mock(return_value='› abcdef'),agent_active=lambda:True,
                   cursor_line=Mock(return_value=(5,'› abcdef')),brand=parsing.BRANDS['codex'])
            w = NS(active=s,sessions=[s],composer=Mock(session=s),notice=Mock())
            with patch.object(GLib,'timeout_add') as timer,patch.object(GLib,'get_monotonic_time',return_value=1) as clock:
                Project.leave_input(w)
                s.term.feed_child.assert_called_once_with(b'\x1b[F')
                check = timer.call_args.args[1]
                self.assertTrue(check())
                self.assertEqual(s.term.feed_child.call_count,1)
                s.cursor_line.return_value = (8,'› abcdef')
                self.assertTrue(check())
                s.term.feed_child.assert_called_with(b'\x7f'*6)
                s.screen.return_value = '› def' if partial else '› '
                s.cursor_line.return_value = (2,s.screen.return_value)
                clock.return_value = 2_000_000
                self.assertFalse(check())
                self.assertEqual(draft.get_text(*draft.get_bounds(),True),'abcdef')
                self.assertEqual(s.direct,'input' if partial else None)

    def test_review_preserves_edits_around_a_paste_chip(self):
        s = NS(leaving_input=False,inserted='first\nsecond',draft=Gtk.TextBuffer(),term=Mock(),
               direct='input',screen=Mock(return_value='› [Pasted text +2 lines] plus'),agent_active=lambda:True,
               cursor_line=Mock(return_value=(29,'› [Pasted text +2 lines] plus')),brand=parsing.BRANDS['codex'])
        w = NS(active=s,sessions=[s],composer=Mock(session=s),notice=Mock())
        with patch.object(GLib,'timeout_add') as timer:
            Project.leave_input(w)
            s.screen.return_value = '› '
            s.cursor_line.return_value = (2,'› ')
            timer.call_args.args[1]()
            self.assertEqual(s.draft.get_text(*s.draft.get_bounds(),True),'first\nsecond plus')

    def test_native_voice_only_follows_live_call_controls(self):
        from relay.agents.activity import voice_status
        self.assertEqual(voice_status('codex','› \n  voice ● listen    f9 mute   /voice stop'),'Listening')
        self.assertEqual(voice_status('codex','› \n  voice muted    f9 unmute   /voice stop'),'Muted')
        self.assertEqual(voice_status('agy','> \n  Live 01:21 · speaking · f6 mute · esc hang up'),'Speaking')
        self.assertEqual(voice_status('agy','> \n  Live 01:21 · f6 mute · esc hang up'),'Mic on')
        self.assertIsNone(voice_status('codex','Voice listening is supported by this release.'))
        self.assertIsNone(voice_status('codex','Use /voice mute to mute or /voice to stop.\n› '))
        self.assertIsNone(voice_status('agy','Started voice chat\n> \n? for shortcuts'))
        self.assertIsNone(voice_status('claude','❯ \n  voice ● listen    f9 mute   /voice stop'))

    def test_quiet_speech_survives_rumble_and_dc_filtering(self):
        import array, math
        def tone(freq,amp,offset=0):
            return array.array('h',[round(offset+amp*math.sin(math.tau*freq*i/16000))
                                    for i in range(400)]).tobytes()
        self.assertEqual(dictation.level(tone(0,0,500)),0)
        quiet = dictation.level(tone(230,60,500))
        self.assertGreater(quiet,.25)
        self.assertLess(dictation.level(tone(12,60)),.1)
        meter = dictation.Meter()
        for _ in range(90):
            floor = meter.read(tone(240,22))
        self.assertLess(floor,.03)
        self.assertFalse(meter.signal)
        self.assertGreater(meter.read(tone(240,140)),.2)
        self.assertTrue(meter.signal)

    def test_ended_call_does_not_resurrect_on_frozen_footer(self):
        call = VoiceCall()
        live = '> \nLive 00:12 · listening · f6 mute · esc hang up'
        stop = '🎤 Stopped voice chat · 00:12'
        call.observe('agy',live,1)
        call.request('end',2)
        for t in (3,4,5):
            call.observe('agy',stop+'\n'+live,t,obscured=True)
            self.assertFalse(call.label)
        call.observe('agy',stop+'\n'+live.replace('00:12','00:01'),6)
        self.assertEqual(call.label,'Listening')
        self.assertEqual(call.since,6)
        call.observe('agy',live+'\n🎤 Stopped voice chat · 00:13',7)
        self.assertFalse(call.label)
        # Some redraws clear the controls before the stop message arrives.
        call.request('start',8)
        call.observe('agy',live,9)
        call.request('end',10)
        call.observe('agy','> ',10.1)
        call.observe('agy',stop+'\n'+live,10.2)
        self.assertFalse(call.label)

    def test_voice_controls_are_not_chat_or_pinned_usage(self):
        screen = 'Reply\n› \nvoice ● listen   f9 mute   /voice stop\n42% context left'
        body,footer,_ = parsing.parse_screen(screen,(2,'› '))
        self.assertEqual((body,footer),('Reply','42% context left'))
        body,_,_ = parsing.parse_screen('Try f9 mute\n› ',(2,'› '))
        self.assertIn('Try f9 mute',body)

    def test_codex_call_strip_above_composer_drives_pill_without_leaking_into_chat(self):
        prompt = '› Ask Codex to do anything'
        meter = '\n   mic ▁▂▃▄▅█  codex ▁▁▁▁▁▁'
        for controls,state in (
                ('◌ connecting', 'Connecting'), ('⠋ connecting', 'Connecting'),
                ('● listening    f9 mute', 'Listening'), ('● speaking   f9 mute', 'Speaking'),
                ('● heard    f9 mute', 'Heard'), ('◌ muted   f9 unmute', 'Muted'),
                ('●    f9 mute','Mic on'), ('','Live')):
            for bars in ('',meter):
                with self.subTest(controls=controls,bars=bars):
                    screen = f'Answer\n voice {controls}   /voice stop{bars}\n\n{prompt}\n\n  42% context left\n  ? for shortcuts'
                    call = VoiceCall()
                    call.request('start',0)
                    call.observe('codex',screen,4)
                    self.assertEqual(call.label,state)
                    self.assertEqual(parsing.split_screen(screen,(2,prompt)),('Answer','42% context left'))

    def test_codex_voice_examples_and_stale_controls_do_not_start_calls(self):
        strip = 'voice ● listening    f9 mute    /voice stop'
        for body in ('Try '+strip,strip+'\nVoice conversation ended',strip+'\nMore recent reply',
                     'mic ▁▂▃  codex ▄▅▆', 'voice commands include /voice stop'):
            screen = body+'\n› '
            call = VoiceCall()
            call.observe('codex',screen,0)
            self.assertIsNone(call.state,body)
            self.assertEqual(parsing.split_screen(screen,(2,'› '))[0],body)

    def test_codex_native_meter_follows_input_only_during_listening(self):
        call = VoiceCall()
        screen = 'voice ● listening   f9 mute   /voice stop\n  mic ▁▃█  codex ▁▁▁\n\n› '
        call.observe('codex',screen,1)
        self.assertEqual(call.current_level,1)
        self.assertFalse(call.started_here)
        call.observe('codex',screen.replace('▁▃█  codex ▁▁▁','▁▁▁  codex ▃▅█'),2)
        self.assertEqual(call.current_level,0)
        call.observe('codex',screen,3,obscured=True)
        self.assertIsNone(call.current_level)
        call.observe('codex',screen.replace('listening','speaking'),4)
        self.assertIsNone(call.current_level)
        call.observe('codex','Voice conversation ended\n› '+('\n'*24),5)
        self.assertIsNone(call.label)

    def test_codex_custom_bindings_show_the_call_without_sending_default_keys(self):
        from relay.agents.activity import voice_controls
        for key in ('f8','ctrl+f9','⌃x m','/voice'):
            screen = f'voice ● listening    {key} mute    /voice stop\n› '
            controls = voice_controls('codex',screen)
            self.assertEqual(controls.state,'Listening')
            self.assertFalse(controls.can_mute)
            self.assertEqual(controls.end_conflict,key=='f8')
            adj = NS(get_value=lambda:75,get_page_size=lambda:25,get_upper=lambda:100)
            session = NS(voice_call=VoiceCall(state='Listening'),agent_active=lambda:True,
                         brand=parsing.BRANDS['codex'],term=NS(get_vadjustment=lambda:adj),
                         screen=lambda:screen,state='unknown',sending=False,direct=None,send_voice=Mock())
            Session.mute_background(session)
            session.send_voice.assert_not_called()

    def test_background_mute_waits_for_positive_ack_and_never_retries(self):
        call = VoiceCall()
        live = '› \nvoice ● listen   f9 mute   /voice stop'
        call.request('start',0)
        self.assertFalse(call.needs_mute())
        call.observe('codex',live,1)
        self.assertTrue(call.needs_mute())
        call.request('mute',1,automatic=True)
        call.observe('codex',live.replace('listen','speaking'),2)
        self.assertEqual(call.label,'Muting…')
        self.assertFalse(call.needs_mute())
        call.observe('codex',live,5)
        self.assertEqual(call.label,'Mute unconfirmed')
        self.assertFalse(call.needs_mute())
        call.observe('codex',live.replace('mute','unmute'),6)
        self.assertEqual(call.label,'Muted')
        self.assertFalse(call.needs_mute())

    def test_call_survives_brief_repaint_and_obscured_footer(self):
        call = VoiceCall()
        live = '> \nLive 01:00:09 · speaking\n F6 to mute · Esc to hang up'
        call.observe('agy',live,1)
        call.observe('agy','',1.2)
        self.assertEqual(call.state,'Speaking')
        call.observe('agy',live,1.4)
        call.observe('agy','Choose an option',5,obscured=True)
        self.assertEqual(call.state,'Speaking')
        call.observe('agy','> ',6)
        call.observe('agy','> ',7)
        self.assertIsNone(call.state)

    def test_automatic_mute_rechecks_target_controls_and_scroll_position(self):
        adj = NS(get_value=lambda:75,get_page_size=lambda:25,get_upper=lambda:100)
        live = '> \nLive 00:03 · f6 mute · esc hang up'
        session = NS(voice_call=VoiceCall(state='Listening'),agent_active=Mock(return_value=True),
                     brand=parsing.BRANDS['agy'],term=NS(get_vadjustment=lambda:adj),
                     screen=Mock(return_value=live),state='unknown',sending=False,
                     direct=None,send_voice=Mock())
        for screen in ('> ',live.replace('mute','unmute')):
            session.screen.return_value = screen
            Session.mute_background(session)
        session.screen.return_value = live
        session.agent_active.return_value = False
        Session.mute_background(session)
        session.agent_active.return_value = True
        session.direct = 'choice'
        Session.mute_background(session)
        session.direct = None
        adj.get_value = lambda:30
        Session.mute_background(session)
        session.send_voice.assert_not_called()
        adj.get_value = lambda:75
        Session.mute_background(session)
        session.send_voice.assert_called_once_with('mute',automatic=True)

    def test_return_unmutes_only_a_switch_mute_and_only_once(self):
        adj = NS(get_value=lambda:75,get_page_size=lambda:25,get_upper=lambda:100)
        muted = '› \nvoice muted    f9 unmute   /voice stop'
        def session(call,screen=muted,dictating=None):
            s = NS(voice_call=call,agent_active=Mock(return_value=True),brand=parsing.BRANDS['codex'],
                   term=NS(get_vadjustment=lambda:adj),screen=Mock(return_value=screen),state='unknown',
                   sending=False,direct=None,send_voice=Mock())
            s.window = NS(composer=NS(session=s,voice=NS(state=dictating)))
            return s
        # Muted by hand: stays muted.
        manual = session(VoiceCall(state='Muted'))
        Session.resume_call(manual)
        manual.send_voice.assert_not_called()
        # The screen no longer shows a muted call, or dictation owns the mic.
        for s in (session(VoiceCall(state='Muted',paused=True),'› \nvoice ● listen   f9 mute   /voice stop'),
                  session(VoiceCall(state='Muted',paused=True),dictating='recording')):
            Session.resume_call(s)
            s.send_voice.assert_not_called()
        # Muted on switch: one unmute, never repeated after it goes unconfirmed.
        call = VoiceCall()
        call.observe('codex','› \nvoice ● listen   f9 mute   /voice stop',0)
        call.request('mute',0,automatic=True)
        call.observe('codex',muted,1)
        self.assertTrue(call.needs_resume())
        back = session(call)
        back.send_voice.side_effect = lambda action,automatic: call.request(action,2,automatic)
        Session.resume_call(back)
        Session.resume_call(back)
        back.send_voice.assert_called_once_with('unmute',automatic=True)
        call.observe('codex',muted,6)
        self.assertEqual(call.warning,'Unmute unconfirmed')
        Session.resume_call(back)
        back.send_voice.assert_called_once()

    def test_microphone_meter_is_independent_of_pipe_boundaries(self):
        import array, io
        pcm = array.array('h',[0]*4000+[1500,-1500]*4000+[0]*4000).tobytes()
        def replay(chunk):
            class Audio(io.BytesIO):
                def read1(self,n):
                    return super().read1(min(n,chunk))
            proc = NS(stdout=Audio(pcm),poll=lambda:0,wait=Mock())
            voice = dictation.Voice(None)
            voice.cancelled = True
            with patch.object(GLib,'idle_add'):
                voice.capture(proc,None)
            indices = [i for i,_ in voice.levels]
            self.assertEqual(indices,list(range(indices[0],indices[0]+len(indices))))
            return tuple(v for _,v in voice.levels)
        signal = replay(1600)
        self.assertEqual(signal,replay(411))
        self.assertGreater(max(signal),.5)
        self.assertLess(signal[-1],.1)

    def test_cancel_never_deletes_a_dropped_file(self):
        with tempfile.TemporaryDirectory() as root:
            original = Path(root,'photo.png')
            original.write_bytes(b'user data')
            session = NS(queue=[dict(id='a',temps=[original])],queue_paused=True)
            Project.cancel_queued(NS(composer=None,notice=Mock()),session,'a')
            self.assertFalse(session.queue)
            self.assertEqual(original.read_bytes(),b'user data')

    def navigate(self,screens,target=2,slash=False):
        screens = iter(screens)
        current = next(screens)
        session = NS(pid=123,agent_active=lambda:True,term=Mock(),confirmed=None,
                     screen=lambda:current,navigating=False,direct='slash' if slash else 'choice',
                     cursor_line=lambda:(3,'› /'),capture_colors=Mock(),live_bg=set(),live_colors={})
        window = NS(notice=Mock(),app=Mock(),composer=None)
        sig = (approvals.parse_slash(current,session.cursor_line()) if slash else approvals.parse(current)).signature
        callbacks = []
        with patch.object(GLib,'timeout_add',side_effect=lambda ms,fn:callbacks.append(fn)):
            Project.navigate_menu(window,session,target,sig,slash,False)
            for current in screens:
                if not callbacks or not callbacks[0]():
                    break
        return [c.args[0] for c in session.term.feed_child.call_args_list]

    def test_delayed_repaint_steps_once_and_waits_for_confirmation(self):
        before = 'Proceed?\n$ make test\n› 1. Yes\n  2. No'
        after = 'Proceed?\n$ make test\n  1. Yes\n› 2. No'
        self.assertEqual(self.navigate([before,before,before,after]),[approvals.DOWN,approvals.ENTER])
        self.assertEqual(self.navigate([before,after.replace('test','install')]),[approvals.DOWN])

    def test_codex_long_approval_scrolls_first_row_out_of_view(self):
        # Captured layout from Codex 0.175 in a 26-row VTE.
        header = ('  Would you like to run the following command?\n\n  Environment: local\n'
                  '  Reason: May I test this JSON message?\n\n'
                  '  $ echo \'{"jsonrpc": "2.0", "id": 1, "method": "tools/call",\n'
                  '  "params": {"name": "write_handoff"}}\' | cat\n\n')
        prefix = "2. Yes, and don't ask again for commands that start with `echo \'{\"jsonrpc\": \"2.0\",\n"
        more = '     "id": 1, "method": "tools/call",\n'
        footer = '  Press enter to confirm or esc to cancel'
        before = header+'› 1. Yes, proceed (y)\n  '+prefix+more+footer
        after = header+'› '+prefix+more+'     "params": {"name": "write_handoff"}}\n'+footer
        self.assertEqual(self.navigate([before,after]),[approvals.DOWN,approvals.ENTER])
        self.assertEqual(self.navigate([before],1),[approvals.ENTER])
        self.assertEqual(self.navigate([before,'',after]),[approvals.DOWN,approvals.ENTER])
        second = before.replace('› 1.', '  1.').replace('  2. Yes','› 2. Yes')
        self.assertEqual(self.navigate([second,'',before],1),[approvals.UP,approvals.ENTER])
        self.assertEqual(approvals.parse(before).kind,'approval')
        self.assertEqual(approvals.parse(after).selected.number,2)
        for changed in (after.replace('| cat','| other'),after.replace('local','remote'),
                        after.replace('write_handoff','other'),after.replace('› 2.','› 3.'),
                        after.replace('again','ever'),after.replace(footer,''),
                        after.replace('     "params"','     "unexpected"')):
            self.assertEqual(self.navigate([before,changed]),[approvals.DOWN])

    def test_click_second_answer_waits_for_each_harness(self):
        for provider,first,second in [
            ('codex','  Question 1/2 (2 unanswered)\n  What next?\n  › 1. Test\n    2. Build\n'
             '  tab to add notes | enter to submit answer | ←/→ to navigate questions',
             '  Question 1/2 (2 unanswered)\n  What next?\n    1. Test\n  › 2. Build\n'
             '  tab to add notes | enter to submit answer | ←/→ to navigate questions'),
            ('claude','What next?\n❯ 1. Test\n  2. Build','What next?\n  1. Test\n❯ 2. Build'),
            ('agy','What next?\n > Test\n   Build\n↑/↓ navigate · enter select',
             'What next?\n   Test\n > Build\n↑/↓ navigate · enter select')]:
            with self.subTest(provider=provider):
                self.assertEqual(self.navigate([first,first,second]),[approvals.DOWN,approvals.ENTER])
                self.assertEqual(self.navigate([first,second.replace('Build','Publish')]),[approvals.DOWN])

    def test_submit_only_the_visible_answer(self):
        frame = 'Question 1/1 (1 unanswered)\nWhere?\n\n  › Home 42\n\nenter to submit answer | esc to interrupt'
        menu = approvals.parse(frame)
        session = NS(navigating=False,agent_active=lambda:True,term=Mock(),screen=lambda:frame)
        window = NS(notice=Mock())
        Project.question_key(window,session,menu,approvals.ENTER)
        session.term.feed_child.assert_called_once_with(approvals.ENTER)
        session.term.feed_child.reset_mock()
        for changed in (frame.replace('Where','When'),frame.replace('42','24'),'› '):
            session.screen = lambda:changed
            Project.question_key(window,session,menu,approvals.ENTER)
        session.term.feed_child.assert_not_called()

    def test_stale_approval_above_prompt_is_inert(self):
        self.assertIsNone(approvals.parse('Proceed?\n› 1. Yes\n  2. No\n› '))
        from relay.agents.activity import infer
        old = 'Do you want to proceed?\n❯ 1. Yes\n   2. No\nDone.'
        self.assertEqual(infer(old+'\n❯ '),'unknown')
        self.assertEqual(infer(old+'\n❯ Next step'),'unknown')
        self.assertEqual(infer(old+'\n• Working (3s • esc to interrupt)\n❯ '),'working')

    def test_bullets_with_durations_are_reply_text(self):
        from relay.agents.activity import infer
        reply = 'Results\n• Unit tests (12s)\n• Build (2m)\n› '
        self.assertEqual(infer(reply),'unknown')
        body,_,thinking = parsing.parse_screen(reply)
        self.assertIsNone(thinking)
        self.assertIn('Unit tests (12s)',body)
        self.assertIn('Build (2m)',body)
        self.assertEqual(infer('• Working (12s)\n› '),'working')

    def test_slash_never_guesses_or_confirms_a_replaced_command(self):
        before = '› /\n❯ /cost  Usage\n  /model  Choose model'
        after = '› /\n  /cost  Usage\n❯ /model  Choose model'
        self.assertEqual(self.navigate([before,after],1,True),[approvals.DOWN,approvals.ENTER])
        self.assertEqual(self.navigate([before,after.replace('/model','/exit')],1,True),[approvals.DOWN])
        self.assertEqual(self.navigate([before.replace('❯',' ')],0,True),[])

    def test_slash_does_not_reopen_old_commands(self):
        self.assertIsNone(approvals.parse_slash('› /cost\nStats\n› ',(2,'› ')))

    def test_slash_tracks_clicked_command_as_cli_window_scrolls(self):
        before = '› /\n❯ /a  First\n  /b  Second\n  /c  Third'
        middle = '› /\n❯ /b  Second\n  /c  Third\n  /d  Fourth'
        after = '› /\n❯ /c  Third\n  /d  Fourth\n  /e  Fifth'
        self.assertEqual(self.navigate([before,middle,after],2,True),
                         [approvals.DOWN,approvals.DOWN,approvals.ENTER])

    def test_background_delivery_uses_the_original_session(self):
        adj = NS(get_page_size=lambda:20,get_upper=lambda:20,get_value=lambda:0)
        term = Mock()
        term.get_vadjustment.return_value = adj
        item = dict(payload='queued',refs=[],text='queued',id=1)
        session = NS(term=term,pid=5,brand=parsing.BRANDS['codex'],queue=[item],settle=None,
                     agent_active=lambda:True,state='unknown',direct=None,sending=False,image_refs=[],
                     screen=lambda:'› ',cursor_line=lambda:(2,'› '),queue_after=0,queue_paused=False)
        w = NS(active=object(),composer=None,_record_sent=Mock())
        w._submit_payload = lambda *args,**kwargs: Project._submit_payload(w,*args,**kwargs)
        with patch.object(GLib,'timeout_add') as timer:
            Project.drain_queue(w,session)
            term.paste_text.assert_called_once_with('queued')
            session.screen = lambda:'› queued'
            session.cursor_line = lambda:(8,'› queued')
            timer.call_args.args[1]()
        term.feed_child.assert_called_once_with(b'\r')
        self.assertFalse(session.queue or session.sending)
        w._record_sent.assert_called_once_with(session,'queued')

    def test_echo_is_bound_to_current_input(self):
        self.assertFalse(parsing.echoed('❯ [Pasted text #1 +3 lines]\nresult\n❯ other',
                                         (7,'❯ other'),'a\nb'))
        self.assertFalse(parsing.echoed('❯ [Pasted text #1 +3 lines]',None,'a\nb',allow_chip=False))
        self.assertTrue(parsing.echoed('❯ first\n\n  second\n─────────',None,'first\n\nsecond'))
        self.assertFalse(parsing.echoed('❯ first\n  second extra',None,'first\nsecond'))
        self.assertEqual(parsing.input_field('prior\n❯ first\n  second\n─────────',None),'❯ first\n  second')

    def test_long_scrollback(self):
        h = parsing.Scrollback()
        for i in range(3000):
            h.capture(f'line {i}\nline {i+1}\nline {i+2}',80)
        self.assertEqual(len(h.history),2999)
        self.assertEqual(h.history[0],'line 0')

    def test_colored_limits_and_dynamic_working_label(self):
        warning = 'You’ve hit your usage limit. Try later.'
        body,footer,info = parsing.parse_screen(f'Done\n✻ Simmering… (40s · 1.2k tokens)\n{warning}\n❯ ')
        self.assertEqual((body,footer,info.verb),('Done',warning,'Simmering'))
        self.assertEqual(parsing.status_color(warning,{}),'#f4ad70')
        self.assertEqual(parsing.status_color(warning,{warning:'#ee9955'}),'#ee9955')

    def test_multiline_prompt_includes_lists_code_and_blank_lines(self):
        lines = ['❯ Check this','','','  # Heading','  ```','  ! npm test','  ```','Results']
        view = NS(brand=parsing.BRANDS['claude'],session=NS(bg_lines=set(),sent_lines={s.strip() for s in lines[3:7]}))
        self.assertEqual(live_view.LiveView._classify_user_lines(view,lines),[True]*7+[False])

    def test_dictation_silence_and_insertion(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp,'silent.wav')
            with wave.open(str(path),'wb') as audio:
                audio.setparams((1,2,16000,0,'NONE',''))
                audio.writeframes(bytes(32000))
            self.assertEqual(dictation.transcribe(path),'')
        session = NS(draft=Gtk.TextBuffer())
        session.draft.set_text('Keep this')
        voice = dictation.Voice(NS(session=session,running=False,window=NS(sessions=[session])))
        voice.finish('new words','')
        self.assertEqual(session.draft.get_text(*session.draft.get_bounds(),True),'Keep this new words')

    def test_bad_provider_schema_is_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home/'.claude.json').write_text('{"cachedUsageUtilization": [1]}')
            self.assertEqual(len(usage.collect(home=home)),3)

    def test_claude_prompt_with_companion(self):
        rule = '─'*76
        def frame(draft):
            row = ('❯ '+draft).ljust(79)+'(  ><  )'
            screen = '\n'.join(['Reply','✻ Brewed for 1s · done 7:55 PM',' '*80+'/\\  /\\',
                rule+'  ((°)(°))',row,rule+'   ----','? for shortcuts'])
            return screen,(2+len(draft),row)
        screen,cursor = frame('')
        self.assertTrue(parsing.prompt_is_empty(screen,cursor,parsing.BRANDS['claude']))
        body,footer = parsing.split_screen(screen,cursor)
        self.assertEqual(body,'Reply\n✻ Brewed for 1s · done 7:55 PM')
        self.assertNotIn('─',footer)
        message = 'Leave (><) in this message'
        screen,cursor = frame(message)
        self.assertFalse(parsing.prompt_is_empty(screen,cursor,parsing.BRANDS['claude']))
        self.assertTrue(parsing.echoed(screen,cursor,message))
        self.assertFalse(parsing.echoed(screen,cursor,'Leave'))
        self.assertFalse(parsing.prompt_is_empty('❯    ( >< )',(2,'❯    ( >< )'),parsing.BRANDS['claude']))

    def test_cli_owned_screen_is_recognized(self):
        # Real Claude Code frames captured from VTE: /buddy's picker, then the prompt after Esc.
        fixtures = Path(__file__).parent/'fixtures'
        claude = parsing.BRANDS['claude']
        def load(name):
            return (fixtures/f'claude-buddy-{name}.txt').read_text()
        def prompt(screen):
            # Where VTE puts the caret: after typed text, or before Claude's placeholder hint.
            row = next(line for line in screen.splitlines() if line.lstrip().startswith('❯'))
            typed = row.split('❯',1)[1].split('  ')[0].strip()
            return row.index('❯')+2+(0 if typed.startswith('Try "') else len(typed)),row
        picker = load('picker')
        cursor = (0,picker.rstrip().splitlines()[-1])
        self.assertTrue(parsing.cli_owns_screen(picker,cursor,claude))
        self.assertIsNone(parsing.prompt_row(picker,cursor)[0])
        empty,draft = load('prompt-empty'),load('prompt-draft')
        self.assertFalse(parsing.cli_owns_screen(empty,prompt(empty),claude))
        self.assertTrue(parsing.prompt_is_empty(empty,prompt(empty),claude))
        self.assertFalse(parsing.cli_owns_screen(draft,prompt(draft),claude))
        self.assertEqual(parsing.prompt_value(draft,prompt(draft)),'hello there buddy')
        # The companion never reaches the transcript or footer: beside a wide
        # prompt (sharing the status and footer rows) or folded at narrow widths.
        for name in ('compact','wide-status','prompt-empty'):
            screen = load(name)
            body,footer = parsing.split_screen(screen,prompt(screen))
            with self.subTest(name=name):
                self.assertTrue(parsing.prompt_is_empty(screen,prompt(screen),claude))
                for part in ('owl','(°)','/\\','[-]'):
                    self.assertNotIn(part,body+footer)
                if name!='prompt-empty':
                    self.assertTrue(footer.startswith('● high · /effort'))
        # Shells, blank redraws, work in progress and menus stay with Relay.
        self.assertFalse(parsing.cli_owns_screen(picker,cursor,parsing.GENERIC))
        self.assertFalse(parsing.cli_owns_screen('\n\n  loading\n',None,claude))
        # A reply between turns has no prompt either, but names no keys.
        reply = '❯ Can you check the sidebar?\n## Project tests\n\nThe terminal redraw passes.\nTry the following command'
        self.assertFalse(parsing.cli_owns_screen(reply,(0,''),claude))
        self.assertTrue(parsing.cli_owns_screen(
            'Agents\n  code-reviewer\n  planner\n\n↑↓ to navigate · Enter to select · Esc to go back',(0,''),claude))
        self.assertFalse(parsing.cli_owns_screen('Plan\nSteps\n✻ Pondering… (3s · esc to interrupt)',None,claude))
        menu = 'Do you want to proceed?\n❯ 1. Yes\n  2. No\n\nEsc to cancel'
        self.assertFalse(parsing.cli_owns_screen(menu,(0,'❯ 1. Yes'),claude))

    def test_long_slash_window_in_both_directions(self):
        commands = [('❯ ' if i==22 else '  ')+f'/cmd-{i}  Details' for i in range(26)]
        for rows in (['❯ /']+commands,commands+['❯ /']):
            menu = approvals.parse_slash('\n'.join(['Previous answer']+rows),(3,'❯ /'))
            self.assertEqual(menu.selected_index,22)
            self.assertEqual(len(menu.items),26)
            self.assertEqual(menu.start,1)

    def test_audio_signal_is_measured_not_simulated(self):
        import array
        self.assertEqual(dictation.level(bytes(100)),0)
        quiet = dictation.level(array.array('h',[150,-150]*100).tobytes())
        loud = dictation.level(array.array('h',[7000,-7000]*100).tobytes())
        self.assertTrue(0 < quiet < loud <= 1)

    def test_edit_queued_restores_text_and_attachments_to_draft(self):
        draft = Gtk.TextBuffer()
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp)/'shot.png'
            img.write_bytes(b'png')
            ref = f'"{img}"'
            item = {'id':'q1','text':'Check the diff','payload':'Check the diff '+ref,
                    'refs':[ref],'files':{ref:img},'preview':'Check the diff [1 image]'}
            s = NS(queue=[item],queue_paused=True,draft=draft,dropped={})
            restored = []
            view = NS(session=s,attachments=NS(restore=lambda r,p:restored.append((r,p))),
                      render_queue=Mock(),editor=Mock())
            w = NS(composer=view,notice=Mock())
            Project.edit_queued(w,s,'q1')
            self.assertEqual(s.queue,[])
            self.assertFalse(s.queue_paused)
            self.assertEqual(draft.get_text(*draft.get_bounds(),True),'Check the diff')
            self.assertEqual(restored,[(ref,img)])
            view.render_queue.assert_called_once()
            view.editor.grab_focus.assert_called_once()
            # Existing draft text is preserved when pulling another queued item back.
            s.queue.append({'id':'q2','text':'First part','payload':'First part','refs':[],'files':{},'preview':'First part'})
            Project.edit_queued(w,s,'q2')
            self.assertEqual(draft.get_text(*draft.get_bounds(),True),'First part\nCheck the diff')

    def test_live_view_inline_find_highlights_and_steps(self):
        buf = Gtk.TextBuffer()
        buf.set_text('Alpha beta\nALPHA gamma\nalpha delta')
        find_tag = buf.create_tag('find_match')
        cur_tag = buf.create_tag('find_current')
        entry = Gtk.Entry()
        count = Gtk.Label()
        prev_btn,next_btn = Gtk.Button(),Gtk.Button()
        bar = Gtk.Box(visible=True)
        jump = Gtk.Button(visible=False)
        adj = Gtk.Adjustment(value=0,lower=0,upper=100,page_size=100)
        v = NS(buf=buf,find_tag=find_tag,find_current_tag=cur_tag,find_entry=entry,
               find_count=count,find_prev=prev_btn,find_next=next_btn,find_bar=bar,
               find_matches=[],find_idx=-1,follow=True,unseen_output=False,scroll_revision=0,
               stop_wheel=Mock(),output=Mock(),scroll=NS(get_vadjustment=lambda:adj),
               jump_btn=jump,focus_input=Mock())
        v.update_jump = lambda: live_view.LiveView.update_jump(v)
        v._highlight_find = lambda scroll: live_view.LiveView._highlight_find(v,scroll)
        entry.set_text('alpha')
        live_view.LiveView.update_find(v,scroll=True)
        self.assertEqual(len(v.find_matches),3)
        self.assertEqual(count.get_text(),'1 / 3')
        self.assertFalse(v.follow)
        live_view.LiveView.step_find(v,1)
        self.assertEqual(count.get_text(),'2 / 3')
        live_view.LiveView.step_find(v,-2)
        self.assertEqual(count.get_text(),'3 / 3')
        live_view.LiveView.close_find(v)
        self.assertFalse(bar.get_visible())
        self.assertEqual(v.find_matches,[])
        v.focus_input.assert_called_once()

    def test_live_view_jump_pill_tracks_scroll_and_new_output(self):
        adj = Gtk.Adjustment(value=100,lower=0,upper=600,page_size=200)
        jump = Gtk.Button(label='↓ Jump to bottom',visible=False)
        v = NS(scroll=NS(get_vadjustment=lambda:adj),follow=False,unseen_output=False,
               jump_btn=jump,to_bottom=Mock(),focus_input=Mock())
        v.update_jump = lambda: live_view.LiveView.update_jump(v)
        live_view.LiveView.update_jump(v)
        self.assertTrue(jump.get_visible())
        self.assertEqual(jump.get_label(),'↓ Jump to bottom')
        self.assertFalse(jump.has_css_class('has-new'))
        v.unseen_output = True
        live_view.LiveView.update_jump(v)
        self.assertEqual(jump.get_label(),'↓ New output')
        self.assertTrue(jump.has_css_class('has-new'))
        live_view.LiveView.jump_to_bottom(v)
        self.assertTrue(v.follow)
        self.assertFalse(v.unseen_output)
        self.assertFalse(jump.get_visible())
        v.to_bottom.assert_called_once()
        v.focus_input.assert_called_once()

    def test_session_cleanup_removes_timers_and_status_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp)/'status'
            status.write_text('working\n')
            s = NS(settle=11,voice_check=22,glide=Mock(),status=status)
            with patch.object(GLib,'source_remove') as remove:
                Session.cleanup(s)
            self.assertEqual([c.args[0] for c in remove.call_args_list],[11,22])
            self.assertIsNone(s.settle)
            self.assertIsNone(s.voice_check)
            s.glide.cancel.assert_called_once()
            self.assertFalse(status.exists())

    def test_slide_finish_safe_after_child_disposed(self):
        from relay.ui import fx
        s = NS(tick=None,guard=None,child=None,goal=0.0,queue_resize=Mock())
        fx.Slide.finish(s)
        s.queue_resize.assert_called_once()

    def test_terminate_closes_all_sessions_without_activating_remaining_tabs(self):
        def fake_session():
            settings = Mock()
            return NS(term=NS(get_settings=lambda: settings),dpi_handler=1,view=object(),
                      cleanup=Mock(),stop=Mock(),resume_call=Mock())
        s1,s2 = fake_session(),fake_session()
        app = NS(projects={Path('/tmp/p'):'win'},refresh=Mock())
        w = NS(sessions=[s1,s2],active=s1,path=Path('/tmp/p'),app=app,stack=Mock(),
               tint=object(),get_display=lambda:None,dismiss_layers=Mock(),destroy=Mock(),wall=Mock())
        with patch.object(Gtk.StyleContext,'remove_provider_for_display'):
            Project.terminate(w)
        self.assertEqual(w.sessions,[])
        self.assertIsNone(w.active)
        self.assertNotIn(Path('/tmp/p'),app.projects)
        s1.cleanup.assert_called_once()
        s2.cleanup.assert_called_once()
        s2.resume_call.assert_not_called()
        w.destroy.assert_called_once()
        app.refresh.assert_called_once()

    def test_live_key_identifies_node_wrapped_agent(self):
        from relay.data import chats
        uid = '12345678-1234-5678-1234-567812345678'
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)/'42'
            proc.mkdir()
            (proc/'stat').write_text('42 (node) S 1 42 42 0 42 0')
            (proc/'comm').write_text('node\n')
            (proc/'cmdline').write_bytes(f'node\x00/usr/bin/claude\x00--resume\x00{uid}\x00'.encode())
            real_path = Path
            def fake_path(arg,*rest):
                if isinstance(arg,str) and arg.startswith('/proc/42'):
                    return real_path(str(proc)+arg[len('/proc/42'):],*rest)
                return real_path(arg,*rest)
            with patch.object(chats,'Path',side_effect=fake_path):
                self.assertEqual(chats.live_key(42),('claude',uid))

    def test_select_index_jumps_directly_and_uses_9_for_last(self):
        sessions = [NS(id=i) for i in range(11)]
        picked = []
        w = NS(sessions=sessions,select=picked.append)
        Project.select_index(w,1)
        Project.select_index(w,8)
        Project.select_index(w,9)
        self.assertEqual([s.id for s in picked],[0,7,10])
        # Out-of-range tab numbers (e.g., Ctrl+5 with 3 tabs) do nothing; Ctrl+9 still picks last.
        short = [NS(id=i) for i in range(3)]
        picked.clear()
        w2 = NS(sessions=short,select=picked.append)
        Project.select_index(w2,5)
        Project.select_index(w2,9)
        self.assertEqual([s.id for s in picked],[2])
