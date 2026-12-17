import shutil
import threading
import unicodedata
import chats
import actions
import interface
import attachments
import agy_prompt
import archive
import approvals
import fx
import usage
import shlex
import time
import math
import os
from pathlib import Path
import signal
import sys
import tempfile
import uuid

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Vte', '3.91')
from gi.repository import Gtk, Gdk, Gio, GLib, Pango, Vte
from activity import ATTENTION, COLORS, VOICE_KEYS, VoiceCall, foreground, infer, voice_status
from preview import content, document
from motion import CursorGlide

ROOT = Path(__file__).resolve().parent
VERSION = '0.19.0'
GLib.set_application_name('Relay')
V = Gtk.Orientation.VERTICAL
KEYS = {
    'm': ('Read response','read_response'),
    'l': ('Project chats and handoffs', 'history'),
    'u': ('Harness usage', 'usage'),
    't': ('New terminal', 'new'), 'w': ('Close terminal', 'close_tab'),
    'o': ('Open project', 'open_project'), 'b': ('Sidebar', 'sidebar'),
    'a': ('Attention', 'attention'),
    'j': ('Next request', 'jump'), 'p': ('Preview file', 'preview'),
    'r': ('Rename tab', 'rename'), 'c': ('Copy', 'copy'), 'v': ('Paste', 'paste'),
    'f': ('Find in terminal','find'), 'h': ('Keyboard shortcuts', 'help'),
}

def box(vertical=False, **kwargs):
    return Gtk.Box(orientation=V if vertical else Gtk.Orientation.HORIZONTAL, **kwargs)

def label(title, style='', **kwargs):
    widget = Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END, **kwargs)
    if style:
        widget.add_css_class(style)
    return widget

def button(title, callback, icon=None, style='flat'):
    b = Gtk.Button(tooltip_text=title, focus_on_click=False)
    if icon:
        fx.icon_control(b)
        asset = ROOT/'icons'/(icon+'.svg')
        if asset.exists():
            b.set_child(Gtk.Image.new_from_file(str(asset)))
        else:
            b.set_icon_name(icon+'-symbolic')
    else:
        b.set_label(title)
    b.add_css_class(style)
    b.connect('clicked', lambda *_: callback())
    return b

def dot(color):
    widget = Gtk.Label()
    widget.set_markup(f'<span foreground="{color}" size="small">●</span>')
    return widget

def brand_mark(brand):
    mark = Gtk.Label(tooltip_text=brand.name)
    mark.set_markup(f'<span foreground="{brand.accent}" size="large">{brand.mark}</span>')
    return mark


def clear(widget):
    while child := widget.get_first_child():
        widget.remove(child)

def color(hexcode):
    rgba = Gdk.RGBA()
    rgba.parse(hexcode)
    return rgba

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
        self.scrollback = interface.Scrollback()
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

    def mute_background(self):
        # F6 also *starts* AGY voice. Never toggle from a cached status, a
        # historical scroll position, or while a previous key is outstanding.
        call = self.voice_call
        if not call.needs_mute() or not self.agent_active():
            return
        adj = self.term.get_vadjustment()
        if adj.get_value()+adj.get_page_size()<adj.get_upper()-.5:
            return
        screen = self.screen()
        if (self.direct or self.sending or self.state=='approval' or approvals.parse(screen)
                or agy_prompt.needs_terminal(screen)):
            return
        live = voice_status(self.brand.provider,screen)
        if live and live not in ('Muted','Connecting','Live'):
            self.send_voice('mute',automatic=True)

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
        if previous is None and self.argv and self.argv[0] in interface.BRANDS:
            previous = 0
        if previous is not None and top>previous and h.columns in (None,cols):
            raw,_ = t.get_text_range_format(Vte.Format.TEXT,max(previous,top-50000),0,top-1,cols-1)
            if raw:
                rows = interface.transcript_lines(raw.splitlines())
                displaced = interface.mask_images('\n'.join(rows),self.image_refs).split('\n') if rows else []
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
                    and h.recover_codex(interface.mask_images(body,self.image_refs))):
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
                if self.state!='approval' and not agy_prompt.needs_terminal(screen):
                    text = interface.response(screen,self.cursor_line())
                    self.capture_colors()
                    self.capture_transcript(interface.mask_images(text,self.image_refs))
            return
        if self.window.active is not self:
            return
        now = GLib.get_monotonic_time()
        if now < self.inspect_at:
            return
        self.inspect_at = now+12000
        try:
            if foreground(self.pid)[1] in interface.BY_NAME and self.update():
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
        fgs, bgs = interface.line_styles(html,self.ansi)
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
        if self.argv and self.argv[0] in interface.BRANDS:
            return interface.BRANDS[self.argv[0]]
        return interface.BY_NAME.get(self.name)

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
                state = 'approval' if agent=='Antigravity' and agy_prompt.needs_terminal(screen) else infer(screen)
        if not agent or self.name!=old[0]:
            self.voice_call = VoiceCall()
        if agent and self.brand and self.brand.provider in VOICE_KEYS:
            self.voice_call.observe(self.brand.provider,screen,time.monotonic(),
                                    not at_bottom or self.direct or state=='approval')
            if self.window.active is not self or not self.window.is_active():
                self.mute_background()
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
            self.scrollback = interface.Scrollback()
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
                  and not approvals.parse(screen) and not interface.finished_turn(screen)):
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
            row.append(Gtk.Image.new_from_file(str(ROOT/'icons/terminal.svg')))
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
            badge = Gtk.Image(file=str(ROOT/'icons'/('mic-muted.svg' if muted else 'voice.svg')))
            badge.set_tooltip_text('Voice · '+self.voice_call.label)
            row.append(badge)
            away = self.window.active is not self or not self.window.is_active()
            if self.voice_call.warning or (away and not muted and not self.call_pending):
                row.append(label('Check mic','voice-warning'))
        if self.unread and self.state not in ATTENTION:
            row.append(fx.unread_mark(brand.accent if brand else self.window.accent))
        return row

class Project(Gtk.ApplicationWindow):
    def __init__(self, app, path):
        super().__init__(application=app, default_width=1120, default_height=730)
        self.app, self.path = app, path
        self.name = path.name or '/'
        self.set_title(f'{self.name} — Relay · {path}')
        self.accent = app.library.accent(path,occupied=(w.accent for w in app.projects.values()))
        self.tint = Gtk.CssProvider()
        self.scope = 'project-'+uuid.uuid4().hex
        self.add_css_class(self.scope)
        Gtk.StyleContext.add_provider_for_display(self.get_display(),self.tint,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+1)
        self.sessions = []
        self.active = None
        self.dialog = self.panel_window = None
        self.update_results = None
        header = Gtk.HeaderBar(show_title_buttons=False)
        self.set_titlebar(header)
        header.pack_start(button('Sidebar  Ctrl Shift B', self.sidebar, 'sidebar-show'))
        title = box(spacing=8, tooltip_text=str(path))
        self.color_button = fx.icon_control(button('Change project color',self.choose_color),compact=True)
        self.color_button.add_css_class('project-color')
        self.apply_color()
        title.append(self.color_button)
        title.append(label(self.name, 'title', max_width_chars=35))
        header.set_title_widget(title)
        header.pack_end(button('Keyboard shortcuts  Ctrl Shift H', self.help, 'keyboard'))
        header.pack_end(button('Usage across harnesses  Ctrl Shift U', self.usage, 'usage'))
        self.alerts = fx.icon_control(button('Attention  Ctrl Shift A', self.attention))
        bell = Gtk.Overlay(child=Gtk.Image.new_from_file(str(ROOT/'icons/bell.svg')))
        self.alert_count = Gtk.Label(halign=Gtk.Align.END,valign=Gtk.Align.START,visible=False,can_target=False)
        self.alert_count.add_css_class('count')
        bell.add_overlay(self.alert_count)
        self.alerts.set_child(bell)
        self.alerts.add_css_class('bell')
        header.pack_end(self.alerts)
        history_button = button('Chats · resume or hand off  Ctrl Shift L', self.history, 'chats')
        header.pack_start(history_button)
        body = box()
        self.overlay = Gtk.Overlay(child=body)
        edge = box(valign=Gtk.Align.START,height_request=1,can_target=False)
        edge.add_css_class('edge')
        self.overlay.add_overlay(edge)
        self.set_child(self.overlay)
        self.reader = None
        self.composer = None
        self.switch_results = None
        self.action_list = None
        self.action_request = None
        self.identity = box(True,spacing=12,can_target=False,visible=False)
        self.identity.add_css_class('project-id')
        self.identity.append(box(vexpand=True))
        self.identity_name = label(self.name,'name',halign=Gtk.Align.CENTER)
        self.identity.append(self.identity_name)
        self.identity.append(label(str(path.parent),'location',halign=Gtk.Align.CENTER))
        self.identity.append(box(vexpand=True))
        self.overlay.add_overlay(self.identity)
        self.connect('notify::is-active', self.focus_changed)
        self.add_css_class('project')
        self.side = box(True, width_request=222)
        self.side.add_css_class('side')
        # GTK 4.24 Wayland blur crashes on a collapsing clip region, so the
        # sidebar slides and fades without clipping.
        self.side_slide = fx.Slide(self.side,duration=.26)
        body.append(self.side_slide)
        heading = box()
        heading.append(label('PROJECTS', 'caption', hexpand=True))
        plus = button('Open project  Ctrl Shift O',self.open_project,'plus')
        plus.get_child().set_pixel_size(16)
        plus.add_css_class('plus')
        plus.add_css_class('compact')
        heading.append(plus)
        self.side.append(heading)
        self.tree = box(True, spacing=2)
        self.tree.add_css_class('tree')
        self.side.append(Gtk.ScrolledWindow(child=self.tree, vexpand=True,
                                            hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.side.append(label('Relay '+VERSION,'version',tooltip_text=f'Relay {VERSION}'))
        self.cache = {}
        self.titles_loading = False
        main = box(True, hexpand=True)
        main.add_css_class('main')
        body.append(main)
        strip = box()
        strip.add_css_class('strip')
        self.tabs = box(halign=Gtk.Align.START)
        self.tabs.add_css_class('tabs')
        self.scroll = Gtk.ScrolledWindow(child=self.tabs, hexpand=True,
                        vscrollbar_policy=Gtk.PolicyType.NEVER, hscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        strip.append(self.scroll)
        self.strip = strip
        self.strip_slide = fx.Slide(strip,vertical=True,duration=.26,shown=False,sign=-1,travel_cap=24)
        click = Gtk.GestureClick(button=1)
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect('pressed',self.strip_clicked)
        strip.add_controller(click)
        main.append(self.strip_slide)
        blank = Gtk.GestureClick(button=1)
        blank.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        blank.connect('pressed',self.strip_clicked)
        self.tree.add_controller(blank)
        self.stack = Gtk.Stack(vexpand=True, hhomogeneous=False, vhomogeneous=False)
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack.add_css_class('pane')
        self.surface = Gtk.Overlay(child=self.stack,vexpand=True)
        # The pane glides when the sidebar or tab bar changes its size.
        self.shift = fx.Shift(self.surface)
        main.append(self.shift)
        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect('key-pressed', self.key)
        controller.connect('key-released',self.released)
        self.add_controller(controller)
        self.connect('close-request', self.ask_close)
        # Software rendering cannot afford large blurred shadows and constant motion.
        self.connect('realize',lambda *_: self.add_css_class('lowfx') if fx.software(self) else None)

    def apply_color(self):
        self.color_button.set_child(fx.project_mark(self.accent))
        scope,c = '.'+self.scope,self.accent
        self.tint.load_from_string(f"""
            window{scope} {{
                background-color: rgba(15,15,16,.70);
                background-image: linear-gradient(140deg, alpha({c},.09), alpha({c},.025) 25%, transparent 49%);
            }}
            {scope} .side, {scope} .strip {{border-color: alpha(mix({c},white,.5),.15);}}
            {scope} .edge {{background-image: linear-gradient(90deg, alpha({c},.94), alpha({c},.35) 23%, transparent 65%);}}
            {scope} button.plus:hover {{box-shadow: 0 0 14px alpha({c},.55), inset 0 0 0 1px alpha({c},.7); color: white;}}
            {scope} .current, {scope} .tab.selected, {scope} list row:selected {{
                background-color: alpha(mix({c},white,.32),.09); border-color: alpha({c},.18);
                box-shadow: inset 3px 0 alpha({c},.96);
            }}
            {scope} .tab.selected {{box-shadow: inset 0 -2px alpha({c},.96);}}
            {scope} .caption, {scope} .eyebrow, {scope} .mode-active {{
                color: mix({c},white,.48);
            }}
            {scope} .side button:hover, {scope} headerbar button:hover {{background-color: alpha({c},.12);}}
            {scope} button.project-color:hover, {scope} button.project-color:active {{background-color: transparent;}}
            {scope} .palette entry:focus-within {{outline-color: alpha({c},.68);}}
            {scope} .live .prompt {{caret-color: {c};}}
        """)

    def choose_color(self,parent=None):
        (parent or self).dismiss_panels()
        dialog = Gtk.ColorDialog(title='Project color',with_alpha=False)
        def chosen(dialog,result):
            try:
                c = dialog.choose_rgba_finish(result)
            except GLib.Error:
                return
            rgb = '#' + ''.join(f'{round(v*255):02x}' for v in (c.red,c.green,c.blue))
            self.accent = self.app.library.accent(self.path,rgb)
            self.apply_color()
            self.app.refresh()
        dialog.choose_rgba(parent or self,color(self.accent),None,chosen)

    def strip_clicked(self, gesture, count, x, y):
        if count!=2:
            return
        area = gesture.get_widget()
        target = area.pick(x,y,Gtk.PickFlags.DEFAULT)
        while target and target!=area:
            if isinstance(target,Gtk.Button):
                return
            if target.has_css_class('tab'):
                return
            target = target.get_parent()
        if target:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self.new()

    def focus_changed(self,*_):
        if not self.is_active() and self.active:
            self.active.mute_background()
        if not self.is_active() and self.composer and self.composer.voice.recording:
            self.composer.voice.stop()
        if self.is_active():
            self.app.clear_ids()
            if self.active and self.active.unread:
                self.active.unread = False
                GLib.idle_add(lambda: self.app.refresh() or False)
        elif self.app.alt_held:
            self.app.show_ids()

    def released(self,controller,key,*_):
        if key in (Gdk.KEY_Alt_L,Gdk.KEY_Alt_R):
            self.app.clear_ids()

    def panel_shortcut(self,key,mods):
        if not mods & Gdk.ModifierType.CONTROL_MASK or mods & Gdk.ModifierType.ALT_MASK:
            return False
        if key==Gdk.KEY_space:
            if self.switch_results is not None and not self.showing_attention:
                self.dismiss_switch()
            else:
                self.switch()
            return True
        k = (Gdk.keyval_name(key) or '').lower()
        if mods & Gdk.ModifierType.SHIFT_MASK and k in ('a','h','u','l','r','f','p','o','m'):
            if k=='m' and self.reader:
                self.dismiss_reader()
            elif k=='a' and self.switch_results is not None and self.showing_attention:
                self.dismiss_switch()
            else:
                getattr(self,KEYS[k][1])()
            return True
        return False

    def key(self, controller, key, code, mods):
        ctrl = mods & Gdk.ModifierType.CONTROL_MASK
        shift = mods & Gdk.ModifierType.SHIFT_MASK
        k = Gdk.keyval_name(key)
        if self.action_request is not None:
            self.action_request = None
            if key==Gdk.KEY_Escape:
                return True
        if key in (Gdk.KEY_Alt_L,Gdk.KEY_Alt_R):
            self.app.alt_held = True
            return False
        if mods & Gdk.ModifierType.ALT_MASK and key in (Gdk.KEY_Tab,Gdk.KEY_ISO_Left_Tab):
            self.app.show_ids()
            return False
        if self.app.alt_held and key not in (Gdk.KEY_Tab,Gdk.KEY_ISO_Left_Tab,Gdk.KEY_Shift_L,Gdk.KEY_Shift_R):
            self.app.clear_ids()
        if (self.reader or self.action_list or self.switch_results) and self.panel_shortcut(key,mods):
            return True
        if self.composer is not None and not (self.reader or self.action_list or self.switch_results):
            if ctrl and k in ('Tab','ISO_Left_Tab','Page_Up','Page_Down'):
                delta = -1 if shift or k=='Page_Up' else 1
                self.select(self.sessions[(self.sessions.index(self.active)+delta)%len(self.sessions)])
                return True
            if ctrl and k=='space':
                self.switch()
                return True
            if ctrl and k in ('c','C') and not (mods & Gdk.ModifierType.ALT_MASK):
                view = self.composer
                # An explicit selection always wins, even with a CLI menu open.
                for buf in (view.buf,self.active.draft):
                    if buf.get_has_selection():
                        buf.copy_clipboard(self.get_clipboard())
                        return True
                if shift:
                    return True
                if view.voice.recording:
                    view.voice.stop(cancel=True)
                    return True
                session = self.active
                if session.agent_active():
                    session.navigating = False
                    if session.queue:
                        session.queue_paused = True
                        view.render_queue()
                    session.term.feed_child(b'\x03')
                return True
            if self.active.direct:
                if not self.active.agent_active():
                    self.active.direct = None
                    self.app.poll()
                    return True
                if ctrl and shift and k and k.lower() in KEYS and k.lower() not in ('c','v','m'):
                    getattr(self,KEYS[k.lower()][1])()
                    return True
                if self.active.navigating:
                    if key==Gdk.KEY_Escape:
                        self.active.navigating = False
                    return True
                if self.active.direct=='choice' and self.composer.current_menu:
                    menu = self.composer.current_menu
                    sel = menu.selected
                    if not ctrl and not (mods & Gdk.ModifierType.ALT_MASK):
                        if key==Gdk.KEY_Up:
                            self.active.term.feed_child(approvals.UP)
                            return True
                        if key==Gdk.KEY_Down:
                            self.active.term.feed_child(approvals.DOWN)
                            return True
                        if key==Gdk.KEY_Left and menu.tabs:
                            self.active.term.feed_child(approvals.LEFT)
                            return True
                        if key==Gdk.KEY_Right and menu.tabs:
                            self.active.term.feed_child(approvals.RIGHT)
                            return True
                        if key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):
                            # After an arrow the CLI may be a frame ahead of the card.
                            current = approvals.parse(self.active.screen())
                            if current and current.signature==menu.signature:
                                self.answer(self.active,current.selected.number,menu.signature)
                            return True
                        if key==Gdk.KEY_Escape:
                            self.active.term.feed_child(approvals.ESC)
                            return True
                        if key==Gdk.KEY_space and menu.multi:
                            self.active.term.feed_child(approvals.SPACE)
                            return True
                        if not (sel and sel.free_text) and all(o.explicit_number for o in menu.options):
                            uni = Gdk.keyval_to_unicode(key)
                            if uni and chr(uni).isdigit():
                                num = int(chr(uni))
                                if any(o.number==num for o in menu.options):
                                    self.answer(self.active,num,menu.signature,toggle=menu.multi)
                                    return True
                elif self.active.direct=='slash':
                    if not ctrl and not (mods & Gdk.ModifierType.ALT_MASK):
                        direct_map = {
                            Gdk.KEY_Up: approvals.UP,
                            Gdk.KEY_Down: approvals.DOWN,
                            Gdk.KEY_Tab: b'\t',
                            Gdk.KEY_Return: approvals.ENTER,
                            Gdk.KEY_KP_Enter: approvals.ENTER,
                            Gdk.KEY_Escape: approvals.ESC,
                        }
                        if key in direct_map:
                            if key==Gdk.KEY_Escape:
                                self.dismiss_commands()
                            else:
                                if key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):
                                    self.composer.slash_grace = 0
                                self.active.term.feed_child(direct_map[key])
                            return True
                if not self.active.term.has_focus() and controller:
                    return controller.forward(self.active.term)
                return False
            provider = self.composer.brand.provider
            if not mods & (Gdk.ModifierType.CONTROL_MASK|Gdk.ModifierType.ALT_MASK|Gdk.ModifierType.SHIFT_MASK):
                if provider=='codex' and k in ('F8','F9'):
                    self.voice_action('mute' if k=='F9' else 'end' if self.active.call else 'start')
                    return True
                if provider=='agy' and (k=='F6' or k=='Escape' and self.active.call):
                    self.voice_action('end' if k=='Escape' else 'mute' if self.active.call else 'start')
                    return True
            if ctrl and shift and k in ('D','d'):
                self.composer.voice.toggle()
                return True
            if (not ctrl and not shift and not (mods & Gdk.ModifierType.ALT_MASK)
                    and key in (Gdk.KEY_Up,Gdk.KEY_Down) and self.composer.editor.has_focus()):
                if self.navigate_history(key==Gdk.KEY_Up):
                    return True
            if (not ctrl and not shift and k=='slash' and self.composer.editor.has_focus()
                    and not self.active.draft.get_char_count() and not self.active.dropped
                    and not self.composer.sending and not self.composer.voice.state and self.open_commands()):
                return True
            if not ctrl and k in ('Page_Up','Page_Down'):
                self.composer.page(k=='Page_Down')
                return True
            if self.composer.appearance.get_active():
                return False
            if key==Gdk.KEY_Escape:
                if self.composer.voice.recording:
                    self.composer.voice.stop(cancel=True)
                elif self.active.state=='working':
                    self.stop_live()
                else:
                    self.composer.editor.grab_focus()
                return True
            if (not ctrl and not shift and key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter)
                    and self.composer.editor.has_focus()):
                self.send_live()
                return True
            if ctrl and key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):
                if self.composer.sending:
                    return True
                if self.active.brand and (self.active.draft.get_char_count() or self.active.dropped):
                    self.insert_draft()
                else:
                    self.composer.actions()
                return True
            if ctrl and k in ('plus','equal','minus','0'):
                self.composer.zoom(k)
                return True
            if ctrl and k in ('v','V') and self.active.brand:
                self.composer.editor.grab_focus()
                if not self.composer.sending:
                    self.composer.attachments.paste()
                return True
            if ctrl and shift and k and k.lower() in KEYS and k.lower()!='m':
                getattr(self, KEYS[k.lower()][1])()
                return True
            if ctrl and shift and k in ('m','M'):
                self.read_response()
                return True
            if ctrl and k=='space':
                self.switch()
                return True
            return False
        if self.reader is not None:
            if ctrl and key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter) and self.response_text:
                self.response_actions()
                return True
            if key==Gdk.KEY_Escape or ctrl and shift and k in ('M','m'):
                self.dismiss_reader()
                return True
            if k in ('Down','Up','Page_Down','Page_Up','space','Home','End'):
                adj = self.read_scroll.get_vadjustment()
                delta = 44 if k in ('Down','Up') else adj.get_page_size()*.88
                adj.set_value(0 if k=='Home' else adj.get_upper() if k=='End' else
                              adj.get_value()+delta*(-1 if k in ('Up','Page_Up') else 1))
                return True
            return False
        if self.action_list is not None:
            return self.action_key(key)
        if self.switch_results is not None:
            if key==Gdk.KEY_Escape or (ctrl and key==Gdk.KEY_space):
                self.dismiss_switch()
                return True
            if key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):
                row = self.switch_results.get_selected_row()
                menu = getattr(row,'menu',None)
                if menu and menu.selected and not ctrl:
                    # Enter means what it means in the CLI: confirm the highlighted option.
                    self.answer(row.session,menu.selected.number,menu.signature)
                elif row:
                    self.switch_results.emit('row-activated',row)
                return True
            return self.move_switch(controller,key)
        if ctrl and not shift and k=='space' and not mods & Gdk.ModifierType.ALT_MASK:
            self.switch()
            return True
        if not ctrl or not self.active or not k:
            return False
        if not shift and k in ('Return','KP_Enter') and not mods & Gdk.ModifierType.ALT_MASK:
            self.run_selection()
        elif shift and k.lower() in KEYS:
            getattr(self, KEYS[k.lower()][1])()
        elif k in ('Tab','ISO_Left_Tab','Page_Up','Page_Down'):
            delta = -1 if shift or k=='Page_Up' else 1
            self.select(self.sessions[(self.sessions.index(self.active)+delta)%len(self.sessions)])
        elif k in ('plus','equal','minus','0'):
            self.active.zoom_terminal(k)
        else:
            return False
        return True

    def new(self, argv=None, cwd=None, chat=None, title=""):
        s = Session(self, argv, cwd, chat, title)
        self.sessions.append(s)
        self.stack.add_child(s.view)
        self.select(s)

    def select(self, s):
        if s not in self.sessions:
            return
        if self.active is s:
            # Clicking an already-open tab should never tear down and replay LiveView.
            self.dismiss_panels()
            had_unread = s.unread
            s.unread = False
            if not self.is_active() or not self.get_visible():
                self.present()
            if self.composer and self.composer.session is s:
                self.composer.focus_input()
            else:
                s.term.grab_focus()
                self.restore_agent()
            if had_unread:
                self.app.refresh()
            return
        if self.active:
            self.active.mute_background()
        self.dismiss_layers()
        self.active = s
        s.unread = False
        self.stack.set_visible_child(s.view)
        s.view.add_css_class('pane-enter')
        GLib.timeout_add(260,lambda: s.view.remove_css_class('pane-enter') or False)
        if not self.is_active() or not self.get_visible():
            self.present()
        s.term.grab_focus()
        self.app.refresh()

    def remove(self, s):
        if self.active is s:
            self.dismiss_layers()
        i = self.sessions.index(s)
        self.sessions.remove(s)
        s.term.get_settings().disconnect(s.dpi_handler)
        s.stop()
        self.stack.remove(s.view)
        if not self.sessions:
            Gtk.StyleContext.remove_provider_for_display(self.get_display(),self.tint)
            del self.app.projects[self.path]
            self.destroy()
        elif self.active == s:
            self.active = self.sessions[min(i,len(self.sessions)-1)]
            self.stack.set_visible_child(self.active.view)
            self.active.term.grab_focus()
        self.app.refresh()

    def load_titles(self):
        # Thread titles come from the same local indexes as Chats, off the main thread.
        if self.titles_loading:
            return
        targets = [(s,s.pid,s.chat.key if s.chat else None) for s in self.sessions if s.brand and s.pid]
        if not targets:
            return
        self.titles_loading = True
        def work():
            try:
                items,_ = chats.history(self.path)
                titles = {c.key:c.title for c in items}
            except (OSError,ValueError,archive.sqlite3.Error):
                titles = {}
            found = {s:(pid,titles.get(key or chats.live_key(pid))) for s,pid,key in targets}
            GLib.idle_add(done,found)
        def done(found):
            self.titles_loading = False
            changed = False
            for s,(pid,title) in found.items():
                if s in self.sessions and s.pid==pid and s.brand and title and title!=s.thread:
                    s.thread,changed = title,True
            if changed:
                self.app.refresh()
            return False
        threading.Thread(target=work,daemon=True).start()

    def cached(self,key,make):
        # Widgets persist across refreshes so transitions and entry motion can play.
        widget = self.cache.get(key)
        if widget is None:
            widget = self.cache[key] = make()
            widget.add_css_class('entering')
            GLib.timeout_add(480,lambda: widget.remove_css_class('entering') or False)
        return widget

    def arrange(self,container,widgets,kind):
        keep = {id(w) for w in widgets}
        child = container.get_first_child()
        while child:
            following = child.get_next_sibling()
            if id(child) not in keep:
                container.remove(child)
            child = following
        previous = None
        for widget in widgets:
            if widget.get_parent() is None:
                container.append(widget)
            container.reorder_child_after(widget,previous)
            previous = widget
        for key in [k for k,w in self.cache.items() if k[0] in kind and id(w) not in keep]:
            del self.cache[key]

    def tab(self,s):
        tab = box()
        tab.add_css_class('tab')
        tab.target = button(s.title, lambda:self.select(s))
        tab.liquid = fx.Liquid()
        layer = Gtk.Overlay(child=tab.liquid)
        layer.add_overlay(tab.target)
        layer.set_measure_overlay(tab.target,True)
        tab.append(layer)
        middle = Gtk.GestureClick(button=2)
        middle.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        middle.connect('released',lambda gesture,n,x,y:self.close_tab(s) if n==1 else None)
        tab.add_controller(middle)
        return tab

    def group(self,w):
        group = box(spacing=1)
        group.add_css_class('project-row')
        edit = fx.icon_control(button('Change color · '+w.name,lambda:w.choose_color(self)),compact=True)
        edit.add_css_class('project-color')
        group.append(edit)
        group.edit = edit
        group.target = button(str(w.path), lambda:w.select(w.active))
        group.target.set_hexpand(True)
        group.append(group.target)
        return group

    def session_row(self,s):
        b = button(f'{s.title} · {s.state}', lambda:s.window.select(s))
        b.add_css_class('session')
        middle = Gtk.GestureClick(button=2)
        middle.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        middle.connect('released',lambda g,n,x,y:self.close_tab(s) if n==1 else None)
        b.add_controller(middle)
        wrap = Gtk.Overlay(child=(liquid:=fx.Liquid()))
        wrap.add_overlay(b)
        wrap.set_measure_overlay(b,True)
        wrap.add_css_class('session-wrap')
        wrap.target,wrap.liquid = b,liquid
        return wrap

    def approval_card(self,s,compact=False,menu=None):
        """One interactive card everywhere: chat approvals/choices/forms, Attention and sidebar."""
        if menu is None:
            if s.state!='approval' or not s.pid or not s.brand:
                return None
            menu = approvals.parse(s.term.get_text_format(Vte.Format.TEXT) or '')
        if not menu:
            return None
        card = box(True,spacing=7)
        card.add_css_class('approval')
        card.add_css_class('compact' if compact else 'full')
        if menu.kind!='approval':
            card.add_css_class('neutral')
        if menu.tabs and not compact:
            tbar = label(menu.tabs,'form-tabs')
            card.append(tbar)
        question = menu.question or ('Choose an option' if menu.kind!='approval' else 'Approval requested')
        tip = (menu.context+'\n\n' if menu.context else '')+question
        q = label(question,'approval-question',tooltip_text=tip)
        if not compact:
            q.set_wrap(True)
            q.set_ellipsize(Pango.EllipsizeMode.NONE)
        card.append(q)
        if menu.context and not compact:
            detail = Gtk.Label(label=menu.context,xalign=0,wrap=True,selectable=True,
                               wrap_mode=Pango.WrapMode.WORD_CHAR,max_width_chars=90)
            detail.add_css_class('approval-context')
            card.append(Gtk.ScrolledWindow(child=detail,propagate_natural_height=True,
                max_content_height=108,hscrollbar_policy=Gtk.PolicyType.NEVER))
        def choice(o):
            b = Gtk.Button(tooltip_text=f'{o.number}. {o.label}',focus_on_click=False)
            b.add_css_class('choice')
            if menu.kind=='approval':
                b.add_css_class('deny' if o.negative else 'always' if o.always else 'approve')
            else:
                b.add_css_class('always')
            if o.selected:
                b.add_css_class('selected')
            b.connect('clicked',lambda *_:self.answer(s,o.number,menu.signature,toggle=menu.multi))
            if compact:
                b.set_label(o.short)
                b.get_child().set_ellipsize(Pango.EllipsizeMode.END)
                return b
            line = box(spacing=10)
            if o.checked is not None:
                line.append(label('☑' if o.checked else '☐','check',valign=Gtk.Align.BASELINE_FILL))
            elif o.explicit_number:
                line.append(label(str(o.number),'num',valign=Gtk.Align.BASELINE_FILL))
            else:
                line.append(label('›' if o.selected else ' ','num',valign=Gtk.Align.BASELINE_FILL))
            text = Gtk.Label(label=approvals._HINT.sub('',o.label),xalign=0,hexpand=True,wrap=True,
                             wrap_mode=Pango.WrapMode.WORD_CHAR,valign=Gtk.Align.BASELINE_FILL)
            line.append(text)
            if o.selected:
                line.append(label('Space' if menu.multi else '↵','enter',valign=Gtk.Align.CENTER))
            b.set_child(line)
            return b
        if compact:
            choices = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,column_spacing=5,row_spacing=5,
                                  max_children_per_line=4,homogeneous=False)
        else:
            choices = box(True,spacing=4)
        for o in menu.options:
            choices.append(choice(o))
        if compact or len(menu.options)<=4:
            card.append(choices)
        else:
            scroll = Gtk.ScrolledWindow(child=choices,propagate_natural_height=True,
                                max_content_height=224,hscrollbar_policy=Gtk.PolicyType.NEVER)
            card.append(scroll)
            self.reveal_choice(scroll,choices)
        if menu.multi and not compact:
            submit = button('Confirm selection   Enter',lambda: self.answer(s,menu.selected.number,menu.signature),style='choice')
            submit.add_css_class('approve')
            card.append(submit)
        return card

    @staticmethod
    def reveal_choice(scroll,listing):
        def reveal(*_):
            if scroll.get_mapped():
                row = next((b for b in listing if b.has_css_class('selected')),None)
                if row:
                    a = row.get_allocation()
                    scroll.get_vadjustment().clamp_page(a.y,a.y+a.height)
            return False
        scroll.reveal_selected = reveal
        scroll.connect('map',lambda *_: GLib.idle_add(reveal))
        scroll.get_vadjustment().connect('changed',reveal)

    def answer(self,s,number,signature,toggle=False):
        self.navigate_menu(s,number,signature,False,toggle)

    def choose_slash(self,s,target_index,signature):
        self.navigate_menu(s,target_index,signature,True,False)

    def navigate_menu(self,s,target,signature,slash,toggle):
        # One outstanding arrow per PTY. Never guess how quickly a CLI repaints,
        # or send Enter to a different command that happens to have the same label.
        if s.navigating:
            return
        pid = s.pid
        token = s.navigating = object()
        deadline = GLib.get_monotonic_time()+2_000_000
        previous = None
        def stop(message=None):
            s.navigating = False
            if message:
                self.notice(message)
            return False
        def step():
            nonlocal previous
            if s.navigating is not token:
                return False
            if (s.pid!=pid or not s.agent_active() or GLib.get_monotonic_time()>deadline
                    or slash and s.direct!='slash'):
                return stop('Could not verify the highlighted option.')
            if slash:
                s.capture_colors()
                screen,cursor = interface.prompt_frame(s.screen(),s.cursor_line())
                menu = approvals.parse_slash(screen,cursor,s.live_bg,s.live_colors)
            else:
                menu = approvals.parse(s.screen())
            if not menu or (not slash and menu.signature!=signature):
                return stop('That prompt changed. Check it again.')
            destination = target
            if slash:
                if menu.query!=signature[0] or not 0<=target<len(signature[1]):
                    return stop('That command list changed.')
                matches = [i for i,item in enumerate(menu.signature[1]) if item==signature[1][target]]
                if len(matches)!=1:
                    return stop('That command changed. Select it again.')
                destination = matches[0]
                selected = menu.selected_index
                if selected is None:
                    return stop('Use the arrow keys and Enter to choose in this CLI.')
            else:
                if not menu.selected or not any(o.number==target for o in menu.options):
                    return stop()
                selected = menu.selected.number
                if s.confirmed==signature:
                    return stop()
            observed = menu.items[selected].command if slash else selected
            if observed==previous:
                return True
            if selected!=destination:
                previous = observed
                s.term.feed_child(approvals.DOWN if destination>selected else approvals.UP)
                return True
            if not slash and menu.kind=='approval':
                s.confirmed = signature
                def unlock():
                    if s.confirmed==signature:
                        s.confirmed = None
                    return False
                GLib.timeout_add(1200,unlock)
            if slash and self.composer and self.composer.session is s:
                self.composer.slash_grace = 0
            s.term.feed_child(approvals.SPACE if toggle else approvals.ENTER)
            GLib.timeout_add(180,lambda: self.app.poll() and False)
            return stop()
        if step():
            GLib.timeout_add(32,step)

    def liquify(self,holder,s):
        working = s.state=='working'
        holder.liquid.set_active(working,s.brand.provider if s.brand else 'terminal')
        target = 'working-'+(s.brand.provider if s.brand else 'terminal') if working else None
        previous = getattr(holder,'working_class',None)
        if previous!=target:
            if previous:
                holder.remove_css_class(previous)
            if target:
                holder.add_css_class(target)
            holder.working_class = target

    def refresh(self):
        if self.update_results:
            self.update_results()
        tabs = []
        for s in self.sessions:
            tab = self.cached(('tab',s),lambda s=s:self.tab(s))
            tab.target.set_child(s.row())
            self.liquify(tab,s)
            if self.active == s:
                tab.add_css_class('selected')
                self.selected = tab
            else:
                tab.remove_css_class('selected')
            tabs.append(tab)
        self.arrange(self.tabs,tabs,('tab',))
        GLib.idle_add(self.reveal, priority=GLib.PRIORITY_LOW)
        rows = []
        for w in self.app.projects.values():
            group = self.cached(('group',w),lambda w=w:self.group(w))
            group.edit.set_child(fx.project_dot(w.accent))
            row = box(spacing=9)
            row.append(label(w.name,'title',hexpand=True,max_width_chars=18))
            if w is not self and any(s.unread for s in w.sessions):
                row.append(fx.unread_mark(w.accent))
            row.append(label(str(len(w.sessions)) if w.get_visible() else 'hidden','small'))
            group.target.set_child(row)
            rows.append(group)
            for s in w.sessions:
                wrap = self.cached(('row',s),lambda s=s:self.session_row(s))
                b = wrap.target
                b.set_child(s.row())
                # Plain shells already show their title and state. A redundant
                # hover tooltip can float over a preview opened by keyboard.
                b.set_tooltip_text(f'{s.title} · {s.state}' if s.brand or s.alias else None)
                self.liquify(wrap,s)
                if s is self.active:
                    b.add_css_class('current')
                else:
                    b.remove_css_class('current')
                rows.append(wrap)
                if card := self.approval_card(s,compact=True):
                    card.set_margin_start(14)
                    rows.append(card)
        self.arrange(self.tree,rows,('group','row'))
        if self.composer and self.active.brand!=self.composer.brand:
            self.dismiss_compose()
        elif self.composer and (self.active.state=='approval' or self.active.direct):
            self.composer.changed()
        self.restore_agent()
        requests = len(self.app.requests())
        self.alert_count.set_text(str(requests) if requests<10 else '9+')
        self.alert_count.set_visible(bool(requests))
        self.alerts.set_tooltip_text(f'Attention · {requests} waiting  Ctrl Shift A' if requests else 'Attention  Ctrl Shift A')
        if requests:
            self.alerts.add_css_class('needs-attention')
        else:
            self.alerts.remove_css_class('needs-attention')

    def reveal(self):
        if self.sessions and self.strip_slide.shown and getattr(self,"selected",None) and self.selected.get_parent():
            a = self.selected.get_allocation()
            self.scroll.get_hadjustment().clamp_page(a.x,a.x+a.width)
        return False

    def run_selection(self):
        source = self.active
        cwd = source.directory()
        selected = source.term.get_text_selected(Vte.Format.TEXT)
        if selected and selected.strip():
            marked = actions.parse(selected,cwd)
            if marked and len(marked)==len(selected.strip().splitlines()):
                self.choose_actions(marked,cwd,selected=True)
            else:
                self.run_text(selected,cwd,True)
            return
        self.message_actions(self.visible_text(),cwd)

    def message_actions(self,text,cwd,review=False):
        source = self.active
        key = chats.live_key(source.pid) if source.brand else None
        if not key and source.chat:
            key = source.chat.key
        def show(groups):
            items = [item for _,entries in groups for item in entries]
            self.choose_actions(items,cwd,review=review or bool(source.brand) or len(groups)>1,
                                groups=groups if source.brand or len(groups)>1 else None)
        screen = actions.screen_replies(text)
        if not key or key[0] not in ('claude','codex'):
            show(actions.grouped(screen,cwd))
            return
        source_state = source.state
        request = self.action_request = object()
        def ready(groups):
            if self.action_request is request and self.active==source and source in self.sessions:
                self.action_request = None
                show(groups)
            return False
        def load():
            try:
                replies = chats.recent_replies(self.path,key)
            except (OSError,ValueError,TypeError,AttributeError,KeyError,archive.sqlite3.Error):
                replies = []
            groups = actions.grouped(replies or screen,cwd)
            # A streamed reply may be visible before the CLI commits it to its log.
            if replies and screen:
                known = {item for _,entries in groups for item in entries}
                extra = [a for a in actions.parse(screen[0][1],cwd) if a not in known]
                if extra:
                    groups.insert(0 if source_state=='working' else len(groups),('On screen',extra[:40]))
            GLib.idle_add(ready,groups)
        threading.Thread(target=load,daemon=True).start()

    def visible_text(self):
        t = self.active.term
        # The alternate screen uses its own row origin, independent of scrollback.
        return t.get_text_format(Vte.Format.TEXT) or ''

    def choose_actions(self,items,cwd,selected=False,review=False,groups=None):
        if not review and len(items)==1 and (selected or not items[0].inferred or items[0].kind=='Preview'):
            self.perform(items[0],cwd)
            return
        if not items:
            self.notice('No actions found. Select a command and press Ctrl Enter.')
            GLib.idle_add(self.restore_agent)
            return
        self.dismiss_panels()
        self.action_shade = shade = box(True)
        shade.add_css_class('shade')
        panel = box(True,spacing=10,width_request=540,height_request=300,
                    halign=Gtk.Align.CENTER,valign=Gtk.Align.CENTER,vexpand=True)
        panel.add_css_class('palette')
        head = box(spacing=9)
        if self.active.brand:
            head.append(brand_mark(self.active.brand))
            head.append(label(self.active.brand.name,'title'))
        head.append(label('Actions','title',hexpand=True))
        head.append(label('↑ ↓  Choose      Enter  Open      Esc  Back','small'))
        panel.append(head)
        panel.append(label(str(cwd),'small'))
        self.action_count = len(items)
        self.action_list = results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,
                                               activate_on_single_click=True)
        panel.append(Gtk.ScrolledWindow(child=results,vexpand=True,hscrollbar_policy=Gtk.PolicyType.NEVER))
        headings = {}
        offset = 0
        for name,entries in groups or ():
            headings[offset] = name
            offset += len(entries)
        if headings:
            def section(row,before):
                title = headings.get(row.get_index())
                row.set_header(label(title,'reply-heading',max_width_chars=64) if title else None)
            results.set_header_func(section)
        for item in items:
            row = Gtk.ListBoxRow()
            row.action_item = item
            line = box(spacing=12)
            action = label(item.kind,'badge',width_chars=7,valign=Gtk.Align.CENTER)
            action.add_css_class('run' if item.kind=='Run' else 'preview')
            line.append(action)
            value = Gtk.Label(label=item.value,xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR,
                              max_width_chars=58)
            value.add_css_class('action-text')
            line.append(value)
            row.set_child(line)
            results.append(row)
        def choose(_,row):
            self.dismiss_actions()
            self.perform(row.action_item,cwd)
        results.connect('row-activated',choose)
        results.select_row(results.get_row_at_index(0))
        shade.append(panel)
        self.overlay.add_overlay(shade)
        self.overlay.get_child().set_sensitive(False)
        results.get_selected_row().grab_focus()

    def action_key(self,key):
        results = self.action_list
        row = results.get_selected_row()
        if key==Gdk.KEY_Escape:
            self.dismiss_actions()
        elif key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):
            results.emit('row-activated',row)
        elif key in (Gdk.KEY_Down,Gdk.KEY_Up):
            index = (row.get_index()+(1 if key==Gdk.KEY_Down else -1)) % self.action_count
            other = results.get_row_at_index(index)
            results.select_row(other)
            other.grab_focus()
        return True

    def dismiss_actions(self):
        self.overlay.remove_overlay(self.action_shade)
        self.overlay.get_child().set_sensitive(True)
        self.action_list = self.action_shade = None
        self.composer.focus_input() if self.composer else self.active.term.grab_focus()
        GLib.idle_add(self.restore_agent)


    def perform(self,item,cwd):
        if item.kind=='Preview':
            try:
                path = cwd/Path(item.value).expanduser()
            except RuntimeError as error:
                self.show_reader('Preview',label(str(error)))
                return
            self.show_file(path)
        else:
            self.run_text(item.value,cwd,True)

    def run_text(self, text, cwd, selected):
        text = text.strip('\r\n')
        if text.startswith('$ '):
            text = text[2:]

        def launch(command):
            self.new([os.environ.get('SHELL') or '/bin/sh', '-c', command], cwd, title='Command')

        unsafe = any(unicodedata.category(ch) in ('Cc','Cf','Zl','Zp') for ch in text)
        if selected and text.strip() and not unsafe and len(text)<4096:
            launch(text)
            return
        d,panel,_ = self.popup('Run in a new terminal',620,300)
        panel.append(label(str(cwd),'small'))
        view = Gtk.TextView(monospace=True,wrap_mode=Gtk.WrapMode.WORD_CHAR)
        buf = view.get_buffer()
        visible = ''.join(c if c in '\n\t' or unicodedata.category(c) not in ('Cc','Cf','Zl','Zp')
                          else repr(c)[1:-1] for c in text)
        buf.set_text(visible)
        panel.append(Gtk.ScrolledWindow(child=view,vexpand=True))
        def run():
            command = buf.get_text(*buf.get_bounds(),True)
            if command.strip():
                d.close()
                launch(command)
        launch_button = button("Run in new tab",run,style="suggested-action")
        actions = box(spacing=8,halign=Gtk.Align.END)
        cancel = button("Cancel",d.close)
        actions.append(cancel)
        actions.append(launch_button)
        panel.append(actions)
        d.set_focus(cancel)
        d.present()

    def live_chats(self):
        live = {}
        for s in self.sessions:
            key = s.chat.key if s.chat else chats.live_key(s.pid)
            if key:
                live[key] = s
        return live

    def resume_picker(self,s,provider,group):
        # A bare resume flag opens the CLI's own picker. Offer Relay's, filtered.
        if s in self.sessions and not self.dialog and chats.resume_picker(s.pid)==(provider,group):
            if self.active is not s:
                self.select(s)
            self.history(provider,(s,group))
        return False

    def replace_picker(self,s,group,argv,chat,title):
        # A modal can outlive the process. Never signal another foreground job.
        if not s.pid or s.argv or chats.resume_picker(s.pid)!=(chat.provider,group):
            self.notice('That resume picker has closed.')
            return
        # Leave the native picker, then resume in the same shell.
        try:
            os.killpg(group,signal.SIGINT)
        except (ProcessLookupError,PermissionError):
            pass
        deadline = GLib.get_monotonic_time()+4_000_000
        escalated = False
        def wait():
            nonlocal escalated
            if s not in self.sessions or not s.pid:
                return False
            try:
                shell,agent = foreground(s.pid)
            except (OSError,ValueError,IndexError):
                shell,agent = '',None
            if agent is None and shell in ('bash','sh','zsh','fish','dash','nu','ksh'):
                s.chat,s.alias = chat,title
                s.term.feed_child((shlex.join(argv)+'\r').encode())
                self.app.refresh()
                return False
            now = GLib.get_monotonic_time()
            if not escalated and now>deadline-2_000_000 and chats.resume_picker(s.pid)==(chat.provider,group):
                escalated = True
                try:
                    os.killpg(group,signal.SIGTERM)
                except (ProcessLookupError,PermissionError):
                    pass
            if now>deadline:
                self.notice('The CLI picker did not exit. Resume it from Chats.')
                return False
            return True
        GLib.timeout_add(100,wait)

    def history(self,provider=None,picker=None):
        title = f'Resume a {chats.PROVIDERS[provider]} chat' if provider else 'Project chats'
        d,panel,keys = self.popup(f'{self.name} · {title}',845,595)
        search = Gtk.Entry(placeholder_text='Find a chat by title, agent or ID')
        panel.append(search)
        status = label('Reading local chat indexes…','small')
        panel.append(status)
        live = self.live_chats()
        def load():
            try:
                items,errors = chats.history(self.path)
                active,archived,notes,warnings = self.app.library.sync(self.path,items,live)
                GLib.idle_add(ready,active,archived,notes,errors+warnings)
            except (OSError,archive.sqlite3.Error) as error:
                GLib.idle_add(status.set_text,str(error))
        def ready(items,archived,notes,errors):
            if not d.get_visible():
                return False
            panel.remove(status)
            self.chat_list(d,panel,keys,search,items,archived,notes,errors,provider,picker)
            return False
        d.present()
        search.grab_focus()
        threading.Thread(target=load,daemon=True).start()

    def chat_list(self,d,panel,keys,search,items,archived,notes,errors,provider=None,picker=None):
        live = self.live_chats()
        mode = 0
        controls = box(spacing=5)
        panel.append(controls)
        pages = []
        def choose_mode(index):
            nonlocal mode
            mode = index
            populate()
        for index in range(3):
            b = button('',lambda i=index:choose_mode(i))
            pages.append(b)
            controls.append(b)
        controls.append(box(hexpand=True))
        harness = Gtk.DropDown.new_from_strings(['All agents',*chats.PROVIDERS.values()])
        if provider in chats.PROVIDERS:
            harness.set_selected(list(chats.PROVIDERS).index(provider)+1)
        controls.append(harness)
        def badge(provider):
            widget = label(interface.BRANDS[provider].mark+'  '+chats.PROVIDERS[provider],
                           'badge',width_chars=15,valign=Gtk.Align.CENTER)
            widget.add_css_class(provider)
            return widget
        current = next((i for i,c in enumerate(items) if live.get(c.key)==self.active),0)
        source = None
        report = label('','small')
        report.set_tooltip_text('\n'.join(errors))
        panel.append(report)
        results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,activate_on_single_click=True)
        panel.append(Gtk.ScrolledWindow(child=results,vexpand=True,hscrollbar_policy=Gtk.PolicyType.NEVER))
        source_bar = box(spacing=10)
        panel.append(source_bar)
        source_bar.append(label('From','small'))
        names = [f'{c.name}  ·  {c.title[:44] or c.id[:8]}  ·  {c.age}' for c in items]
        selector = Gtk.DropDown.new_from_strings(names)
        selector.set_hexpand(True)
        selector.set_enable_search(True)
        if items:
            selector.set_selected(current)
        source_bar.append(selector)
        previews = {}
        def preview():
            if source:
                try:
                    note = chats.document(self.app.runtime.name,chats.handoff(source))
                    previews[source.key] = note
                    self.show_file(note)
                except OSError as e:
                    hint.set_text(str(e))
        inspect = button('Preview',preview)
        inspect.set_sensitive(bool(items))
        source_bar.append(inspect)
        footer = box(spacing=5)
        include = Gtk.CheckButton(label='Include handoff')
        include.set_tooltip_text('Give the new agent context from the selected source')
        include.set_active(False)
        source_bar.prepend(include)
        panel.append(footer)
        hint = label('', 'small')
        panel.append(hint)

        def open_chat(provider,target=None,share=False):
            existing = live.get(target.key) if target else None
            if existing and (existing not in self.sessions or not existing.pid or
                             (existing.chat.key if existing.chat else chats.live_key(existing.pid))!=target.key):
                hint.set_text('That chat changed. Reopen Chats to refresh it.')
                return
            if share and existing and existing.state in ('working','approval'):
                hint.set_text('Wait for the agent to return to its prompt before drafting.')
                return
            if share and (not source or source==target):
                return
            if not existing and not shutil.which(provider):
                hint.set_text(f'{provider} is unavailable on PATH')
                return
            note = None
            if share:
                try:
                    note = previews.get(source.key) or chats.document(self.app.runtime.name,chats.handoff(source))
                except OSError as e:
                    hint.set_text(str(e))
                    return
            if existing:
                d.close()
                self.select(existing)
                if note:
                    existing.term.paste_text(chats.prompt(note))
                return
            argv = chats.command(provider,target,note,self.path)
            title = target.title[:48] if target else ''
            d.close()
            if picker and target and picker[0] in self.sessions:
                self.replace_picker(*picker,argv,target,title)
                return
            self.new(argv,chat=target,title=title)

        def change(c,to_archive):
            nonlocal current
            try:
                self.app.library.change(c,to_archive)
            except archive.sqlite3.Error as error:
                hint.set_text(str(error))
                return
            if to_archive:
                items.remove(c)
                archived[c] = time.time()
            else:
                del archived[c]
                items.append(c)
                items.sort(key=lambda c:c.updated,reverse=True)
            names = [f'{c.name}  ·  {c.title[:44] or c.id[:8]}  ·  {c.age}' for c in items]
            current = items.index(source) if source in items else 0
            selector.set_model(Gtk.StringList.new(names))
            if items:
                selector.set_selected(current)
            populate()

        def revive(note,provider):
            if not note.path.is_file():
                hint.set_text('Handoff file unavailable')
            elif not shutil.which(provider):
                hint.set_text(f'{provider} is unavailable on PATH')
            else:
                d.close()
                self.new(chats.command(provider,note=note.path,project=self.path),title=note.title[:48])

        def activate(row,share=False):
            if mode==0:
                open_chat(row.chat.provider,row.chat,share)
            elif mode==1:
                change(row.chat,False)
            else:
                self.show_file(row.chat.path)

        def populate(*_):
            nonlocal source
            selected = selector.get_selected()
            source = items[selected] if selected<len(items) else None
            for i,(title,count) in enumerate(zip(('Active','Archive','Handoffs'),(len(items),len(archived),len(notes)))):
                pages[i].set_label(f'{title}  {count}')
                if i==mode:
                    pages[i].add_css_class('current')
                else:
                    pages[i].remove_css_class('current')
            source_bar.set_visible(mode==0 and bool(items))
            inspect.set_sensitive(bool(source))
            footer.set_visible(mode==0)
            provider_filter = harness.get_selected()
            clear(results)
            clear(footer)
            footer.append(label('New chat','small'))
            for provider,name in chats.PROVIDERS.items():
                new_chat = button(interface.BRANDS[provider].mark+'  '+name,
                                  lambda p=provider:open_chat(p,share=bool(source) and include.get_active()))
                new_chat.add_css_class(provider)
                footer.append(new_chat)
            words = search.get_text().casefold().split()
            matches = 0
            pool = (items,sorted(archived,key=archived.get,reverse=True),notes)[mode]
            for c in pool:
                if provider_filter and c.provider!=list(chats.PROVIDERS)[provider_filter-1]:
                    continue
                haystack = f'{c.title} {chats.PROVIDERS[c.provider]} {getattr(c,"id","")} {c.provider}'
                if not all(w in haystack.casefold() for w in words):
                    continue
                matches += 1
                row = Gtk.ListBoxRow(tooltip_text=str(c.path) if mode==2 else f'{c.date} · {c.id}')
                row.chat = c
                line = box(spacing=9)
                line.append(badge(c.provider))
                text = box(True,spacing=4,hexpand=True)
                text.append(label(c.title or 'Untitled chat','title',max_width_chars=42))
                line.append(text)
                row.set_child(line)
                results.append(row)
                if mode==2:
                    text.append(label(time.strftime('Saved %b %d, %Y',time.localtime(c.saved)),'small'))
                    line.append(button('Preview',lambda c=c:self.show_file(c.path)))
                    line.append(label('Revive in','small'))
                    for provider in chats.PROVIDERS:
                        line.append(button(provider,lambda c=c,p=provider:revive(c,p)))
                    continue
                if mode==1:
                    days = max(0,math.ceil((archived[c]+archive.FORTNIGHT-time.time())/86400))
                    text.append(label(f'{c.age}   ·   {days} days until removal','small'))
                    line.append(button('Restore',lambda c=c:change(c,False)))
                    continue
                text.append(label(c.age+('   ·   Open' if c.key in live else ''),'small'))
                archive_button = button('Archive',lambda c=c:change(c,True))
                archive_button.set_sensitive(c.key not in live)
                archive_button.set_tooltip_text('Close the running tab first' if c.key in live else 'Keep for 14 days before saving a handoff')
                line.append(archive_button)
                line.append(button('Focus' if c.key in live else 'Resume',
                                   lambda c=c:open_chat(c.provider,c)))
                b = button('Draft & focus' if c.key in live else 'Catch up',
                           lambda c=c:open_chat(c.provider,c,True))
                b.set_sensitive(c!=source and (c.key not in live or live[c.key].state not in ('working','approval')))
                if c.key in live:
                    b.set_tooltip_text('Paste the handoff request without pressing Enter. Unavailable while working or approving.')
                b.add_css_class('accent')
                line.append(b)
            info = ('Inactive chats move to Archive after 14 days.',
                    'After 14 days Relay saves a handoff and removes the chat here. CLI history stays intact.',
                    'Start a fresh chat with the saved context. Original CLI history stays intact.')[mode]
            report.set_text(errors[0] if errors else info)
            if first:=results.get_row_at_index(0):
                results.select_row(first)
            else:
                results.set_placeholder(label(('No matching active chats','No archived chats','No saved handoffs')[mode]))
            hint.set_text(('Preview only. ' if source and not source.log else '')+
                          ('Catch up shares recent context with the chosen agent. Enter resumes · Shift Enter catches up.'
                           if source else 'Start an agent or open a project with saved chats.'))

            if mode:
                hint.set_text('Enter restores the selected chat' if mode==1 else 'Enter previews the saved handoff')

        def move(_,key,code,mods):
            row = results.get_selected_row()
            if row and key in (Gdk.KEY_Up,Gdk.KEY_Down):
                other = results.get_row_at_index(row.get_index()+(1 if key==Gdk.KEY_Down else -1))
                if other:
                    results.select_row(other)
                    a = other.get_allocation()
                    results.get_parent().get_vadjustment().clamp_page(a.y,a.y+a.height)
                return True
            if row and (d.get_focus()==search or d.get_focus() and d.get_focus().is_ancestor(search)) and key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter):
                activate(row,bool(mods & Gdk.ModifierType.SHIFT_MASK))
                return True
            return False
        results.connect('row-activated',lambda _,row:activate(row))
        harness.connect('notify::selected',populate)
        keys.connect('key-pressed',move)
        search.connect('changed',populate)
        selector.connect('notify::selected',populate)
        populate()

    def sidebar(self):
        opening = not self.side_slide.shown
        progress = max(0,min(1,self.side_slide.eased()))
        self.shift.begin(self.overlay,max(.04,.26*abs(float(opening)-progress)))
        self.side_slide.set_shown(opening)
        self.strip_slide.set_shown(not opening)
        self.refresh()

    def copy(self):
        self.active.term.copy_clipboard_format(Vte.Format.TEXT)

    def paste(self):
        self.active.term.paste_clipboard()

    def ask_close(self, *_):
        if self.dialog:
            self.dialog.present()
            return True
        def close(choice):
            if choice == 1:
                if self.active:
                    self.active.mute_background()
                self.hide()
                self.app.refresh()
            elif choice == 2:
                for s in self.sessions.copy():
                    self.remove(s)
        self.confirm(f'Close {self.name}?', 'Keep shells running and reopen with relay, or end all terminals in this project.', close, True)
        return True

    def close_tab(self, s=None):
        s = s or self.active
        owner = s.window
        detail = s.title if owner==self else f'{owner.name} · {s.title}'
        self.confirm('End this terminal?', detail, lambda n:owner.remove(s) if n==2 and s in owner.sessions else None)

    def confirm(self, title, detail, action, project=False):
        if self.dialog:
            self.dialog.present()
            return
        self.dismiss_panels()
        d = Gtk.MessageDialog(transient_for=self, modal=True, text=title, secondary_text=detail)
        self.dialog = d
        d.add_button('Cancel',0)
        if project:
            d.add_button('Keep running',1)
        d.add_button('Terminate',2).add_css_class('destructive-action')
        d.set_default_response(1 if project else 0)
        def respond(_, n):
            self.dialog = None
            d.destroy()
            action(n)
        d.connect('response', respond)
        d.present()

    def popup(self, title, w=500, h=-1):
        self.dismiss_panels()
        d = Gtk.Window(transient_for=self, modal=True, title=title, default_width=w,
                       default_height=h, destroy_with_parent=True)
        self.panel_window = d
        def closed(*_):
            if self.panel_window is d:
                self.panel_window = None
            d.hide()
            d.set_transient_for(None)
            # Allow pending input-method callbacks to finish on the
            # still-realized X11 surface, as for the switcher below.
            GLib.timeout_add(250,d.destroy,priority=GLib.PRIORITY_LOW)
            return True
        d.connect('close-request',closed)
        panel = box(True,spacing=9)
        panel.add_css_class('panel')
        d.set_child(panel)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', lambda _,k,code,mods: (d.close() or True)
                     if k==Gdk.KEY_Escape else self.panel_shortcut(k,mods))
        d.add_controller(keys)
        return d, panel, keys

    def switch(self, attention=False):
        self.dismiss_panels()
        self.showing_attention = attention
        # Keep the initiating window focused throughout activation.
        self.shade = shade = box(True)
        shade.add_css_class('shade')
        # Attention grows to fit its approval cards, so the options never hide below a fold.
        panel = box(True,spacing=10,width_request=640 if attention else 520,
                    height_request=-1 if attention else 340,
                    halign=Gtk.Align.CENTER,valign=Gtk.Align.CENTER,vexpand=True)
        panel.add_css_class('palette')
        shade.append(panel)
        panel.append(label('ATTENTION' if attention else 'PROJECTS', 'eyebrow'))
        self.overlay.add_overlay(shade)
        self.overlay.get_child().set_sensitive(False)
        outside = Gtk.GestureClick()
        def cancel(_,n,x,y):
            if shade.pick(x,y,Gtk.PickFlags.DEFAULT)==shade:
                self.dismiss_switch()
        outside.connect('released',cancel)
        shade.add_controller(outside)
        search = Gtk.Entry(placeholder_text='Search projects, paths, tasks and agents')
        panel.append(search)
        self.switch_results = results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, activate_on_single_click=True)
        listing = Gtk.ScrolledWindow(child=results, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        if attention:
            listing.set_propagate_natural_height(True)
            listing.set_max_content_height(max(260,self.get_height()-230))
        panel.append(listing)
        expanded = None
        hint = label('↑ ↓  Choose    Enter  Expand project    Esc  Back','small')
        panel.append(hint)

        def hints(*_):
            row = results.get_selected_row()
            if attention:
                menu = getattr(row,'menu',None)
                hint.set_text(f'1–{len(menu.options)}  Answer    Enter  Confirm ↵    Ctrl Enter  Open chat    Esc  Close'
                              if menu else '↑ ↓  Choose    Enter  Open    Esc  Close')
            else:
                hint.set_text('↑ ↓  Choose    Enter  Open    ←  Collapse' if expanded else
                              '↑ ↓  Choose    Enter  Expand project    Esc  Back')
        results.connect('row-selected',hints)

        def populate(*_,select=None):
            nonlocal expanded
            current = select or getattr(results.get_selected_row(),'target',None)
            chosen = None
            clear(results)
            words = search.get_text().casefold().split()
            def append(target,line,tip):
                nonlocal chosen
                row = Gtk.ListBoxRow(tooltip_text=tip)
                row.set_child(line)
                row.target = target
                row.session = target if isinstance(target,Session) else None
                results.append(row)
                if current is target:
                    chosen = row
                return row
            projects = sorted(self.app.projects.values(),key=lambda w:w==self)
            for w in projects:
                matches = [s for s in w.sessions if (not attention or s.state in ATTENTION)
                           and all(word in f'{w.path} {s.title} {s.name} {s.state}'.casefold() for word in words)]
                if not matches:
                    continue
                if not attention:
                    line = box(spacing=10)
                    line.append(fx.project_dot(w.accent))
                    line.append(label(w.name,'title',max_width_chars=22))
                    line.append(label(str(w.path.parent),'small',hexpand=True,max_width_chars=25))
                    line.append(label(str(len(matches))+' tab'+('s' if len(matches)!=1 else ''),'small'))
                    line.append(label('⌄' if expanded is w else '›'))
                    parent = append(w,line,str(w.path))
                    parent.preferred = w.active if w.active in matches else matches[0]
                    if expanded is not w:
                        continue
                for s in matches:
                    line = s.row(True)
                    if attention:
                        line.prepend(label(w.name,'title',max_width_chars=16))
                        line.prepend(fx.project_dot(w.accent))
                        menu = approvals.parse(s.term.get_text_format(Vte.Format.TEXT) or '') if s.state=='approval' and s.brand and s.pid else None
                        if card := self.approval_card(s,menu=menu):
                            stacked = box(True,spacing=8)
                            stacked.append(line)
                            stacked.append(card)
                            line = stacked
                    else:
                        line.set_margin_start(24)
                        if s is w.active:
                            line.append(label('active','small'))
                    append(s,line,str(w.path)).menu = menu if attention else None
            if first := results.get_row_at_index(0):
                results.select_row(chosen or first)
            else:
                results.set_placeholder(label('Nothing needs attention' if attention and not words else 'No matches'))
            hints()
            def reveal():
                if self.switch_results==results and (row:=results.get_selected_row()):
                    a = row.get_allocation()
                    results.get_parent().get_vadjustment().clamp_page(a.y,a.y+a.height)
                return False
            GLib.idle_add(reveal)

        def choose(_,row):
            nonlocal expanded
            if not row:
                return
            target = row.target
            if isinstance(target,Project):
                if expanded is not target:
                    expanded = target
                    populate(select=row.preferred)
                    return
                target = target.active
            self.dismiss_switch()
            target.window.select(target)

        def move(_, key, *args):
            nonlocal expanded
            row = results.get_selected_row()
            if not row:
                return False
            menu = getattr(row,'menu',None)
            if menu and not search.get_text():
                digit = Gdk.keyval_to_unicode(key)
                number = int(chr(digit)) if digit and chr(digit).isdigit() else None
                if number and any(o.number==number for o in menu.options):
                    self.answer(row.session,number,menu.signature)
                    return True
            if not search.get_text() and key==Gdk.KEY_Left and expanded:
                parent,expanded = expanded,None
                populate(select=parent)
                return True
            if not search.get_text() and key==Gdk.KEY_Right and not row.session and expanded!=row.target:
                choose(None,row)
                return True
            if key in (Gdk.KEY_Up,Gdk.KEY_Down):
                other = results.get_row_at_index(row.get_index()+(1 if key==Gdk.KEY_Down else -1))
                if other:
                    results.select_row(other)
                    a = other.get_allocation()
                    results.get_parent().get_vadjustment().clamp_page(a.y,a.y+a.height)
                return True
            return False
        def changed(*_):
            nonlocal expanded
            expanded = None
            populate()
        search.connect('changed',changed)
        search.connect('activate',lambda *_:choose(None,results.get_selected_row()))
        results.connect('row-activated',choose)
        self.move_switch = move
        self.update_results = populate
        populate()
        # A shortcut can replace the switcher before the first frame. Don't
        # give IBus a cursor on an entry that was never shown.
        def focus_search():
            if self.switch_results is results and search.get_mapped():
                search.grab_focus()
            return False
        GLib.idle_add(focus_search,priority=GLib.PRIORITY_HIGH_IDLE)

    def dismiss_switch(self):
        self.update_results = self.switch_results = self.move_switch = None
        self.overlay.get_child().set_sensitive(True)
        # IBus creates an input context asynchronously. Detaching a focused
        # search field in that same frame can leave its X11 callback with
        # no surface. Hide now and let GTK drain the pending callbacks.
        shade = self.shade
        if self.active:
            self.composer.focus_input() if self.composer else self.active.term.grab_focus()
        shade.hide()
        GLib.timeout_add(250,self.overlay.remove_overlay,shade,priority=GLib.PRIORITY_LOW)
        self.shade = None
        GLib.idle_add(self.restore_agent)


    def attention(self):
        self.switch(True)

    def jump(self):
        sessions = self.app.requests()
        if sessions:
            i = sessions.index(self.active)+1 if self.active in sessions else 0
            s = sessions[i%len(sessions)]
            s.window.select(s)
        else:
            self.attention()

    def open_project(self):
        self.choose(True)

    def preview(self):
        self.choose(False)

    def choose(self, folder):
        self.dismiss_panels()
        picker = Gtk.FileDialog(initial_folder=Gio.File.new_for_path(str(self.path)))
        def done(p, result):
            try:
                file = p.select_folder_finish(result) if folder else p.open_finish(result)
            except GLib.Error:
                return
            if folder:
                self.app.open_path(file.get_path())
            else:
                self.show_file(file.get_path())
        (picker.select_folder if folder else picker.open)(self,None,done)

    def read_response(self):
        t = self.active.term
        if self.composer:
            view = self.composer
            bounds = view.buf.get_selection_bounds()
            selected = view.buf.get_text(*bounds,True) if bounds else None
            raw = text = selected or view.last
        else:
            selected = t.get_text_selected(Vte.Format.TEXT)
            text = selected or self.visible_text()
            raw = interface.response(text) if self.active.brand and not selected else text
        try:
            child = document(raw,self.active.directory())
        except (OSError,ValueError,GLib.Error,RecursionError) as error:
            child = label(str(error))
        self.read_selection = bool(selected)
        self.show_reader('Selection' if selected else 'Response' if self.active.brand else 'Terminal',child,text)

    def show_file(self, path):
        try:
            child = content(path)
        except (OSError, ValueError, GLib.Error, RecursionError) as error:
            child = label(str(error))
        self.show_reader(Path(path).name,child)

    def show_reader(self,title,child,response_text=None):
        self.dismiss_panels()
        self.response_text = response_text
        self.reader = shade = box(True)
        shade.add_css_class('shade')
        pane = box(True,spacing=14,vexpand=True,hexpand=True)
        pane.add_css_class('reader')
        head = box(spacing=12)
        brand = self.active.brand
        if brand:
            head.append(brand_mark(brand))
            head.append(label(brand.name,'title'))
        head.append(label(title,'small' if brand else 'title',hexpand=True))
        if response_text:
            head.append(button('Actions   Ctrl ↵',self.response_actions))
        if brand:
            head.append(button('Compose',self.compose))
        head.append(button('Close preview',self.dismiss_reader,'window-close'))
        pane.append(head)
        self.read_scroll = Gtk.ScrolledWindow(child=child,vexpand=True,focusable=True,
                                              hscrollbar_policy=Gtk.PolicyType.NEVER)
        pane.append(self.read_scroll)
        shade.append(pane)
        self.overlay.add_overlay(shade)
        self.overlay.get_child().set_sensitive(False)
        self.read_scroll.grab_focus()

    def dismiss_reader(self):
        self.overlay.remove_overlay(self.reader)
        self.reader = self.read_scroll = self.response_text = None
        self.overlay.get_child().set_sensitive(True)
        self.composer.focus_input() if self.composer else self.active.term.grab_focus()
        GLib.idle_add(self.restore_agent)


    def notice(self,message):
        if getattr(self,'toast',None):
            self.overlay.remove_overlay(self.toast)
        toast = self.toast = label(message,'toast',halign=Gtk.Align.CENTER,valign=Gtk.Align.END,
                                    can_target=False)
        self.overlay.add_overlay(toast)
        def expire():
            if self.toast==toast:
                self.overlay.remove_overlay(toast)
                self.toast = None
            return False
        GLib.timeout_add(2600,expire)

    def dismiss_layers(self):
        self.dismiss_panels()
        if self.composer:
            self.dismiss_compose()

    def dismiss_panels(self):
        # One transient surface per project. The underlying agent, draft,
        # scroll position and CLI-owned interactive prompts stay intact.
        self.action_request = None
        if self.composer:
            self.composer.appearance.popdown()
        if self.panel_window:
            self.panel_window.close()
        if self.reader:
            self.dismiss_reader()
        if self.action_list is not None:
            self.dismiss_actions()
        if self.switch_results is not None:
            self.dismiss_switch()

    def response_actions(self):
        if not self.read_selection:
            text = self.response_text
            self.dismiss_reader()
            self.message_actions(text,self.active.directory(),review=True)
            return
        items = actions.parse(self.response_text,self.active.directory())
        if not items:
            self.notice('No commands or files detected in this response.')
            return
        self.dismiss_reader()
        self.choose_actions(items,self.active.directory())

    def compose(self):
        if self.reader:
            self.dismiss_reader()
        self.restore_agent()
        if self.composer:
            self.composer.focus_input()

    def restore_agent(self):
        s = self.active
        if (s and s in self.sessions and s.brand and not self.composer
                and not self.reader and self.switch_results is None and self.action_list is None
                and not self.action_request):
            self.composer = interface.LiveView(s,self,True)
            self.surface.add_overlay(self.composer)
            self.stack.set_opacity(0)
            self.composer.start()
        return False

    def dismiss_compose(self):
        self.composer.stop()
        self.surface.remove_overlay(self.composer)
        self.composer = None
        self.stack.set_opacity(1)
        self.active.term.grab_focus()

    def open_commands(self):
        s = self.active
        if not s.pid or not s.brand or s.state in ('working','approval'):
            return False
        try:
            if foreground(s.pid)[1]!=s.brand.name:
                return False
        except (OSError,ValueError,IndexError):
            return False
        screen = self.visible_text()
        if not interface.prompt_is_empty(screen,s.cursor_line(),s.brand):
            return False
        self.composer.slash_grace = GLib.get_monotonic_time()+600000
        self.composer.show_panel('slash','› /',(3,'› /'))
        s.term.feed_child(b'/')
        return True

    def dismiss_commands(self):
        # Escape closes the CLI popup but leaves its query behind on both
        # Claude and Codex. Clear only a verified command prefix at the caret.
        s = self.active
        screen,cursor = interface.prompt_frame(s.screen(),s.cursor_line())
        menu = self.composer.current_slash
        query = menu.query if menu else ''
        if (query and len(query)<=64 and query.isascii()
                and all(c.isalnum() or c in '/-_.' for c in query)
                and cursor[0]==len(query)+2 and cursor[1].strip()[:1] in ('❯','›','>')
                and cursor[1].strip()[1:].strip()==query):
            s.term.feed_child(b'\x7f'*len(query))
        else:
            s.term.feed_child(approvals.ESC)
        self.composer.slash_grace = 0

    def navigate_history(self,up):
        s = self.active
        buf = s.draft
        if not s.prompt_history:
            return False
        it = buf.get_iter_at_mark(buf.get_insert())
        line = it.get_line()
        last_line = max(0,buf.get_line_count()-1)
        if up:
            if line!=0:
                return False
            if s.history_idx is None:
                s.history_saved = buf.get_text(*buf.get_bounds(),True)
                s.history_idx = len(s.prompt_history)-1
            elif s.history_idx>0:
                s.history_idx -= 1
            else:
                return True
            target = s.prompt_history[s.history_idx]
        else:
            if s.history_idx is None or line!=last_line:
                return False
            if s.history_idx<len(s.prompt_history)-1:
                s.history_idx += 1
                target = s.prompt_history[s.history_idx]
            else:
                s.history_idx = None
                target = s.history_saved
        s._navigating_history = True
        try:
            buf.set_text(target)
            pos = buf.get_start_iter() if (up and '\n' in target) else buf.get_end_iter()
            buf.place_cursor(pos)
        finally:
            s._navigating_history = False
        return True

    def voice_action(self,action):
        view,s = self.composer,self.active
        if not view or view.session is not s or view.brand.provider not in VOICE_KEYS:
            return
        if (s.direct or s.sending or view.voice.state or not s.agent_active()
                or s.brand!=view.brand or s.call_pending):
            return
        provider = s.brand.provider
        adj = s.term.get_vadjustment()
        if adj.get_value()+adj.get_page_size()<adj.get_upper()-.5:
            self.notice('Scroll to the current prompt to use voice controls.')
            return
        screen = s.screen()
        if approvals.parse(screen) or s.state=='approval':
            self.notice('Answer the current prompt before using voice controls.')
            return
        live = voice_status(provider,screen)
        if (bool(live)!=(action!='start') or bool(s.call)!=bool(live)
                or action=='mute' and (s.call=='Muted')!=(live=='Muted')):
            self.notice('Voice controls changed. Check the current call status.')
            return
        if action=='start' and (s.draft.get_char_count() or s.dropped or view.attachments.pending
                                or not interface.prompt_is_empty(screen,s.cursor_line(),s.brand)):
            self.notice('Start a voice call with an empty prompt.')
            return
        # Only forward the requested key to the verified foreground process.
        # Never retry a toggle automatically, as that could reopen a microphone.
        if action=='mute' and live=='Muted':
            action = 'unmute'
        s.send_voice(action)
        view.indicator()
        self.app.refresh()

    def stop_live(self):
        s = self.active
        if not s or not s.agent_active() or s.state!='working' or approvals.parse(s.screen()):
            return
        now = GLib.get_monotonic_time()
        second = (now - s.last_stop_at) < 2_500_000 and s.state=='working'
        s.last_stop_at = now
        s.term.feed_child(b'\x03' if second else b'\x1b')
        if s.queue and not s.queue_paused:
            s.queue_paused = True
            if self.composer and self.composer.session is s:
                self.composer.render_queue()
        self.notice('Sending Ctrl+C…' if second else 'Stopping task…')

    def cancel_queued(self,s,qid):
        item = next((q for q in s.queue if q['id']==qid),None)
        if not item:
            return
        s.queue.remove(item)
        if not s.queue:
            s.queue_paused = False
        if self.composer and self.composer.session is s:
            self.composer.render_queue()
        self.notice('Queued message cancelled.')

    def resume_queue(self,s):
        s.queue_paused = False
        if self.composer and self.composer.session is s:
            self.composer.render_queue()
        self.drain_queue(s)

    def drain_queue(self,s):
        if not s.queue or s.queue_paused or s.sending or s.direct or s.settle is not None:
            return
        if s.state in ('working','approval','failed','waiting') or GLib.get_monotonic_time()<s.queue_after:
            return
        view = self.composer if self.active is s else None
        if view and (view.voice.state or view.session is not s):
            return
        screen = s.screen()
        if approvals.parse(screen) or not interface.prompt_is_empty(screen,s.cursor_line(),s.brand):
            return
        item = s.queue[0]
        self._submit_payload(view,s,item['text'],item['payload'],item['refs'],from_queue=item)

    def _record_sent(self,s,raw_text):
        clean_raw = raw_text.strip()
        if clean_raw:
            if not s.thread and not s.alias and not clean_raw.startswith('/'):
                s.thread = clean_raw.splitlines()[0][:72]
                self.app.refresh()
            if not s.prompt_history or s.prompt_history[-1]!=clean_raw:
                s.prompt_history.append(clean_raw)
                if len(s.prompt_history)>200:
                    s.prompt_history = s.prompt_history[-200:]
            for line in clean_raw.splitlines():
                ls = line.strip()
                if ls:
                    s.sent_lines.add(ls)
            while len(s.sent_lines)>500:
                s.sent_lines.pop()
        s.history_idx = None
        s.history_saved = ''

    def send_live(self):
        # Submit single-line or multiline prompts once the CLI echoes them, or queue while working.
        view = self.composer
        session = self.active
        if not view or session is not view.session or view.sending or session.sending or session.direct:
            return
        if view.attachments.pending:
            self.notice('Preparing the attachment…')
            return
        if view.voice.state:
            self.notice('Finishing dictation…')
            return
        buf = session.draft
        raw_text = buf.get_text(*buf.get_bounds(),True).replace('\r\n','\n').replace('\r','\n')
        value = attachments.payload(session,raw_text).replace('\r\n','\n').replace('\r','\n')
        if not value.strip():
            return
        if any(c not in ('\n','\t') and unicodedata.category(c) in ('Cc','Cf','Zl','Zp') for c in value):
            self.notice('Use Ctrl Enter to review this draft with control characters.')
            return
        session.update()
        screen = self.visible_text()
        if not session.agent_active() or session.brand!=view.brand:
            self.notice('Agent changed. Your draft is saved.')
            return
        working = session.state=='working' or infer(screen)=='working'
        if working or session.queue:
            # Queue message while the agent is busy so the user can keep writing or cancel it.
            refs = list(session.dropped)
            # Dropped paths belong to the user. Clipboard files are owned by the
            # runtime directory. Cancelling a message never unlinks either.
            view.attachments.clear()
            buf.set_text('')
            first = next((l.strip() for l in raw_text.splitlines() if l.strip()),'')
            if len(raw_text.splitlines())>1:
                first += f' (+{len(raw_text.splitlines())-1} lines)'
            if refs:
                first = (first + ' ' if first else '') + f'[{len(refs)} image{"s" if len(refs)!=1 else ""}]'
            session.queue.append({
                'id': uuid.uuid4().hex,
                'text': raw_text,
                'payload': value,
                'refs': refs,
                'preview': first or '(attachment)',
            })
            view.render_queue()
            view.editor.grab_focus()
            self.notice('Queue paused.' if session.queue_paused else 'Queued · will send when the agent finishes.')
            return
        refs = list(session.dropped)
        self._submit_payload(view,session,raw_text,value,refs)

    def _submit_payload(self,view,session,raw_text,value,refs,from_queue=None):
        # Delivery belongs to a PTY, not to the short-lived widget for its tab.
        pid,brand = session.pid,session.brand
        def current():
            v = self.composer
            return v if v and v.session is session else None

        def ready():
            if (session.pid!=pid or session.brand!=brand or session.direct
                    or not session.agent_active() or session.state in ('working','approval')):
                return False
            adj = session.term.get_vadjustment()
            screen = session.screen()
            return (adj.get_value()+adj.get_page_size() >= adj.get_upper()-.5
                    and not approvals.parse(screen) and infer(screen) not in ('working','approval'))

        def finish(sent):
            session.sending = False
            if sent:
                session.term.feed_child(b'\r')
                session.queue_after = GLib.get_monotonic_time()+1500000
                session.image_refs = (session.image_refs+refs)[-50:]
                self._record_sent(session,raw_text)
                if from_queue is None:
                    if current():
                        current().attachments.clear()
                    else:
                        session.dropped.clear()
                    session.draft.set_text('')
            elif from_queue is not None:
                session.queue.insert(0,from_queue)
                session.queue_paused = True
            v = current()
            if v:
                v.sending = False
                if sent and brand.provider=='claude':
                    v.sent_until = GLib.get_monotonic_time()+750000
                v.attachments.set_sensitive(True)
                v.editor.set_editable(True)
                v.render_queue()
                if sent and from_queue is None:
                    v.follow = True
                    v.to_bottom()
                    v.editor.grab_focus()
                    v.pulse_sent()
                if not sent:
                    v.show_panel('input',session.screen(),session.cursor_line())
                    self.notice('Check the agent input before pressing Enter.')
                v.changed()
            return False

        if session.sending or not ready():
            if from_queue is None:
                self.notice('Waiting for the agent to accept input. Your draft is saved.')
            return
        screen,cursor = session.screen(),session.cursor_line()
        if not interface.prompt_is_empty(screen,cursor,brand):
            if from_queue is None:
                if interface.echoed(screen,cursor,value,allow_chip=False):
                    finish(True)
                else:
                    view.editor.grab_focus()
                    self.notice('Draft saved. Ctrl Enter reviews the CLI input.')
            return
        session.sending = True
        if from_queue is not None:
            session.queue.pop(0)
        if view:
            view.render_queue()
            view.sending = True
            view.attachments.set_sensitive(False)
            view.editor.set_editable(False)
        session.term.paste_text(value)
        deadline = GLib.get_monotonic_time()+(1800000 if '\n' in value else 1200000)
        def confirm():
            if ready():
                if interface.echoed(session.screen(),session.cursor_line(),value):
                    return finish(True)
                if GLib.get_monotonic_time()<deadline:
                    return True
            return finish(False)
        GLib.timeout_add(24,confirm)

    def insert_draft(self):
        if self.composer.voice.state or self.composer.sending:
            return
        if self.composer.attachments.pending:
            self.notice('Preparing the attachment…')
            return
        s = self.active
        buf = s.draft
        value = attachments.payload(s,buf.get_text(*buf.get_bounds(),True))
        if not value.strip():
            return
        if not s.pid or s.state in ('approval','working') or infer(self.visible_text()) in ('approval','working'):
            self.notice('Wait for the agent prompt. Your draft is saved in this tab.')
            return
        try:
            _,name = foreground(s.pid)
        except (OSError,IndexError,ValueError):
            name = None
        if not s.brand or name!=s.brand.name or self.composer.brand!=s.brand:
            self.notice('Agent changed. Your draft was kept.')
            return
        screen,cursor = s.screen(),s.cursor_line()
        if not interface.prompt_is_empty(screen,cursor,s.brand):
            # Review existing input without appending a second copy of a
            # partial paste or combining it with the editor's unsent draft.
            if interface.input_field(screen,cursor) and not approvals.parse(screen):
                self.composer.show_panel('input',screen,cursor)
                self.notice('Reviewing CLI input. Your separate draft is saved.')
            else:
                self.notice('Waiting for the agent prompt. Your draft is saved.')
            return
        s.image_refs = (s.image_refs+list(s.dropped))[-50:]
        self.composer.attachments.clear()
        self.composer.show_panel('input','› '+interface.mask_images(value,s.image_refs),(0,''))
        # Until the CLI echoes the paste, its prompt still looks empty. Do not leave input mode for that.
        s.input_since = GLib.get_monotonic_time()
        s.term.paste_text(value)
        buf.set_text('')

    def rename(self):
        s = self.active
        d,panel,_ = self.popup('Rename terminal')
        entry = Gtk.Entry(text=s.alias, placeholder_text=s.name, max_length=60)
        panel.append(entry)
        def save(*_):
            s.alias = entry.get_text().strip()
            d.close()
            self.app.refresh()
        entry.connect('activate',save)
        panel.append(button('Save',save))
        d.present()

    def find(self):
        t = self.active.term
        d,panel,_ = self.popup('Find in scrollback')
        entry = Gtk.Entry(placeholder_text='Search text · Enter for next match')
        panel.append(entry)
        t.search_set_wrap_around(True)
        def search(*_):
            value = GLib.regex_escape_string(entry.get_text(),-1)
            regex = Vte.Regex.new_for_search(value,-1,0x400|0x8) if value else None
            t.search_set_regex(regex,0)
            if regex:
                t.search_find_next()
        entry.connect('changed',search)
        entry.connect('activate',lambda *_:t.search_find_next())
        panel.append(button('Previous match', t.search_find_previous))
        d.present()

    def usage(self):
        d,panel,_ = self.popup('Harness usage',890,470)
        head = box(spacing=10)
        head.append(label('HARNESS USAGE','eyebrow',hexpand=True))
        refresh_btn = button('Refresh',lambda: load())
        head.append(refresh_btn)
        panel.append(head)
        summary = box(homogeneous=True,spacing=12)
        details = box(homogeneous=True,spacing=12,valign=Gtk.Align.START)
        panel.append(summary)
        panel.append(Gtk.Separator())
        panel.append(Gtk.ScrolledWindow(child=details,vexpand=True,hscrollbar_policy=Gtk.PolicyType.NEVER))

        def note(text,style='usage-sub'):
            line = Gtk.Label(label=text,xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR)
            line.add_css_class(style)
            return line

        def meter_row(provider,m):
            wrap = box(True,spacing=5)
            top = box(spacing=6)
            top.append(label(m.label,'usage-stat',hexpand=True))
            pct = max(0.,min(100.,m.percent))
            used,left = m.percent_labels()
            top.append(label(used,'usage-number'))
            wrap.append(top)
            track = Gtk.ProgressBar(fraction=pct/100,tooltip_text=f'{m.label} · {used} · {left}')
            track.update_property([Gtk.AccessibleProperty.LABEL],[f'{m.label} quota used'])
            track.add_css_class('usage-track')
            track.add_css_class(m.severity if m.severity!='normal' else provider)
            wrap.append(track)
            wrap.append(note(' · '.join(filter(None,(left,m.reset_text)))))
            return wrap

        def render(items):
            if not d.get_visible():
                return False
            refresh_btn.set_sensitive(True)
            clear(summary)
            clear(details)
            for item in items:
                card = box(True,spacing=9)
                card.add_css_class('usage-card')
                card.add_css_class(item.provider)
                top = box(spacing=7)
                top.append(brand_mark(interface.BRANDS[item.provider]))
                top.append(label(item.name,'title',hexpand=True))
                top.append(label(f'{item.live_tabs} open','small'))
                card.append(top)
                for period,value in (('24h',item.today_label),('7d',item.week_label)):
                    row = box(spacing=6)
                    row.append(label(period,'usage-period',width_chars=3))
                    row.append(label(value or '—','usage-stat',tooltip_text=value or None))
                    card.append(row)
                summary.append(card)

                column = box(True,spacing=13)
                column.add_css_class('usage-details')
                for meter in item.meters:
                    column.append(meter_row(item.provider,meter))
                if not item.meters:
                    column.append(note('No local quota data','usage-stat'))
                if item.plan or item.total_label:
                    column.append(note(' · '.join(filter(None,(item.plan,item.total_label))),'usage-stat'))
                for text in item.live_notes:
                    column.append(note(text,'usage-stat'))
                if item.note:
                    column.append(note(item.note))
                details.append(column)
            return False

        def load():
            refresh_btn.set_sensitive(False)
            live = [s for w in self.app.projects.values() for s in w.sessions]
            def work():
                items = usage.collect(live)
                GLib.idle_add(render,items)
            threading.Thread(target=work,daemon=True).start()

        summary.append(label('Reading local usage data…','small'))
        d.present()
        load()

    def help(self):
        d,panel,_ = self.popup('Relay shortcuts',440)
        for key,(title,_) in KEYS.items():
            line = box()
            line.append(label(title,hexpand=True))
            line.append(label('Ctrl  Shift  '+key.upper(), 'small'))
            panel.append(line)
        panel.append(label('Ctrl Space     Switch projects · Enter expands sessions'))
        panel.append(label('Enter / Shift Enter     Send (or queue while working) / New line'))
        panel.append(label('↑ / ↓     Cycle prompt history in chat'))
        panel.append(label('Ctrl Enter     Run selection or review draft in terminal'))
        panel.append(label('Ctrl Tab  /  Ctrl Shift Tab     Cycle terminals'))
        panel.append(label('Ctrl +  /  −  /  0     Zoom in, out, reset'))
        panel.append(label('Ctrl C     Copy selection or send Ctrl C to the agent'))
        panel.append(label('Ctrl Shift D     Start or stop local dictation'))
        panel.append(label('Codex     F8 voice call / end · F9 mute'))
        panel.append(label('Antigravity     F6 voice call / mute · Esc end'))
        panel.append(label(f'Relay {VERSION}','version'))
        d.present()

class Relay(Gtk.Application):
    def __init__(self):
        super().__init__(application_id='dev.relay.Terminal', flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.projects = {}
        self.alt_held = False
        self.id_timer = None
        self.library = archive.Library()
        self.cleaning = False
        self.runtime = tempfile.TemporaryDirectory(prefix='relay-')
        self.start = Path.cwd()

    def clear_ids(self):
        self.alt_held = False
        if self.id_timer:
            GLib.source_remove(self.id_timer)
            self.id_timer = None
        for w in self.projects.values():
            w.identity.hide()
        return False

    def show_ids(self):
        if self.id_timer:
            GLib.source_remove(self.id_timer)
        for w in self.projects.values():
            if w.get_visible():
                size = max(24,min(106,int(w.get_width()*1.35/max(9,len(w.name)))))
                w.identity_name.set_markup(f'<span size="{size*1024}">{GLib.markup_escape_text(w.name)}</span>')
                w.identity.show()
        self.id_timer = GLib.timeout_add(4500,self.clear_ids)
        return False

    def do_startup(self):
        Gtk.Application.do_startup(self)
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        theme.add_search_path(str(ROOT/'icons'))
        Gtk.Window.set_default_icon_name('relay')
        settings = Gtk.Settings.get_default()
        settings.set_property('gtk-interface-color-scheme', Gtk.InterfaceColorScheme.DARK)
        # Keep the grid pixel-aligned, but don't snap glyph outlines past
        # their ink bounds. With hintfull even a 15px T can lose its top
        # stroke when the run contains no taller letters.
        settings.set_property('gtk-font-rendering',Gtk.FontRendering.MANUAL)
        settings.set_property('gtk-hint-font-metrics',True)
        settings.set_property('gtk-xft-hinting',0)
        settings.set_property('gtk-xft-hintstyle','hintnone')
        css = Gtk.CssProvider()
        css.load_from_path(str(ROOT/'style.css'))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        GLib.timeout_add(750,self.poll)
        GLib.idle_add(self.maintain_once)
        GLib.timeout_add_seconds(3600,self.maintain)

    def maintain_once(self):
        self.maintain()
        return False

    def maintain(self):
        if self.cleaning:
            return True
        self.cleaning = True
        live = {path:set(w.live_chats()) for path,w in self.projects.items()}
        def sweep():
            try:
                for project in set(self.library.projects()).union(live):
                    if project.is_dir():
                        items,_ = chats.history(project)
                        self.library.sync(project,items,live.get(project,()))
            except (OSError,archive.sqlite3.Error) as e:
                print(f'Relay archive maintenance: {e}',file=sys.stderr)
            finally:
                self.cleaning = False
        threading.Thread(target=sweep,daemon=True).start()
        return True

    def do_activate(self):
        if self.projects:
            w = next((p for p in self.projects.values() if not p.get_visible()),None) or next(iter(self.projects.values()))
            w.select(w.active)
        else:
            self.open_path(self.start)

    def do_open(self, files, n, hint):
        for f in files:
            self.open_path(f.get_path())

    def open_path(self, path):
        if not path or not Path(path).is_dir():
            print(f'Expected a local project directory, got {path}',file=sys.stderr)
            return
        path = Path(path).resolve()
        if w := self.projects.get(path):
            w.select(w.active)
        else:
            self.projects[path] = w = Project(self,path)
            w.new()

    def requests(self):
        return [s for w in self.projects.values() for s in w.sessions if s.state in ATTENTION]

    def poll(self):
        changed = False
        self.polls = getattr(self,'polls',0)+1
        for w in self.projects.values():
            for s in w.sessions:
                changed |= s.update()
                if s.queue:
                    w.drain_queue(s)
            if changed or self.polls%20==1:
                w.load_titles()
        if changed:
            self.refresh()
        return True

    def refresh(self):
        for w in self.projects.values():
            w.refresh()

if __name__ == '__main__':
    sys.exit(Relay().run(sys.argv))
