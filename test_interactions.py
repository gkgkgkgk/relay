"""PTY boundary regressions. No accounts, live agents or user input required."""
from pathlib import Path
from types import SimpleNamespace as NS
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from app import Project, Session, GLib, Gtk
from activity import VoiceCall
import approvals
import dictation
import interface
import usage


class InteractionTests(unittest.TestCase):
    def test_native_voice_only_follows_live_call_controls(self):
        from activity import voice_status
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
        body,footer,_ = interface.parse_screen(screen,(2,'› '))
        self.assertEqual((body,footer),('Reply','42% context left'))
        body,_,_ = interface.parse_screen('Try f9 mute\n› ',(2,'› '))
        self.assertIn('Try f9 mute',body)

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
                     brand=interface.BRANDS['agy'],term=NS(get_vadjustment=lambda:adj),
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
            return tuple(voice.levels)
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

    def test_stale_approval_above_prompt_is_inert(self):
        self.assertIsNone(approvals.parse('Proceed?\n› 1. Yes\n  2. No\n› '))
        from activity import infer
        old = 'Do you want to proceed?\n❯ 1. Yes\n   2. No\nDone.'
        self.assertEqual(infer(old+'\n❯ '),'unknown')
        self.assertEqual(infer(old+'\n❯ Next step'),'unknown')
        self.assertEqual(infer(old+'\n• Working (3s • esc to interrupt)\n❯ '),'working')

    def test_bullets_with_durations_are_reply_text(self):
        from activity import infer
        reply = 'Results\n• Unit tests (12s)\n• Build (2m)\n› '
        self.assertEqual(infer(reply),'unknown')
        body,_,thinking = interface.parse_screen(reply)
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
        session = NS(term=term,pid=5,brand=interface.BRANDS['codex'],queue=[item],settle=None,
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
        self.assertFalse(interface.echoed('❯ [Pasted text #1 +3 lines]\nresult\n❯ other',
                                         (7,'❯ other'),'a\nb'))
        self.assertFalse(interface.echoed('❯ [Pasted text #1 +3 lines]',None,'a\nb',allow_chip=False))
        self.assertTrue(interface.echoed('❯ first\n\n  second\n─────────',None,'first\n\nsecond'))
        self.assertFalse(interface.echoed('❯ first\n  second extra',None,'first\nsecond'))
        self.assertEqual(interface.input_field('prior\n❯ first\n  second\n─────────',None),'❯ first\n  second')

    def test_long_scrollback(self):
        h = interface.Scrollback()
        for i in range(3000):
            h.capture(f'line {i}\nline {i+1}\nline {i+2}',80)
        self.assertEqual(len(h.history),2999)
        self.assertEqual(h.history[0],'line 0')

    def test_colored_limits_and_dynamic_working_label(self):
        warning = 'You’ve hit your usage limit. Try later.'
        body,footer,info = interface.parse_screen(f'Done\n✻ Simmering… (40s · 1.2k tokens)\n{warning}\n❯ ')
        self.assertEqual((body,footer,info.verb),('Done',warning,'Simmering'))
        self.assertEqual(interface.status_color(warning,{}),'#f4ad70')
        self.assertEqual(interface.status_color(warning,{warning:'#ee9955'}),'#ee9955')

    def test_multiline_prompt_includes_lists_code_and_blank_lines(self):
        lines = ['❯ Check this','','','  # Heading','  ```','  ! npm test','  ```','Results']
        view = NS(brand=interface.BRANDS['claude'],session=NS(bg_lines=set(),sent_lines={s.strip() for s in lines[3:7]}))
        self.assertEqual(interface.LiveView._classify_user_lines(view,lines),[True]*7+[False])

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
        self.assertTrue(interface.prompt_is_empty(screen,cursor,interface.BRANDS['claude']))
        body,footer = interface.split_screen(screen,cursor)
        self.assertEqual(body,'Reply\n✻ Brewed for 1s · done 7:55 PM')
        self.assertNotIn('─',footer)
        message = 'Leave (><) in this message'
        screen,cursor = frame(message)
        self.assertFalse(interface.prompt_is_empty(screen,cursor,interface.BRANDS['claude']))
        self.assertTrue(interface.echoed(screen,cursor,message))
        self.assertFalse(interface.echoed(screen,cursor,'Leave'))
        self.assertFalse(interface.prompt_is_empty('❯    ( >< )',(2,'❯    ( >< )'),interface.BRANDS['claude']))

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
