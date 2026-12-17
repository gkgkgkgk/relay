"""A level-only microphone meter for the voice call orb.

During a provider's native call the provider owns the audio. If it has no
meter, Relay can open a second reader on the default PipeWire source while
the call is listening to you. Each 10 ms frame becomes one number, then the
audio is dropped: nothing is recorded, written to disk or sent anywhere.
"""
import os
import signal
import subprocess
import threading
import time

from relay.ui.dictation import Meter, RATE

FRAME = RATE*2//100   # 10 ms of mono signed 16-bit PCM


def wanted(call,active,focused,animate,dictating):
    """Whether the orb can follow a level in the current tab.

    Only while the provider reports that it is listening, with no mute, toggle
    or warning in flight, in the focused window's visible tab, with motion
    enabled and no local dictation using the microphone."""
    return bool(call is not None and (call.started_here or call.current_level is not None)
                and call.controls_visible
                and call.state=='Listening' and not call.pending
                and not call.paused and not call.warning
                and active and focused and animate and not dictating)


class MicMeter:
    """Reads levels from `pw-record` on a thread. `level` is 0..1."""
    def __init__(self):
        self.proc = None
        self.level = 0.0
        self.heard = 0.0     # monotonic time of the last chunk
        self.failed = False

    @property
    def current_level(self):
        return self.level if time.monotonic()-self.heard<.2 else 0.

    @property
    def running(self):
        return self.proc is not None

    def start(self):
        if self.proc is not None or self.failed:
            return
        try:
            proc = subprocess.Popen([os.getenv('RELAY_RECORDER','pw-record'),'--raw',
                '--rate=16000','--channels=1','--format=s16','--latency=10ms','-'],
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        except OSError:
            # No PipeWire recorder: the orb keeps its idle breathing.
            self.failed = True
            return
        self.proc = proc
        self.heard = 0.
        self.level = 0.0
        threading.Thread(target=self.read,args=(proc,),daemon=True).start()

    def stop(self):
        proc,self.proc = self.proc,None
        self.level = 0.0
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.send_signal(signal.SIGTERM)
            except OSError:
                pass
        def reap():
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        threading.Thread(target=reap,daemon=True).start()

    def read(self,proc):
        meter = Meter(frame_ms=10)
        envelope = 0.0
        pending = b''
        try:
            with proc.stdout as stream:
                while self.proc is proc:
                    chunk = stream.read1(FRAME*4)
                    if not chunk:
                        break
                    pending += chunk
                    while len(pending)>=FRAME:
                        value = meter.read(pending[:FRAME])
                        pending = pending[FRAME:]
                        envelope += (value-envelope)*(.7 if value>envelope else .18)
                    if self.proc is proc:
                        self.level = envelope
                        self.heard = time.monotonic()
        except (OSError,ValueError):
            pass
        finally:
            if self.proc is proc:
                # The recorder died on its own: don't restart it in a loop.
                self.proc = None
                self.failed = True
                self.level = 0.0
                try:
                    proc.wait(timeout=.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
