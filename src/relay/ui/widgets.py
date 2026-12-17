"""Small widget helpers shared by the window and its sessions."""
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk, Gdk, Pango
from relay import ICONS
from relay.ui import fx

V = Gtk.Orientation.VERTICAL

def box(vertical=False, **kwargs):
    return Gtk.Box(orientation=V if vertical else Gtk.Orientation.HORIZONTAL, **kwargs)

def label(title, style='', **kwargs):
    kwargs.setdefault('ellipsize', Pango.EllipsizeMode.END)
    widget = Gtk.Label(label=title, xalign=0, **kwargs)
    if style:
        widget.add_css_class(style)
    return widget

def button(title, callback, icon=None, style='flat'):
    b = Gtk.Button(tooltip_text=title, focus_on_click=False)
    if icon:
        fx.icon_control(b)
        asset = ICONS/(icon+'.svg')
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
