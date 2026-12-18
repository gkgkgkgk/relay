"""The live agent view: a chat-style window onto an agent CLI's terminal.

The CLI keeps the session. This view reads its screen and forwards keys."""
from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import re
import time
from urllib.parse import urlparse,unquote
import gi
gi.require_version('Gtk','4.0')
gi.require_version('Vte','3.91')
from gi.repository import Gtk, Gdk, GLib, Pango, GdkPixbuf, Vte
from relay import ICONS
from relay.prefs import FAMILIES
from relay.data.usage import agy_quota
from relay.data import questions
from relay.ui.questions import ReplyCard
from relay.agents import actions, antigravity, approvals
from relay.agents.activity import VOICE_KEYS, infer, interrupt_footer
from relay.agents.parsing import (GENERIC, _ART, _META, _PROMPT, _RULE, _SCREEN_RULE, _SCROLL_COUNT, cli_owns_screen, cli_region, new_rows,
                                 cli_title, diff_shade, fence_code, input_field, line_key, mark_seen, mask_images, parse_screen, SEEN_LINE,
                                 prompt_frame, prompt_is_empty, prompt_ready, prompt_row, reflow_prose, relay_hints,
                                 runs_markup, screen_runs, status_color, footer_hints)
from relay.ui import attachments, fx
from relay.ui.dictation import Voice
from relay.ui import mic_level
from relay.ui.widgets import clear
from relay.ui.preview import IMAGES

THUMB = 40      # px: the height of a picture of what an agent looked at
_DECODER = ThreadPoolExecutor(max_workers=2,thread_name_prefix='relay-preview')
_INLINE = re.compile(r'\*\*([^*]+)\*\*|`([^`]+)`|\*([^*]+)\*|(!?)\[([^\]]*)\]\(([^)]+)\)')


class PromptEditor(Gtk.TextView):
    def do_size_allocate(self,width,height,baseline):
        Gtk.TextView.do_size_allocate(self,width,height,baseline)
        # GTK can retain the old viewport after a multiline draft grows.
        adj = self.get_vadjustment()
        if height>0 and adj.get_page_size()!=height:
            offset = min(adj.get_value(),max(0,adj.get_upper()-height))
            adj.configure(offset,0,adj.get_upper(),adj.get_step_increment(),height*.9,height)


_ALT_MOVES = {Gdk.KEY_Left:(Gtk.MovementStep.WORDS,-1),Gdk.KEY_Right:(Gtk.MovementStep.WORDS,1),
              Gdk.KEY_Up:(Gtk.MovementStep.PARAGRAPH_ENDS,-1),Gdk.KEY_Down:(Gtk.MovementStep.PARAGRAPH_ENDS,1)}
_ALT_MOVES |= {Gdk.KEY_KP_Left:_ALT_MOVES[Gdk.KEY_Left],Gdk.KEY_KP_Right:_ALT_MOVES[Gdk.KEY_Right],
               Gdk.KEY_KP_Up:_ALT_MOVES[Gdk.KEY_Up],Gdk.KEY_KP_Down:_ALT_MOVES[Gdk.KEY_Down]}


def alt_edit(text,key,mods):
    """Word-sized editing with Alt: Alt arrows move by word (Up and Down to
    the start or end of the paragraph), Shift adds selection, and Alt
    Backspace or Delete removes a word. True if the key was used."""
    if not mods & Gdk.ModifierType.ALT_MASK or mods & (Gdk.ModifierType.CONTROL_MASK|Gdk.ModifierType.SUPER_MASK):
        return False
    shift = bool(mods & Gdk.ModifierType.SHIFT_MASK)
    if key in _ALT_MOVES:
        step,count = _ALT_MOVES[key]
        text.emit('move-cursor',step,count,shift)
        return True
    if key in (Gdk.KEY_BackSpace,Gdk.KEY_Delete,Gdk.KEY_KP_Delete) and not shift:
        if not text.get_editable():
            return True
        buf = text.get_buffer()
        if buf.get_has_selection():
            buf.delete_selection(True,True)
        else:
            text.emit('delete-from-cursor',Gtk.DeleteType.WORD_ENDS,-1 if key==Gdk.KEY_BackSpace else 1)
        return True
    return False


_OPTION_ROW = re.compile(r'^\s*(?:[❯›>]\s*)?\d+[.)]\s')


def menu_header(menu,screen,before):
    """(question, context, start) for a menu's card. A frameless picker like
    Codex's /model has its title just above its options and transcript above
    that, so start where the screen changed since the last prompt."""
    since = new_rows(screen,before) if before and menu.kind=='choice' else None
    if since is None or since<=menu.start:
        return menu.question,menu.context,menu.start
    rows = screen.splitlines()
    first = next((i for i in range(since,len(rows)) if _OPTION_ROW.match(rows[i])),None)
    if first is None:
        return menu.question,menu.context,menu.start
    lines = [r.strip() for r in rows[since:first] if r.strip() and not _SCREEN_RULE.match(r)]
    if menu.tabs and menu.tabs in lines:
        lines.remove(menu.tabs)
    if not lines:
        return menu.question,menu.context,since
    return lines[0],'\n'.join(lines[1:]),since


def picker_notes(menu,screen):
    """Lines a picker shows between its options and its key hints, with the
    CLI's key words in Relay's form: "● High effort  ← →  adjust"."""
    if menu.kind!='choice':
        return ()
    rows = screen.splitlines()
    _,end,hints,_ = cli_region(screen)
    notes = []
    for row in reversed(rows[menu.start:hints]):
        if _OPTION_ROW.match(row) or approvals._TOGGLE_ROW.match(row):
            break
        if row.strip() and not _SCROLL_COUNT.match(row):
            notes.insert(0,re.sub(r'\s*←/→ to (\w+)',r'   ← →  \1',row.strip()))
    return tuple(notes)

class LiveView(Gtk.Box):
    """A transient view of the actual PTY. No model requests or provider credentials."""
    def __init__(self,session,window,focus):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.session,self.window,self.brand = session,window,session.brand or GENERIC
        self.focus_editor = focus
        self.set_hexpand(True)
        self.set_vexpand(True)
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,vexpand=True)
        self.append(pane)
        self.pane = pane
        self.passive = False    # on the wall and not focused: its input waits in the tile, hidden
        pane.add_css_class('live')
        pane.add_css_class('live-'+self.brand.provider)
        header = Gtk.Box(spacing=10)
        header.add_css_class('tab-head')     # the same header line as a terminal's
        pane.append(header)
        self.header = header
        self.symbol = Gtk.Label()
        self.symbol.add_css_class('signature')
        header.append(self.symbol)
        title = Gtk.Label(label=self.brand.name)
        title.add_css_class('title')
        header.append(title)
        # On the wall, several chats show at once: each says which tab it is.
        self.tab_name = Gtk.Label(visible=False,ellipsize=Pango.EllipsizeMode.END,max_width_chars=40)
        self.tab_name.add_css_class('tab-name')
        header.append(self.tab_name)
        self.status = Gtk.Label(xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
        self.status.add_css_class('small')
        self.started_work = 0
        self.sent_until = 0
        self.thinking_info = None
        # A transcription can outlive the tab's previous set of widgets.
        self.voice = session.dictation or Voice(self)
        self.voice.view = self
        header.append(self.status)
        self.call_bar = Gtk.Box(spacing=10,visible=False,halign=Gtk.Align.CENTER)
        self.call_bar.add_css_class('call-bar')
        self.orb = fx.VoiceOrb(self.brand.provider)
        self.call_bar.append(self.orb)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2,valign=Gtk.Align.CENTER)
        self.call_label = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END,width_chars=19)
        self.call_label.add_css_class('call-status')
        self.call_title = fx.Scramble(self.call_label)
        details.append(self.call_label)
        self.call_detail = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END)
        self.call_detail.add_css_class('call-detail')
        details.append(self.call_detail)
        self.call_bar.append(details)
        self.call_mute = fx.icon_control(Gtk.Button(focus_on_click=False))
        self.call_mute.add_css_class('mute-btn')
        self.call_mute.connect('clicked',lambda *_: window.voice_action('mute'))
        self.call_bar.append(self.call_mute)
        end = fx.icon_control(Gtk.Button(tooltip_text='End voice call',focus_on_click=False))
        end.set_child(Gtk.Image.new_from_file(str(ICONS/'hangup.svg')))
        end.add_css_class('stop-btn')
        end.connect('clicked',lambda *_: window.voice_action('end'))
        self.call_bar.append(end)
        # The agent's link to Relay: Relay's mark and its calls, then an icon and
        # a count for terminals it may use and things it showed you. Clicking
        # a part opens the popover on that part's tab.
        self.relay_button = Gtk.MenuButton(has_frame=False,visible=False)
        self.relay_button.add_css_class('relay-calls')
        chip = Gtk.Box(spacing=9)
        self.relay_parts = {}
        for key,icon in (('calls','relay-mark'),('terminals','terminal'),('shown','display'),('handoffs','handoff')):
            part = Gtk.Box(spacing=4)
            part.append(Gtk.Image(file=str(ICONS/f'{icon}.svg'),pixel_size=12 if key=='calls' else 11))
            count = Gtk.Label()
            part.append(count)
            if key=='shown':
                dot = Gtk.Label(label='•',visible=False)
                dot.add_css_class('unseen-dot')
                part.append(dot)
                self.relay_dot = dot
            press = Gtk.GestureClick()
            press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            press.connect('pressed',lambda *_a,key=key: setattr(self,'relay_want',key))
            part.add_controller(press)
            chip.append(part)
            self.relay_parts[key] = (part,count)
        self.relay_button.set_child(chip)
        relay_pop = Gtk.Popover()
        relay_pop.add_css_class('relay-pop')
        self.relay_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
        self.relay_body.add_css_class('relay-log')
        relay_pop.set_child(self.relay_body)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed',lambda _c,key,_code,mods: self.relay_key(key,mods))
        relay_pop.add_controller(keys)
        relay_pop.connect('show',lambda *_: self.relay_opened())
        relay_pop.connect('closed',lambda *_: GLib.idle_add(lambda: self.editor.grab_focus() and False))
        self.relay_button.set_popover(relay_pop)
        self.relay_shown = None
        self.relay_fresh = None
        self.relay_page = None      # the tab the user last looked at
        self.relay_want = None      # the tab a click on the chip asked for
        self.relay_picked = None    # the tab the user last chose, not one drawn first
        self.relay_rows = {}        # tab -> [(row widget, kind, thing)]
        self.relay_tabs = {}        # tab -> its toggle in the segment bar
        self.relay_cursor = -1      # the row the keys are on; -1 is the tab bar
        self.relay_choosing = None
        self.other_handoffs = False
        header.append(self.relay_button)
        self.find_bar = Gtk.Box(spacing=6,visible=False)
        self.find_bar.add_css_class('find-bar')
        self.find_entry = Gtk.Entry(placeholder_text='Find in transcript',hexpand=True)
        self.find_entry.connect('changed',lambda *_: self.update_find(scroll=True))
        self.find_bar.append(self.find_entry)
        self.find_count = Gtk.Label(xalign=1)
        self.find_count.add_css_class('find-count')
        self.find_bar.append(self.find_count)
        self.find_prev = fx.icon_control(Gtk.Button(icon_name='go-up-symbolic',focus_on_click=False,
                                                    tooltip_text='Previous match  Shift Enter'),compact=True)
        self.find_prev.connect('clicked',lambda *_: self.step_find(-1))
        self.find_bar.append(self.find_prev)
        self.find_next = fx.icon_control(Gtk.Button(icon_name='go-down-symbolic',focus_on_click=False,
                                                    tooltip_text='Next match  Enter'),compact=True)
        self.find_next.connect('clicked',lambda *_: self.step_find(1))
        self.find_bar.append(self.find_next)
        find_close = fx.icon_control(Gtk.Button(icon_name='window-close-symbolic',focus_on_click=False,
                                                tooltip_text='Close search  Esc'),compact=True)
        find_close.connect('clicked',lambda *_: self.close_find())
        self.find_bar.append(find_close)
        pane.append(self.find_bar)
        self.find_matches = []
        self.find_idx = -1
        self.output = Gtk.TextView(editable=False,cursor_visible=False,wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                   pixels_above_lines=4,pixels_below_lines=3,pixels_inside_wrap=4,
                                   left_margin=6,right_margin=10,top_margin=10,bottom_margin=10)
        self.output.add_css_class('transcript')
        self.buf = self.output.get_buffer()
        self.end_mark = self.buf.create_mark('end',self.buf.get_end_iter(),False)
        # Every line wraps, as in a terminal: no line is wider than the pane.
        # Tables and boxes with words wrap between words; pure drawing, a
        # border or a logo, wraps at the edge the way a terminal wraps it.
        self.buf.create_tag('grid',family='monospace',pixels_above_lines=1,pixels_below_lines=1,
                            foreground=self.brand.accent)
        self.buf.create_tag('art',family='monospace',pixels_above_lines=1,pixels_below_lines=1,
                            wrap_mode=Gtk.WrapMode.CHAR,foreground=self.brand.accent)
        self.heading_tag = self.buf.create_tag('heading',weight=700,foreground=self.brand.accent,pixels_above_lines=9,pixels_below_lines=4)
        # Code and diffs sit in one solid band: the same margins, no gaps between lines.
        block = dict(family='monospace',left_margin=10,right_margin=10,pixels_above_lines=0,
                     pixels_below_lines=0,pixels_inside_wrap=0)
        self.code_tag = self.buf.create_tag('code',foreground='#c3d9e8',paragraph_background='#1c2127',**block)
        self.buf.create_tag('added',foreground='#a3dbad',paragraph_background='#1b3224',**block)
        self.buf.create_tag('removed',foreground='#f3aaa8',paragraph_background='#392323',**block)
        self.buf.create_tag('hunk',foreground='#9fc6f9',paragraph_background='#1f2c3d',**block)
        # Lines the CLI itself paints as added or removed, such as Claude Code's edits: the
        # same bands, keeping the CLI's own text colors.
        self.buf.create_tag('added_line',paragraph_background='#1b3224')
        self.buf.create_tag('removed_line',paragraph_background='#392323')
        # A block's language, small, above it.
        self.buf.create_tag('fence',foreground='#9a9a9a',scale=.8,left_margin=10,pixels_above_lines=6,
                            pixels_below_lines=2,weight=600)
        self.images,self.cache,self.pending = [],{},{}
        self.thumbs,self.thumbs_waiting,self.seen_shown = {},{},{}
        self.buf.create_tag('user',paragraph_background='#292c30',foreground='#fafafa',
                            left_margin=10,right_margin=10,pixels_above_lines=2,pixels_below_lines=2)
        self.buf.create_tag('user_first',pixels_above_lines=7)
        self.buf.create_tag('user_last',pixels_below_lines=7)
        self.buf.create_tag('bold',weight=700)
        self.buf.create_tag('inline',family='monospace',foreground='#f0cc99',background='#2c2a29')
        self.buf.create_tag('bullet',foreground=self.brand.accent,weight=700)
        self.buf.create_tag('gap',scale=.55,pixels_above_lines=1,pixels_below_lines=1)
        self.buf.create_tag('italic',style=Pango.Style.ITALIC)
        self.buf.create_tag('link',underline=Pango.Underline.SINGLE,foreground='#92cafa')
        self.links = {}
        link_click = Gtk.GestureClick(button=1)
        link_click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        link_click.connect('pressed',self.link_pressed)
        link_click.connect('released',self.link_released)
        self.output.add_controller(link_click)
        hover = Gtk.EventControllerMotion()
        hover.connect('motion',self.link_motion)
        self.output.add_controller(hover)
        self.pressed_link = self.hover_link = None
        self.buf.create_tag('muted',foreground='#adadad')
        self.meta_tag = self.buf.create_tag('meta',foreground='#a1a4aa',pixels_above_lines=5,pixels_below_lines=5)
        self.find_tag = self.buf.create_tag('find_match',background='#4d4329',foreground='#fff3cf')
        self.find_current_tag = self.buf.create_tag('find_current',background='#8f6b29',foreground='#ffffff')
        self.scroll = Gtk.ScrolledWindow(child=self.output,vexpand=True,hscrollbar_policy=Gtk.PolicyType.NEVER)
        # The transcript never scrolls sideways: every line wraps, and with
        # no scrollbar there'd be no way back.
        self.scroll.get_hadjustment().connect('value-changed',lambda a: a.get_value() and a.set_value(0))
        self.scroll_overlay = Gtk.Overlay(child=self.scroll,vexpand=True)
        self.jump_btn = Gtk.Button(label='↓ Jump to bottom',focus_on_click=False,visible=False,
                                   halign=Gtk.Align.END,valign=Gtk.Align.END,
                                   tooltip_text='Return to live output')
        self.jump_btn.add_css_class('flat')
        self.jump_btn.add_css_class('jump-bottom')
        self.jump_btn.connect('clicked',lambda *_: self.jump_to_bottom())
        self.scroll_overlay.add_overlay(self.jump_btn)
        pane.append(self.scroll_overlay)
        self.history = session.scrollback
        self.follow = self.history.position is None
        self.unseen_output = False
        self.scroll_revision = 0
        self.wheel_tick = None
        self._updating = False
        self._programmatic_scroll = False
        self.scroll_input_until = 0
        self.dragging_scrollbar = False
        adj = self.scroll.get_vadjustment()
        self.pin_tick = None
        self.smooth_until = self.scroll_frame = 0
        self.repaint_timer = None
        self.repaint_deadline = None
        adj.connect('value-changed',self.scrolled)
        adj.connect('changed',self.bounds_changed)
        # Scrolling past the top loads earlier turns from the CLI's log.
        self.scroll.connect('edge-overshot',lambda _w,pos: pos==Gtk.PositionType.TOP and self.load_earlier())
        self.anchor_line = None
        # A layout change (an attachment, menu, pill or font change) can move
        # the adjustment just like a scroll. Only user input changes follow mode.
        drag = Gtk.GestureClick(button=0)
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.connect('pressed',lambda *_: setattr(self,'dragging_scrollbar',True))
        for signal in ('released','cancel','stopped'):
            drag.connect(signal,lambda *_: setattr(self,'dragging_scrollbar',False))
        self.scroll.get_vscrollbar().add_controller(drag)
        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect('scroll',self.wheel)
        self.scroll.add_controller(wheel)
        pill = Gtk.Box(spacing=11,halign=Gtk.Align.START)
        pill.add_css_class('thinking')
        self.pill_loader = fx.Loader(self.brand.provider,30,valign=Gtk.Align.CENTER)
        pill.append(self.pill_loader)
        self.pill_text = Gtk.Label(xalign=0,margin_end=3)
        self.pill_text.add_css_class('shimmer')
        pill.append(self.pill_text)
        self.waveform = fx.Waveform(self.brand.provider)
        pill.append(self.waveform)
        self.pill_meta = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END,margin_end=3)
        self.pill_meta.add_css_class('pill-meta')
        pill.append(self.pill_meta)
        self.pill = fx.Slide(pill,vertical=True,duration=.24,shown=False,overshoot=0.9,travel_cap=18)
        pane.append(self.pill)
        pane.append(self.call_bar)
        self.shimmer_tick = None
        self.pill_words = ''
        self.menu_label = Gtk.Label(xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR,selectable=True)
        self.panel = Gtk.ScrolledWindow(child=self.menu_label,visible=False,min_content_height=44,
                       propagate_natural_height=True,max_content_height=160,hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.panel.add_css_class('agent-panel')
        # The CLI's own input, under review: say whose it is and how to leave.
        self.panel_hint = Gtk.Label(xalign=0,visible=False,ellipsize=Pango.EllipsizeMode.END,
                                    label=f'Enter  send     Esc  back to your draft     Typing edits {self.brand.name}\u2019s input')
        self.panel_hint.add_css_class('hint')
        # Unified native card for approvals, pickers and multi-choice/forms.
        self.choice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6,visible=False)
        self.choice.add_css_class('choice-area')
        self.choice_key = None
        self.current_menu = None
        # Native slash command palette above the input bar.
        self.slash_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,visible=False)
        self.slash_box.add_css_class('slash-menu')
        self.slash_key = None
        self.current_slash = None
        self.slash_grace = None
        self.slash_retry = None
        # Queued follow-up messages waiting for the current turn.
        self.queue_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4,visible=False)
        self.queue_box.add_css_class('queue-strip')
        # A CLI's own screen (a slider, a picker, a status page) drawn in
        # Relay's style. Keys go to the CLI, which stays the source of truth.
        self.screen_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8,visible=False)
        self.screen_card.add_css_class('cli-screen')
        self.screen_title = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END,visible=False)
        self.screen_title.add_css_class('cli-screen-title')
        self.screen_card.append(self.screen_title)
        self.screen_body = Gtk.Label(xalign=0,yalign=0,use_markup=True)
        self.screen_body.add_css_class('cli-screen-body')
        self.screen_scroll = Gtk.ScrolledWindow(child=self.screen_body,propagate_natural_height=True,
                                                max_content_height=380)
        self.screen_card.append(self.screen_scroll)
        self.screen_hint = Gtk.Label(xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.screen_hint.add_css_class('hint')
        self.screen_card.append(self.screen_hint)
        self.screen_key = None
        self.screen_since = None
        self.screen_leaving = None
        self.screen_retry = None
        self.prompt_screen = None
        self.menu_header = None
        # The chat is an overlay. Its minimum height can exceed the tile
        # unless the entire prompt, including its header and hints, can scroll.
        self.choice_scroll = Gtk.ScrolledWindow(child=self.choice,visible=False,
            propagate_natural_height=True,max_content_height=460,hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.choice.bind_property('visible',self.choice_scroll,'visible')
        self.choice_scroll.get_vadjustment().connect('changed',lambda *_: self.reveal_answer(self.choice_key))
        pane.append(self.choice_scroll)
        pane.append(self.slash_box)
        pane.append(self.screen_card)
        pane.append(self.panel)
        pane.append(self.panel_hint)
        self.queue_scroll = Gtk.ScrolledWindow(child=self.queue_box,propagate_natural_height=True,
                              max_content_height=128,hscrollbar_policy=Gtk.PolicyType.NEVER)
        pane.append(self.queue_scroll)
        self.reply_card = ReplyCard(self.send_answer,self.dismiss_question)
        pane.append(self.reply_card)
        self.bottom = bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6)
        bottom.add_css_class('draft')
        pane.append(bottom)
        self.editor = PromptEditor(buffer=session.draft,wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                   accepts_tab=False,top_margin=8,bottom_margin=8,
                                   pixels_above_lines=2,pixels_below_lines=2,pixels_inside_wrap=2)
        self.editor.add_css_class('prompt')
        self.font = Gtk.CssProvider()
        for widget in (self.output,self.editor):
            widget.get_style_context().add_provider(self.font,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+1)
        self.attachments = attachments.Attachments(self)
        bottom.append(self.attachments)
        self.voice_preview = Gtk.Label(xalign=0,visible=False,ellipsize=Pango.EllipsizeMode.START)
        self.voice_preview.add_css_class('voice-preview')
        bottom.append(self.voice_preview)
        line = Gtk.Box(spacing=8)
        line.add_css_class("prompt-line")
        prefix = Gtk.Label(label={'claude':'❯','codex':'›'}.get(self.brand.provider,'>'),valign=Gtk.Align.START)
        prefix.add_css_class('signature')
        prefix.set_margin_top(8)
        line.append(prefix)
        self.editor_scroll = Gtk.ScrolledWindow(child=self.editor,max_content_height=166,
                          hexpand=True,propagate_natural_height=True,hscrollbar_policy=Gtk.PolicyType.NEVER)
        line.append(self.editor_scroll)
        self.apply_font()
        bottom.append(line)
        self.mic = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER)
        fx.icon_control(self.mic)
        self.mic.add_css_class('mic')
        self.mic.connect('clicked',self.voice.toggle)
        self.mic_state = ''
        line.append(self.mic)
        self.call_start = None
        if self.brand.provider in VOICE_KEYS:
            key = 'F8' if self.brand.provider=='codex' else 'F6'
            self.call_start = fx.icon_control(Gtk.Button(focus_on_click=False,
                tooltip_text=f'Start a voice call with {self.brand.name}  {key} · Provider audio, local meter if needed'))
            self.call_start.set_child(Gtk.Image.new_from_file(str(ICONS/'call-start.svg')))
            self.call_start.add_css_class('send-btn')
            self.call_start.connect('clicked',lambda *_: window.voice_action('start'))
            line.append(self.call_start)
        self.stop_btn = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER,visible=False,
                                   tooltip_text='Stop task  Esc')
        self.stop_btn.set_child(Gtk.Image.new_from_file(str(ICONS/'stop.svg')))
        fx.icon_control(self.stop_btn)
        self.stop_btn.add_css_class('stop-btn')
        self.stop_btn.connect('clicked',lambda *_: window.stop_live())
        line.append(self.stop_btn)
        self.insert = Gtk.Button(focus_on_click=False,valign=Gtk.Align.CENTER,
                                 tooltip_text='Send  Enter')
        self.insert.set_child(Gtk.Image.new_from_file(str(ICONS/'send.svg')))
        fx.icon_control(self.insert)
        self.insert.add_css_class('send-btn')
        self.insert.connect('clicked',lambda *_: window.send_live())
        line.append(self.insert)
        self.footer = Gtk.Label(xalign=0,visible=False,ellipsize=Pango.EllipsizeMode.END)
        self.footer_keys = set()
        self.footer.add_css_class('agent-footer')
        pane.append(self.footer)
        self.last = ''
        self.rendered_lines = []
        self.render_states = [(False,False,False)]
        self.reflow_prefix = ''
        self.reflow_start = 0
        self.reflow_key = None
        self.tick = self.timer = None
        self.running = False
        self.sending = session.sending
        self.editor.set_editable(not self.sending)
        self.attachments.set_sensitive(not self.sending)
        self.fade = None
        self.fresh = self.buf.create_tag('fresh',foreground='#ababab')
        self.render_queue()
        self.display_card = None
        self.render_relay()
        GLib.idle_add(self.open_unseen)

    def start(self):
        self.running = True
        self.signal = self.session.term.connect('contents-changed',self.changed)
        self.refresh()
        self.indicator()
        self.timer = GLib.timeout_add(140,self.indicator)
        if not self.passive:        # a tile in the background never takes the keys
            self.focus_input()

    def focus_input(self):
        (self.session.term if self.session.direct else self.editor).grab_focus()

    def dismiss_question(self,request):
        self.session.dismissed_question = request
        self.reply_card.show_request(None)
        self.editor.grab_focus()

    def send_answer(self,request,answers):
        s = self.session
        if (self.window.composer is not self or self.reply_card.request!=request or s.sending or
                s.direct or not all(map(questions.safe,answers))):
            return
        if not request.thread and questions.reply_choices(parse_screen(s.screen(),s.cursor_line())[0])!=request:
            self.changed()
            return
        # A choice is ordinary user text. A leading slash, bang or digit
        # in an agent-provided option must never be treated as a CLI action.
        text = 'My answer: '+answers[0] if len(answers)==1 else 'My answers:\n'+'\n'.join(
            f'{i}. {value}' for i,value in enumerate(answers,1))
        self.window._submit_payload(self,s,text,text,[],reply=request)

    def render_question(self,mode,screen,cursor,text):
        s = self.session
        if mode or self.passive or s.state=='approval' or self.brand.provider not in ('agy','claude','codex'):
            self.reply_card.set_visible(False)
            return
        request = s.question if self.brand.provider=='codex' else None
        # A question in a reply waits for you only once the turn is over: while
        # the agent is still working, its input row is there but it isn't asking.
        if (not request and s.state!='working' and infer(screen)!='working'
                and prompt_ready(screen,cursor,self.brand)):
            request = questions.reply_choices(text)
        if request==s.dismissed_question:
            request = None
        elif not request and s.dismissed_question and not s.dismissed_question.thread:
            s.dismissed_question = None
        self.reply_card.show_request(request)
        self.reply_card.set_visible(bool(request))

    def render_queue(self):
        while child := self.queue_box.get_first_child():
            self.queue_box.remove(child)
        queue = self.session.queue
        self.queue_box.set_visible(bool(queue))
        self.queue_scroll.set_visible(bool(queue))
        if not queue:
            return
        paused = self.session.queue_paused
        for idx,item in enumerate(queue):
            row = Gtk.Box(spacing=8)
            row.add_css_class('queue-item')
            badge = Gtk.Label(label='Paused' if paused else (f'Queued #{idx+1}' if len(queue)>1 else 'Queued'))
            badge.add_css_class('queue-badge')
            if paused:
                badge.add_css_class('paused')
            row.append(badge)
            preview = Gtk.Label(label=item['preview'],xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
            preview.add_css_class('queue-preview')
            preview.set_tooltip_text(item['text'])
            row.append(preview)
            if paused and idx==0:
                resume = Gtk.Button(icon_name='media-playback-start-symbolic',focus_on_click=False,tooltip_text='Resume sending queued messages')
                fx.icon_control(resume,compact=True)
                resume.connect('clicked',lambda *_: self.window.resume_queue(self.session))
                row.append(resume)
            edit = Gtk.Button(icon_name='document-edit-symbolic',focus_on_click=False,tooltip_text='Move back to draft to edit')
            fx.icon_control(edit,compact=True)
            edit.connect('clicked',lambda *_,qid=item['id']: self.window.edit_queued(self.session,qid))
            row.append(edit)
            cancel = Gtk.Button(icon_name='window-close-symbolic',focus_on_click=False,tooltip_text='Cancel queued message')
            fx.icon_control(cancel,compact=True)
            cancel.add_css_class('queue-cancel')
            cancel.connect('clicked',lambda *_,qid=item['id']: self.window.cancel_queued(self.session,qid))
            row.append(cancel)
            self.queue_box.append(row)

    def render_slash(self,parsed):
        key = (parsed.signature,parsed.selected_index)
        if key==self.slash_key:
            return
        self.slash_key = key
        if not hasattr(self,'slash_listing'):
            self.slash_query = Gtk.Label(xalign=0,ellipsize=Pango.EllipsizeMode.END)
            self.slash_query.add_css_class('slash-query')
            self.slash_box.append(self.slash_query)
            self.slash_listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
            self.slash_scroll = Gtk.ScrolledWindow(child=self.slash_listing,propagate_natural_height=True,
                    max_content_height=256,hscrollbar_policy=Gtk.PolicyType.NEVER)
            self.slash_box.append(self.slash_scroll)
            self.window.reveal_choice(self.slash_scroll,self.slash_listing)
            hint = Gtk.Label(label='↑ ↓  choose     Tab  complete     Enter  run     Esc  cancel',xalign=0,
                             ellipsize=Pango.EllipsizeMode.END)
            hint.add_css_class('hint')
            self.slash_box.append(hint)
        marker = {'claude':'❯','codex':'›'}.get(self.brand.provider,'>')
        self.slash_query.set_text(f'{marker}  {parsed.query}')
        # A moving CLI completion window may replace all its rows on each
        # keystroke. Reuse the same viewport and buttons across repaints.
        listing = self.slash_listing
        buttons = list(listing)
        for idx,item in enumerate(parsed.items):
            if idx>=len(buttons):
                b = Gtk.Button(focus_on_click=False)
                b.add_css_class('flat')
                b.add_css_class('slash-item')
                row = Gtk.Box(spacing=12)
                b.cmd = Gtk.Label(xalign=0,max_width_chars=35,ellipsize=Pango.EllipsizeMode.END)
                b.cmd.add_css_class('slash-cmd')
                b.desc = Gtk.Label(xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
                b.desc.add_css_class('slash-desc')
                row.append(b.cmd)
                row.append(b.desc)
                b.set_child(row)
                b.connect('clicked',lambda button,target=idx: self.window.choose_slash(
                    self.session,target,button.signature))
                listing.append(b)
            else:
                b = buttons[idx]
            b.signature = parsed.signature
            b.cmd.set_text(item.command)
            b.desc.set_text(item.description)
            b.set_tooltip_text(item.description or item.command)
            if item.selected:
                b.add_css_class('selected')
            else:
                b.remove_css_class('selected')
        for b in buttons[len(parsed.items):]:
            listing.remove(b)
        self.slash_scroll.set_visible(bool(parsed.items))
        self.slash_scroll.reveal_selected()

    def retry_slash(self):
        self.slash_retry = None
        self.changed()
        return False

    def show_panel(self,mode,screen,cursor):
        was_following = self.follow
        if mode and self.voice.recording:
            self.voice.stop()
        if self.session.direct=='input' and mode is None:
            self.window.input_done(self.session)
        self.session.direct = mode
        self.bottom.set_visible(not mode and not self.passive)
        if mode:
            self.reply_card.set_visible(False)
        if mode=='screen':
            self.choice.set_visible(False)
            self.slash_box.set_visible(False)
            self.panel.set_visible(False)
            self.panel_hint.set_visible(False)
            self.current_menu = self.current_slash = None
            self.choice_key = self.slash_key = None
            self.render_screen(screen)
            self.footer.hide()
            self.focus_input()
            return 'screen'
        self.hide_screen()
        menu = approvals.parse(screen) if mode=='choice' else None
        if mode=='slash':
            self.session.capture_colors()
        slash = approvals.parse_slash(screen,cursor,self.session.live_bg,self.session.live_colors) if mode=='slash' else None
        self.current_menu = menu
        self.current_slash = slash
        if not slash:
            self.slash_key = None
        self.choice.set_visible(bool(menu))
        self.slash_box.set_visible(bool(slash))
        self.panel.set_visible(False)
        self.panel_hint.set_visible(False)
        if menu:
            notes = picker_notes(menu,screen)
            header = self.menu_header = menu_header(menu,screen,self.prompt_screen)
            # Keys go to the CLI; its own selection is the source of truth. Rebuild only on change.
            key = (menu.signature,menu.selected.number if menu.selected else None,tuple(o.checked for o in menu.options),menu.tabs,notes,header)
            if key!=self.choice_key:
                self.choice_key = key
                while child := self.choice.get_first_child():
                    self.choice.remove(child)
                self.choice.append(self.window.approval_card(self.session,menu=menu,header=header[:2]))
                if notes:
                    # Settings under a picker's options, like /model's effort level.
                    note = Gtk.Label(label='\n'.join(notes),xalign=0,wrap=True)
                    note.add_css_class('picker-notes')
                    self.choice.append(note)
                parts = ['↑ ↓  choose']
                if menu.multi:
                    parts.append('Space  toggle')
                if menu.tabs:
                    parts.append('← →  section')
                parts.extend(['Enter  confirm','Esc  cancel','or click'])
                rows = screen.splitlines()
                _,end,hints,_ = cli_region(screen)
                if menu.kind!='approval' and hints<end:
                    # A picker names its own keys, like /model's "s to use this
                    # session only". Show those, since every key reaches the CLI.
                    parts = [relay_hints(rows[hints:end])]
                    if menu.options and menu.answer is None:
                        parts.append('or click')
                hint = Gtk.Label(label='     '.join(parts),xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR)
                hint.add_css_class('hint')
                self.choice.append(hint)
                self.choice_scroll.get_vadjustment().set_value(0)
                GLib.idle_add(self.reveal_answer,self.choice_key)
            self.footer.hide()
            self.follow = was_following
            if was_following:
                self.to_bottom()
            self.focus_input()
            return menu
        self.choice_key = None
        if slash:
            self.render_slash(slash)
            self.footer.hide()
            self.follow = was_following
            if was_following:
                self.to_bottom()
            self.focus_input()
            return slash
        self.slash_key = None
        if mode:
            # Show only the editable field here. Unknown CLI screens stay in
            # the normal transcript so their instructions remain accessible.
            field = input_field(screen,cursor) if mode=='input' else ''
            self.menu_label.set_text(mask_images(field,self.session.image_refs))
            self.panel.set_visible(bool(field))
            self.panel_hint.set_visible(mode=='input' and bool(field))
            if field:
                GLib.idle_add(self.panel_to_bottom)
            self.footer.hide()
        else:
            self.follow = was_following
            if was_following:
                self.to_bottom()
        self.focus_input()
        return None

    def reveal_answer(self,key):
        """Keep the active row reachable when a long card is rebuilt."""
        if key is None or self.choice_key!=key or not self.choice.get_mapped():
            return False
        card = self.choice.get_first_child()
        target = card.answer_target
        if target:
            ok,bounds = target.compute_bounds(self.choice)
            if ok:
                adj = self.choice_scroll.get_vadjustment()
                y = bounds.get_y()
                adj.clamp_page(y,y+min(bounds.get_height(),adj.get_page_size()))
        return False

    def panel_to_bottom(self):
        adj = self.panel.get_vadjustment()
        adj.set_value(adj.get_upper()-adj.get_page_size())
        return False

    def render_screen(self,screen):
        """Draw the CLI's own screen as a card: its rows in its own colors,
        its title on top and its key hints in Relay's style underneath."""
        rows = screen.splitlines()
        start,end,hints,full = cli_region(screen,self.prompt_screen)
        try:
            runs = screen_runs(self.session.term.get_text_format(Vte.Format.HTML) or '')
        except (GLib.Error,TypeError):
            runs = []
        if len(runs)<end or any(''.join(t for t,_ in runs[i]).rstrip()!=rows[i].rstrip()
                                for i in range(start,hints)):
            # The export and the text grid disagree mid-redraw. Draw plain text.
            runs = [[(row,'')] for row in rows]
        hint_rows = rows[hints:end]
        title = None
        if full and start<hints:
            title,top_hint = cli_title(rows[start])
            if top_hint:
                start += 1
                hint_rows = hint_rows+[top_hint]
        body = list(range(start,hints))
        while body and not rows[body[-1]].strip():
            body.pop()
        if (not title and len(body)>2 and len(rows[body[0]].strip())<=40
                and not rows[body[1]].strip()):
            # A short first line set apart by a blank one is the screen's heading.
            title = rows[body[0]].strip()
            body = body[2:]
            while body and not rows[body[0]].strip():
                body.pop(0)
        indent = min((len(rows[i])-len(rows[i].lstrip()) for i in body if rows[i].strip()),default=0)
        markup = '\n'.join(runs_markup(runs[i],indent) for i in body)
        hint = relay_hints(hint_rows)
        key = (markup,title,hint,full)
        if key==self.screen_key:
            return
        self.screen_key = key
        self.screen_title.set_text(title or '')
        self.screen_title.set_visible(bool(title))
        self.screen_body.set_markup(markup)
        # A CLI that indents its whole screen deeply is centering it, like a slider.
        self.screen_body.set_halign(Gtk.Align.CENTER if not full and indent>=12 else Gtk.Align.FILL)
        self.screen_hint.set_text(hint)
        self.screen_hint.set_visible(bool(hint))
        # A full page takes the transcript's place; an inline picker sits below it.
        self.scroll_overlay.set_visible(not full)
        self.screen_card.set_vexpand(full)
        self.screen_scroll.set_vexpand(full)
        self.screen_scroll.set_max_content_height(-1 if full else 380)
        if full:
            self.screen_card.add_css_class('full')
        else:
            self.screen_card.remove_css_class('full')
        self.screen_card.set_visible(True)

    def retry_screen(self,delay):
        if self.screen_retry:
            GLib.source_remove(self.screen_retry)
        def retry():
            self.screen_retry = None
            self.changed()
            return False
        self.screen_retry = GLib.timeout_add(max(1,int(delay)//1000+1),retry)

    def hide_screen(self):
        if self.screen_card.get_visible():
            self.screen_card.set_visible(False)
            self.scroll_overlay.set_visible(True)
            self.screen_key = None

    def stop(self):
        self.stop_wheel()
        self.history.position = None if self.follow else self.scroll.get_vadjustment().get_value()
        self.running = False
        if self.repaint_timer:
            GLib.source_remove(self.repaint_timer)
            self.repaint_timer = None
        if self.slash_retry:
            GLib.source_remove(self.slash_retry)
            self.slash_retry = None
        if self.screen_retry:
            GLib.source_remove(self.screen_retry)
            self.screen_retry = None
        if self.pin_tick is not None:
            self.remove_tick_callback(self.pin_tick)
            self.pin_tick = None
        self.attachments.stop()
        self.voice.stop()
        self.sync_mic_meter(False)
        if self.shimmer_tick is not None:
            self.pill_text.remove_tick_callback(self.shimmer_tick)
            self.shimmer_tick = None
        self.session.term.disconnect(self.signal)
        if self.tick:
            self.remove_tick_callback(self.tick)
        if self.timer:
            GLib.source_remove(self.timer)
        if self.fade:
            self.remove_tick_callback(self.fade)

    def shimmer(self,widget,clock):
        # A light band sweeps across the status words, like a glint on glass.
        t = clock.get_frame_time()/1e6
        words = self.pill_words
        n = max(1,len(words))
        center = (t*.9 % 1.6 - .3)*n
        accent = fx.rgb(self.brand.accent)
        out = []
        for i,ch in enumerate(words):
            k = max(0.0,1-abs(i-center)/4.5)
            r,g,b = fx.mix((.62,.63,.66),fx.mix(accent,(1,1,1),.55),k)
            out.append(f'<span foreground="#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}">'
                       f'{GLib.markup_escape_text(ch)}</span>')
        widget.set_markup(''.join(out))
        return True

    def pulse_sent(self):
        """A crisp, subtle confirmation rim when the user sends a prompt."""
        if not self.running:
            return
        if not self.session.animate or not fx.animations(self):
            return
        self.bottom.add_css_class('sent')
        GLib.timeout_add(260,lambda: self.bottom.remove_css_class('sent') or False)

    def call_indicator(self,animate):
        call = self.session.voice_call
        connected = bool(call.state or call.pending)
        self.call_bar.set_visible(connected)
        self.mic.set_visible(not connected)
        if not connected:
            self.orb.show_state(None,False)
            self.sync_mic_meter(False)
            return
        muted = call.state=='Muted'
        title = orb = call.label
        # The call bar stands in for the thinking pill during a call.
        work = self.agent_activity()
        if call.warning:
            orb = 'Check mic'
        elif muted and call.paused and not call.pending:
            title = 'Muted on switch'
        elif work and not call.pending and call.state not in ('Muted','Speaking'):
            title,orb = work[0],'Thinking'
        elif title=='Live':
            title = 'Voice connected'
        elif title=='Heard':
            title = 'Heard you'
        self.orb.show_state(orb,animate)
        self.sync_mic_meter(orb=='Listening' and animate and not self.session.direct)
        elapsed = max(0,int(time.monotonic()-call.since)) if call.state else 0
        detail = '  ·  '.join([self.brand.name,f'{elapsed//60:02d}:{elapsed%60:02d}']+(work[1] if work else []))
        # Mic state and warnings must be legible even mid-transition. Keep
        # the scramble for ordinary activity changes and animate the orb.
        scramble = animate and not (call.pending or call.warning or orb in ('Listening','Muted','Mic on'))
        self.call_title.set_text(title,scramble)
        if self.call_detail.get_text()!=detail:
            self.call_detail.set_text(detail)
            self.call_detail.set_tooltip_text(detail)
        mute = 'Unmute microphone' if muted else 'Mute microphone'
        if self.call_mute.get_tooltip_text()!=mute:
            icon = 'mic-muted.svg' if muted else 'mic.svg'
            self.call_mute.set_child(Gtk.Image.new_from_file(str(ICONS/icon)))
            self.call_mute.set_tooltip_text(mute)
            self.call_mute.update_property([Gtk.AccessibleProperty.LABEL],[mute])
        meter = getattr(self,'mic_meter',None)
        self.call_mute.set_sensitive(call.can_mute)
        hint = ('Muted while you were away. Relay unmutes it when you return.' if call.paused and muted
                else 'Voice state reported by '+self.brand.name+'. Switching away requests mute.')
        if not call.can_mute:
            hint = 'Mute shortcut unavailable. Check the microphone in '+self.brand.name+'.'
        if self.orb.source is call:
            hint += '\nThe orb follows the microphone level reported by '+self.brand.name+'.'
        elif meter and meter.running:
            hint += '\nRelay is measuring local microphone volume for the orb. Audio is discarded.'
        elif meter and meter.failed:
            hint += '\nLocal microphone meter unavailable.'
        self.call_bar.set_tooltip_text(hint)
        self.call_bar.set_sensitive(not self.session.direct and not call.pending and
                                    not self.sending and self.session.state!='approval')

    def dock(self,slot):
        """The wall's one input box is this chat's: its input row moves there."""
        self.passive = False
        self.bottom.get_parent().remove(self.bottom)
        slot.append(self.bottom)
        self.bottom.set_visible(not self.session.direct)

    def undock(self,passive=True):
        parent = self.bottom.get_parent()
        if parent is not self.pane:
            parent.remove(self.bottom)
            self.pane.insert_child_after(self.bottom,self.reply_card)
        self.passive = passive
        self.bottom.set_visible(not passive and not self.session.direct)

    def show_display(self,item):
        """What the agent showed, in a sheet rising from the message box with
        the agent's line on top. The message box keeps the user's keys."""
        from relay.ui.widgets import brand_mark
        self.close_display()
        item['seen'] = True
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=10,valign=Gtk.Align.END)
        card.add_css_class('display-card')
        head = Gtk.Box(spacing=10)
        head.append(brand_mark(self.brand))
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2,hexpand=True)
        message = Gtk.Label(label=item.get('message') or item['title'],xalign=0,wrap=True,
                            wrap_mode=Pango.WrapMode.WORD_CHAR)
        message.add_css_class('display-message')
        words.append(message)
        line = Gtk.Box(spacing=6)
        line.append(Gtk.Image(file=str(ICONS/f'show-{item.get("type","doc")}.svg'),pixel_size=12))
        what = Gtk.Label(label=item['title'] if item['title']!=item.get('message') else
                         {'doc':'Document','diff':'Diff','image':'Image','code':'Code'}
                         .get(item.get('type'),'Shown'),xalign=0,ellipsize=Pango.EllipsizeMode.END)
        what.add_css_class('display-title')
        line.append(what)
        words.append(line)
        head.append(words)
        hint = Gtk.Label(label='Replies are about this  ·  Select to quote  ·  Esc  Close',valign=Gtk.Align.START)
        hint.add_css_class('display-hint')
        head.append(hint)
        close = Gtk.Button(has_frame=False,valign=Gtk.Align.START,tooltip_text='Close  Esc',
                           focus_on_click=False,focusable=False)
        close.set_child(Gtk.Label(label='✕'))
        close.add_css_class('display-close')
        close.connect('clicked',lambda *_: self.close_display())
        head.append(close)
        card.append(head)
        try:
            body = self.window.display_view(item)
        except (OSError,ValueError,GLib.Error,RecursionError,UnicodeError) as error:
            body = Gtk.Label(label=str(error),xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR)
        # As tall as it needs, up to two thirds of the conversation. Anything
        # wider than the window scrolls sideways rather than pushing past it.
        room = self.scroll_overlay.get_height() or 600
        self.display_scroll = Gtk.ScrolledWindow(child=body,propagate_natural_height=True,
                                                 max_content_height=max(160,int(room*.68)-80),
                                                 hscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        card.append(self.display_scroll)
        # The conversation steps back behind a dark layer, so the sheet reads
        # on its own. Clicking the layer closes the sheet.
        scrim = Gtk.Box(hexpand=True,vexpand=True)
        scrim.add_css_class('display-scrim')
        away = Gtk.GestureClick()
        away.connect('released',lambda *_: self.close_display())
        scrim.add_controller(away)
        self.scroll_overlay.add_overlay(scrim)
        self.scroll_overlay.add_overlay(card)
        self.display_card,self.display_scrim = card,scrim
        self.display_item = item
        self.scroll.add_css_class('behind-display')
        self.render_relay(force=True)

    def close_display(self):
        card = getattr(self,'display_card',None)
        if card is not None:
            self.scroll_overlay.remove_overlay(card)
            self.scroll_overlay.remove_overlay(self.display_scrim)
            self.display_card = self.display_scrim = self.display_item = None
            self.scroll.remove_css_class('behind-display')
            return True
        return False

    def display_reply(self,text):
        """A message sent with a display open is about it: say which, and quote
        what the user selected in it, so the agent knows exactly what they mean."""
        item = getattr(self,'display_item',None)
        if item is None or getattr(self,'display_card',None) is None:
            return text
        picked = []
        stack = [self.display_scroll]
        while stack:
            widget = stack.pop()
            if isinstance(widget,Gtk.Label) and widget.get_selectable():
                bounds = widget.get_selection_bounds()
                if bounds and bounds[0]!=bounds[1]:
                    picked.append(widget.get_text()[min(bounds):max(bounds)])
            child = widget.get_last_child()
            while child is not None:
                stack.append(child)
                child = child.get_prev_sibling()
        about = item['title']
        if item.get('path'):
            about += f' ({item["path"]})'
        head = item.get('about') or f'(About what you showed: "{about}")'
        quote = '\n'.join('> '+line for part in picked for line in part.strip('\n').splitlines())
        return '\n'.join([head]+([quote] if quote else []))+'\n\n'+text

    def page_display(self,down):
        """Page Up and Down scroll an open display; False if none is open."""
        if getattr(self,'display_card',None) is None:
            return False
        adj = self.display_scroll.get_vadjustment()
        adj.set_value(adj.get_value()+adj.get_page_size()*(.9 if down else -.9))
        return True

    def open_unseen(self):
        """Coming back to a chat with something new to see: show the newest."""
        fresh = [d for d in self.session.displays if not d['seen']]
        if fresh and self.window.composer is self:
            self.show_display(fresh[-1])
        return False

    def open_relay(self):
        """Ctrl Shift S: the chip's popover, from the keyboard."""
        if self.relay_button.get_visible():
            self.relay_button.popup()
            return True
        return False

    def relay_opened(self):
        rows = self.relay_rows.get('handoffs',[])
        near = any(k=='limit' for _r,k,_t in rows)
        waiting = any(k=='catch' for _r,k,t in rows)
        want = self.relay_want or ('handoffs' if near else
                                   'shown' if any(not d['seen'] for d in self.session.displays) else
                                   'handoffs' if waiting else None)
        self.relay_want = None
        if self.relay_choosing is not None or self.other_handoffs:
            self.other_handoffs = False
            self.relay_choosing = None
            self.render_relay(force=True)
        if want in self.relay_tabs:
            self.relay_tabs[want].set_active(True)
        self.relay_cursor = -1
        self.move_relay(1)

    def relay_rows_here(self):
        return self.relay_rows.get(self.relay_page,[])

    def move_relay(self,step):
        rows = self.relay_rows_here()
        self.relay_cursor = max(-1,min(len(rows)-1,self.relay_cursor+step))
        for name,items in self.relay_rows.items():
            for i,(row,_kind,_thing) in enumerate(items):
                if name==self.relay_page and i==self.relay_cursor:
                    row.add_css_class('cursor')
                else:
                    row.remove_css_class('cursor')
        for name,tab in self.relay_tabs.items():
            if self.relay_cursor<0 and name==self.relay_page:
                tab.add_css_class('cursor')
            else:
                tab.remove_css_class('cursor')
        kind = rows[self.relay_cursor][1] if 0<=self.relay_cursor<len(rows) else None
        hint = getattr(self,'relay_hint',None)
        if hint is not None:
            tabs = 'Tab  Next tab    ' if len(self.relay_tabs)>1 else ''
            if kind=='choice':
                hint.set_text('↑ ↓  Move    Enter  Choose    Esc  Back')
            else:
                hint.set_text(tabs+'↑ ↓  Move    '+{'terminal':'Enter  Access','track':'Enter  Options',
                                                    'catch':'Enter  Catch up','others':'Enter  Toggle',
                                                    'connect':'Enter  Settings',
                                                    'limit':'Enter  Options','wrap':'Enter  Wrap up',
                                                    'call':'Enter  Answer'}.get(kind,'Enter  Open')+'    Esc  Close')
        if 0<=self.relay_cursor<len(rows):
            # Keep the row in view as the keys move down a long list.
            row = rows[self.relay_cursor][0]
            scroll = row.get_ancestor(Gtk.ScrolledWindow)
            if scroll is not None:
                ok,bounds = row.compute_bounds(scroll.get_child())
                if ok:
                    adj = scroll.get_vadjustment()
                    y,h = bounds.get_y(),bounds.get_height()
                    if y<adj.get_value():
                        adj.set_value(y)
                    elif y+h>adj.get_value()+adj.get_page_size():
                        adj.set_value(y+h-adj.get_page_size())

    def relay_key(self,key,mods):
        """Arrows and Enter in the chip's popover: Left and Right change tabs,
        or the level on a terminal row; Up and Down move; Enter opens."""
        if mods & (Gdk.ModifierType.CONTROL_MASK|Gdk.ModifierType.ALT_MASK):
            return False
        if key==Gdk.KEY_Escape:
            return self.relay_back()     # otherwise the menu closes itself
        rows = self.relay_rows_here()
        here = rows[self.relay_cursor] if 0<=self.relay_cursor<len(rows) else None
        if key in (Gdk.KEY_Up,Gdk.KEY_Down):
            self.move_relay(-1 if key==Gdk.KEY_Up else 1)
            return True
        if key in (Gdk.KEY_Tab,Gdk.KEY_ISO_Left_Tab):
            step = -1 if key==Gdk.KEY_ISO_Left_Tab or mods & Gdk.ModifierType.SHIFT_MASK else 1
            if self.relay_choosing:
                self.relay_back()
            names = list(self.relay_tabs)
            if len(names)>1:
                at = names.index(self.relay_page) if self.relay_page in names else 0
                self.relay_tabs[names[(at+step)%len(names)]].set_active(True)
                self.relay_cursor = -1
                self.move_relay(1)
            return True
        if key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter,Gdk.KEY_space) and here:
            row,kind,thing = here
            if kind=='shown':
                row.emit('clicked')
            elif kind=='others':
                self.toggle_handoffs()
            elif kind=='catch':
                self.relay_button.popdown()
                self.window.handoff_choice(self.session,thing.track,'catch')
            elif kind=='wrap':
                self.relay_button.popdown()
                self.window.wrap_up(self.session)
            elif kind=='connect':
                self.relay_button.popdown()
                self.window.settings('agents')
            elif kind=='history':
                self.relay_button.popdown()
                self.window.project_history(self.session)
            elif kind in ('terminal','track','limit'):
                # Its choices open as rows below it: the same keys pick one.
                self.relay_choosing = thing
                self.render_relay(force=True)
                choices = [i for i,(_r,k,t) in enumerate(self.relay_rows_here()) if k=='choice']
                # Not shared yet: the cursor starts on View, the likely choice.
                want = (thing.choices[0] if kind in ('track','limit') else thing.level if thing.shared else 'view')
                current = [i for i in choices if self.relay_rows_here()[i][2][1]==want]
                self.relay_cursor = (current or choices)[0]-1
                self.move_relay(1)
            elif kind=='choice' and thing[0].key[0] in ('track','limit'):
                row,choice = thing
                self.relay_choosing = None
                if choice not in ('dismiss','done','later'):
                    self.relay_button.popdown()
                self.window.handoff_choice(self.session,row.track,choice)
                if choice in ('dismiss','done','later'):
                    self.render_relay(force=True)
                    self.relay_cursor = -1
                    self.move_relay(1)
            elif kind=='choice':
                link,choice = thing
                self.relay_choosing = None
                if choice=='go':
                    self.relay_button.popdown()
                    link.term.window.select(link.term)
                    return True
                at = self.relay_cursor
                if choice!=link.level or not link.shared:
                    self.window.app.connection.set_level(link.agent,link.term,choice)
                self.render_relay(force=True)
                rows = self.relay_rows_here()
                self.relay_cursor = next((i for i,(_r,k,t) in enumerate(rows)
                                          if k=='terminal' and t.key==link.key),min(at,len(rows)-1))
                self.move_relay(0)
            else:
                row.set_expanded(not row.get_expanded())
            return True
        return False

    def toggle_handoffs(self):
        self.other_handoffs = not self.other_handoffs
        self.relay_choosing = None
        self.render_relay(force=True)
        self.relay_cursor = next((i for i,(_,k,_) in enumerate(self.relay_rows_here()) if k=='others'),0)
        self.move_relay(0)

    def relay_back(self):
        """Esc with a terminal's choices open closes them, back on its row."""
        link = self.relay_choosing
        if link is None:
            if self.relay_page=='handoffs' and self.other_handoffs:
                self.toggle_handoffs()
                return True
            return False
        self.relay_choosing = None
        self.render_relay(force=True)
        rows = self.relay_rows_here()
        self.relay_cursor = next((i for i,(_r,k,t) in enumerate(rows)
                                  if k in ('terminal','track','limit') and t.key==link.key),0)
        self.move_relay(0)
        return True

    def handoff_rows(self):
        """The project's handoffs as this chat sees them: work no chat is carrying
        (the warning), work this chat carries, and parallel work."""
        from relay.ui import handoffs as hand
        from relay.connection import alive
        app = self.window.app
        conn,store = app.connection,getattr(app,'tracks',None)
        if conn is None or store is None or self.brand is None:
            return None,[]
        primary,others = store.handoffs(self.window.path,conn.carrier(self.session),alive)
        return (hand.TrackRow(*primary) if primary else None),[hand.TrackRow(*r) for r in others]

    def relay_pages(self,calls,linked,displays,handoff=None,near=None,past=0,connected=True):
        """name -> rows for each kind there is: shown, terminals, calls.
        Times show once, where they change."""
        from relay.ui import links as link_ui
        pop = self.relay_button.get_popover()
        pages = {}
        def stamp(at,last):
            when = time.strftime('%H:%M',time.localtime(at))
            label = Gtk.Label(label=when if when!=last else '',width_chars=5,xalign=1)
            label.add_css_class('dim-meta')
            return label,when
        if displays:
            rows,last = [],None
            for item in reversed(displays[-12:]):
                row = Gtk.Button(has_frame=False,focusable=False,tooltip_text=item.get('message') or item['title'])
                row.add_css_class('display-row')
                if not item['seen']:
                    row.add_css_class('unseen')
                line = Gtk.Box(spacing=9)
                line.append(Gtk.Image(file=str(ICONS/f'show-{item.get("type","doc")}.svg'),pixel_size=14))
                line.append(Gtk.Label(label=item['title'],xalign=0,hexpand=True,
                                      ellipsize=Pango.EllipsizeMode.END,max_width_chars=36))
                if item.get('looked'):
                    # Not shown to you: what the agent looked at itself.
                    tag = Gtk.Label(label='looked at')
                    tag.add_css_class('dim-meta')
                    line.append(tag)
                when,last = stamp(item['at'],last)
                line.append(when)
                row.set_child(line)
                def open_it(_b,item=item):
                    pop.popdown()
                    self.window.open_display(self.session,item)
                row.connect('clicked',open_it)
                rows.append((row,'shown',item))
            pages['shown'] = rows
        def pick(row):
            # A click does what Enter does on that row.
            def picked(*_a):
                self.relay_cursor = [r for r,_k,_t in self.relay_rows_here()].index(row)
                self.relay_key(Gdk.KEY_Return,Gdk.ModifierType(0))
            press = Gtk.GestureClick()
            press.connect('released',picked)
            row.add_controller(press)
        if handoff is not None:
            from relay.ui import handoffs as hand
            rows = []
            # A limit coming close comes first: it's the one thing with a clock on it.
            for r in [hand.LimitRow(near,connected)] if near else []:
                line = hand.limit_row(r)
                line.add_css_class('relay-row')
                pick(line)
                rows.append((line,'limit',r))
                if self.relay_choosing is not None and self.relay_choosing.key==r.key:
                    for choice_line,choice in hand.choice_rows(r):
                        pick(choice_line)
                        rows.append((choice_line,'choice',(r,choice)))
            primary,others = handoff
            def add(line,kind,item=None):
                line.add_css_class('relay-row')
                pick(line)
                rows.append((line,kind,item))
            def track(r):
                if r is primary and r.role=='loose':
                    add(hand.track_row(r,catch=True),'catch',r)
                    add(hand.options_row(),'track',r)
                else:
                    add(hand.track_row(r),'track',r)
                if self.relay_choosing is not None and self.relay_choosing.key==r.key:
                    for choice_line,choice in hand.choice_rows(r):
                        if r is primary and choice=='catch':
                            continue
                        pick(choice_line)
                        rows.append((choice_line,'choice',(r,choice)))
            if primary:
                track(primary)
            if not connected:
                # Without Relay's tools it can catch up (the handoff goes in the
                # message) but can't write one: say so, and where to fix it,
                # once: near a limit, that row already offers it.
                if not near:
                    add(hand.connect_row(self.brand.name),'connect')
            elif not near and (not primary or primary.role!='mine'):
                # Near a limit, the limit row's Hand off now is this.
                add(hand.wrap_row(),'wrap')
            if 0<len(others)<=3:
                for r in others:
                    track(r)
            elif others:
                add(hand.plain_row(f'Other handoffs  ·  {len(others)}',
                                   'Hide list' if self.other_handoffs else 'Show list'),'others')
                if self.other_handoffs:
                    for r in others:
                        track(r)
            if past:
                add(hand.history_row(past),'history')
            pages['handoffs'] = rows
        if linked:
            rows = []
            for l in linked:
                row = link_ui.link_row(l,self.session)
                row.add_css_class('relay-row')
                pick(row)
                rows.append((row,'terminal',l))
                if self.relay_choosing is not None and self.relay_choosing.key==l.key:
                    for line,choice in link_ui.choice_rows(l,self.session):
                        pick(line)
                        rows.append((line,'choice',(l,choice)))
            pages['terminals'] = rows
        if calls:
            rows,last = [],None
            for call in reversed(calls[-40:]):
                notes = [] if call.ok else ['failed']
                if not call.sure:
                    notes.append('matched by folder')
                row = Gtk.Expander()
                head = Gtk.Box(spacing=8)
                when,last = stamp(call.at,last)
                head.append(when)
                head.append(Gtk.Label(label=call.summary+(f'  · {" · ".join(notes)}' if notes else ''),
                                      xalign=0,ellipsize=Pango.EllipsizeMode.END,max_width_chars=48))
                row.set_label_widget(head)
                row.add_css_class('relay-call')
                if not call.ok:
                    row.add_css_class('failed')
                answer = Gtk.Label(label=call.result[:4000],xalign=0,wrap=True,selectable=True,
                                   wrap_mode=Pango.WrapMode.WORD_CHAR,max_width_chars=64)
                answer.add_css_class('relay-answer')
                row.set_child(answer)
                rows.append((row,'call',call))
            pages['calls'] = rows
        return pages

    def render_relay(self,force=False):
        """The connection chip, and its popover in tabs: what the agent showed
        you, the terminals it may use, and every call it made."""
        calls = self.session.relay_calls
        conn = self.window.app.connection
        linked = [l for l in conn.links_of(self.session) if l.agent is self.session] if conn else []
        if conn and self.brand:
            linked += conn.unshared(self.session)     # share one before the agent asks
        displays = self.session.displays
        looked = [self.seen_display(i) for i in self.session.seen[-12:]]
        unseen = sum(not d['seen'] for d in displays)
        on = [l for l in linked if l.shared and l.level!='off']
        handoff = self.handoff_rows()
        primary,others = handoff
        waiting = bool(primary and primary.role=='loose')
        tracks = ([primary] if primary else [])+others
        offer = conn is not None and self.brand is not None     # wrap up is always offered
        near = self.window.near(self.session) if offer else None
        store = getattr(self.window.app,'tracks',None)
        past = len(store.all(self.window.path,settled=True)) if offer and store else 0
        self.relay_button.set_visible(bool(calls or linked or displays or looked or tracks or offer))
        # Settings can connect it only when its harness isn't set up: an agent
        # that's set up but still starting connects by itself in a moment.
        connected = self.window.reaches(self.session)
        shown = (len(calls),tuple((l.term.tab_id,l.level,l.shared,l.term.title) for l in linked),
                 len(displays),unseen,id(self.session.seen),tuple((r.track.id,r.role,r.track.updated,r.track.title) for r in tracks),
                 near and (near.key,near.title,near.meta),past,connected)
        if not (calls or linked or displays or looked or tracks or offer) or shown==self.relay_shown and not force:
            return
        fresh = self.relay_shown is not None and len(calls)>self.relay_shown[0]
        self.relay_shown = shown
        counts = {'calls':len(calls),'terminals':len(on),'shown':len(displays)+len(looked),'handoffs':int(waiting)}
        for key,(part,count) in self.relay_parts.items():
            part.set_visible(bool(counts[key]) or key=='calls' or key=='terminals' and bool(linked)
                             or key=='handoffs' and bool(tracks))
            if key=='handoffs':
                # Work no chat is carrying: amber, like anything else that needs you.
                (part.add_css_class if waiting or near else part.remove_css_class)('waiting')
                part.set_visible(part.get_visible() or bool(near))
                if near:
                    # Close to a limit, the chip says so itself: there's a clock on it.
                    count.set_text(f'{near.chip} · Hand off' if connected else near.chip)
                    count.set_visible(True)
                    if not part.has_css_class('near') and self.window.app.prefs.animate:
                        part.add_css_class('near-pop')
                        GLib.timeout_add(2400,lambda p=part: p.remove_css_class('near-pop') or False)
                    part.add_css_class('near')
                    continue
                part.remove_css_class('near')
            count.set_text(str(counts[key]) if counts[key] else '')
            count.set_visible(bool(counts[key]))
        self.relay_dot.set_visible(bool(unseen))
        def plural(n,word):
            return f'{n} {word}{"s" if n!=1 else ""}'
        tip = [plural(len(calls),'call')] if calls else []
        if on:
            tip.append(plural(len(on),'terminal'))
        elif linked:
            tip.append('share a terminal')
        if displays:
            tip.append(plural(len(displays),'thing')+' shown'+(f', {unseen} new' if unseen else ''))
        if looked:
            tip.append(plural(len(self.session.seen),'image')+' looked at')
        if waiting:
            tip.append('Catch up on '+primary.track.title)
        if near:
            tip.insert(0,near.tip)
        self.relay_button.set_tooltip_text(f'{self.brand.name} and Relay · '+' · '.join(tip)+'  ·  Ctrl Shift S')
        clear(self.relay_body)
        pages = self.relay_pages(calls,linked,sorted(displays+looked,key=lambda d:d['at']),
                                 handoff if offer else None,near,past,connected)
        stack = Gtk.Stack(vhomogeneous=False,hhomogeneous=True)
        bar = Gtk.Box(spacing=0,halign=Gtk.Align.START)
        bar.add_css_class('linked')
        bar.add_css_class('relay-segments')
        self.relay_rows,self.relay_tabs = pages,{}
        first = None
        icons = {'shown':'display','handoffs':'handoff','terminals':'terminal','calls':'relay-mark'}
        names = {'shown':'Shown to you','handoffs':'Handoffs','terminals':'Terminals','calls':'Calls to Relay'}
        for name,rows in pages.items():
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=2)
            for row,_kind,_thing in rows:
                page.append(row)
            stack.add_named(page,name)
            tab = Gtk.ToggleButton(focusable=False,tooltip_text=names[name])
            face = Gtk.Box(spacing=5)
            face.append(Gtk.Image(file=str(ICONS/f'{icons[name]}.svg'),pixel_size=12))
            if name!='handoffs':
                face.append(Gtk.Label(label=str(sum(k in ('shown','call') or k=='terminal' and t.shared
                                                    for _r,k,t in rows))))
            if name=='shown' and unseen:
                dot = Gtk.Label(label='•')
                dot.add_css_class('unseen-dot')
                face.append(dot)
            tab.set_child(face)
            if first is None:
                first = tab
            else:
                tab.set_group(first)
            def chosen(tab,name=name):
                if tab.get_active():
                    stack.set_visible_child_name(name)
                    self.relay_page = name
                    if self.relay_button.get_active():
                        self.relay_picked = name
                    title.set_text(names[name])
            tab.connect('toggled',chosen)
            bar.append(tab)
            self.relay_tabs[name] = tab
        top = Gtk.Box(spacing=10)
        top.append(bar)
        title = Gtk.Label(xalign=0,hexpand=True)
        title.add_css_class('relay-page-title')
        top.append(title)
        bar.set_visible(len(pages)>1)
        self.relay_body.append(top)
        # Open on what matters now: something new to see, else where the user last was.
        # While it's open, the user's tab stays put.
        open_now = self.relay_button.get_active()
        page = (self.relay_page if self.relay_page in pages and open_now
                else 'handoffs' if near and 'handoffs' in pages
                else 'shown' if unseen and 'shown' in pages
                else self.relay_picked if self.relay_picked in pages else next(iter(pages)))
        self.relay_page = None
        self.relay_tabs[page].set_active(True)
        if self.relay_page!=page:      # a lone tab is already active
            stack.set_visible_child_name(page)
            self.relay_page = page
            title.set_text(names[page])
        self.relay_body.append(Gtk.ScrolledWindow(child=stack,propagate_natural_height=True,
                                                  propagate_natural_width=True,max_content_height=380,
                                                  min_content_width=360,hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.relay_hint = Gtk.Label(xalign=0)
        self.relay_hint.add_css_class('relay-hint')
        self.relay_body.append(self.relay_hint)
        if open_now:
            self.relay_cursor = min(self.relay_cursor,len(pages[self.relay_page])-1)
            self.move_relay(0)
        if fresh:
            # A brief glow says a call just happened, without taking focus.
            self.relay_button.add_css_class('fresh')
            if self.relay_fresh:
                GLib.source_remove(self.relay_fresh)
            def settle():
                self.relay_fresh = None
                self.relay_button.remove_css_class('fresh')
                return False
            self.relay_fresh = GLib.timeout_add(1600,settle)

    def sync_mic_meter(self,listening,*_):
        """Run the orb's level meter only while the call listens in this focused tab."""
        meter = getattr(self,'mic_meter',None)
        window = self.window
        call = self.session.voice_call
        run = listening and self.running and mic_level.wanted(
            call,window.active is self.session and window.composer is self,
            window.is_active(),True,bool(self.voice.state))
        native = run and call.current_level is not None
        if run and getattr(self,'focus_signal',None) is None:
            self.focus_signal = window.connect('notify::is-active',
                lambda *_: self.running and self.call_indicator(
                    self.session.animate and fx.animations(self)))
        if run and not native and call.started_here:
            if meter is None:
                meter = self.mic_meter = mic_level.MicMeter()
            meter.start()
            self.orb.listen(meter if meter.running else None)
            return
        self.orb.listen(call if native else None)
        if meter is not None:
            meter.stop()
        if not self.running and getattr(self,'focus_signal',None) is not None:
            window.disconnect(self.focus_signal)
            self.focus_signal = self.mic_meter = None

    def agent_activity(self,now=None):
        """The verb and details for agent work, or None when idle.

        Shared by the thinking pill and, during a call, the call bar."""
        state = self.session.state
        delivering = self.sending or (now or GLib.get_monotonic_time())<self.sent_until
        if (not (state=='working' or delivering) or state in ('approval','failed')
                or self.session.direct):
            return None
        if delivering:
            return 'Sending',[]
        now = now or GLib.get_monotonic_time()
        info = self.thinking_info
        seconds = (now-self.started_work)//1000000 if self.started_work else 0
        parts = []
        if info and info.elapsed:
            parts.append(info.elapsed)
        elif seconds:
            parts.append(f'{seconds//60}:{seconds%60:02d}')
        if info and info.tokens:
            parts.append(info.tokens)
        return (info.verb if info and info.verb else 'Thinking'),parts

    def indicator(self):
        now = GLib.get_monotonic_time()
        state = self.session.state
        working = state=='working'
        animate = self.session.animate and self.get_settings().get_property('gtk-enable-animations')
        self.symbol.set_text(self.brand.mark)
        self.pill_loader.set_visible(animate and not self.voice.recording)
        self.waveform.set_visible(self.voice.recording)
        self.started_work = (self.started_work or now) if working else 0
        if not working and self.session.state in ('completed','failed','shell','approval'):
            self.thinking_info = None
        voice = self.voice.state
        if working or state!='unknown' or self.session.direct:
            self.sent_until = 0
        delivering = self.sending or now<self.sent_until
        pill = voice or (working or delivering) and state not in ('approval','failed')
        # During a native call the call bar carries this status instead.
        in_call = bool(self.session.voice_call.state or self.session.voice_call.pending)
        pill = bool(pill) and not self.session.direct and not (in_call and not voice)
        self.pill.set_shown(pill,animate)
        if voice=='listening':
            words,meta = 'Listening',self.voice.status()
        elif voice=='transcribing':
            words,meta = 'Transcribing',''
        else:
            words,parts = self.agent_activity(now) or ('Thinking',[])
            meta = '  ·  '.join(parts+([] if delivering else ['Esc to stop']))
        self.pill_meta.set_text(meta)
        self.pill_meta.set_tooltip_text(meta or None)
        if words!=self.pill_words or not animate:
            self.pill_words = words
            self.pill_text.set_text(words)
        if pill and animate and self.shimmer_tick is None:
            self.shimmer_tick = self.pill_text.add_tick_callback(self.shimmer)
        elif not (pill and animate) and self.shimmer_tick is not None:
            self.pill_text.remove_tick_callback(self.shimmer_tick)
            self.shimmer_tick = None
        if voice!=self.mic_state:
            self.mic_state = voice
            recording = self.voice.recording
            if recording:
                self.waveform.set_levels(())
                self.mic.add_css_class('recording')
            else:
                self.mic.remove_css_class('recording')
            icon = 'stop.svg' if recording else 'mic.svg'
            self.mic.set_child(Gtk.Image.new_from_file(str(ICONS/icon)))
            self.mic.update_property([Gtk.AccessibleProperty.LABEL],['Stop and transcribe' if recording else 'Dictate locally'])
            self.mic.set_tooltip_text('Stop and transcribe  Ctrl Shift D' if recording else
                                      'Dictate locally  Ctrl Shift D')
        if self.voice_preview.get_text()!=self.voice.preview:
            self.voice_preview.set_text(self.voice.preview)
        self.voice_preview.set_visible(bool(self.voice.preview))
        call = self.session.call
        pending = self.session.call_pending
        self.mic.set_sensitive(not self.sending and voice!='transcribing' and not call and not pending)
        self.call_indicator(animate)
        # The pill is the only place for live status, tokens and elapsed time.
        self.status.set_text(self.session.voice_call.warning if self.session.voice_call.warning and not call else
                             {'failed':'Failed','waiting':'Waiting for input',
                              'completed':'Completed'}.get(state,''))
        self.stop_btn.set_visible(working and state!='approval')
        has_draft = bool(self.session.draft.get_char_count() or self.session.dropped)
        if self.call_start:
            offer = not (has_draft or call or pending or voice or self.sending or self.attachments.pending)
            self.call_start.set_visible(offer)
            self.call_start.set_sensitive(not pending and state!='approval')
            self.insert.set_visible(not offer and (has_draft or not (call or pending)))
        action = 'Queue message' if working else 'Send'
        if self.insert.get_tooltip_text()!=action+'  Enter':
            self.insert.set_tooltip_text(action+'  Enter')
            self.insert.update_property([Gtk.AccessibleProperty.LABEL],[action])
        self.insert.set_sensitive(not self.sending and not self.attachments.pending
                                  and not voice and state!='approval' and has_draft)
        if (self.session.queue and not self.session.queue_paused and not self.sending
                and not self.session.direct and state not in ('working','approval')):
            self.window.drain_queue(self.session)
        return True

    def scrolled(self,adj):
        if self._updating or self._programmatic_scroll:
            return
        if adj.get_value()<=1 and adj.get_upper()>adj.get_page_size()+1:
            self.load_earlier()
        if self.dragging_scrollbar or GLib.get_monotonic_time()<self.scroll_input_until:
            self.scroll_revision += 1
            self.follow = adj.get_value()+adj.get_page_size()>=adj.get_upper()-2
            self.update_jump()
        elif self.follow and adj.get_value()+adj.get_page_size()<adj.get_upper()-1:
            self.bounds_changed(adj)

    def bounds_changed(self,adj):
        if self.running and self.follow and not self.dragging_scrollbar:
            # GTK can revise the page size again while the pill or a picture
            # is being allocated. Idle callbacks may starve during animation.
            self.pin_frames = 3
            if self.pin_tick is None:
                self.pin_tick = self.add_tick_callback(self.pin_after_layout)

    def pin_after_layout(self,widget,clock):
        if self.running and self.follow and not self.dragging_scrollbar:
            self.pin_frames -= 1
            adj = self.scroll.get_vadjustment()
            now = clock.get_frame_time()
            gap = adj.get_upper()-adj.get_page_size()-adj.get_value()
            # Follow short bursts with a single moving target. Starting a new
            # GTK scroll animation per token can chase stale end positions.
            if now<self.smooth_until and 1<gap<=self.session.read_size*8:
                dt = min(32000,now-self.scroll_frame) if self.scroll_frame else 16000
                self.scroll_frame = now
                self.pin_bottom(gap*math.exp(-dt/23500))
                return True
            self.pin_bottom()
            if self.pin_frames>0:
                return True
        self.pin_tick = None
        self.scroll_frame = 0
        return False

    def stop_wheel(self):
        if self.wheel_tick is not None:
            self.remove_tick_callback(self.wheel_tick)
            self.wheel_tick = None

    def wheel_frame(self,widget,clock):
        adj = self.scroll.get_vadjustment()
        if self.running and not self.dragging_scrollbar:
            phase = min(1,max(0,(clock.get_frame_time()-self.wheel_start)/95000))
            adj.set_value(self.wheel_target+(self.wheel_from-self.wheel_target)*(1-phase)**3)
            if phase<1:
                return True
            self.follow = adj.get_value()+adj.get_page_size()>=adj.get_upper()-2
            self.update_jump()
        self.wheel_tick = None
        return False

    def wheel(self,controller,dx,dy):
        adj = self.scroll.get_vadjustment()
        if dy<0 and adj.get_value()<=1:
            # Up at the top, even when there's too little to scroll: earlier turns.
            self.load_earlier()
        self.scroll_revision += 1
        if controller.get_unit()!=Gdk.ScrollUnit.WHEEL:
            self.stop_wheel()
            if dy<0 and adj.get_value()>0:
                self.follow = False
            self.scroll_input_until = GLib.get_monotonic_time()+450000
            return False
        # Accumulate high-speed wheel notches. Touchpads retain GTK inertia.
        distance = max(1,self.session.term.get_row_count()//10)*self.session.term.get_char_height()
        limit = max(0.,adj.get_upper()-adj.get_page_size())
        current = adj.get_value()
        base = self.wheel_target if self.wheel_tick is not None else current
        if (base-current)*dy<0:
            base = current
        self.wheel_target = max(0.,min(limit,base+dy*distance))
        self.stop_wheel()
        if current!=self.wheel_target and self.session.animate and fx.animations(self):
            self.follow = False
            self.wheel_from = current
            self.wheel_start = GLib.get_monotonic_time()
            self.wheel_tick = self.add_tick_callback(self.wheel_frame)
        else:
            self.follow = self.wheel_target>=limit-2
            adj.set_value(self.wheel_target)
            self.update_jump()
        return True

    def load_earlier(self):
        """At the top of what the CLI drew: bring in the turns before it, keeping
        your place on the line you were reading."""
        s = self.session
        if self.brand is None or self.brand.provider not in ('claude','codex') or s.earlier_done:
            return
        def loaded(added):
            if not (added and self.running and self.session is s):
                return
            adj = self.scroll.get_vadjustment()
            top,_ = self.output.get_line_at_y(int(adj.get_value()))
            self.anchor_line = (top.get_line(),len(self.rendered_lines))
            self.follow = False
            self.changed()
        s.load_earlier(loaded)

    def page(self,down):
        self.stop_wheel()
        adj = self.scroll.get_vadjustment()
        if not down and adj.get_value()<=1:
            self.load_earlier()
        self.scroll_revision += 1
        if not down and adj.get_value()>0:
            self.follow = False
        target = max(0.0,min(max(0.0,adj.get_upper()-adj.get_page_size()),adj.get_value()+adj.get_page_size()*(.9 if down else -.9)))
        adj.set_value(target)
        if down and target + adj.get_page_size() >= adj.get_upper() - 24:
            self.follow = True
        self.update_jump()

    def changed(self,*_):
        if self.running and self.tick is None:
            self.tick = self.add_tick_callback(self.refresh)

    def retry_repaint(self):
        self.repaint_timer = None
        self.changed()
        return False

    def incomplete_repaint(self,text):
        # Hold only a disappearing tail. New output, changed replies and
        # interactive controls must be presented immediately. Limit the wait
        # from the first incomplete frame so a real clear always wins.
        prior = getattr(self,'last_screen','')
        if prior and (not text or prior.startswith(text+'\n')):
            now = GLib.get_monotonic_time()
            if self.repaint_deadline is None:
                self.repaint_deadline = now+150000
                self.repaint_timer = GLib.timeout_add(151,self.retry_repaint)
            if now<self.repaint_deadline:
                return True
        if self.repaint_timer:
            GLib.source_remove(self.repaint_timer)
            self.repaint_timer = None
        self.repaint_deadline = None
        return False

    def refresh(self,*_):
        self.tick = None
        if self.sending or not self.running or self.session.leaving_input:
            return False
        screen,cursor = self.window.visible_text(self.session),self.session.cursor_line()
        mode = self.session.direct
        detected_menu = approvals.parse(screen)
        if detected_menu and detected_menu.kind in ('approval','question'):
            mode = 'choice'
        if mode=='slash':
            screen,cursor = prompt_frame(screen,cursor)
        palette = approvals.parse_slash(screen,cursor) if mode=='slash' else None
        if mode=='slash' and not palette and not detected_menu and not antigravity.needs_terminal(screen):
            # Start the grace period on the missing frame, even if the user
            # paused for a long time before pressing the next arrow.
            now = GLib.get_monotonic_time()
            if self.slash_grace is None:
                self.slash_grace = now+220000
            if now<self.slash_grace:
                if not self.slash_retry:
                    self.slash_retry = GLib.timeout_add((self.slash_grace-now)//1000+1,self.retry_slash)
                return False
        if self.slash_retry:
            GLib.source_remove(self.slash_retry)
            self.slash_retry = None
        now = GLib.get_monotonic_time()
        owned = not palette and cli_owns_screen(screen,cursor,self.brand)
        if owned:
            # The CLI drew its own screen. Show it as a card once it holds
            # past a single redraw frame, and send it the keys.
            self.screen_leaving = None
            if self.session.direct!='screen':
                if self.screen_since is None:
                    self.screen_since = now
                if now-self.screen_since<90000:
                    self.retry_screen(self.screen_since+90000-now)
                    return False
            self.screen_since = None
            mode = 'screen'
        else:
            self.screen_since = None
            prompted = prompt_row(screen,cursor)[0] is not None
            if prompted:
                # Rows unchanged from here on are transcript when a CLI screen opens.
                self.prompt_screen = screen
            # A partly painted option such as "› 1. Yes" also looks like
            # a composer. Hold the previous card briefly until the grid settles.
            leaving_menu = (self.session.direct=='choice' and self.current_menu is not None
                            and not prompt_is_empty(screen,cursor,self.brand))
            if (not palette and detected_menu is None and
                    (leaving_menu or self.session.direct in ('screen','slash') and not prompted)):
                # Running a command or closing its screen, the CLI repaints
                # before its prompt or its next screen is up. Hold what's
                # shown over those frames rather than flash them.
                if self.screen_leaving is None:
                    self.screen_leaving = now+(150000 if leaving_menu else 450000)
                if now<self.screen_leaving:
                    self.retry_screen(self.screen_leaving-now)
                    return False
            self.screen_leaving = None
        if owned:
            pass
        elif palette and (palette.items or not detected_menu):
            self.slash_grace = None
        elif detected_menu is not None or antigravity.needs_terminal(screen):
            mode = 'choice'
        elif mode in ('screen','slash'):
            mode = None if prompt_is_empty(screen,cursor,self.brand) else ('input' if input_field(screen,cursor) else None)
        elif mode=='choice' and prompt_is_empty(screen,cursor,self.brand):
            mode = None
        elif self.session.state=='approval' and not prompt_is_empty(screen,cursor,self.brand):
            mode = 'choice'
        elif (mode and prompt_is_empty(screen,cursor,self.brand)
              and not (mode=='input' and GLib.get_monotonic_time()-getattr(self.session,'input_since',0)<1500000)):
            mode = None
        if mode or self.session.direct:
            widget = self.show_panel(mode,screen,cursor)
            if mode and not isinstance(widget,approvals.Menu):
                if isinstance(widget,approvals.SlashMenu):
                    # Completion lists temporarily push transcript lines off
                    # the PTY. Preserve the last stable transcript and scroll.
                    if self.last:
                        return False
                    screen,cursor = '\n'.join(screen.rstrip().splitlines()[:widget.start]),None
                elif mode=='screen':
                    # The transcript above a CLI screen doesn't change while
                    # it's open. Keep the last one, scroll position and all.
                    if self.last:
                        return False
                    start,_,_,full = cli_region(screen,self.prompt_screen)
                    above = [] if full else screen.splitlines()[:start]
                    # The CLI's rule belongs to its screen, not the transcript.
                    while above and (not above[-1].strip() or _SCREEN_RULE.match(above[-1])):
                        above.pop()
                    screen,cursor = '\n'.join(above),None
                elif mode=='input':
                    field = input_field(screen,cursor)
                    if field:
                        rows = screen.rstrip().splitlines()
                        start = next((i for i in reversed(range(len(rows))) if _PROMPT.fullmatch(rows[i].strip())),len(rows))
                        screen,cursor = '\n'.join(rows[:start]),None
            elif isinstance(widget,approvals.Menu):
                # The card shows the approval/choice. Keep the conversation above it, without a duplicate.
                start = widget.start
                if widget is self.current_menu and self.menu_header:
                    start = self.menu_header[2]
                screen,cursor = '\n'.join(screen.rstrip().splitlines()[:start]),None
        text,footer,thinking = parse_screen(screen,cursor)
        self.render_question(mode,screen,cursor,text)
        # The spinner can be the only change on a redraw. Sample the live
        # session on its leading edge so the pill, Stop and queue agree even
        # before the next periodic poll. Never infer work over a menu.
        if (not mode and self.brand.provider=='claude' and self.session.state=='unknown'
                and (thinking or any(interrupt_footer(l) for l in screen.rstrip().splitlines()[-5:]))
                and self.session.update()):
            GLib.idle_add(self.window.app.refresh)
        if thinking or self.session.state!='working':
            self.thinking_info = thinking
        self.indicator()
        if not mode and self.incomplete_repaint(text):
            return False
        if footer!=getattr(self,'last_footer',None) or text!=getattr(self,'last_screen',None):
            # Serializing colors is costly. Only do it when the screen text changed.
            self.session.capture_colors()
            self.last_footer,self.last_screen = footer,text
        colors = self.session.colors
        # Show only hints Relay honors; the keys they name go to the CLI.
        parts,self.footer_keys = footer_hints(footer)
        shown = '   ·   '.join(s for _,s in parts)
        self.footer.set_markup('   ·   '.join(
            f'<span foreground="{color}">{GLib.markup_escape_text(s)}</span>'
            if (color:=status_color(part,colors)) else GLib.markup_escape_text(s)
            for part,s in parts))
        if not mode and self.brand.provider=='agy':
            previous = self.session.quota_reading
            self.session.quota_reading = agy_quota(footer,previous=previous) or previous
        self.footer.set_tooltip_text(shown or None)
        self.footer.set_visible(bool(shown) and not mode)
        text = mask_images(text,self.session.image_refs)
        cols = self.session.term.get_column_count()
        if self.brand!=GENERIC:
            history = self.session.scrollback
            if not mode:
                self.session.capture_transcript(text)
                self.session.refresh_code()
                self.session.refresh_seen()
            blocks = self.session.code_blocks
            # Only reflow the live tail. A frozen prefix ends at a paragraph
            # boundary outside fenced code and survives subsequent repaints.
            key = (cols,history.discarded,history.prepended,id(blocks))
            if self.reflow_key!=key:
                self.reflow_start,self.reflow_prefix,self.reflow_key = 0,'',key
            def flow(value):
                return reflow_prose(fence_code(value,blocks),cols,self.brand.provider,self.session.colors,
                                    self.session.bg_lines)
            if len(history.history)-self.reflow_start>320:
                fence = False
                boundary = self.reflow_start
                for i in range(self.reflow_start,len(history.history)-64):
                    line = history.history[i]
                    if line.lstrip().startswith(('~~~','```')):
                        fence = not fence
                    if not fence and not line.strip():
                        boundary = i+1
                if boundary>self.reflow_start:
                    self.reflow_prefix += flow('\n'.join(history.history[self.reflow_start:boundary]))+'\n'
                    self.reflow_start = boundary
            text = self.reflow_prefix+flow('\n'.join(history.history[self.reflow_start:]+text.splitlines()))
            # What the agent looked at, on a line under the row where it looked.
            text = mark_seen(text,self.session.seen)
        if text==self.last:
            return False
        adj = self.scroll.get_vadjustment()
        follow = self.follow
        position = self.history.position if self.history.position is not None else adj.get_value()
        self.history.position = None
        old_size = self.buf.get_char_count()
        append = self.last and text.startswith(self.last)
        # Repaint just the changed lines. VTE may rewrite a line instead of appending.
        lines = text.split('\n')
        old = self.rendered_lines
        common = 0
        for a,b in zip(old,lines):
            if a!=b:
                break
            common += 1
        # Preserve complete paragraphs (and embedded images) above the
        # changing line. Rebuilding them per token invalidates GTK layout.
        if common==len(lines) and common:
            common -= 1
        while common and self.render_states[common][2]:
            common -= 1
        code,diff,_ = self.render_states[common]
        del self.render_states[common+1:]
        tail = lines[common:]
        user_flags = self._classify_user_lines(tail,code)
        self.rendered_lines = lines
        self._updating = True
        try:
            if common and common==len(old):
                self.buf.insert(self.buf.get_end_iter(),'\n')
            else:
                _,start = self.buf.get_iter_at_line(common)
                first_changed = start.get_offset()
                while self.links and next(reversed(self.links))>=first_changed:
                    self.links.popitem()
                self.buf.delete(start,self.buf.get_end_iter())
            self.images = [(a,w) for a,w in self.images if not a.get_deleted()]
            for n,line in enumerate(tail):
                fence = not user_flags[n] and line.lstrip().startswith(('```','~~~'))
                if fence:
                    code = not code
                    diff = code and line.strip()[3:].strip().lower() in ('diff','patch')
                elif not code:
                    if line.startswith(('diff --git ','@@ ','--- ')):
                        diff = True
                    elif diff and not line.startswith(('+','-',' ','@@','index ','\\')):
                        diff = False
                self.render_states.append((code,diff,user_flags[n]))
                if n:
                    self.write('\n','gap' if not tail[n-1].strip() and not code else None)
                if user_flags[n]:
                    first = n==0 or not user_flags[n-1]
                    last = n==len(tail)-1 or not user_flags[n+1]
                    self._write_user_line(line,first,last)
                elif diff and not fence and line.startswith(('+++ ','--- ')):
                    self.write(' '+line,'hunk')
                elif diff and not fence and line.startswith(('+','-','@@')):
                    self.write(' '+line,{'-':'removed','+':'added','@':'hunk'}[line[0]])
                elif not code and (looked:=SEEN_LINE.match(line)):
                    self.seen_line(looked[1])
                else:
                    self.format_line(line,code,fence)
        finally:
            self._updating = False
        had_last = bool(self.last)
        self.last = text
        if self.find_bar.get_visible() and self.find_entry.get_text():
            self.update_find(scroll=False)
        if not follow and had_last and lines[-3:]!=old[-3:]:
            # Only a change at the bottom is new output: not earlier turns arriving above.
            self.unseen_output = True
        if append and self.session.animate and self.buf.get_char_count()>old_size and self.get_settings().get_property('gtk-enable-animations'):
            self.buf.remove_tag(self.fresh,*self.buf.get_bounds())
            self.buf.apply_tag(self.fresh,self.buf.get_iter_at_offset(old_size),self.buf.get_end_iter())
            self.fade_start = GLib.get_monotonic_time()
            if self.fade is None:
                self.fade = self.add_tick_callback(self.brighten)
        self.follow = follow
        if follow:
            if (append or (common>0 and common>=len(old)-2 and len(lines)>=len(old))) and self.session.animate and fx.animations(self):
                self.smooth_until = GLib.get_monotonic_time()+150000
                self.bounds_changed(adj)
            else:
                self.to_bottom()
        else:
            revision = self.scroll_revision
            anchor,self.anchor_line = self.anchor_line,None
            def restore():
                if self.running and not self.follow and revision==self.scroll_revision:
                    a = self.scroll.get_vadjustment()
                    self._programmatic_scroll = True
                    try:
                        if anchor:
                            # Earlier turns came in above: the line you were on stays put.
                            line,count = anchor
                            at = self.buf.get_iter_at_line(max(0,line+len(lines)-count))[1]
                            y,_ = self.output.get_line_yrange(at)
                            a.set_value(min(y,max(0.0,a.get_upper()-a.get_page_size())))
                        else:
                            a.set_value(min(position,max(0.0,a.get_upper()-a.get_page_size())))
                    finally:
                        self._programmatic_scroll = False
                return False
            self._programmatic_scroll = True
            try:
                adj.set_value(min(position,max(0.0,adj.get_upper()-adj.get_page_size())))
            finally:
                self._programmatic_scroll = False
            GLib.idle_add(restore)
            if anchor:
                # Lines just added may be measured only after a frame or two: settle again.
                GLib.timeout_add(120,restore)
        self.update_jump()
        return False

    def _classify_user_lines(self,lines,code=False):
        """Identify full single-line and multiline user prompt blocks."""
        flags = [False]*len(lines)
        in_user = False
        bg_lines = self.session.bg_lines
        sent_lines = self.session.sent_lines
        for i,line in enumerate(lines):
            if in_user and line.strip() and (line.strip() in sent_lines or line_key(line) in bg_lines):
                flags[i] = True
                continue
            if line.lstrip().startswith(('```','~~~')):
                code = not code
                in_user = False
                continue
            if code:
                continue
            s = line.strip()
            starts_user = (
                (self.brand.provider=='agy' and line.lstrip().startswith('> '))
                or bool(re.match(r'^\s*[❯›]\s+\S',line))
            )
            if starts_user:
                flags[i] = True
                in_user = True
                continue
            if in_user:
                if not s:
                    # Keep blank line inside a multiline user message only if the next line also belongs to it.
                    j = i+1
                    while j<len(lines) and not lines[j].strip():
                        j += 1
                    if j<len(lines):
                        nxt = lines[j]
                        ns = nxt.strip()
                        if ns and ((bg_lines and line_key(nxt) in bg_lines) or ns in sent_lines):
                            flags[i] = True
                            continue
                    in_user = False
                    continue
                if (_ART.search(line) or _META.match(s) or _RULE.fullmatch(s)
                        or s.startswith(('⏺','●','•','⎿','Bash(','Read(','Edit(','Write(','Update(','Search(','Task(','! ','$ ','▶ ','◇ ','#'))):
                    in_user = False
                    continue
                if line.startswith(('  ','\t')) or (bg_lines and line_key(line) in bg_lines) or s in sent_lines:
                    flags[i] = True
                    continue
                in_user = False
        return flags

    def _write_user_line(self,line,first,last):
        tags = ['user']
        if first:
            tags.append('user_first')
        if last:
            tags.append('user_last')
        text = line.strip() if first else (line if line.startswith(('  ','\t')) else '  '+line.lstrip())
        self.buf.insert_with_tags_by_name(self.buf.get_end_iter(),text,*tags)

    def brighten(self,_,clock):
        phase = max(0,(clock.get_frame_time()-self.fade_start)/90000)
        if phase>=1:
            self.buf.remove_tag(self.fresh,*self.buf.get_bounds())
            self.fade = None
            return False
        gray = int(178+47*(1-(1-phase)**2))
        self.fresh.set_property('foreground','#'+f'{gray:02x}'*3)
        return True

    def write(self,text,tag=None):
        if tag:
            self.buf.insert_with_tags_by_name(self.buf.get_end_iter(),text,tag)
        else:
            self.buf.insert(self.buf.get_end_iter(),text)

    def format_line(self,line,code,fence):
        color = None if code or fence or _PROMPT.match(line.strip()) else status_color(line,self.session.colors)
        start = self.buf.get_char_count()
        self.format_plain(line,code,fence)
        key = line_key(line)
        shade = None if code or fence else diff_shade(self.session.bg_colors.get(key))
        if shade:
            self.buf.apply_tag_by_name(shade+'_line',self.buf.get_iter_at_offset(start),self.buf.get_end_iter())
        # Code is written as it is, so the CLI's own syntax colors still line up.
        runs = self.session.ansi.get(key) if not fence else None
        if runs:
            # Offsets refer to terminal text. Never apply them to a line
            # whose Markdown delimiters have been replaced by GTK styling.
            plain = self.buf.get_slice(self.buf.get_iter_at_offset(start),self.buf.get_end_iter(),True)
            margin = plain.find(key)
            if margin>=0:
                for a,b,style in runs:
                    self.style_range(style,start+margin+a,start+margin+b)
                return
        if color:
            self.style_range(color,start,self.buf.get_char_count())

    def style_range(self,style,start,end):
        name = 'fg'+style if style.startswith('#') else style
        tag = self.buf.get_tag_table().lookup(name)
        if tag is None:
            tag = self.buf.create_tag(name,foreground=style)
        self.buf.apply_tag(tag,self.buf.get_iter_at_offset(start),self.buf.get_iter_at_offset(end))

    def format_plain(self,line,code,fence):
        if not code and _META.match(line.strip()):
            self.write(line.strip().strip('─━ '),'meta')
            return
        if not code and _ART.search(line):
            self.write(line,'grid' if re.search(r'\w',line) else 'art')
            return
        if fence:
            # The opening fence names the language; the closing one is a sliver of space.
            if code:
                self.write(line.strip().strip('`~').strip().upper() or 'CODE','fence')
            else:
                self.write(' ','gap')
            return
        if code or line.lstrip().startswith(('! ','$ ','▶ ','Bash(')):
            # A space of padding inside the band; a blank line keeps its band too.
            self.write(' '+line if code else line,'code')
            return
        if line.lstrip().startswith('⎿'):
            self.write(line,'muted')
            return
        heading = re.match(r'^\s*#{1,6} +(.+)',line)
        start = self.buf.get_char_count()
        if heading:
            line = heading[1]
        bullet = re.match(r'^(\s*)([-*•]|\d+[.)])\s+(.+)',line)
        if bullet:
            self.write(bullet[1]+('•' if len(bullet[2])==1 else bullet[2])+' ','bullet')
            line = bullet[3]
        if line.startswith('> '):
            self.write('│  ','bullet')
            line = line[2:]
        if line.startswith('◇ ') and line.endswith(' ◀') and self.image(line[2:-2]):
            return
        end = 0
        for m in _INLINE.finditer(line):
            self.write_urls(line[end:m.start()])
            end = m.end()
            if m[1]:
                self.write(m[1],'bold')
            elif m[2]:
                if m[2].startswith(('https://','http://')):
                    self.write_link(m[2],m[2])
                else:
                    self.write(m[2],'inline')
            elif m[3]:
                self.write(m[3],'italic')
            elif m[4]=='!' and self.image(m[6]):
                continue
            else:
                self.write_link(m[5] or m[6],m[6])
        self.write_urls(line[end:])
        if heading:
            self.buf.apply_tag_by_name('heading',self.buf.get_iter_at_offset(start),self.buf.get_end_iter())

    def write_urls(self,text):
        end = 0
        for m in re.finditer(r'https?://[^\s<>"\x60]+',text):
            url = m[0].rstrip('.,;:!?\'’”')
            for left,right in (('(',')'),('[',']'),('{','}')):
                while url.endswith(right) and url.count(right)>url.count(left):
                    url = url[:-1]
            self.write(text[end:m.start()])
            self.write_link(url,url)
            end = m.start()+len(url)
        self.write(text[end:])

    def write_link(self,caption,target):
        try:
            uri = urlparse(target)
        except ValueError:
            return self.write(caption)
        if ((uri.scheme and (uri.scheme not in ('http','https') or not uri.hostname))
                or not uri.scheme and (uri.netloc or not uri.path)):
            return self.write(caption)
        start = self.buf.get_char_count()
        self.links[start] = (start+len(caption),target)
        self.write(caption,'link')

    def link_at(self,x,y):
        x,y = self.output.window_to_buffer_coords(Gtk.TextWindowType.WIDGET,int(x),int(y))
        inside,it = self.output.get_iter_at_location(x,y)
        if not inside or not it.has_tag(self.buf.get_tag_table().lookup('link')):
            return None
        pos = it.get_offset()
        for start in reversed(self.links):
            if start<=pos:
                end,uri = self.links[start]
                return uri if pos<end else None

    def link_motion(self,controller,x,y):
        uri = self.link_at(x,y)
        if uri!=self.hover_link:
            self.hover_link = uri
            self.output.set_cursor_from_name('pointer' if uri else 'text')
            self.output.set_tooltip_text(uri)

    def link_pressed(self,gesture,count,x,y):
        self.pressed_link = self.link_at(x,y) if count==1 else None

    def link_released(self,gesture,count,x,y):
        uri,self.pressed_link = self.pressed_link,None
        if uri and self.link_at(x,y)==uri and not self.buf.get_has_selection():
            self.open_link(uri)

    def open_link(self,target):
        try:
            uri = urlparse(target)
            if uri.scheme in ('http','https') and uri.hostname:
                Gtk.UriLauncher(uri=target).launch(self.window,None,None)
                return
            if not uri.scheme and not uri.netloc:
                root = self.session.directory().resolve()
                path = (root/re.sub(r':\d+(?::\d+)?$','',unquote(uri.path))).resolve()
                if path.is_relative_to(root) and path.is_file():
                    self.window.show_file(path)
                    return
        except (OSError,RuntimeError,ValueError,GLib.Error):
            pass
        self.window.notice('Link unavailable. Local links must be files in this project.')

    def image(self,url):
        try:
            uri = urlparse(url)
            if uri.scheme or uri.netloc or len(self.images)>=10:
                return False
            root = self.session.directory().resolve()
            path = (root/unquote(uri.path)).resolve()
            if not path.is_relative_to(root) or path.suffix.lower() not in IMAGES:
                return False
            if not path.is_file() or path.stat().st_size>20_000_000:
                return False
        except (ValueError,OSError,RuntimeError):
            return False
        anchor = self.buf.create_child_anchor(self.buf.get_end_iter())
        widget = Gtk.Picture(can_shrink=True,content_fit=Gtk.ContentFit.CONTAIN,
                             alternative_text=path.name,tooltip_text=path.name)
        self.output.add_child_at_anchor(widget,anchor)
        self.images.append((anchor,widget))
        if path in self.cache:
            self.attach(widget,self.cache[path])
        elif path in self.pending:
            self.pending[path].append(widget)
        else:
            self.pending[path] = [widget]
            def decode():
                try:
                    info,width,height = GdkPixbuf.Pixbuf.get_file_info(str(path))
                    pix = (GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path),min(width,580),min(height,260),True)
                           if info and width*height<=40_000_000 else None)
                except GLib.Error:
                    pix = None
                GLib.idle_add(self.loaded,path,pix)
            _DECODER.submit(decode)
        return True

    def seen_display(self,item):
        """An image the agent looked at, as something to open in the sheet:
        a reply sent with it open is about that image."""
        shown = self.seen_shown.get(item['path'])
        if shown is None:
            if len(self.seen_shown)>=60:
                self.seen_shown.pop(next(iter(self.seen_shown)))
            what = item.get('source') or item['title']
            shown = self.seen_shown[item['path']] = {
                'kind':'path','type':'image','path':item['path'],'folder':str(Path(item['path']).parent),
                'title':item['title'],'message':f'{self.brand.name} looked at this','at':item['at'],
                'seen':True,'looked':True,'about':f'(About the image you looked at: {what})'}
        return shown

    def seen_line(self,numbers):
        """Small pictures of what the agent looked at, muted like the CLI's
        own tool output. A click opens one in the sheet."""
        items = [self.session.seen[n] for n in map(int,numbers.split(',')) if n<len(self.session.seen)]
        self.write('  ⎿  ','muted')
        for item in items[:6]:
            anchor = self.buf.create_child_anchor(self.buf.get_end_iter())
            what = item.get('source') or item['title']
            button = Gtk.Button(has_frame=False,focusable=False,focus_on_click=False,valign=Gtk.Align.CENTER,
                                tooltip_text=f'{self.brand.name} looked at {what}  ·  Click to open')
            button.add_css_class('seen-thumb')
            button.set_overflow(Gtk.Overflow.HIDDEN)
            picture = Gtk.Picture(can_shrink=True,content_fit=Gtk.ContentFit.COVER,alternative_text=item['title'])
            picture.set_size_request(56,THUMB)
            button.set_child(picture)
            button.connect('clicked',lambda _b,item=item: self.show_display(self.seen_display(item)))
            self.output.add_child_at_anchor(button,anchor)
            self.thumb(picture,item['path'])
            self.write(' ')
        if len(items)>6:
            self.write(f'+{len(items)-6} ','muted')
        names = list(dict.fromkeys(i['title'] for i in items))
        self.write(' '+(names[0] if len(names)==1 else f'{len(items)} images'),'muted')

    def thumb(self,picture,path):
        if path in self.thumbs:
            self.set_thumb(picture,self.thumbs[path])
            return
        waiting = self.thumbs_waiting.setdefault(path,[])
        waiting.append(picture)
        if len(waiting)>1:
            return
        def decode():
            try:
                pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path,-1,THUMB*2,True)
            except GLib.Error:
                pix = None
            GLib.idle_add(self.thumb_loaded,path,pix)
        _DECODER.submit(decode)

    def thumb_loaded(self,path,pix):
        texture = Gdk.Texture.new_for_pixbuf(pix) if pix else None
        if len(self.thumbs)>=60:
            self.thumbs.pop(next(iter(self.thumbs)))
        self.thumbs[path] = texture
        for picture in self.thumbs_waiting.pop(path,[]):
            self.set_thumb(picture,texture)
        return False

    def set_thumb(self,picture,texture):
        if texture is None:
            picture.set_alternative_text('Preview unavailable')
            return
        picture.set_paintable(texture)
        picture.set_size_request(max(28,min(THUMB*12//5,round(THUMB*texture.get_width()/texture.get_height()))),THUMB)

    def loaded(self,path,pix):
        widgets = self.pending.pop(path,[])
        if self.running:
            if len(self.cache)>=10:
                self.cache.pop(next(iter(self.cache)))
            self.cache[path] = pix
            for widget in widgets:
                if widget.get_parent():
                    self.attach(widget,pix)
            if self.follow:
                GLib.idle_add(self.to_bottom)
        return False

    def pin_bottom(self,remaining=0):
        adj = self.scroll.get_vadjustment()
        self._programmatic_scroll = True
        try:
            target = max(0.0,adj.get_upper()-adj.get_page_size()-remaining)
            adj.set_value(target)
            # When a transcript shrinks below one page, GTK clamps the
            # adjustment to 0 without moving the TextView's own offset,
            # hiding the first lines until something else scrolls it.
            if target==0 and self.output.get_visible_rect().y>0:
                adj.emit('value-changed')
        finally:
            self._programmatic_scroll = False

    def to_bottom(self):
        if self.running and self.follow:
            self.stop_wheel()
            self.smooth_until = 0
            # A TextView lays out long transcripts lazily. Targeting the end
            # mark validates the last paragraph before the final frame pin.
            self.output.scroll_to_mark(self.end_mark,0.0,True,0.0,1.0)
            self.pin_bottom()
            self.bounds_changed(self.scroll.get_vadjustment())
            self.update_jump()
        return False

    def update_jump(self):
        adj = self.scroll.get_vadjustment()
        scrollable = adj.get_upper()-adj.get_page_size()>24
        away = not self.follow and scrollable and adj.get_value()+adj.get_page_size()<adj.get_upper()-24
        if not away:
            self.unseen_output = False
        else:
            label = '↓ New output' if self.unseen_output else '↓ Jump to bottom'
            if self.jump_btn.get_label()!=label:
                self.jump_btn.set_label(label)
            if self.unseen_output:
                self.jump_btn.add_css_class('has-new')
            else:
                self.jump_btn.remove_css_class('has-new')
        self.jump_btn.set_visible(away)

    def jump_to_bottom(self):
        self.unseen_output = False
        self.follow = True
        self.to_bottom()
        self.update_jump()
        self.focus_input()

    def attach(self,widget,pix):
        if pix:
            widget.set_paintable(Gdk.Texture.new_for_pixbuf(pix))
            width = min(pix.get_width(),max(160,self.output.get_width()-48))
            widget.set_size_request(width,round(pix.get_height()*width/pix.get_width()))
        else:
            widget.set_alternative_text('Preview unavailable')
            widget.set_size_request(32,32)

    def zoom(self,key):
        # Text size is Relay-wide: every open chat follows.
        prefs = self.window.app.prefs
        prefs.set('read_size',15 if key=='0' else prefs.read_size+(-1 if key=='minus' else 1))

    def apply_font(self):
        family = FAMILIES[self.session.read_family]
        size = self.session.read_size
        self.meta_tag.props.scale = max(10,round(size*.86))/size
        self.heading_tag.props.scale = round(size*1.07)/size
        self.code_tag.props.scale = round(size*.95)/size
        self.editor_scroll.set_min_content_height(max(44,size*2+18))
        self.font.load_from_string(f'textview {{font-family: {family}; font-size: {self.session.read_size}px;}}')

    def actions(self):
        selected = self.buf.get_selection_bounds()
        text = self.buf.get_text(*selected,True) if selected else self.window.visible_text(self.session)
        if not selected:
            self.window.message_actions(text,self.session.directory(),review=True)
            return
        items = actions.parse(text,self.session.directory())
        if not items:
            self.window.notice('No commands or local files detected.')
            return
        self.window.choose_actions(items,self.session.directory(),review=True)

    def read(self):
        self.window.read_response()

    def find_focused(self):
        if not self.find_bar.get_visible():
            return False
        focused = self.window.get_focus()
        return focused is not None and (focused is self.find_entry or focused.is_ancestor(self.find_entry))

    def open_find(self):
        bounds = self.buf.get_selection_bounds()
        if bounds:
            selected = self.buf.get_text(*bounds,True)
            if selected and '\n' not in selected and len(selected)<=120:
                self.find_entry.set_text(selected)
        self.find_bar.set_visible(True)
        self.update_find(scroll=True)
        self.find_entry.grab_focus()
        self.find_entry.select_region(0,-1)

    def close_find(self):
        if not self.find_bar.get_visible():
            return
        self.find_bar.set_visible(False)
        self.buf.remove_tag(self.find_tag,*self.buf.get_bounds())
        self.buf.remove_tag(self.find_current_tag,*self.buf.get_bounds())
        self.find_matches = []
        self.find_idx = -1
        self.find_count.set_text('')
        self.focus_input()

    def update_find(self,scroll=True):
        self.buf.remove_tag(self.find_tag,*self.buf.get_bounds())
        self.buf.remove_tag(self.find_current_tag,*self.buf.get_bounds())
        query = self.find_entry.get_text()
        if not query:
            self.find_matches = []
            self.find_idx = -1
            self.find_count.set_text('')
            self.find_prev.set_sensitive(False)
            self.find_next.set_sensitive(False)
            return
        haystack = self.buf.get_slice(*self.buf.get_bounds(),True)
        matches = [(m.start(),m.end()) for m in re.finditer(re.escape(query),haystack,re.IGNORECASE)]
        self.find_matches = matches
        for start,end in matches:
            self.buf.apply_tag(self.find_tag,self.buf.get_iter_at_offset(start),self.buf.get_iter_at_offset(end))
        has = bool(matches)
        self.find_prev.set_sensitive(has)
        self.find_next.set_sensitive(has)
        if not has:
            self.find_idx = -1
            self.find_count.set_text('No matches')
            return
        if scroll or not 0<=self.find_idx<len(matches):
            self.find_idx = 0
        self._highlight_find(scroll)

    def step_find(self,delta):
        if not self.find_matches:
            return
        self.find_idx = (self.find_idx+delta)%len(self.find_matches)
        self._highlight_find(scroll=True)

    def _highlight_find(self,scroll):
        self.buf.remove_tag(self.find_current_tag,*self.buf.get_bounds())
        start,end = self.find_matches[self.find_idx]
        s_iter = self.buf.get_iter_at_offset(start)
        e_iter = self.buf.get_iter_at_offset(end)
        self.buf.apply_tag(self.find_current_tag,s_iter,e_iter)
        self.find_count.set_text(f'{self.find_idx+1} / {len(self.find_matches)}')
        if scroll:
            self.follow = False
            self.stop_wheel()
            self.scroll_revision += 1
            self.output.scroll_to_iter(s_iter,0.2,False,0.0,0.5)
            self.update_jump()
