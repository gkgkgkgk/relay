"""Handoff rows in an agent's Relay chip: a usage limit coming close, work no
chat is carrying, the work this chat carries, parallel work, and the
project's history. The same row-then-choices shape as a terminal: only the
state shows, Enter opens what you can do."""
from dataclasses import dataclass

from gi.repository import Gtk

from relay import ICONS
from relay.data.tracks import ago
from relay.ui.widgets import box, label

CHOICES = {
    'catch':'Catch up here  ·  this chat picks it up',
    'read':'Read it',
    'open':'Open its chat',
    'dismiss':'Not this one  ·  hide it in this chat',
    'done':'Done with it  ·  nobody needs to pick it up',
    'wrap':'Hand it on  ·  ask for a note so another chat can carry on',
    'handoff':'Hand off now  ·  it leaves a note, another chat carries on',
    'note':'Save a note, keep going',
    'later':'Not now  ·  until this limit resets',
    'connect':'Connect it to Relay  ·  so it can leave a note',
}
ROLES = {
    'loose':('catch','read','open','dismiss','done'),
    'dismissed':('catch','read','open','done'),
    'mine':('read','wrap'),
    'other':('read',),
}


@dataclass
class TrackRow:
    track: object
    role: str           # loose, dismissed, mine, other
    why: str = ''

    @property
    def key(self):
        return ('track',self.track.id)

    @property
    def choices(self):
        return tuple(c for c in ROLES[self.role] if c!='open' or self.track.chat)


@dataclass
class LimitRow:
    """This chat's harness is close to a usage limit: hand off while it can."""
    near: object
    connected: bool = True
    track = None

    @property
    def key(self):
        return ('limit',0)

    @property
    def choices(self):
        # An agent without Relay's tools can't leave a note: say how to fix that.
        return ('handoff','note','later') if self.connected else ('connect','later')


def track_row(row,catch=False):
    t = row.track
    line = box(spacing=8)
    line.add_css_class('link-row')
    line.add_css_class('track-row')
    if row.role in ('dismissed','other'):
        line.add_css_class('off')
    line.append(Gtk.Image(file=str(ICONS/'handoff.svg'),pixel_size=13))
    words = box(True,spacing=1,hexpand=True)
    words.append(label(t.title,'link-name',max_width_chars=30,tooltip_text=t.title))
    left = len(t.left)
    meta = {'loose':f'{row.why} · {left} open' if left else row.why,
            'dismissed':f'{row.why} · hidden here',
            'mine':'this chat carries it',
            'other':f'{t.harness} is on it in parallel'}[row.role]
    words.append(label(f'{meta} · {ago(t.updated)}','dim-meta',max_width_chars=40))
    line.append(words)
    if catch:
        line.append(label('Catch up here','link-name'))
    line.append(label('↵','link-enter',valign=Gtk.Align.CENTER,tooltip_text='Enter to catch up' if catch else 'Enter for what you can do'))
    return line


def limit_row(row):
    near = row.near
    line = box(spacing=8)
    line.add_css_class('link-row')
    line.add_css_class('track-row')
    line.add_css_class('limit-row')
    line.append(label('!','track-warn',valign=Gtk.Align.CENTER))
    words = box(True,spacing=1,hexpand=True)
    words.append(label(near.title,'link-name',max_width_chars=34))
    words.append(label(near.meta,'dim-meta',max_width_chars=44,tooltip_text=near.meta))
    line.append(words)
    line.append(label('↵','link-enter',valign=Gtk.Align.CENTER,tooltip_text='Enter for what you can do'))
    return line


def plain_row(title,meta,icon='handoff'):
    line = box(spacing=8)
    line.add_css_class('link-row')
    line.append(Gtk.Image(file=str(ICONS/f'{icon}.svg'),pixel_size=13))
    words = box(True,spacing=1,hexpand=True)
    words.append(label(title,'link-name'))
    words.append(label(meta,'dim-meta'))
    line.append(words)
    line.append(label('↵','link-enter',valign=Gtk.Align.CENTER))
    return line


def wrap_row():
    return plain_row('Wrap up this chat','ask it for a note, so another chat can carry on')


def options_row():
    return plain_row('Read it first, or other choices','read it  ·  open its chat  ·  not this one  ·  done with it')


def connect_row(name):
    return plain_row(f'Connect {name} to Relay','so it can leave a handoff note  ·  Settings, Agents')


def history_row(count):
    return plain_row('Project history',f'{count} line{"s" if count!=1 else ""} of work: '
                     'what was asked, decided and ruled out')


def choice_rows(row):
    rows = []
    for choice in row.choices:
        line = box(spacing=8)
        line.add_css_class('relay-choice')
        tick = Gtk.Label(label='',width_chars=2)
        tick.add_css_class('choice-tick')
        line.append(tick)
        line.append(Gtk.Label(label=CHOICES[choice],xalign=0,hexpand=True))
        rows.append((line,choice))
    return rows
