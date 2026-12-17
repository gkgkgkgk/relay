"""Motion and light: harness loaders, project marks, clip-free slides and unread marks.

Nothing here reads terminal content. Every animation follows the frame clock and
stops when GTK animations are disabled or the widget is unmapped.
"""
from functools import lru_cache
from pathlib import Path
import math
import os
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Gsk', '4.0')
gi.require_version('Graphene', '1.0')
gi.require_foreign("cairo")
import cairo
from gi.repository import Gtk, Gdk, Gsk, GLib, Graphene, GdkPixbuf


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
    svg = (Path(__file__).parent/'icons/relay-mark.svg').read_text()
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


class VoiceOrb(Gtk.DrawingArea):
    """Contours breathe inward while listening and radiate outward during playback."""
    def __init__(self,provider):
        super().__init__(content_width=56,content_height=56,can_target=False)
        self.colors = [rgb(c) for c in PALETTES[provider]]
        self.state = None
        self.tick = None
        self.moving = False
        self.t = 0
        self.set_draw_func(self.draw_orb)
        self.connect('map',self.sync)
        self.connect('unmap',self.sync)

    def show_state(self,state,animate):
        moving = animate and state not in ('Muted','Check mic',None)
        if (self.state,self.moving)!=(state,moving):
            self.state,self.moving = state,moving
            self.sync()
            self.queue_draw()

    def sync(self,*_):
        if self.get_mapped() and self.moving:
            if self.tick is None:
                self.tick = self.add_tick_callback(self.frame)
        elif self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None

    def frame(self,_,clock):
        t = clock.get_frame_time()/1e6
        if t-self.t>=.03:
            self.t = t
            self.queue_draw()
        return True

    def draw_orb(self,area,cr,width,height):
        cr.translate(width/2,height/2)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        if self.state in ('Muted','Check mic'):
            cr.set_source_rgb(*rgb('#aab2c1' if self.state=='Muted' else '#ffbb79'))
            cr.set_line_width(1.6)
            cr.arc(0,0,15,0,math.tau)
            cr.stroke()
            cr.move_to(-10,10)
            cr.line_to(10,-10)
            cr.stroke()
            return
        a,b,c,d = self.colors
        speaking = self.state=='Speaking'
        waiting = self.state not in ('Speaking','Listening','Mic on')
        t = self.t if self.moving else 0
        phase = t*(5.2 if speaking else 1.9)
        halo = cairo.RadialGradient(0,0,0,0,0,28)
        halo.add_color_stop_rgba(0,*c,.55)
        halo.add_color_stop_rgba(.52,*a,.3)
        halo.add_color_stop_rgba(1,*a,0)
        cr.set_source(halo)
        cr.paint()
        # Six offset, luminous contours give the sphere depth at small sizes.
        for k in range(6):
            u = k/5
            color = mix(a,d if speaking else b,u)
            cr.set_source_rgba(*color,.38+.52*u)
            cr.set_line_width(.85+.35*u)
            for i in range(65):
                q = math.tau*i/64
                wave = math.sin(3*q+phase+u*3)+.6*math.cos(5*q-phase*.82+u*2)
                r = 11+5*u+(2.5 if speaking else 1.1)*wave+math.sin(phase)
                cr.line_to(r*math.cos(q),r*math.sin(q))
            cr.close_path()
            cr.stroke()
        if waiting:
            cr.set_source_rgba(*c,.95)
            cr.set_line_width(2)
            cr.arc(0,0,21,phase,phase+1.45)
            cr.stroke()
        else:
            p = (t*(1.25 if speaking else -.52))%1
            cr.set_source_rgba(*b,.52*(1-p))
            cr.set_line_width(1)
            cr.arc(0,0,17+9*p,0,math.tau)
            cr.stroke()
        cr.set_source_rgba(.93,1,1,.96)
        if speaking:
            cr.set_line_width(1.8)
            for i in range(-2,3):
                h = 1+(5-abs(i))*(.5+.5*math.sin(phase*2+i*2))
                cr.move_to(i*3,-h)
                cr.line_to(i*3,h)
                cr.stroke()
        else:
            cr.arc(0,0,2.6+.7*math.sin(phase),0,math.tau)
            cr.fill()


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
