"""Links between an agent's tab and a terminal it may view or use.

The same small control appears at both ends of a link: in the corner of the
terminal and in the agent's Relay chip. One switch says what the agent may
do there, and it takes effect from the agent's next call."""
from gi.repository import GLib, Gtk

from relay import ICONS
from relay.ui.widgets import box, label

LEVEL_NAMES = {'off':'Off','view':'View','run':'Run'}
LEVEL_HELP = {'off':'can\'t view or use this terminal',
              'view':'can read this terminal',
              'run':'can read this terminal and type into it'}


def mark(brand,size='small'):
    """An agent's mark, or Relay's when the agent has gone."""
    if brand is None:
        return Gtk.Image(file=str(ICONS/'relay-mark.svg'),pixel_size=12)
    m = Gtk.Label()
    m.set_markup(f'<span foreground="{brand.accent}" size="{size}">{GLib.markup_escape_text(brand.mark)}</span>')
    return m


def level_switch(conn,link,focusable=True):
    """Off · View · Run, as one linked group."""
    group = box(spacing=0,valign=Gtk.Align.CENTER)
    group.add_css_class('linked')
    group.add_css_class('link-switch')
    first = None
    for level,name in LEVEL_NAMES.items():
        shared = getattr(link,'shared',True)
        b = Gtk.ToggleButton(label=name,active=shared and link.level==level,focusable=focusable)
        b.set_tooltip_text(f'{agent_name(link)} {LEVEL_HELP[level]}')
        if first is None:
            first = b
        else:
            b.set_group(first)
        def toggled(b,level=level):
            if b.get_active() and (link.level!=level or not getattr(link,'shared',True)):
                conn.set_level(link.agent,link.term,level)
        b.connect('toggled',toggled)
        group.append(b)
    return group


def agent_name(link):
    brand = link.agent.brand
    return brand.name if brand else 'The agent'


def link_row(conn,link,here,popover=None,focusable=True):
    """One link seen from one end: the other tab, the switch, and a way there."""
    other = link.term if here is link.agent else link.agent
    row = box(spacing=8)
    row.add_css_class('link-row')
    if link.level=='off':
        row.add_css_class('off')
    if other is link.term:
        row.append(Gtk.Image(file=str(ICONS/'terminal.svg')))
    else:
        row.append(mark(other.brand,'medium'))
    what = (LEVEL_HELP[link.level] if other is link.agent else
            {'off':'Off','view':'Can read it','run':'Can read it and type into it'}[link.level])
    if not getattr(link,'shared',True):
        what = 'Not shared yet  ·  Enter to share it'
    row.append(label(other.title,'link-name',hexpand=True,valign=Gtk.Align.CENTER,width_chars=12,
                     max_width_chars=26,tooltip_text=f'{other.title} · {what}'))
    row.append(level_switch(conn,link,focusable))
    go = Gtk.Button(has_frame=False,valign=Gtk.Align.CENTER,focusable=focusable,
                    tooltip_text=f'Go to {other.title}')
    go.set_child(Gtk.Label(label='→'))
    go.add_css_class('link-go')
    def visit(*_):
        if popover:
            popover.popdown()
        other.window.select(other)
    go.connect('clicked',visit)
    row.append(go)
    return row
