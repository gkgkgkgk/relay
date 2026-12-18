"""One terminal tab: its shell or agent process, state, draft and voice call."""
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
import os
from pathlib import Path
import shutil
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
from relay.agents.activity import ATTENTION, COLORS, VOICE_KEYS, VoiceCall, foreground, infer, voice_controls
from relay.data import archive, chats, questions, seen
from relay.data.tracks import near_limit, stopped_at_limit
from relay.ui import fx
from relay.ui.motion import CursorGlide
from relay.ui.widgets import box, brand_mark, color, dot, label

_TAB_IDS = itertools.count(1)
_CODEX_READS = ThreadPoolExecutor(max_workers=2,thread_name_prefix='relay-questions')


def _with_note(arg):
    """Add Relay's connection note to Codex instructions Relay passes itself."""
    from relay.connection import AGENT_NOTE
    if not arg.startswith('developer_instructions='):
        return arg
    try:
        text = json.loads(arg.split('=',1)[1])
    except ValueError:
        return arg
    return 'developer_instructions='+json.dumps(text+'\n\n'+AGENT_NOTE,ensure_ascii=False)


class Session:
    def __init__(self, window, argv=None, cwd=None, chat=None, title=""):
        self.window = window
        self.pid = None
        # Names this tab to its agents' Relay connection.
        self.key = uuid.uuid4().hex[:12]
        # A short public id agents can name tabs by. The key stays private.
        self.tab_id = next(_TAB_IDS)
        self.relay_calls = []
        self.opened_by = None       # the agent tab that asked Relay to open this one
        self.opened_tabs = []       # when this tab's agent opened others
        self.displays = []          # what this tab's agent showed the user, oldest first
        self.display_process = None # the agent process that showed them: the chat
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
        # Every tab has the same header line as an agent's chat: what runs
        # there, its name on the wall, and on the right the pill that shows
        # which agents share it.
        self.head = Gtk.Box(spacing=10)
        self.head.add_css_class('tab-head')
        icon = Gtk.Image(file=str(ICONS/'terminal.svg'),pixel_size=13)
        icon.add_css_class('signature')
        self.head.append(icon)
        self.head_title = Gtk.Label(label=self.name)
        self.head_title.add_css_class('title')
        self.head.append(self.head_title)
        self.head_tab = Gtk.Label(visible=False,ellipsize=Pango.EllipsizeMode.END,max_width_chars=40)
        self.head_tab.add_css_class('tab-name')
        self.head.append(self.head_tab)
        self.head.append(Gtk.Box(hexpand=True))
        self.head_end = Gtk.Box(spacing=8,valign=Gtk.Align.CENTER)
        self.head.append(self.head_end)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        column.add_css_class('term-column')
        column.append(self.head)
        column.append(t)
        self.view = Gtk.Overlay(child=column)
        self.links_choosing = None   # the link whose choices are open in the pill
        self.limit_line = False      # the usage limit its agent stopped at; False until first seen
        self.near_line = None        # a warning on screen that a limit is close
        self.near_shown = None       # the limit window the handoff offer is showing for
        self.near_ack = None         # the window the user answered it for: not again until the next
        self.link_pill = None
        self.link_glow = None
        self.glide = CursorGlide(t,enabled=lambda: not self.argv and
                                 self.name in ('bash','zsh','sh','fish','dash','nu','ksh'))
        self.draft = Gtk.TextBuffer()
        self.dictation = None
        self.voice_call = VoiceCall()
        self.voice_check = None
        self.dropped = {}
        self.image_refs = []
        self.direct = None
        # The CLI is showing its own interactive screen in the real terminal.
        self.scrollback = parsing.Scrollback()
        # Code blocks of the chat's recent replies, read from its CLI's log.
        self.code_blocks = []
        self.code_read_at = 0
        self.code_reading = False
        # Images the agent looked at, read from its CLI's log as it grows.
        self.seen = []
        self.seen_reader = None
        self.seen_read_at = 0
        self.seen_reading = False
        # Earlier turns, loaded from the CLI's log as you scroll up past what it drew.
        self.earlier_reading = False
        self.earlier_done = False
        self.earlier_left = None    # turns from the log not yet shown, once the screen is placed
        self.colors = {}
        self.ansi = {}
        self.bg_lines = set()
        self.bg_colors = {}         # line -> its main background color, for diff lines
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
        # What Relay last put in the CLI's input, to restore on Esc.
        self.inserted = ''
        self.leaving_input = False
        self.navigating = False
        self.confirmed = None
        self.approval_key = None
        self.last_stop_at = 0
        self.quota_reading = None
        self.thread = None
        self.unread = False
        self.settle = None
        self.last_work = 0
        self.reply_pending = False
        self.codex_events = questions.CodexEvents()
        self.reading_events = False
        self.question = self.dismissed_question = self.codex_turn = None
        self.resume_seen = None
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
        controls = voice_controls(self.brand.provider,screen)
        if controls and controls.can_mute and controls.state not in ('Muted','Connecting','Live'):
            self.send_voice('mute',automatic=True)

    def resume_call(self):
        """Unmute a call that Relay muted when you switched away, once you're back.

        One attempt per automatic mute, and only when the screen still shows it
        muted. A call you muted yourself stays muted."""
        view = self.window.composer
        if (not self.voice_call.needs_resume() or view and view.session is self and view.voice.state
                or (screen := Session.toggle_screen(self)) is None):
            return
        controls = voice_controls(self.brand.provider,screen)
        if controls and controls.can_mute and controls.state=='Muted':
            self.send_voice('unmute',automatic=True)

    def cursor_line(self):
        t = self.term
        col,row = t.get_cursor_position()
        line,_ = t.get_text_range_format(Vte.Format.TEXT,row,0,row,t.get_column_count()-1)
        return col,line or ''

    def refresh_code(self):
        """Read the code blocks of this chat's recent replies from its CLI's
        log, every few seconds while the agent isn't working: the CLI draws them
        without their fences, so the view can't otherwise tell code from prose."""
        now = time.monotonic()
        provider = self.brand.provider if self.brand else None
        if (provider not in ('claude','codex') or self.code_reading or now<self.code_read_at
                or self.state=='working' or not self.pid):
            return
        self.code_reading,self.code_read_at = True,now+3
        pid,project,known = self.pid,self.directory(),self.chat.key if self.chat else None
        def done(blocks):
            self.code_reading = False
            if blocks is not None and blocks!=self.code_blocks and self.pid==pid:
                self.code_blocks = blocks
                view = self.window.composer
                if view and view.session is self:
                    view.changed()
            return False
        def read():
            blocks = None
            try:
                key = chats.live_key(pid) or known
                if key and key[0]==provider:
                    blocks = parsing.code_blocks([body for _,body in chats.recent_replies(project,key)[:16]])
            except (OSError,ValueError,TypeError,KeyError):
                pass
            finally:
                GLib.idle_add(done,blocks)
        threading.Thread(target=read,daemon=True).start()

    def refresh_seen(self):
        """Read the images the agent looked at from its CLI's log, every couple
        of seconds, while it works too: only what the log gained is read."""
        now = time.monotonic()
        provider = self.brand.provider if self.brand else None
        runtime = getattr(self.window.app,'runtime',None)
        if (provider not in ('claude','codex') or self.seen_reading or now<self.seen_read_at
                or not self.pid or runtime is None):
            return
        self.seen_reading,self.seen_read_at = True,now+2
        if self.seen_reader is None:
            self.seen_reader = seen.Reader(Path(runtime.name)/'seen'/self.key)
        pid,project,known,reader = self.pid,self.directory(),self.chat.key if self.chat else None,self.seen_reader
        def done(items):
            self.seen_reading = False
            if items is not None and items is not self.seen and self.pid==pid:
                self.seen = items
                for view in (self.window.composer,getattr(self.window.wall.tile(self),'live',None)):
                    if view and view.session is self:
                        view.changed()
                        view.render_relay()
            return False
        def read():
            items = None
            try:
                key = chats.live_key(pid) or known
                log = chats.log_for(project,key) if key and key[0]==provider else None
                if log:
                    items = reader.read(log)
            except (OSError,ValueError,TypeError,KeyError):
                pass
            finally:
                GLib.idle_add(done,items)
        threading.Thread(target=read,daemon=True).start()

    EARLIER_BATCH = 24

    def load_earlier(self,loaded):
        """Put the turns from before the oldest part of the chat on screen above
        it, a batch at a time, read from the CLI's log. Reads more of a long log
        only as far as it takes to find where the screen begins."""
        provider = self.brand.provider if self.brand else None
        if provider not in ('claude','codex') or self.earlier_reading or self.earlier_done or not self.pid:
            return
        h = self.scrollback
        first = not h.prepended
        if self.earlier_left is not None:
            # Placed already: the log only grows at its end, so the rest is known.
            self.show_earlier(self.earlier_left,first,loaded)
            return
        self.earlier_reading = True
        shown = (h.history or h.previous)[:600]
        pid,project,known = self.pid,self.directory(),self.chat.key if self.chat else None
        def done(before,complete):
            self.earlier_reading = False
            if self.pid!=pid or self.scrollback is not h:
                return False
            if before is None:
                # The screen couldn't be placed in the log: add nothing rather than repeat a turn.
                self.earlier_done = complete
                return False
            self.show_earlier(before,first,loaded)
            return False
        def read():
            before,complete = None,True
            try:
                key = chats.live_key(pid) or known
                if key and key[0]==provider:
                    limit = 4_000_000
                    while True:
                        turns,complete = chats.turns(project,key,limit)
                        before = parsing.earlier_turns(turns,shown,provider)
                        if before is not None or complete:
                            break
                        limit *= 4
                    if before is not None and not complete:
                        # Placed within the end of a long log: everything before it, from all of it.
                        after = len(turns)-len(before)
                        turns,complete = chats.turns(project,key,None)
                        before = turns[:len(turns)-after]
            except (OSError,ValueError,TypeError,KeyError,MemoryError):
                before = None
            finally:
                GLib.idle_add(done,before,complete)
        threading.Thread(target=read,daemon=True).start()

    def show_earlier(self,before,first,loaded):
        """The newest batch of the earlier turns, above everything else."""
        h = self.scrollback
        batch,self.earlier_left = before[-self.EARLIER_BATCH:],before[:-self.EARLIER_BATCH]
        lines = parsing.render_turns(batch,self.brand.provider)
        # A long message of yours stays one block across its blank lines.
        for role,body in batch:
            if role=='user':
                self.sent_lines.update(l.strip() for l in body.split('\n') if l.strip())
        while len(self.sent_lines)>2000:
            self.sent_lines.pop()
        if first and lines:
            lines += [f'── Earlier in this chat, from {self.brand.name}\'s log ──','']
        if not self.earlier_left:
            self.earlier_done = True
            if lines or h.prepended:
                lines[:0] = ['── Start of this chat ──','']
        if lines:
            h.prepend(lines)
        loaded(len(lines))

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

    def check_codex_events(self):
        # Codex delivers asynchronous questions without opening a terminal
        # menu. Read only this tab's writer-locked thread, off the GTK loop.
        if self.reading_events:
            return
        self.reading_events = True
        pid,project = self.pid,self.directory()
        reader = self.codex_events
        def done(value,turn):
            self.reading_events = False
            if self.pid!=pid or reader is not self.codex_events or self not in self.window.sessions:
                return False
            self.codex_turn = turn
            if self.question!=value:
                self.question = value
                active = self.window.composer
                if active and active.session is self:
                    active.changed()
            return False
        def read():
            try:
                value = reader.read(pid,project)
                turn = reader.turn
            except (OSError,ValueError,archive.sqlite3.Error):
                value = turn = None
            GLib.idle_add(done,value,turn)
        _CODEX_READS.submit(read)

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
        fgs, bgs = parsing.line_styles(html,self.ansi,self.bg_colors)
        while len(self.bg_colors)>3000:
            self.bg_colors.pop(next(iter(self.bg_colors)))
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
        on_screen = w.active is self or w.wall.tile(self) is not None
        return on_screen and w.is_active() and w.get_visible()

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
        path = str(ROOT/'bin')+':'+os.environ.get('PATH','')
        env = ['RELAY_STATUS_FILE='+str(self.status), 'COLORTERM=truecolor']
        connection = self.window.app.connection
        if connection:
            # Agents started here reach Relay through its connection.
            env += [f'{k}={v}' for k,v in connection.env(self).items()]
            path = str(ROOT/'bin'/'connect')+':'+path
        env.append('PATH='+path)
        shell = os.environ.get('SHELL') or '/bin/sh'
        argv = self.argv or [shell]
        if connection and argv[0] in ('claude','codex'):
            # Agents Relay starts itself go through the same wrappers as typed ones.
            argv = [str(ROOT/'bin'/'connect'/argv[0]),*argv[1:]]
            argv = [_with_note(a) for a in argv]
        self.term.spawn_async(Vte.PtyFlags.DEFAULT, str(self.cwd), argv, env,
                      GLib.SpawnFlags.SEARCH_PATH, None, None, -1, None, self.started, None)

    def link(self, gesture, n, x, y):
        if gesture.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK:
            uri = self.term.check_hyperlink_at(x,y)
            if uri and uri.startswith(('https://','http://')):
                Gtk.UriLauncher(uri=uri).launch(self.window, None, None)

    # Text and motion are Relay-wide settings, shared by every chat.
    @property
    def read_size(self):
        return self.window.app.prefs.read_size

    @property
    def read_family(self):
        return self.window.app.prefs.read_family

    @property
    def animate(self):
        return self.window.app.prefs.animate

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
            self.queue.clear()
            self.queue_paused = False
            self.dropped.clear()
            self.image_refs.clear()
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

    def cleanup(self):
        # What this chat showed goes with it.
        runtime = getattr(getattr(getattr(self,'window',None),'app',None),'runtime',None)
        if runtime is not None:
            shutil.rmtree(Path(runtime.name)/'shown'/self.key,ignore_errors=True)
            shutil.rmtree(Path(runtime.name)/'seen'/self.key,ignore_errors=True)
        if self.settle is not None:
            GLib.source_remove(self.settle)
            self.settle = None
        if self.voice_check is not None:
            GLib.source_remove(self.voice_check)
            self.voice_check = None
        self.glide.cancel()
        try:
            self.status.unlink(missing_ok=True)
        except OSError:
            pass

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
                if at_bottom and self.brand:
                    # Stopped at a usage limit, its work is loose for other chats.
                    line = None if state=='working' else stopped_at_limit(screen)
                    if line!=self.limit_line:
                        self.limit_line = line
                        GLib.idle_add(lambda: self.window.limit_changed(self,line) or False)
                    near = None if line else near_limit(screen)
                    if near!=self.near_line:
                        self.near_line = near
                        GLib.idle_add(lambda: self.window.limits_changed() or False)
        if not agent or self.name!=old[0]:
            self.voice_call = VoiceCall()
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
            if old[0]=='Codex':
                self.codex_events = questions.CodexEvents()
                self.question = self.dismissed_question = self.codex_turn = None
            self.thread = None
            self.quota_reading = None
            self.colors.clear()
            self.ansi.clear()
            self.bg_lines.clear()
            self.live_bg.clear()
            self.live_colors.clear()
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
        # Claude and Codex redraw the spinner between tool calls. Hold inferred
        # activity through brief gaps. Explicit events and menus win at once.
        now = GLib.get_monotonic_time()
        if agent in ('Claude Code','Codex') and not self.explicit:
            if state=='working':
                self.last_work = now
            elif (state=='unknown' and ((agent=='Codex' and self.codex_turn) or
                  (old==(self.name,'working') and now-self.last_work<1800000))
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

    def shared_with(self):
        """Links from agents to this terminal, newest first."""
        conn = self.window.app.connection
        if not conn or self.brand:
            return []
        return [l for l in reversed(conn.links_of(self)) if l.term is self]

    def render_links(self):
        """The corner pill: which agents can view or use this terminal.
        Click it to change that or go to the agent."""
        from relay.ui import links as link_ui
        shared = self.shared_with()
        drawn = (tuple((l.agent.tab_id,l.agent.title,l.level) for l in shared),self.links_choosing)
        if drawn==getattr(self,'links_drawn',()) and (self.link_pill is None or
                                                     self.link_pill.get_visible()==bool(shared)):
            return
        self.links_drawn = drawn
        if not shared:
            if self.link_pill:
                self.link_pill.set_visible(False)
            return
        if self.link_pill is None:
            pill = self.link_pill = Gtk.MenuButton(valign=Gtk.Align.CENTER,has_frame=False,can_focus=False)
            pill.add_css_class('link-pill')
            pop = Gtk.Popover(has_arrow=False)
            pop.add_css_class('link-pop')
            pill.set_popover(pop)
            def closed(*_):
                if self.links_choosing is not None:
                    self.links_choosing = None
                    GLib.idle_add(lambda: self.render_links() or False)
            pop.connect('closed',closed)
            self.head_end.prepend(pill)
        pill = self.link_pill
        pill.set_visible(True)
        on = [l for l in shared if l.level!='off']
        marks = box(spacing=4)
        marks.append(Gtk.Image(file=str(ICONS/'relay-mark.svg'),pixel_size=11))
        for l in on[:3]:
            marks.append(link_ui.mark(l.agent.brand))
        if not on:
            marks.append(label('Off','small'))
        pill.set_child(marks)
        if on:
            pill.remove_css_class('off')
        else:
            pill.add_css_class('off')
            pill.remove_css_class('fresh')
        pill.set_tooltip_text('\n'.join(f'{l.agent.title} · {link_ui.agent_name(l)} '
                                         f'{link_ui.LEVEL_HELP[l.level]}' for l in shared))
        pop = pill.get_popover()
        body = box(True,spacing=6)
        body.append(label('Agents with access to this terminal','relay-log-title'))
        conn = self.window.app.connection
        def clicked(widget,action):
            press = Gtk.GestureClick()
            press.connect('released',lambda *_: GLib.idle_add(lambda: action() or False))
            widget.add_controller(press)
        for l in shared:
            row = link_ui.link_row(l,self)
            row.add_css_class('relay-row')
            def toggle(l=l):
                self.links_choosing = None if self.links_choosing==l.key else l.key
                self.render_links()
            clicked(row,toggle)
            body.append(row)
            if self.links_choosing==l.key:
                for line,choice in link_ui.choice_rows(l,self):
                    def chosen(l=l,choice=choice):
                        self.links_choosing = None
                        if choice=='go':
                            pop.popdown()
                            l.agent.window.select(l.agent)
                        elif choice!=l.level:
                            conn.set_level(l.agent,l.term,choice)
                        else:
                            self.render_links()
                    clicked(line,chosen)
                    body.append(line)
        pop.set_child(body)

    def render_head(self,on_wall=False):
        """The header names what runs here, and on the wall which tab this is."""
        if self.head_title.get_text()!=self.name:
            self.head_title.set_text(self.name)
        self.head_tab.set_text(f'·  {self.title}')
        self.head_tab.set_visible(on_wall)

    def glow_links(self):
        """The pill brightens while an agent reads or types here."""
        if not self.link_pill or self.link_pill.has_css_class('off'):
            return
        self.link_pill.add_css_class('fresh')
        if self.link_glow:
            GLib.source_remove(self.link_glow)
        def settle():
            self.link_glow = None
            if self.link_pill:
                self.link_pill.remove_css_class('fresh')
            return False
        self.link_glow = GLib.timeout_add(1400,settle)

    def row(self, subtitle=False, index=None):
        row = box(spacing=9)
        if index is not None:
            row.append(label(str(index),'tab-num',valign=Gtk.Align.CENTER))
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
        shared = [l for l in self.shared_with() if l.level!='off']
        if shared:
            from relay.ui import links as link_ui
            marks = box(spacing=2,valign=Gtk.Align.CENTER)
            marks.add_css_class('link-marks')
            for l in shared[:3]:
                marks.append(link_ui.mark(l.agent.brand,'x-small'))
            row.append(marks)
        if self.unread and self.state not in ATTENTION:
            row.append(fx.unread_mark(brand.accent if brand else self.window.accent))
        return row
