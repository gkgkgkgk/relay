"""Motion and light: harness loaders, the aurora backdrop, clip-free slides and unread marks.

Nothing here reads terminal content. Every animation follows the frame clock and
stops when GTK animations are disabled or the widget is unmapped.
"""
import math
import os
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gsk', '4.0')
gi.require_version('Graphene', '1.0')
gi.require_foreign("cairo")
import cairo
from gi.repository import Gtk, Gdk, Gsk, GLib, Graphene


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
    """An aurora ring per harness: a blurred glow under a crisp, rotating gradient.

    claude  Ember bloom: a comet ring around a breathing eight-petal spark.
    codex   Tidal orbit: counter-rotating arcs with a satellite and its wake.
    agy     Gravity well: tilted orbits with particles drifting upward.
    """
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

    def ring(self, cr, cx, cy, r, width, spin, tail=0.82, alpha=1.0):
        # Cairo has no conic stroke. Short segments with a tapering tail make one.
        steps = 54
        for k in range(steps):
            u = k / steps
            fade = max(0.0, (u - (1 - tail)) / tail) if tail < 1 else 1.0
            if fade <= 0:
                continue
            a0 = spin + u * 2 * math.pi
            r_, g, b = self.color(u + spin / (2 * math.pi) * .35)
            cr.set_source_rgba(r_, g, b, alpha * fade ** 1.6)
            cr.set_line_width(width * (.45 + .55 * fade))
            cr.arc(cx, cy, r, a0, a0 + 2 * math.pi / steps + .02)
            cr.stroke()

    def paint(self, cr, s, t, glow):
        cx = cy = s / 2
        p = self.provider
        cr.set_line_cap(1)
        if p == 'claude':
            spin = t * 4.2
            self.ring(cr, cx, cy, s * .36, s * (.15 if glow else .085), spin)
            breathe = .5 + .5 * math.sin(t * 3.1)
            petals = 8
            cr.save()
            cr.translate(cx, cy)
            cr.rotate(-t * 1.3)
            for i in range(petals):
                ang = i * 2 * math.pi / petals
                length = s * (.13 + .07 * breathe * (1 if i % 2 else .6))
                r_, g, b = self.color(i / petals + t * .1)
                cr.set_source_rgba(r_, g, b, .95 if not glow else .55)
                cr.set_line_width(s * (.07 if glow else .05))
                cr.move_to(math.cos(ang) * s * .03, math.sin(ang) * s * .03)
                cr.line_to(math.cos(ang) * length, math.sin(ang) * length)
                cr.stroke()
            cr.restore()
        elif p == 'codex':
            self.ring(cr, cx, cy, s * .38, s * (.14 if glow else .075), t * 3.6, tail=.55)
            self.ring(cr, cx, cy, s * .24, s * (.12 if glow else .065), -t * 5.4 + 1.7, tail=.45, alpha=.9)
            for k in range(9):
                lag = k * .075
                a = t * 3.6 + 2 * math.pi * .55 - lag
                x, y = cx + math.cos(a) * s * .38, cy + math.sin(a) * s * .38
                r_, g, b = self.color(.25 + k * .03)
                cr.set_source_rgba(r_, g, b, (1 - k / 9) ** 2)
                cr.arc(x, y, s * (.07 if k == 0 else .045) * (1 - k / 14), 0, 2 * math.pi)
                cr.fill()
            if not glow:
                pulse = .5 + .5 * math.sin(t * 4)
                r_, g, b = self.colors[2]
                cr.set_source_rgba(r_, g, b, .55 + .45 * pulse)
                cr.arc(cx, cy, s * (.05 + .025 * pulse), 0, 2 * math.pi)
                cr.fill()
        elif p == 'agy':
            for i, tilt in enumerate((0, math.pi / 3, -math.pi / 3)):
                cr.save()
                cr.translate(cx, cy)
                cr.rotate(tilt + t * .5)
                cr.scale(1, .42)
                self.ring(cr, 0, 0, s * .38, s * (.16 if glow else .09), t * (3 + i * .7) + i * 2.1, tail=.7,
                          alpha=.95 - i * .12)
                cr.restore()
            for k in range(6):
                u = (t * .55 + k / 6) % 1
                x = cx + math.sin(k * 2.4 + t) * s * .2
                y = cy + s * .36 - u * s * .72
                r_, g, b = self.color(k / 6)
                cr.set_source_rgba(r_, g, b, math.sin(u * math.pi) * (.9 if not glow else .5))
                cr.arc(x, y, s * .045, 0, 2 * math.pi)
                cr.fill()
            r_, g, b = self.colors[2]
            cr.set_source_rgba(r_, g, b, .9)
            cr.arc(cx, cy, s * .07, 0, 2 * math.pi)
            cr.fill()
        else:
            self.ring(cr, cx, cy, s * .36, s * (.14 if glow else .08), t * 4)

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


class Aurora(Gtk.Widget):
    """Soft colored light drifting behind the glass. Brightens while an agent works."""
    __gtype_name__ = 'RelayAurora'

    def __init__(self, **kwargs):
        super().__init__(hexpand=True, vexpand=True, can_target=False, **kwargs)
        self.base = rgb('#8f9bb0')
        self.accent = rgb('#8f9bb0')
        self.energy = 0.0
        self.target = 0.0
        self.t = 0.0
        self.last = 0
        self.timer = None
        self.connect('map', lambda *_: self.wake())
        self.connect('unmap', lambda *_: self.sleep())

    def set_colors(self, base, accent):
        self.base, self.accent = rgb(base), rgb(accent)
        self.queue_draw()

    def set_busy(self, busy):
        self.target = 1.0 if busy else 0.0
        self.wake()

    def wake(self):
        # The software renderer cannot afford full-window gradients every frame.
        # Work gently brightens the backdrop. When it ends, let the light settle.
        # Low priority, so terminal input is never starved by a redraw.
        settled = self.target == 0 and self.energy < .01
        if (self.timer is None and self.get_mapped() and animations(self)
                and not software(self) and not settled):
            self.last = GLib.get_monotonic_time()
            self.timer = GLib.timeout_add(33, self.step, priority=GLib.PRIORITY_LOW)

    def sleep(self):
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def step(self):
        now = GLib.get_monotonic_time()
        dt = min(.1, (now - self.last) / 1e6)
        self.last = now
        self.energy += (self.target - self.energy) * min(1, dt * 2.2)
        # Light drifts slowly at rest and moves with more energy while working.
        self.t += dt * (.12 + .55 * self.energy)
        self.queue_draw()
        if self.energy < .01 and self.target == 0:
            self.energy = 0.0
            self.timer = None
            return False
        return True

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        t = self.t
        e = self.energy
        blobs = (
            (self.base, .18 + .12 * math.sin(t * .7), .05 + .06 * math.cos(t * .5), .62, .10 + .05 * e),
            (self.accent, .82 + .1 * math.cos(t * .6), .96 + .04 * math.sin(t * .8), .70, .07 + .13 * e),
            (mix(self.base, self.accent, .5), .55 + .25 * math.sin(t * .42 + 2), .45 + .2 * math.cos(t * .37),
             .45, .03 + .07 * e),
        )
        for color, x, y, radius, alpha in blobs:
            r = max(w, h) * radius
            stops = []
            for offset, a in ((0, alpha), (.45, alpha * .45), (1, 0)):
                s = Gsk.ColorStop()
                s.offset = offset
                s.color = Gdk.RGBA(red=color[0], green=color[1], blue=color[2], alpha=a)
                stops.append(s)
            center = point(x * w, y * h)
            snapshot.append_radial_gradient(rect(0, 0, w, h), center, r, r * .8, 0, 1, stops)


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


class Waveform(Gtk.DrawingArea):
    """The last 36 microphone level samples, oldest at the left."""
    def __init__(self,provider):
        super().__init__(content_width=144,content_height=30,visible=False,can_target=False)
        self.colors = [rgb(c) for c in PALETTES[provider][:2]]
        self.samples = ()
        self.set_draw_func(self.draw_signal)

    def set_levels(self,samples):
        self.samples = samples
        self.queue_draw()

    def draw_signal(self,area,cr,width,height):
        values = (0.,)*(36-len(self.samples))+self.samples
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for i,value in enumerate(values):
            phase = i/35
            color = mix(*self.colors,phase)
            x = width*(i+.5)/36
            radius = value**.8*(height-6)/2
            for line,alpha in ((4.5,.12*value),(2.4,(.35+.65*phase)*(.46+.54*value))):
                cr.set_source_rgba(*color,alpha)
                cr.set_line_width(line)
                cr.move_to(x,height/2-radius)
                cr.line_to(x,height/2+radius+.12)
                cr.stroke()
