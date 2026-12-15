"""Offline, hold-to-talk dictation. No terminal input or network access."""
import array
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import wave

from gi.repository import GLib


def transcribe(path):
    # Don't let the model hallucinate text on an empty input or a silent mic.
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
        self.state = None
        self.holding = False
        self.limit = None
        self.proc = None
        self.keyboard = False

    def available(self):
        return bool(os.getenv('RELAY_VOICE_MODEL') and not self.view.sending
                    and not self.state and not self.view.session.direct)

    def button_down(self,*_):
        if not self.hold():
            self.view.window.notice('Local dictation unavailable. Check the voice runtime and audio input.')

    def button_up(self,*_):
        if not self.keyboard:
            self.release()

    def hold(self,from_key=False):
        if self.holding:
            return True
        if not self.available():
            return False
        root = self.view.window.app.runtime.name
        with tempfile.NamedTemporaryFile(dir=root,suffix='.wav',delete=False) as f:
            path = Path(f.name)
        try:
            proc = subprocess.Popen([os.getenv('RELAY_RECORDER','pw-record'),'--rate=16000',
                '--channels=1','--format=s16',str(path)],stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except OSError:
            path.unlink(missing_ok=True)
            return False
        self.path,self.proc = path,proc
        self.state,self.holding,self.keyboard = 'listening',True,from_key
        self.started = GLib.get_monotonic_time()
        self.limit = GLib.timeout_add(150,self.monitor)
        self.view.indicator()
        return True

    def monitor(self):
        if self.proc.poll() is not None or GLib.get_monotonic_time()-self.started>=120_000_000:
            self.limit = None
            self.release()
            return False
        return True

    def release(self,cancel=False):
        if not self.holding:
            return
        if self.limit:
            GLib.source_remove(self.limit)
            self.limit = None
        self.holding = False
        self.state = 'transcribing'
        proc,path = self.proc,self.path
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
        if self.view.running:
            self.view.indicator()
        def worker():
            text = message = ''
            try:
                try:
                    status = proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
                if not cancel:
                    # pw-record exits 1 on SIGINT even after finalizing a valid WAV.
                    if status and path.stat().st_size<=44:
                        message = 'Could not record. Check your PipeWire microphone.'
                    else:
                        text = transcribe(path)
                        if not text:
                            message = 'No speech detected. Hold the mic while speaking.'
            except (KeyError,OSError,EOFError,wave.Error,subprocess.SubprocessError):
                message = 'Dictation failed. Check the microphone and local speech model.'
            finally:
                path.unlink(missing_ok=True)
                GLib.idle_add(self.finish,text,message)
        threading.Thread(target=worker,daemon=True).start()

    def finish(self,text,message):
        self.state = self.proc = None
        session = self.view.session
        if session not in self.view.window.sessions:
            return False
        if text:
            buf = session.draft
            existing = buf.get_text(*buf.get_bounds(),True)
            buf.insert(buf.get_end_iter(),(' ' if existing and not existing[-1].isspace() else '')+text)
        if self.view.running:
            if message:
                self.view.window.notice(message)
            self.view.indicator()
        return False
