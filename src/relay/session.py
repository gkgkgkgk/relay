"""One terminal tab: its shell or agent process, state, draft and voice call."""
import os
from pathlib import Path
import signal
import threading
import time
import uuid
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Vte', '3.91')
from gi.repository import Gtk, Gdk, GLib, Pango, Vte
from relay import ICONS, ROOT
from relay.agents import antigravity, approvals, parsing
from relay.agents.activity import ATTENTION, COLORS, VOICE_KEYS, VoiceCall, foreground, infer, voice_status
from relay.data import archive, chats
from relay.ui import fx
from relay.ui.motion import CursorGlide
from relay.ui.widgets import box, brand_mark, color, dot, label


class Session:
    def __init__(self, window, argv=None, cwd=None, chat=None, title=""):
        self.window = window
        self.pid = None
        self.alias = title
        self.chat = chat
        self.cwd = cwd or window.path
        self.argv = argv
        self.name = Path(os.environ.get('SHELL') or '/bin/sh').name
        self.state = 'starting'
        self.explicit = None
        self.last_event = None
        self.status = Path(window.app.runtime.name)/uuid.uuid4().hex
        self.term = t = Vte.Terminal(hexpand=True, vexpand=True)
        t.set_cursor_shape(Vte.CursorShape.IBEAM)
        self.view = t
        self.glide = CursorGlide(t,enabled=lambda: not self.argv and
                                 self.name in ('bash','zsh','sh','fish','dash','nu','ksh'))
        self.draft = Gtk.TextBuffer()
        self.dictation = None
        self.voice_call = VoiceCall()
        self.voice_check = None
        self.dropped = {}
        self.image_refs = []
        self.read_size = 15
        self.read_family = 1
        self.direct = None
        # The CLI is showing its own interactive screen in the real terminal.
        self.native = False
        self.native_check = None
        self.scrollback = parsing.Scrollback()
        self.colors = {}
        self.ansi = {}
        self.bg_lines = set()
        self.live_bg = set()
        self.live_colors = {}
        self.sent_lines = set()
        self.prompt_history = []
        self.history_idx = None
        self.history_saved = ''
        self.queue = []
        self.queue_paused = False
        self.sending = False
        self.queue_after = 0
        self.navigating = False
        self.confirmed = None
        self.approval_key = None
        self.last_stop_at = 0
        self.last_footer_text = ''
        self.thread = None
        self.unread = False
        self.settle = None
        self.last_work = 0
        self.reply_pending = False
        self.resume_seen = None
        self.animate = True
        self.draft.connect('changed', self._draft_edited)
        t.set_scrollback_lines(50000)
        t.set_allow_hyperlink(True)
        t.set_audible_bell(False)
        self.zoom_terminal('0')
        self.dpi_handler = t.get_settings().connect('notify::gtk-xft-dpi',self.dpi_changed)
        t.set_cell_height_scale(1.12)
        palette = ('22272f f3868b 85d2ab e9c38d 86acf4 c3a3f5 7dcad3 d6dce5 '
                   '677382 ff999e a1e3bd f9d49a a4c6ff d2b9ff 93e2eb f5f7fc')
        t.set_clear_background(False)
        t.set_colors(color('#eeeeee'), color('#111111'), [color('#'+c) for c in palette.split()])
        self.inspect_at = 0
        t.connect('contents-changed',self.detect_launch)
        t.connect('child-exited', self.exited)
        t.connect('hyperlink-hover-uri-changed', lambda t,uri,*a: t.set_tooltip_text(uri))
        click = Gtk.GestureClick(button=1)
        click.connect('released', self.link)
        t.add_controller(click)
        self.spawn()

    def dpi_changed(self,*_):
        term = self.term
        # Fractional pixel sizes (11pt = 14.67px at 96dpi) can lose the
        # first scanline of a glyph on VTE repaints, even with full hinting.
        dpi = term.get_settings().get_property('gtk-xft-dpi')/1024
        pixels = round(11*(dpi if dpi>0 else 96)/72*self.zoom_step/10)
        term.set_font(Pango.FontDescription.from_string(f'Monospace {pixels}px'))

    def zoom_terminal(self,key):
        self.zoom_step = 10 if key=='0' else min(30,max(5,self.zoom_step+(-1 if key=='minus' else 1)))
        self.dpi_changed()

    def agent_active(self):
        if not self.pid or not self.brand or self not in self.window.sessions:
            return False
        try:
            return foreground(self.pid)[1] == self.brand.name
        except (OSError,ValueError,IndexError):
            return False

    def screen(self):
        return self.term.get_text_format(Vte.Format.TEXT) or ''

    @property
    def call(self):
        return self.voice_call.state

    @property
    def call_pending(self):
        return self.voice_call.pending

    def check_voice_soon(self):
        if self.voice_check is not None:
            return
        def check():
            self.voice_check = None
            if self in self.window.sessions:
                if self.update():
                    self.window.app.refresh()
                if self.window.active is self and self.window.composer:
                    self.window.composer.indicator()
            return False
        self.voice_check = GLib.timeout_add(80,check)

    def send_voice(self,action,automatic=False):
        call = self.voice_call
        call.request(action,time.monotonic(),automatic)
        key = 'mute' if action=='unmute' else action
        self.term.feed_child(VOICE_KEYS[self.brand.provider][key])
        self.check_voice_soon()

    def toggle_screen(self):
        """The live screen, only when an automatic voice toggle is safe to send.

        F6 also *starts* AGY voice. Never toggle from a cached status, a
        historical scroll position, or while a menu or prompt owns the keys."""
        if not self.agent_active():
            return None
        adj = self.term.get_vadjustment()
        if adj.get_value()+adj.get_page_size()<adj.get_upper()-.5:
            return None
        screen = self.screen()
        if (self.direct or self.sending or self.state=='approval' or approvals.parse(screen)
                or antigravity.needs_terminal(screen)):
            return None
        return screen

    def mute_background(self):
        if not self.voice_call.needs_mute() or (screen := Session.toggle_screen(self)) is None:
            return
        live = voice_status(self.brand.provider,screen)
        if live and live not in ('Muted','Connecting','Live'):
            self.send_voice('mute',automatic=True)

    def resume_call(self):
        """Unmute a call that Relay muted when you switched away, once you're back.

        One attempt per automatic mute, and only when the screen still shows it
        muted. A call you muted yourself stays muted."""
        view = self.window.composer
        if (not self.voice_call.needs_resume() or view and view.session is self and view.voice.state
                or (screen := Session.toggle_screen(self)) is None):
            return
        if voice_status(self.brand.provider,screen)=='Muted':
            self.send_voice('unmute',automatic=True)

    def check_native(self):
        """Return to the live view once the CLI's prompt is back for two frames."""
        if self.native_check is not None:
            return
        seen = []
        def check():
            back = not (self.agent_active() and parsing.cli_owns_screen(
                self.screen(),self.cursor_line(),self.brand))
            if back and not seen:
                seen.append(True)
                return True
            self.native_check = None
            if back and self.native:
                self.native = False
                if self in self.window.sessions:
                    self.window.restore_agent()
            return False
        self.native_check = GLib.timeout_add(160,check)

    def cursor_line(self):
        t = self.term
        col,row = t.get_cursor_position()
        line,_ = t.get_text_range_format(Vte.Format.TEXT,row,0,row,t.get_column_count()-1)
        return col,line or ''

    def capture_transcript(self,text):
        t = self.term
        adj = t.get_vadjustment()
        top = int(adj.get_upper()-adj.get_page_size())
        cols = t.get_column_count()
        h = self.scrollback
        previous = h.top
        h.top = top
        displaced = None
        # A resumed CLI can print several screens before its first frame.
        # Never import shell history from before a manually started agent.
        if previous is None and self.argv and self.argv[0] in parsing.BRANDS:
            previous = 0
        if previous is not None and top>previous and h.columns in (None,cols):
            raw,_ = t.get_text_range_format(Vte.Format.TEXT,max(previous,top-50000),0,top-1,cols-1)
            if raw:
                rows = parsing.transcript_lines(raw.splitlines())
                displaced = parsing.mask_images('\n'.join(rows),self.image_refs).split('\n') if rows else []
        h.capture(text,cols,displaced)

    def check_reply(self):
        # Inline sessions have real scrollback. Some full-screen CLIs instead
        # replace the entire grid with the tail of a completed response.
        h = self.scrollback
        if (h.top!=0 or self.direct or self.state not in ('unknown','completed')
                or len(h.previous)<max(4,self.term.get_row_count()//2)
                or self.reply_pending or h.checked==h.previous):
            return
        h.checked = h.previous
        self.reply_pending = True
        pid,project = self.pid,self.directory()
        known = self.chat.key if self.chat else None
        def done(body):
            self.reply_pending = False
            if (self in self.window.sessions and self.pid==pid and self.scrollback is h
                    and h.checked==h.previous and self.state in ('unknown','completed')
                    and h.recover_codex(parsing.mask_images(body,self.image_refs))):
                view = self.window.composer
                if view and view.session is self:
                    view.changed()
            return False
        def read():
            body = ''
            try:
                key = chats.live_key(pid) or known
                if key and key[0]=='codex':
                    recent = chats.recent_replies(project,key)
                    if recent:
                        body = recent[0][1]
            except (OSError,ValueError,TypeError,KeyError,archive.sqlite3.Error):
                pass
            finally:
                GLib.idle_add(done,body)
        threading.Thread(target=read,daemon=True).start()

    def detect_launch(self,t):
        # Catch a foreground change before GTK paints the first agent frame.
        if not self.pid:
            return
        if self.brand:
            if self.call_pending or self.call:
                self.check_voice_soon()
            if self.native:
                self.check_native()
                return
            if (self.window.active is not self or not self.window.composer) and not self.direct:
                screen = t.get_text_format(Vte.Format.TEXT) or ''
                if self.state!='approval' and not antigravity.needs_terminal(screen):
                    text = parsing.response(screen,self.cursor_line())
                    self.capture_colors()
                    self.capture_transcript(parsing.mask_images(text,self.image_refs))
            return
        if self.window.active is not self:
            return
        now = GLib.get_monotonic_time()
        if now < self.inspect_at:
            return
        self.inspect_at = now+12000
        try:
            if foreground(self.pid)[1] in parsing.BY_NAME and self.update():
                self.window.app.refresh()
        except (OSError,ValueError,IndexError):
            pass

    def _draft_edited(self, *_):
        if not getattr(self, '_navigating_history', False):
            self.history_idx = None

    def capture_colors(self):
        # Keep the CLI's own colors and background markers for lines in the shared view.
        try:
            html = self.term.get_text_format(Vte.Format.HTML) or ''
        except (GLib.Error,TypeError):
            return
        fgs, bgs = parsing.line_styles(html,self.ansi)
        while len(self.ansi)>3000:
            self.ansi.pop(next(iter(self.ansi)))
        self.colors.update(fgs)
        self.live_bg = bgs
        self.live_colors = fgs
        self.bg_lines.update(bgs)
        while len(self.colors)>3000:
            self.colors.pop(next(iter(self.colors)))
        while len(self.bg_lines)>2000:
            self.bg_lines.pop()

    def viewed(self):
        w = self.window
        return w.active is self and w.is_active() and w.get_visible()

    def finished(self):
        # Debounced: a working hint can blink off between redraws.
        self.settle = None
        if self not in self.window.sessions or self.state=='working' or self.state in ATTENTION:
            return False
        if not self.viewed():
            self.unread = True
            self.window.app.refresh()
        return False

    def spawn(self):
        env = ['RELAY_STATUS_FILE='+str(self.status), 'COLORTERM=truecolor',
               'PATH='+str(ROOT/'bin')+':'+os.environ['PATH']]
        shell = os.environ.get('SHELL') or '/bin/sh'
        self.term.spawn_async(Vte.PtyFlags.DEFAULT, str(self.cwd), self.argv or [shell], env,
                      GLib.SpawnFlags.SEARCH_PATH, None, None, -1, None, self.started, None)

    def link(self, gesture, n, x, y):
        if gesture.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            uri = self.term.check_hyperlink_at(x,y)
            if uri and uri.startswith(('https://','http://')):
                Gtk.UriLauncher(uri=uri).launch(self.window, None, None)

    @property
    def brand(self):
        if self.argv and self.argv[0] in parsing.BRANDS:
            return parsing.BRANDS[self.argv[0]]
        return parsing.BY_NAME.get(self.name)

    @property
    def title(self):
        if self.alias:
            return self.alias
        if self.brand:
            return self.thread or 'New chat'
        return self.name

    def started(self, term, pid, error, *_):
        if error:
            self.state = 'failed'
            self.chat = None
            term.feed(str(error).encode())
            self.window.app.refresh()
        elif self not in self.window.sessions:
            self.stop(pid)
        else:
            self.pid = pid
            self.window.app.poll()

    def exited(self, term, status):
        self.pid = None
        self.voice_call = VoiceCall()
        if self not in self.window.sessions:
            return
        if self.argv:
            self.argv = self.chat = None
            self.glide.cancel()
            self.alias = ''
            code = os.waitstatus_to_exitcode(status)
            term.feed(f'\r\n[Process exited with status {code}]\r\n'.encode())
            GLib.idle_add(self.restart)
        else:
            self.window.remove(self)

    def restart(self):
        if self in self.window.sessions:
            self.spawn()
        return False

    def directory(self):
        if self.pid:
            try:
                cwd = Path(f'/proc/{self.pid}/cwd').readlink()
                if cwd.is_dir():
                    return cwd
            except OSError:
                pass
        return self.cwd

    def stop(self, pid=None):
        if pid or self.pid:
            try:
                os.kill(pid or self.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass

    def update(self):
        if not self.pid:
            return False
        old = self.name, self.state
        old_call = self.voice_call.label
        try:
            name, agent = foreground(self.pid)
            self.name = agent or name
        except (OSError, ValueError, IndexError):
            agent = None
            state = 'unknown'
        else:
            state = 'shell'
            if agent:
                t = self.term
                adj = t.get_vadjustment()
                at_bottom = adj.get_value()+adj.get_page_size()>=adj.get_upper()-.5
                screen = (t.get_text_format(Vte.Format.TEXT) or '') if at_bottom else ''
                state = 'approval' if agent=='Antigravity' and antigravity.needs_terminal(screen) else infer(screen)
        if not agent or self.name!=old[0]:
            self.voice_call = VoiceCall()
            self.native = False
        elif self.native:
            self.check_native()
        if agent and self.brand and self.brand.provider in VOICE_KEYS:
            self.voice_call.observe(self.brand.provider,screen,time.monotonic(),
                                    not at_bottom or self.direct or state=='approval')
            if self.window.active is not self or not self.window.is_active():
                self.mute_background()
            else:
                self.resume_call()
        if agent and self.name != old[0]:
            self.explicit = None
        try:
            stat = self.status.stat()
            revision = stat.st_ino, stat.st_mtime_ns
            if revision != self.last_event:
                with self.status.open() as f:
                    event = f.read(32).strip()
                self.last_event = revision
                if event in COLORS:
                    self.explicit = None if event == 'unknown' else event
        except OSError:
            pass
        if self.name!=old[0]:
            self.thread = None
            self.last_footer_text = ''
            self.colors.clear()
            self.ansi.clear()
            self.bg_lines.clear()
            self.sent_lines.clear()
            self.confirmed = None
            self.direct = None
            if self.queue:
                self.queue_paused = True
            self.scrollback = parsing.Scrollback()
            if agent:
                picker = chats.resume_picker(self.pid)
                if picker and picker!=self.resume_seen:
                    self.resume_seen = picker
                    GLib.idle_add(self.window.resume_picker,self,*picker)
            else:
                self.resume_seen = None
        # Claude redraws the spinner between tool calls. Hold only inferred
        # activity through brief gaps. Explicit events and menus win at once.
        now = GLib.get_monotonic_time()
        if agent=='Claude Code' and not self.explicit:
            if state=='working':
                self.last_work = now
            elif (state=='unknown' and old==(self.name,'working') and now-self.last_work<1800000
                  and not approvals.parse(screen) and not parsing.finished_turn(screen)):
                state = 'working'
        else:
            self.last_work = 0
        self.state = self.explicit or state
        if agent=='Codex':
            self.check_reply()
        menu = approvals.parse(self.screen()) if self.state=='approval' else None
        key = (menu.signature,menu.selected.number) if menu and menu.selected else None
        menu_changed = key!=self.approval_key
        self.approval_key = key
        if self.confirmed and not menu and not approvals.parse(self.screen()):
            self.confirmed = None
        if old[1]=='working' and self.state!='working' and self.settle is None:
            self.settle = GLib.timeout_add(1200,self.finished)
        elif self.state=='working' and self.settle is not None:
            GLib.source_remove(self.settle)
            self.settle = None
        return menu_changed or old_call!=self.voice_call.label or old != (self.name, self.state)

    def row(self, subtitle=False):
        row = box(spacing=9)
        brand = self.brand
        if brand:
            row.append(brand_mark(brand))
        elif self.name in ('bash','sh','zsh','fish','dash','nu','ksh'):
            row.append(Gtk.Image.new_from_file(str(ICONS/'terminal.svg')))
            if self.state not in ('shell','starting','unknown','working'):
                row.append(dot(COLORS[self.state]))
        else:
            row.append(dot(COLORS[self.state]))
        title = self.title
        if self.alias and self.name != self.alias and not brand:
            title += ' · '+self.name
        if brand:
            # The thread is the name. The harness is context.
            text = box(True,hexpand=True,valign=Gtk.Align.CENTER)
            text.append(label(title,'thread',max_width_chars=36 if subtitle else 20,tooltip_text=title))
            text.append(label(brand.name,'harness'))
            row.append(text)
        else:
            row.append(label(title,hexpand=True,max_width_chars=36 if subtitle else 18))
        if self.state=='working':
            row.append(fx.Loader(brand.provider if brand else 'terminal',15,valign=Gtk.Align.CENTER,
                                 tooltip_text='Working'))
        elif self.state not in ('shell','starting','unknown'):
            if brand:
                row.append(dot(COLORS[self.state]))
            row.append(label(self.state,'small'))
        elif self.state=='unknown' and subtitle:
            row.append(label('Unknown','small'))
        if self.call or self.call_pending:
            muted = self.call=='Muted'
            badge = Gtk.Image(file=str(ICONS/('mic-muted.svg' if muted else 'voice.svg')))
            badge.set_tooltip_text('Voice · '+self.voice_call.label)
            row.append(badge)
            away = self.window.active is not self or not self.window.is_active()
            if self.voice_call.warning or (away and not muted and not self.call_pending):
                row.append(label('Check mic','voice-warning'))
        if self.unread and self.state not in ATTENTION:
            row.append(fx.unread_mark(brand.accent if brand else self.window.accent))
        return row
