"""Motion and light: harness loaders, project marks, clip-free slides and unread marks.

Nothing here reads terminal content. Every animation follows the frame clock and
stops when GTK animations are disabled or the widget is unmapped.
"""
from functools import lru_cache
import math
import os
import random
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gsk', '4.0')
gi.require_version('Graphene', '1.0')
gi.require_foreign("cairo")
import cairo
from gi.repository import Gtk, Gdk, Gsk, GLib, Graphene, GdkPixbuf
from relay import ICONS


def icon_control(button, compact=False):
    """Keep icon-only actions square even inside tall rows and multiline drafts."""
    button.add_css_class('flat')
    button.add_css_class('icon-control')
    if compact:
        button.add_css_class('compact')
    if button.get_valign()==Gtk.Align.FILL:
        button.set_valign(Gtk.Align.CENTER)
    if button.get_halign()==Gtk.Align.FILL:
        button.set_halign(Gtk.Align.CENTER)
    if button.get_tooltip_text():
        button.update_property([Gtk.AccessibleProperty.LABEL],[button.get_tooltip_text()])
    return button


def rgba(hexcode, alpha=1.0):
    c = Gdk.RGBA()
    c.parse(hexcode)
    c.alpha = alpha
    return c


def rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


def point(x, y):
    return Graphene.Point().init(x, y)


def animations(widget):
    return widget.get_settings().get_property('gtk-enable-animations')


def software(widget):
    """True on the Cairo renderer, where per-frame blur and full-window light are too costly."""
    if os.environ.get('GSK_RENDERER') == 'cairo':
        return True
    native = widget.get_native()
    renderer = native.get_renderer() if native else None
    return renderer is not None and type(renderer).__name__ == 'CairoRenderer'


# Each harness gets its own palette and motion. Colors stay close to the brand accents.
PALETTES = {
    'claude': ('#ff8a5c', '#ffcf8a', '#f0a77c', '#ff6f91'),
    'codex': ('#5fe0c4', '#6fd3ff', '#a5dccc', '#7cf2b5'),
    'agy': ('#8a7dff', '#6fd3ff', '#abbdff', '#d79bff'),
    'terminal': ('#9aa4b0', '#d6dce5', '#c6c6c6', '#8794a3'),
}


def mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def rgb(hexcode):
    c = rgba(hexcode)
    return c.red, c.green, c.blue


class Loader(Gtk.Widget):
    """Harness-specific pixel glyphs over a soft glow."""
    __gtype_name__ = 'RelayLoader'

    def __init__(self, provider='terminal', size=26, **kwargs):
        super().__init__(**kwargs)
        self.provider = provider if provider in PALETTES else 'terminal'
        self.size = size
        self.colors = [rgb(c) for c in PALETTES[self.provider]]
        self.t = GLib.get_monotonic_time() / 1e6
        self.tick = None
        self.set_can_target(False)
        self.connect('map', self._map)
        self.connect('unmap', self._unmap)

    def do_measure(self, orientation, for_size):
        return self.size, self.size, -1, -1

    def _map(self, *_):
        if self.tick is None and animations(self):
            self.tick = self.add_tick_callback(self._frame)

    def _unmap(self, *_):
        if self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None

    def _frame(self, widget, clock):
        # A shared clock keeps rebuilt rows in phase instead of restarting their motion.
        self.t = clock.get_frame_time() / 1e6
        self.queue_draw()
        return True

    def color(self, u):
        u %= 1.0
        n = len(self.colors)
        i = int(u * n)
        return mix(self.colors[i], self.colors[(i + 1) % n], u * n - i)

    def paint(self,cr,s,t,glow):
        # A nine-cell glyph drawn at device-aligned coordinates. Keep the
        # soft color underneath, with a crisp square foreground at tab size.
        n = 9 if s>=22 else 7
        r = n//2
        pitch = s/n
        size = max(1,round(pitch*.76))
        cr.set_antialias(cairo.ANTIALIAS_NONE)
        for row in range(n):
            for col in range(n):
                x,y = col-r,row-r
                radius = math.hypot(x,y)
                phase = math.atan2(y,x)/(2*math.pi)
                if self.provider=='claude':
                    # Eight pulsing rays, like the CLI asterisk.
                    if x*y and abs(x)!=abs(y) or radius>r+.35:
                        continue
                    amount = .23+.77*(.5+.5*math.cos(phase*6.28-t*4-radius*.68))**2
                elif self.provider=='codex':
                    # A scan around a hexagonal outline and a blinking caret.
                    if not x and abs(y)<=1:
                        amount = .5+.45*math.sin(t*5)
                    elif abs(max(abs(x),.54*abs(x)+abs(y))-r)>.52:
                        continue
                    else:
                        amount = .22+.78*(1-(phase-t*.65)%1)**2
                else:
                    # Staggered columns of falling phosphor.
                    if col%2:
                        continue
                    trail = (t*(6+col%3)+col*3.3-row)%n
                    amount = max(.06,1-trail/(n*.72))**1.6
                if amount<.04:
                    continue
                cr.set_source_rgba(*self.color(.18*t+row/n*.55),amount)
                side = size+(2 if glow else 0)
                cr.rectangle(round((col+.5)*pitch-side/2),round((row+.5)*pitch-side/2),side,side)
                cr.fill()

    def do_snapshot(self, snapshot):
        s = self.size
        t = self.t if animations(self) else 0
        pad = s * .5
        bounds = rect(-pad, -pad, s + 2 * pad, s + 2 * pad)
        if not software(self):
            # The glow is a real gaussian blur, so it reads as light instead of a halo.
            snapshot.push_opacity(.85)
            snapshot.push_blur(s * .16)
            cr = snapshot.append_cairo(bounds)
            self.paint(cr, s, t, True)
            snapshot.pop()
            snapshot.pop()
        cr = snapshot.append_cairo(bounds)
        self.paint(cr, s, t, False)


@lru_cache(maxsize=48)
def _project_texture(accent):
    # The bare mark, drawn in the project's accent. The tiled relay.svg is for launchers.
    svg = (ICONS/'relay-mark.svg').read_text()
    svg = svg.replace('fill="#fdf1db"',f'fill="{accent}"')
    loader = GdkPixbuf.PixbufLoader.new_with_type('svg')
    loader.set_size(64,64)
    loader.write(svg.encode())
    loader.close()
    return Gdk.Texture.new_for_pixbuf(loader.get_pixbuf())


def _accent_style(widget, css):
    provider = Gtk.CssProvider()
    provider.load_from_string(css)
    widget.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2)
    return widget


def project_mark(accent):
    """The Relay mark in the project's accent. Hovering its button lights the mark's own outline."""
    image = Gtk.Image(paintable=_project_texture(accent),pixel_size=20,valign=Gtk.Align.CENTER)
    image.add_css_class('project-mark')
    off,on = (f'0 0 2px alpha({accent},{a}), 0 0 5px alpha({accent},{b}), 0 0 11px alpha({accent},{c})'
              for a,b,c in ((0,0,0),(1,.85,.55)))
    return _accent_style(image, f"""
        image.project-mark {{ -gtk-icon-shadow: {off}; }}
        button:hover > image.project-mark {{ -gtk-icon-shadow: {on}; }}""")


def project_dot(accent):
    """A plain accent dot that stands for a project in lists."""
    dot = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    dot.add_css_class('project-dot')
    return _accent_style(dot, f"""
        box.project-dot {{ background-color: {accent}; box-shadow: 0 0 6px 1px alpha({accent},0); }}
        button:hover > box.project-dot {{ box-shadow: 0 0 6px 1px alpha({accent},.7); }}""")


def ease_out(p):
    p = max(0.0, min(1.0, p))
    return 1 - (1 - p) ** 4


def smooth(p):
    p = max(0.0, min(1.0, p))
    return p * p * (3 - 2 * p)


class Slide(Gtk.Widget):
    """Reveal a child by translating and fading it, never by clipping.

    GTK 4.24 crashes when blur meets a collapsing clip region, so the hidden part
    is drawn outside its slot instead of behind a clip. The slot changes size
    once, at the start of a transition. Neighbors use Shift with the exact same
    duration and easing so edges stay locked together without double-ghosting or
    per-frame terminal rewraps.
    """
    __gtype_name__ = 'RelaySlide'

    def __init__(self, child, vertical=False, duration=.26, shown=True, sign=1, overshoot=0.0, travel_cap=None, **kwargs):
        super().__init__(**kwargs)
        self.child = child
        self.vertical = vertical
        self.duration = duration
        self.sign = sign
        self.overshoot = overshoot
        self.travel_cap = travel_cap
        self.progress = 1.0 if shown else 0.0
        self.goal = self.progress
        self.tick = None
        self.guard = None
        self.start = 0
        self.origin = self.progress
        child.set_parent(self)
        child.set_child_visible(shown)
        self.set_overflow(Gtk.Overflow.VISIBLE)

    @property
    def shown(self):
        return self.goal > .5

    def do_dispose(self):
        if self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None
        if self.guard:
            GLib.source_remove(self.guard)
            self.guard = None
        if self.child is not None:
            self.child.unparent()
            self.child = None
        Gtk.Widget.do_dispose(self)

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

    def eased(self):
        p = (self.progress - self.origin) / (self.goal - self.origin) if self.goal != self.origin else 1.0
        if self.goal > self.origin:
            c = self.overshoot
            k = 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2 if c else ease_out(p)
            return self.origin + (self.goal - self.origin) * k
        return self.origin + (self.goal - self.origin) * ease_out(p)

    def do_measure(self, orientation, for_size):
        if self.goal <= 0:
            return 0, 0, -1, -1
        cmin, cnat, _, _ = self.child.measure(orientation, -1)
        return cmin, cnat, -1, -1

    def do_size_allocate(self, width, height, baseline):
        val = max(-.15, min(1.15, self.eased()))
        travel = 1.0 - val
        if self.vertical:
            full = max(height, self.child.measure(Gtk.Orientation.VERTICAL, width)[1])
            dist = min(full, self.travel_cap) if self.travel_cap is not None else full
            shift = travel * dist * self.sign
            self.child.allocate(width, full, -1, Gsk.Transform.new().translate(point(0, shift)))
        else:
            full = max(width, self.child.measure(Gtk.Orientation.HORIZONTAL, height)[1])
            dist = min(full, self.travel_cap) if self.travel_cap is not None else full
            shift = -travel * dist
            self.child.allocate(full, height, -1, Gsk.Transform.new().translate(point(shift, 0)))

    def span(self):
        return self.duration * (abs(self.goal - self.origin) or 1.0)

    def set_shown(self, shown, animate=True):
        goal = 1.0 if shown else 0.0
        if goal == self.goal:
            return
        self.progress = max(0.0,min(1.0,self.eased()))
        self.goal = goal
        # Reverse from the visible, eased position when toggled mid-flight.
        self.origin = self.progress
        self.child.set_child_visible(True)
        if self.origin==goal or not animate or not animations(self) or not self.get_mapped():
            self.progress = goal
            self.finish()
            return
        self.start = GLib.get_monotonic_time()
        self.child.set_opacity(smooth(self.progress))
        if self.tick is None:
            self.tick = self.add_tick_callback(self.frame)
        # The frame clock stops for hidden windows. Never leave a transition half done.
        if self.guard:
            GLib.source_remove(self.guard)
        self.guard = GLib.timeout_add(int(self.span() * 1000) + 120, self.settle)
        self.queue_resize()

    def settle(self):
        self.guard = None
        if self.tick is not None:
            self.progress = self.goal
            self.finish()
        return False

    def frame(self, widget, clock):
        k = min(1.0, (clock.get_frame_time() - self.start) / 1e6 / self.span())
        self.progress = self.origin + (self.goal - self.origin) * k
        shown = max(0.0, min(1.0, self.eased()))
        if self.goal > 0:
            self.child.set_opacity(smooth(min(1.0, shown * 1.25)))
        else:
            # Fade out swiftly when hiding so a collapsing panel never lingers over neighbors.
            self.child.set_opacity(smooth(max(0.0, shown * 1.4 - .2)))
        # Only the child's transform changes. Neighbors keep their allocation.
        self.queue_allocate()
        if k >= 1:
            self.tick = None
            self.finish()
            return False
        return True

    def finish(self):
        if self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None
        if self.guard:
            GLib.source_remove(self.guard)
            self.guard = None
        if self.child is not None:
            self.child.set_opacity(1)
            self.child.set_child_visible(self.goal > 0)
        self.queue_resize()


class Shift(Gtk.Widget):
    """Glide content smoothly into its new slot after a one-time relayout.

    Translates the real widget directly without a ghost crossfade overlay, so
    text stays razor sharp and moves in 1:1 lockstep with an adjacent Slide.
    """
    __gtype_name__ = 'RelayShift'

    def __init__(self, child, **kwargs):
        super().__init__(hexpand=True, vexpand=True, **kwargs)
        self.child = child
        child.set_parent(self)
        self.dx = self.dy = 0.0
        self.tick = None
        self.layer = None
        self.guard = None
        self.set_overflow(Gtk.Overflow.VISIBLE)

    def do_dispose(self):
        self.end()
        if self.child is not None:
            self.child.unparent()
            self.child = None
        Gtk.Widget.do_dispose(self)

    def do_measure(self, orientation, for_size):
        return self.child.measure(orientation, for_size)

    def do_size_allocate(self, width, height, baseline):
        transform = Gsk.Transform.new().translate(point(self.dx, self.dy)) if self.dx or self.dy else None
        self.child.allocate(width, height, baseline, transform)

    def begin(self, layer, duration=.26):
        """Call before a layout change. `layer` is an ancestor covering this widget."""
        prev_dx, prev_dy = self.dx, self.dy
        self.end()
        if not self.get_mapped() or not animations(self):
            return
        ok, bounds = self.compute_bounds(layer)
        if not ok or bounds.get_width() < 2:
            return
        self.layer = layer
        self.origin_x = bounds.get_x() + prev_dx
        self.origin_y = bounds.get_y() + prev_dy
        self.duration = duration
        self.start = GLib.get_monotonic_time()
        self.tick = self.add_tick_callback(self.frame)
        self.guard = GLib.timeout_add(int(duration * 1000) + 150, lambda: self.end() or False)

    def frame(self, widget, clock):
        k = min(1.0, (clock.get_frame_time() - self.start) / 1e6 / self.duration)
        e = ease_out(k)
        ok, now = self.compute_bounds(self.layer)
        if ok:
            self.dx = (self.origin_x - now.get_x()) * (1.0 - e)
            self.dy = (self.origin_y - now.get_y()) * (1.0 - e)
        self.queue_allocate()
        if k >= 1:
            self.tick = None
            self.end()
            return False
        return True

    def end(self):
        if self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None
        if self.guard:
            GLib.source_remove(self.guard)
            self.guard = None
        if self.dx or self.dy:
            self.dx = self.dy = 0.0
            self.queue_allocate()


def unread_mark(color):
    """A small glowing dot that pops in once."""
    mark = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, tooltip_text='Unread output')
    mark.add_css_class('unread')
    provider = Gtk.CssProvider()
    provider.load_from_string(f'box.unread {{ background-color: {color}; box-shadow: 0 0 7px 1px alpha({color},.75); }}')
    mark.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2)
    return mark


class Liquid(Gtk.Widget):
    """A slow liquid fill with a glowing crest, drawn under a working tab.

    The rounded shape is a Cairo clip inside one node, not a GSK clip region.
    """
    __gtype_name__ = 'RelayLiquid'

    def __init__(self, **kwargs):
        super().__init__(can_target=False, **kwargs)
        self.colors = [rgb(c) for c in PALETTES['terminal']]
        self.active = False
        self.level = 0.0
        self.t = 0.0
        self.tick = None
        self.connect('map', lambda *_: self.wake())
        self.connect('unmap', lambda *_: self.halt())

    def set_active(self, active, provider='terminal'):
        self.colors = [rgb(c) for c in PALETTES.get(provider, PALETTES['terminal'])]
        if active != self.active:
            self.active = active
            if not animations(self):
                self.level = 1.0 if active else 0.0
                self.queue_draw()
            self.wake()

    def wake(self):
        if self.tick is None and self.get_mapped() and animations(self) and (self.active or self.level > 0):
            self.tick = self.add_tick_callback(self.frame)

    def halt(self):
        if self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None

    def frame(self, widget, clock):
        self.t = clock.get_frame_time() / 1e6
        goal = 1.0 if self.active else 0.0
        self.level += (goal - self.level) * .08
        if not self.active and self.level < .01:
            self.level = 0.0
            self.queue_draw()
            self.tick = None
            return False
        self.queue_draw()
        return True

    def paint(self, cr, w, h, glow):
        r = min(9.0, h / 2)
        cr.new_path()
        cr.arc(w - r, r, r, -math.pi / 2, 0)
        cr.arc(w - r, h - r, r, 0, math.pi / 2)
        cr.arc(r, h - r, r, math.pi / 2, math.pi)
        cr.arc(r, r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()
        cr.clip()
        t, lv = self.t, self.level
        for layer, (speed, amp, alpha) in enumerate(((1.6, 2.6, .20), (-1.1, 2.0, .15))):
            base = h * (1 - .55 * lv) + layer * 2.5
            cr.new_path()
            cr.move_to(0, h)
            x = 0.0
            while x <= w + 4:
                y = base + math.sin(x / 15 + t * speed + layer * 1.7) * amp + math.sin(x / 7 - t * 2.3) * .8
                cr.line_to(x, y)
                x += 3
            cr.line_to(w, h)
            cr.close_path()
            # A horizontal gradient that flows with the wave.

            span = max(40.0, w * .8)
            offset = -((t * 22 * (1 if layer else -1)) % (span * 2))
            grad = cairo.LinearGradient(offset, 0, offset + span, 0)
            grad.set_extend(cairo.EXTEND_REFLECT)
            n = len(self.colors)
            for i, c in enumerate(self.colors):
                grad.add_color_stop_rgba(i / (n - 1), *c, alpha * lv * (1.6 if glow else 1))
            cr.set_source(grad)
            cr.fill()
        if not glow:
            # Dither just the moving edge of the wash, clear of the title.
            cr.set_antialias(cairo.ANTIALIAS_NONE)
            for x in range(3,int(w)-2,4):
                crest = h-3-int((.5+.5*math.sin(x*.065-t*3))*8)
                for y in range(crest,int(h),4):
                    if (x//4+y//4)%2==0:
                        cr.set_source_rgba(*self.colors[1],.23*lv)
                        cr.rectangle(x,y,2,2)
                        cr.fill()
        if glow:
            cr.set_line_width(2.4)
            c = self.colors[1]
            cr.set_source_rgba(*c, .55 * lv)
            x = 0.0
            base = h * (1 - .55 * lv)
            cr.move_to(0, base)
            while x <= w + 4:
                cr.line_to(x, base + math.sin(x / 15 + t * 1.6) * 2.6 + math.sin(x / 7 - t * 2.3) * .8)
                x += 3
            cr.stroke()

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0 or self.level <= 0:
            return
        if not software(self):
            snapshot.push_blur(4)
            self.paint(snapshot.append_cairo(rect(-6, -6, w + 12, h + 12)), w, h, True)
            snapshot.pop()
        self.paint(snapshot.append_cairo(rect(0, 0, w, h)), w, h, False)


# Weights: (speaking, waiting, muted, check mic). Listening and "Mic on" are all zero.
_ORB_WEIGHTS = {'Speaking':(1,0,0,0),'Listening':(0,0,0,0),'Mic on':(0,0,0,0),
                'Muted':(0,0,1,0),'Check mic':(0,0,0,1)}


def orb_weights(state):
    """Thinking, Connecting, Heard, Live and pending labels all wait on the provider."""
    return _ORB_WEIGHTS.get(state,(0,1,0,0))


class Blend:
    """An eased crossfade between weight vectors.

    Retargeting mid-flight starts from the current blended position, so a
    reversal never jumps."""
    def __init__(self,weights,duration=.4):
        self.origin = self.goal = tuple(weights)
        self.start = 0.0
        self.duration = duration

    def value(self,now):
        p = 1.0 if self.duration<=0 else min(1.0,max(0.0,(now-self.start)/self.duration))
        e = smooth(p)
        return tuple(a+(b-a)*e for a,b in zip(self.origin,self.goal))

    def active(self,now):
        return self.origin!=self.goal and now<self.start+self.duration

    def retarget(self,weights,now,animate=True):
        weights = tuple(weights)
        if weights==self.goal:
            return False
        self.origin = self.value(now) if animate else weights
        self.goal = weights
        self.start = now
        return True


class VoiceOrb(Gtk.DrawingArea):
    """Contours breathe inward while listening and radiate outward during playback.

    Every visual parameter is a function of blended state weights, and phases
    integrate speed over time, so states morph into each other without a cut."""
    def __init__(self,provider):
        super().__init__(content_width=56,content_height=56,can_target=False)
        self.colors = [rgb(c) for c in PALETTES[provider]]
        self.state = None
        self.blend = Blend(orb_weights(None))
        self.tick = None
        self.moving = False
        self.t = None
        self.phase = 0.0
        self.ring = 0.0
        self.source = None     # .current_level in 0..1, or None during a repaint
        self.voice = 0.0       # the smoothed level the contours follow
        self.set_draw_func(self.draw_orb)
        self.connect('map',self.sync)
        self.connect('unmap',self.sync)

    @staticmethod
    def now():
        return GLib.get_monotonic_time()/1e6

    def show_state(self,state,animate):
        moving = animate and state not in ('Muted','Check mic',None)
        changed = state!=self.state
        if changed:
            # A hidden call bar has nothing to morph from.
            self.blend.retarget(orb_weights(state),self.now(),animate and self.state is not None
                                and self.get_mapped())
        if changed or moving!=self.moving:
            self.state,self.moving = state,moving
            self.sync()
            self.queue_draw()

    def listen(self,source):
        """Follow a microphone level source while listening, or None to stop."""
        if source is not self.source:
            self.source = source
            self.sync()

    def listening(self,weights=None):
        """How much of the blended state is the plain listening shape."""
        return max(0.0,1-sum(weights or self.blend.value(self.now())))

    def follow(self,dt,level):
        """Ease the voice level: quick to rise, slower to fall. Pure, for tests."""
        if level is None:
            level = 0.0
        rate = 22 if level>self.voice else 5
        self.voice += (level-self.voice)*min(1.0,dt*rate)
        if self.voice<.002 and level==0:
            self.voice = 0.0
        return self.voice

    def sync(self,*_):
        if self.get_mapped() and (self.moving or self.blend.active(self.now())
                                  or self.source is not None or self.voice>0):
            if self.tick is None:
                self.t = None
                self.tick = self.add_tick_callback(self.frame)
        elif self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None

    def frame(self,_,clock):
        t = clock.get_frame_time()/1e6
        if self.t is None:
            self.t = t
        dt = t-self.t
        if dt>=.012:
            self.t = t
            weights = self.blend.value(t)
            s = weights[0]
            dt = min(dt,.1)
            level = self.source.current_level if self.source is not None else 0.0
            v = self.follow(dt,level)*self.listening(weights)
            # Integrate, so a speed change never jumps the contours or the ring.
            self.phase += dt*(1.9+3.3*s+2.4*v)
            self.ring += dt*(-.52+1.77*s)
            self.queue_draw()
        if (not self.moving and not self.blend.active(t)
                and self.source is None and self.voice==0):
            self.tick = None
            self.queue_draw()
            return False
        return True

    def draw_orb(self,area,cr,width,height):
        cr.translate(width/2,height/2)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        s,w,m,k = weights = self.blend.value(self.now())
        quiet = min(1.0,m+k)
        live = 1-quiet
        phase = self.phase
        # Your voice swells the listening contours; other states ignore it.
        # Expand the quiet end of the meter. Keep the outline inside the
        # 56px canvas even at full scale, and keep silence at zero.
        v = min(1.0,self.voice)**.55*self.listening(weights)
        if live>.002:
            a,b,c,d = self.colors
            halo = cairo.RadialGradient(0,0,0,0,0,27)
            halo.add_color_stop_rgba(0,*c,min(1.0,.55+.35*v)*live)
            halo.add_color_stop_rgba(.52,*a,(.3+.55*v)*live)
            halo.add_color_stop_rgba(1,*a,0)
            cr.set_source(halo)
            cr.paint()
            outer = mix(b,d,s)
            amp = 1.1+1.4*s+1.5*v
            # Six offset, luminous contours give the sphere depth at small sizes.
            for j in range(6):
                u = j/5
                cr.set_source_rgba(*mix(mix(a,outer,u),(.94,1,1),.45*v),min(1,.38+.52*u+.24*v)*live)
                cr.set_line_width(.85+.35*u+.65*v)
                for i in range(65):
                    q = math.tau*i/64
                    wave = math.sin(3*q+phase+u*3)+.6*math.cos(5*q-phase*.82+u*2)
                    r = 10+5*u+amp*wave+math.sin(phase)*(1-.5*v)+6.5*v
                    cr.line_to(r*math.cos(q),r*math.sin(q))
                cr.close_path()
                cr.stroke()
            if w>.002:
                cr.set_source_rgba(*c,.95*w*live)
                cr.set_line_width(2)
                cr.arc(0,0,21,phase,phase+1.45)
                cr.stroke()
            if w<.998:
                p = self.ring%1
                cr.set_source_rgba(*b,.52*(1-p)*(1-w)*live)
                cr.set_line_width(1)
                cr.arc(0,0,17+9*p,0,math.tau)
                cr.stroke()
            # The dot opens into five level bars as playback starts.
            cr.set_source_rgba(.93,1,1,.96*live)
            dot = (2.6+.7*math.sin(phase))*(1-s)+5.5*v
            if dot>.05:
                cr.arc(0,0,dot,0,math.tau)
                cr.fill()
            if s>.002:
                cr.set_line_width(1.8*min(1,.4+s))
                for i in range(-2,3):
                    h = s*(1+(5-abs(i))*(.5+.5*math.sin(phase*2+i*2)))
                    cr.move_to(i*3*s,-h)
                    cr.line_to(i*3*s,h)
                    cr.stroke()
        if quiet>.002:
            tone = mix(rgb('#aab2c1'),rgb('#ffbb79'),k/(m+k) if m+k else 0)
            cr.set_source_rgba(*tone,quiet)
            cr.set_line_width(1.6)
            cr.arc(0,0,15,0,math.tau)
            cr.stroke()
            # The slash draws itself in as the call goes quiet.
            cr.move_to(-10,10)
            cr.line_to(-10+20*quiet,10-20*quiet)
            cr.stroke()


_GLYPHS = 'abcdefghijklmnopqrstuvwxyz'


def scramble_text(old,new,p,pick):
    """The frame of a rescramble from `old` to `new` at progress p in [0,1].

    Characters flip to random glyphs in a wave, then settle left to right.
    The length eases between the two words, trimming or growing at the end."""
    if p>=1:
        return new
    if p<=0:
        return old
    n = max(len(old),len(new),1)
    size = round(len(old)+(len(new)-len(old))*smooth(p))
    out = []
    for i in range(size):
        flip = .3*i/n
        settle = .35+.65*(i+1)/n
        if i<len(new) and p>=settle:
            out.append(new[i])
        elif i<len(old) and p<flip:
            out.append(old[i])
        else:
            target = new[i] if i<len(new) else old[i] if i<len(old) else 'a'
            out.append(' ' if target==' ' else pick(target))
    return ''.join(out)


def _glyph(target):
    ch = random.choice(_GLYPHS)
    return ch.upper() if target.isupper() else ch


class Scramble:
    """Retitles a label by rescrambling its letters into the new word."""
    DURATION = .36

    def __init__(self,label):
        self.label = label
        self.target = label.get_text()
        self.source = ''
        self.start = 0.0
        self.last = 0.0
        self.tick = None
        label.connect('unmap',lambda *_: self.finish())

    def set_text(self,text,animate=True):
        if text==self.target:
            if not animate and self.tick is not None:
                self.finish()
            return
        shown = self.label.get_text()
        self.target = text
        if not (animate and shown and self.label.get_mapped() and animations(self.label)):
            self.finish()
            return
        # Restart from whatever is on screen, even mid-scramble.
        self.source = shown
        self.start = self.last = GLib.get_monotonic_time()/1e6
        if self.tick is None:
            self.tick = self.label.add_tick_callback(self.frame)

    def frame(self,_,clock):
        now = clock.get_frame_time()/1e6
        p = (now-self.start)/self.DURATION
        if p>=1:
            self.tick = None
            self.label.set_text(self.target)
            return False
        # Change glyphs at a readable rate rather than every frame.
        if now-self.last>=.045:
            self.last = now
            self.label.set_text(scramble_text(self.source,self.target,p,_glyph))
        return True

    def finish(self):
        if self.tick is not None:
            self.label.remove_tick_callback(self.tick)
            self.tick = None
        if self.label.get_text()!=self.target:
            self.label.set_text(self.target)


class Waveform(Gtk.DrawingArea):
    """Microphone levels scrolling right to left, oldest at the left.

    Samples arrive every 25 ms in uneven bursts. A playhead advances with the
    frame clock and is gently locked to the newest sample, so the bars glide
    at the display's frame rate instead of jumping one slot per sample."""
    SLOTS = 36
    RATE = 40.0       # level samples per second (one per 25 ms of audio)
    LAG = 1.6         # samples held back to absorb delivery jitter

    def __init__(self,provider):
        super().__init__(content_width=144,content_height=30,visible=False,can_target=False)
        self.colors = [rgb(c) for c in PALETTES[provider][:2]]
        self.samples = ()
        self.end = 0              # index one past the newest sample
        self.playhead = None      # fractional sample index at the right edge
        self.gain = 0.0           # fades the bars out when the stream stops
        self.live = False
        self.t = None
        self.tick = None
        self.set_draw_func(self.draw_signal)
        self.connect('map',self.sync)
        self.connect('unmap',self.sync)

    def set_levels(self,samples,end=None):
        """Show `samples`, the most recent levels, ending at index `end`.

        Without an index each call counts as one new sample. An empty
        sequence means the stream paused: the bars settle to the baseline."""
        samples = tuple(samples)
        if samples:
            self.end = end if end is not None else self.end+1
            self.samples = samples
            self.live = True
        else:
            self.live = False
            if end==0 or self.playhead is None:
                self.samples = ()
        self.sync()
        self.queue_draw()

    def value(self,index):
        base = self.end-len(self.samples)
        if base<=index<self.end:
            return self.samples[index-base]
        return 0.0

    def sync(self,*_):
        wanted = self.get_mapped() and (self.live or self.gain>.002)
        if wanted and self.tick is None:
            self.t = None
            self.tick = self.add_tick_callback(self.frame)
        elif not wanted and self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None

    def advance(self,dt):
        """Move the playhead and gain by dt seconds. Pure, for tests."""
        target = self.end-self.LAG
        if self.playhead is None or abs(target-self.playhead)>8:
            self.playhead = target
        else:
            # Advance at the audio rate, and pull gently toward the newest
            # sample so bursts and gaps neither jump nor drift.
            self.playhead += dt*self.RATE if self.live else 0.0
            self.playhead += (target-self.playhead)*min(1.0,dt*5)
        goal = 1.0 if self.live else 0.0
        self.gain += (goal-self.gain)*min(1.0,dt*(14 if goal else 6))

    def frame(self,_,clock):
        t = clock.get_frame_time()/1e6
        dt = 0.0 if self.t is None else min(.1,t-self.t)
        self.t = t
        self.advance(dt)
        self.queue_draw()
        if not self.live and self.gain<=.002:
            self.gain = 0.0
            self.tick = None
            return False
        return True

    def bars(self):
        """(x fraction, level, edge alpha) for every slot on screen."""
        head = self.end-self.LAG if self.playhead is None else self.playhead
        first = math.floor(head)-self.SLOTS
        out = []
        for j in range(first,first+self.SLOTS+2):
            # Sample `head` sits at the right edge; older ones drift left.
            slot = j-head+self.SLOTS-.5
            if slot<-.5 or slot>self.SLOTS-.5:
                continue
            edge = min(1.0,(slot+.5)/1.5,(self.SLOTS-.5-slot)/1.0+.25)
            out.append((slot/self.SLOTS+.5/self.SLOTS,self.value(j)*self.gain,max(0.0,edge)))
        return out

    def draw_signal(self,area,cr,width,height):
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for x,value,edge in self.bars():
            phase = min(1.0,max(0.0,x))
            color = mix(*self.colors,phase)
            radius = value**.57*(height-6)/2
            for line,alpha in ((4.5,.12*value),(2.4,(.35+.65*phase)*(.46+.54*value))):
                cr.set_source_rgba(*color,alpha*edge)
                cr.set_line_width(line)
                cr.move_to(width*x,height/2-radius)
                cr.line_to(width*x,height/2+radius+.12)
                cr.stroke()
