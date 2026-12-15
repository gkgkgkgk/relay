"""Animate the native VTE caret only. Never paint over an application's cursor."""
from gi.repository import Gdk, Gtk, GLib


class CursorGlide:
    duration = 92_000  # Microseconds, on the GTK frame clock.

    def __init__(self, term, enabled=None):
        self.term = term
        self.enabled = enabled
        self.tick_id = None
        self.progress = 1
        self.previous = None
        self.start = 0
        self.input_at = 0
        self.color = Gdk.RGBA()
        self.color.alpha = 1
        term.connect('cursor-moved', self.moved)
        term.connect('unmap', self.cancel)
        term.connect('notify::has-focus', self.cancel)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect('key-pressed', self.input)
        term.add_controller(keys)

    def input(self, _, key, code, mods):
        self.previous = None
        if (mods & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK |
                    Gdk.ModifierType.SUPER_MASK) or
                (Gdk.keyval_to_unicode(key) < 32 and
                 key not in (Gdk.KEY_BackSpace, Gdk.KEY_Left, Gdk.KEY_Right))):
            return False
        if self.enabled is None or self.enabled():
            self.input_at = GLib.get_monotonic_time()
            self.previous = self.term.get_cursor_position()
        return False

    def moved(self, term):
        previous, self.previous = self.previous, None
        now = GLib.get_monotonic_time()
        current = term.get_cursor_position()
        # Redraws, wraps and external cursor movements must clear an ongoing pulse.
        if (previous is None or now - self.input_at > 180_000 or not term.get_mapped()
                or not term.get_settings().get_property('gtk-enable-animations')
                or previous[1] != current[1] or not 0 < abs(current[0] - previous[0]) <= 2
                or (self.enabled is not None and not self.enabled())):
            self.cancel()
            return
        self.start = now
        self.progress = 0
        if self.tick_id is None:
            self.tick_id = term.add_tick_callback(self.frame)

    def cancel(self, *_):
        self.previous = None
        if self.tick_id is not None:
            self.term.remove_tick_callback(self.tick_id)
            self.reset()

    def reset(self):
        self.progress = 1
        self.tick_id = None
        self.term.set_color_cursor(None)

    def frame(self, term, clock):
        self.progress = max(0, (clock.get_frame_time() - self.start) / self.duration)
        if self.progress >= 1 or (self.enabled is not None and not self.enabled()):
            self.reset()
            return False
        brightness = .93 - .24 * (1 - self.progress) ** 2
        self.color.red = self.color.green = self.color.blue = brightness
        term.set_color_cursor(self.color)
        return True
