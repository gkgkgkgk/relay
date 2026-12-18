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


def agent_name(link):
    brand = link.agent.brand
    return brand.name if brand else 'The agent'


def link_row(link,here):
    """One link seen from one end: the other tab and what the agent may do
    there. Only the current level shows; Enter or a click opens the choices."""
    other = link.term if here is link.agent else link.agent
    shared = getattr(link,'shared',True)
    row = box(spacing=8)
    row.add_css_class('link-row')
    if link.level=='off' or not shared:
        row.add_css_class('off')
    if other is link.term:
        row.append(Gtk.Image(file=str(ICONS/'terminal.svg')))
    else:
        row.append(mark(other.brand,'medium'))
    what = ('Not shared yet' if not shared else LEVEL_HELP[link.level] if other is link.agent else
            {'off':'Off','view':'Can read it','run':'Can read it and type into it'}[link.level])
    row.append(label(other.title,'link-name',hexpand=True,valign=Gtk.Align.CENTER,width_chars=12,
                     max_width_chars=26,tooltip_text=f'{other.title} · {what}'))
    level = label(LEVEL_NAMES[link.level] if shared else 'Not shared','link-level',valign=Gtk.Align.CENTER)
    if shared and link.level=='run':
        level.add_css_class('run')
    row.append(level)
    enter = label('↵','link-enter',valign=Gtk.Align.CENTER,tooltip_text='Enter to change')
    row.append(enter)
    return row


CHOICES = (('off','Off  ·  it can\'t see this terminal'),
           ('view','View  ·  it can read it'),
           ('run','Run  ·  it can read it and type into it'))


def choice_rows(link,here):
    """The choices that open below a link row: its levels, and a way to the other tab."""
    other = link.term if here is link.agent else link.agent
    shared = getattr(link,'shared',True)
    rows = []
    for choice,text in CHOICES+(('go',f'Go to {other.title}'),):
        line = box(spacing=8)
        line.add_css_class('relay-choice')
        tick = Gtk.Label(label='●' if shared and choice==link.level else '',width_chars=2)
        tick.add_css_class('choice-tick')
        line.append(tick)
        line.append(Gtk.Label(label=text,xalign=0,hexpand=True))
        rows.append((line,choice))
    return rows
