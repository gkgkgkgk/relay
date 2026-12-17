"""Toggle local dictation. Meter and transcription use the same PCM stream."""
import array
from collections import deque
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
import wave

from gi.repository import GLib

RATE = 16000
MAX_SECONDS = 120
FRAME = RATE*2//40  # 25ms of mono signed 16-bit PCM


class Meter:
    """Display-only 80 Hz high-pass, room floor and compressed RMS."""
    def __init__(self,frame_ms=25):
        self.dc = None
        self.floor = 7.
        self.recent = deque(maxlen=2000//frame_ms)
        self.warmup = 500//frame_ms
        self.rise = 1-.955**(frame_ms/25)
        self.signal = False

    def read(self,pcm):
        samples = array.array('h',pcm)
        if not samples:
            return 0.
        dc = samples[0] if self.dc is None else self.dc
        power = 0.
        for sample in samples:
            dc += .031*(sample-dc)
            power += (sample-dc)**2
        self.dc = dc
        rms = math.sqrt(power/len(samples))
        self.recent.append(rms)
        if len(self.recent)>=self.warmup:
            # Learn from pauses. Limit the rise so continuous quiet speech
            # doesn't become the new silence baseline.
            low = sorted(self.recent)[len(self.recent)//8]
            target = max(7.,min(24.,low*1.4))
            self.floor += (target-self.floor)*(self.rise if target>self.floor else .35)
        self.signal = rms>max(18.,self.floor*1.6)
        return min(1.,(math.log10(max(1.,rms/self.floor))/3)**.82)


def level(pcm):
    return Meter().read(pcm)


def decode(pcm,root):
    with tempfile.NamedTemporaryFile(dir=root,suffix='.wav') as f:
        with wave.open(f,'wb') as wav:
            wav.setparams((1,2,RATE,0,'NONE',''))
            wav.writeframes(pcm[:len(pcm)//2*2])
        f.flush()
        return transcribe(f.name)


def transcribe(path):
    with wave.open(str(path),'rb') as audio:
        samples = array.array('h',audio.readframes(audio.getnframes()))
        if len(samples)<audio.getframerate()//4 or max(map(abs,samples),default=0)<90:
            return ''
    result = subprocess.run([os.getenv('RELAY_WHISPER','whisper-cli'),
        '-m',os.environ['RELAY_VOICE_MODEL'],'-f',str(path),'-nt','-np','-ng','-t','4'],
        capture_output=True,timeout=60,check=True,text=True)
    text = ' '.join(result.stdout.split())
    return '' if re.fullmatch(r'\[.*?\]|\(.*?\)',text) else text


class Voice:
    def __init__(self,view):
        self.view = view
        self.state = self.proc = self.timer = None
        # (index, level) pairs, so the waveform can place each sample in time.
        self.levels = deque(maxlen=40)
        self.started = self.last_audio = self.last_signal = 0.
        self.cancelled = False
        self.preview = ''

    @property
    def recording(self):
        return self.state=='listening'

    def toggle(self,*_):
        if self.recording:
            self.stop()
        elif not self.state:
            self.start()

    def start(self):
        view = self.view
        if (self.state or view.sending or view.session.direct or getattr(view.session,'call',None)
                or getattr(view.session,'call_pending',0)):
            return
        if not Path(os.getenv('RELAY_VOICE_MODEL','')).is_file():
            view.window.notice('Speech model missing. Set RELAY_VOICE_MODEL or rebuild the Nix runtime.')
            return
        try:
            proc = subprocess.Popen([os.getenv('RELAY_RECORDER','pw-record'),'--raw',
                '--rate=16000','--channels=1','--format=s16','--latency=25ms','-'],
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        except OSError:
            view.window.notice('Unable to start the PipeWire recorder.')
            return
        self.proc = proc
        view.session.dictation = self
        self.cancelled = False
        self.preview = ''
        self.levels.clear()
        self.state = 'listening'
        self.started = time.monotonic()
        self.last_signal = self.last_audio = 0.
        self.timer = GLib.timeout_add(25,self.monitor)
        threading.Thread(target=self.capture,args=(proc,view.window.app.runtime.name),daemon=True).start()
        view.indicator()
        view.editor.grab_focus()

    def monitor(self):
        now = time.monotonic()
        if not self.recording:
            self.timer = None
            return False
        if now-self.started>=MAX_SECONDS or now-(self.last_audio or self.started)>5:
            self.timer = None
            self.stop()
            return False
        recent = tuple(self.levels)
        if recent and now-self.last_audio<.3:
            self.view.waveform.set_levels(tuple(v for _,v in recent),recent[-1][0]+1)
        else:
            self.view.waveform.set_levels(())
        return True

    def status(self):
        now = time.monotonic()
        seconds = int(now-self.started)
        hint = 'No signal' if seconds>=2 and now-self.last_signal>1.5 else 'Esc cancels'
        return f'{seconds//60}:{seconds%60:02d}  ·  {hint}'

    def stop(self,cancel=False):
        if not self.recording:
            return
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        self.cancelled = cancel
        if cancel:
            self.preview = ''
        self.state = 'transcribing'
        proc = self.proc
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            def watchdog():
                if proc.poll() is None:
                    proc.kill()
                return False
            GLib.timeout_add(1500,watchdog)
        if self.view.running:
            self.view.indicator()

    def partial(self,proc,pcm,root):
        # Previews are speculative. An older recording must never update the
        # next one, and only the full pass can change a user's draft.
        try:
            words = decode(pcm,root)
        except (KeyError,OSError,EOFError,wave.Error,subprocess.SubprocessError):
            return
        def show():
            if words and self.proc is proc and self.recording and self.view.running:
                self.preview = words
                self.view.indicator()
            return False
        GLib.idle_add(show)

    def capture(self,proc,root):
        pcm = bytearray()
        measured = 0
        meter = Meter()
        envelope = 0.
        count = 0
        worker = None
        next_preview = RATE*2
        text = message = ''
        try:
            with proc.stdout as stream:
                while len(pcm)<RATE*2*MAX_SECONDS:
                    chunk = stream.read1(FRAME)
                    if not chunk:
                        break
                    pcm.extend(chunk)
                    self.last_audio = time.monotonic()
                    # PipeWire reads need not end at a sample boundary. Keep
                    # incomplete frames, and smooth in audio time, not UI time.
                    while measured+FRAME<=len(pcm):
                        value = meter.read(pcm[measured:measured+FRAME])
                        measured += FRAME
                        envelope += (value-envelope)*(.82 if value>envelope else .25)
                        self.levels.append((count,envelope))
                        count += 1
                        if meter.signal:
                            self.last_signal = self.last_audio
                    if (measured>=next_preview and self.recording and self.last_signal
                            and self.last_audio-self.last_signal<1.2
                            and (not worker or not worker.is_alive())):
                        # Bound CPU and latency on long recordings. The live
                        # line follows the latest phrase, the final pass uses all audio.
                        tail = bytes(pcm[max(0,measured-RATE*2*10):measured])
                        worker = threading.Thread(target=self.partial,args=(proc,tail,root),daemon=True)
                        worker.start()
                        next_preview = measured+RATE*2
            if proc.poll() is None and len(pcm)>=RATE*2*MAX_SECONDS:
                proc.terminate()
            proc.wait(timeout=2)
            GLib.idle_add(self.stop,priority=GLib.PRIORITY_DEFAULT)
            if not self.cancelled:
                if not pcm:
                    message = 'No microphone stream. Check the default PipeWire input.'
                elif not self.last_signal:
                    message = 'No signal. Check microphone mute and input volume.'
                else:
                    text = decode(pcm,root)
                    if not text:
                        message = 'No speech detected. Try recording again.'
        except (KeyError,OSError,EOFError,wave.Error,subprocess.SubprocessError):
            message = 'Dictation failed. Check the input device and speech model.'
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            GLib.idle_add(self.finish,text,message,priority=GLib.PRIORITY_DEFAULT)

    def finish(self,text,message):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        self.state = self.proc = None
        self.preview = ''
        session = self.view.session
        session.dictation = None
        if session not in self.view.window.sessions:
            return False
        if text and not self.cancelled:
            buf = session.draft
            existing = buf.get_text(*buf.get_bounds(),True)
            buf.insert(buf.get_end_iter(),(' ' if existing and not existing[-1].isspace() else '')+text)
        if self.view.running:
            if message and not self.cancelled:
                self.view.window.notice(message)
            self.view.indicator()
        return False
