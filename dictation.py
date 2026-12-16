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


def level(pcm):
    """Logarithmic RMS, with silence at zero and headroom for quiet mics."""
    samples = array.array('h',pcm)
    if not samples:
        return 0.
    rms = math.sqrt(sum(x*x for x in samples)/len(samples))
    return min(1.,max(0.,20*math.log10(max(1,rms)/12)/57))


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
        self.levels = deque(maxlen=36)
        self.started = self.last_audio = self.last_signal = 0.
        self.cancelled = False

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
        if self.state or view.sending or view.session.direct:
            return
        if not Path(os.getenv('RELAY_VOICE_MODEL','')).is_file():
            view.window.notice('Speech model missing. Rebuild the Relay runtime.')
            return
        try:
            proc = subprocess.Popen([os.getenv('RELAY_RECORDER','pw-record'),'--raw',
                '--rate=16000','--channels=1','--format=s16','--latency=50ms','-'],
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        except OSError:
            view.window.notice('Unable to start the PipeWire recorder.')
            return
        self.proc = proc
        view.session.dictation = self
        self.cancelled = False
        self.levels.clear()
        self.state = 'listening'
        self.started = time.monotonic()
        self.last_signal = self.last_audio = 0.
        self.timer = GLib.timeout_add(40,self.monitor)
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
        self.view.waveform.set_levels(tuple(self.levels) if now-self.last_audio<.3 else ())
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

    def capture(self,proc,root):
        pcm = bytearray()
        text = message = ''
        try:
            with proc.stdout as stream:
                while len(pcm)<RATE*2*MAX_SECONDS:
                    chunk = stream.read1(1600)
                    if not chunk:
                        break
                    pcm.extend(chunk)
                    value = level(chunk[:len(chunk)//2*2])
                    self.levels.append(value)
                    self.last_audio = time.monotonic()
                    if value>.06:
                        self.last_signal = self.last_audio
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
                    # Close the WAV header before passing the file to Whisper.
                    with tempfile.NamedTemporaryFile(dir=root,suffix='.wav') as f:
                        with wave.open(f,'wb') as wav:
                            wav.setparams((1,2,RATE,0,'NONE',''))
                            wav.writeframes(pcm[:len(pcm)//2*2])
                        f.flush()
                        text = transcribe(f.name)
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
