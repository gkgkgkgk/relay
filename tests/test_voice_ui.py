"""Voice motion: the orb morph, the title rescramble, the waveform and the call's
level meter. No display required."""
import array
import math
import os
from pathlib import Path
import stat
import tempfile
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from relay.agents.activity import VoiceCall
from relay.ui import mic_level
from relay.ui.fx import Blend, VoiceOrb, Waveform, orb_weights, scramble_text
from relay.ui.live_view import LiveView


class BlendTests(unittest.TestCase):

    def test_settles_on_target_with_eased_midpoint(self):
        b = Blend((0,0),duration=.4)
        self.assertTrue(b.retarget((1,0),10))
        self.assertEqual(b.value(10),(0,0))
        self.assertAlmostEqual(b.value(10.2)[0],.5)
        self.assertLess(b.value(10.05)[0],.05/.4)  # eases in
        self.assertEqual(b.value(10.4),(1,0))
        self.assertFalse(b.active(10.4))
        self.assertFalse(b.retarget((1,0),11))

    def test_reversal_continues_from_the_current_position(self):
        b = Blend((0,),duration=.4)
        b.retarget((1,),0)
        mid = b.value(.1)[0]
        b.retarget((0,),.1)
        self.assertAlmostEqual(b.value(.1)[0],mid)
        self.assertTrue(b.active(.2))
        self.assertEqual(b.value(.5),(0,))

    def test_without_animation_jumps(self):
        b = Blend((0,))
        b.retarget((1,),0,animate=False)
        self.assertEqual(b.value(0),(1,))
        self.assertFalse(b.active(0))

    def test_every_call_state_has_convex_weights(self):
        for state in ('Listening','Mic on','Speaking','Thinking','Connecting','Heard','Live',
                      'Muted','Check mic','Muting…',None):
            w = orb_weights(state)
            self.assertEqual(len(w),4)
            self.assertLessEqual(sum(w),1)
        self.assertEqual(orb_weights('Speaking')[0],1)
        self.assertEqual(orb_weights('Listening'),(0,0,0,0))


class ScrambleTests(unittest.TestCase):

    def pick(self,target):
        return '#'

    def test_ends_and_starts_exactly(self):
        self.assertEqual(scramble_text('Listening','Speaking',0,self.pick),'Listening')
        self.assertEqual(scramble_text('Listening','Speaking',1,self.pick),'Speaking')

    def test_letters_settle_left_to_right(self):
        old,new = 'Listening','Speaking'
        settled = []
        for i in range(1,20):
            frame = scramble_text(old,new,i/20,self.pick)
            done = 0
            while done<min(len(frame),len(new)) and frame[done]==new[done]:
                done += 1
            settled.append(done)
        self.assertEqual(settled,sorted(settled))
        self.assertGreater(settled[-1],settled[0])

    def test_length_eases_between_words(self):
        old,new = 'Muted on switch','Heard you'
        sizes = [len(scramble_text(old,new,i/20,self.pick)) for i in range(21)]
        self.assertEqual(sizes[0],len(old))
        self.assertEqual(sizes[-1],len(new))
        self.assertEqual(sizes,sorted(sizes,reverse=True))
        grow = [len(scramble_text('Heard you','Voice connected',i/20,self.pick)) for i in range(21)]
        self.assertEqual(grow,sorted(grow))

    def test_spaces_stay_spaces_while_scrambling(self):
        frame = scramble_text('Listening','Heard you',.5,self.pick)
        if len(frame)>5:
            self.assertEqual(frame[5],' ')
        self.assertTrue(all(c in '# ' or c in 'Heard you' for c in frame))


class WaveformTests(unittest.TestCase):
    """Bars glide at the frame rate however unevenly samples arrive."""

    def wave(self):
        w = NS(end=0,samples=(),playhead=None,gain=0.0,live=False,
               LAG=Waveform.LAG,RATE=Waveform.RATE,SLOTS=Waveform.SLOTS)
        w.value = lambda j: Waveform.value(w,j)
        return w

    def test_bursty_delivery_scrolls_smoothly(self):
        w = self.wave()
        heads = []
        frame,t,next_burst = 1/60,0.0,0.0
        while t<3:
            if t>=next_burst:
                # PipeWire hands over four 25 ms samples every 100 ms.
                w.end += 4
                w.samples = tuple(.5 for _ in range(min(36,w.end)))
                w.live = True
                next_burst += .1
            Waveform.advance(w,frame)
            heads.append(w.playhead)
            t += frame
        steps = [b-a for a,b in zip(heads[60:],heads[61:])]
        self.assertTrue(all(s>=0 for s in steps),'never scrolls backwards')
        # 40 samples a second is 0.67 of a slot per 60 Hz frame. Bursts may
        # nudge that, but never by a whole slot.
        self.assertLess(max(steps),1.0)
        self.assertGreater(min(steps),.3)
        self.assertLess(abs(heads[-1]-(w.end-Waveform.LAG)),3)

    def test_pause_fades_bars_to_the_baseline(self):
        w = self.wave()
        w.end,w.samples,w.live = 40,(1.0,)*36,True
        for _ in range(30):
            Waveform.advance(w,1/60)
        self.assertGreater(w.gain,.95)
        w.live = False
        gains = []
        for _ in range(90):
            Waveform.advance(w,1/60)
            gains.append(w.gain)
        self.assertEqual(gains,sorted(gains,reverse=True))
        self.assertLess(gains[-1],.01)
        self.assertTrue(all(level<.01 for _,level,_ in Waveform.bars(w)))

    def test_bars_cover_the_width_with_faded_edges(self):
        w = self.wave()
        w.end,w.samples,w.live,w.gain = 100,tuple(i/100 for i in range(36)),True,1.0
        w.playhead = 98.3
        bars = Waveform.bars(w)
        xs = [x for x,_,_ in bars]
        self.assertEqual(xs,sorted(xs))
        self.assertTrue(0<=xs[0]<.05 and .95<xs[-1]<=1)
        self.assertLess(bars[0][2],1)
        self.assertEqual(max(e for _,_,e in bars),1)


class OrbVoiceTests(unittest.TestCase):

    def test_quiet_speech_is_visible_in_the_rendered_orb(self):
        import cairo
        from relay.ui.dictation import Meter
        def pixels(volume):
            image = cairo.ImageSurface(cairo.FORMAT_ARGB32,56,56)
            orb = NS(phase=0.,ring=.2,voice=volume,now=lambda:0.,
                     blend=Blend(orb_weights('Listening')),listening=lambda _:1.,
                     colors=[(.4,.95,.7)]*4)
            VoiceOrb.draw_orb(orb,None,cairo.Context(image),56,56)
            return bytes(image.get_data())[3::4]
        quiet = array.array('h',[round(60*math.sin(math.tau*200*i/16000)) for i in range(160)])
        meter,orb = Meter(frame_ms=10),NS(voice=0.)
        for i in range(100):
            VoiceOrb.follow(orb,.01,meter.read(quiet.tobytes()))
            if i in (9,99):
                self.assertGreater(sum(abs(a-b)>75 for a,b in zip(pixels(0),pixels(orb.voice))),300)
        self.assertFalse(any(pixels(1.)[:56]))

    def test_voice_rises_quickly_and_falls_gently(self):
        orb = NS(voice=0.0)
        rise = [VoiceOrb.follow(orb,1/60,1.0) for _ in range(6)]
        self.assertGreater(rise[-1],.85)
        fall = [VoiceOrb.follow(orb,1/60,0.0) for _ in range(6)]
        self.assertGreater(fall[-1],.4)
        for _ in range(200):
            VoiceOrb.follow(orb,1/60,0.0)
        self.assertEqual(orb.voice,0.0)

    def test_meter_disappearing_between_animation_frames_decays_to_silence(self):
        orb = NS(voice=1.)
        self.assertTrue(0<VoiceOrb.follow(orb,1/60,None)<1)
        for _ in range(100):
            VoiceOrb.follow(orb,1/60,None)
        self.assertEqual(orb.voice,0.)

    def test_only_the_listening_shape_follows_the_voice(self):
        orb = NS()
        self.assertEqual(VoiceOrb.listening(orb,orb_weights('Listening')),1)
        for state in ('Speaking','Muted','Thinking','Check mic','Connecting'):
            self.assertEqual(VoiceOrb.listening(orb,orb_weights(state)),0,state)
        halfway = tuple(.5*a for a in orb_weights('Speaking'))
        self.assertAlmostEqual(VoiceOrb.listening(orb,halfway),.5)


class MicMeterRules(unittest.TestCase):

    def call(self,**kw):
        c = VoiceCall()
        c.request('start',0)
        c.observe('codex','› \nvoice ● listen  F9 mute  /voice stop',1)
        for k,v in kw.items():
            setattr(c,k,v)
        return c

    def test_only_explicit_fresh_calls_can_start_local_audio(self):
        ok = dict(active=True,focused=True,animate=True,dictating=False)
        call = VoiceCall()
        call.observe('codex','Docs: the footer reads “voice ● listen”',1)
        self.assertIsNone(call.state)
        call.observe('codex','› \nvoice ● listen  F9 mute  /voice stop',2)
        self.assertFalse(mic_level.wanted(call,**ok))
        view = self.view()
        view.session.voice_call = call
        with patch.object(mic_level,'MicMeter') as local:
            LiveView.sync_mic_meter(view,True)
            view.orb.listen.assert_called_with(None)
            call.observe('codex','voice ● listening  F9 mute  /voice stop\nmic ▁▃█  codex ▁▁▁\n› ',2.5)
            LiveView.sync_mic_meter(view,True)
            view.orb.listen.assert_called_with(call)
            local.assert_not_called()
        call = self.call()
        for screen in ('','Settings\nSearch\nEsc to close'):
            call.observe('codex',screen,3,obscured=True)
            self.assertFalse(mic_level.wanted(call,**ok))

    def test_runs_only_while_listening_in_the_focused_tab(self):
        ok = dict(active=True,focused=True,animate=True,dictating=False)
        self.assertTrue(mic_level.wanted(self.call(),**ok))
        for state in ('Muted','Speaking','Connecting',None):
            self.assertFalse(mic_level.wanted(self.call(state=state),**ok),state)
        for change in (dict(pending='mute'),dict(paused=True),dict(warning='Mute unconfirmed')):
            self.assertFalse(mic_level.wanted(self.call(**change),**ok),change)
        for flag in ok:
            self.assertFalse(mic_level.wanted(self.call(),**{**ok,flag:not ok[flag]}),flag)
        self.assertFalse(mic_level.wanted(None,**ok))

    def view(self):
        session = NS(voice_call=self.call())
        window = Mock(active=session,is_active=Mock(return_value=True))
        view = NS(session=session,window=window,running=True,voice=NS(state=None),
                  orb=Mock(),mic_meter=None)
        window.composer = view
        return view

    def test_view_starts_and_stops_the_meter_with_the_call(self):
        meters = []
        class Fake:
            def __init__(self):
                self.running = False
                meters.append(self)
            def start(self):
                self.running = True
            def stop(self):
                self.running = False
        view = self.view()
        with patch.object(mic_level,'MicMeter',Fake):
            LiveView.sync_mic_meter(view,True)
            self.assertTrue(meters[0].running)
            view.orb.listen.assert_called_with(meters[0])
            # Leaving the window, then the call going to Speaking, each stop it.
            view.window.is_active.return_value = False
            LiveView.sync_mic_meter(view,True)
            self.assertFalse(meters[0].running)
            view.orb.listen.assert_called_with(None)
            view.window.is_active.return_value = True
            LiveView.sync_mic_meter(view,True)
            self.assertTrue(meters[0].running)
            LiveView.sync_mic_meter(view,False)
            self.assertFalse(meters[0].running)
            # Another tab, then the view closing.
            LiveView.sync_mic_meter(view,True)
            view.window.active = NS()
            LiveView.sync_mic_meter(view,True)
            self.assertFalse(meters[0].running)
            view.running = False
            LiveView.sync_mic_meter(view,False)
            self.assertIsNone(view.mic_meter)
            view.window.disconnect.assert_called_once()
        self.assertEqual(len(meters),1)

    def test_meter_reads_levels_and_stops_its_recorder(self):
        with tempfile.TemporaryDirectory() as root:
            tone = array.array('h',[int(6000*math.sin(i/3)) for i in range(16000)]).tobytes()
            pcm = os.path.join(root,'tone.raw')
            Path(pcm).write_bytes(tone)
            pidfile = os.path.join(root,'pid')
            script = os.path.join(root,'recorder')
            Path(script).write_text(f'#!/bin/sh\necho $$ > {pidfile}\ncat {pcm}\nexec sleep 30\n')
            os.chmod(script,stat.S_IRWXU)
            with patch.dict(os.environ,RELAY_RECORDER=script):
                meter = mic_level.MicMeter()
                meter.start()
                deadline = time.monotonic()+5
                while meter.level<.3 and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertGreater(meter.level,.3)
                pid = int(Path(pidfile).read_text())
                meter.stop()
                self.assertFalse(meter.running)
                self.assertEqual(meter.level,0)
                deadline = time.monotonic()+3
                while time.monotonic()<deadline:
                    try:
                        os.kill(pid,0)
                    except ProcessLookupError:
                        break
                    if Path(f'/proc/{pid}/stat').read_text().split(')')[1].split()[0]=='Z':
                        break
                    time.sleep(.05)
                else:
                    self.fail('recorder still running')

    def test_missing_recorder_is_silent(self):
        with patch.dict(os.environ,RELAY_RECORDER='/nonexistent/pw-record'):
            meter = mic_level.MicMeter()
            meter.start()
            self.assertFalse(meter.running)
            meter.start()
            self.assertTrue(meter.failed)


if __name__ == '__main__':
    unittest.main()
