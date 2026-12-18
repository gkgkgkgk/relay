"""The project side of the usage window: totals for this project on top of the
harness limits, and a Project page of what has been done here, from every
harness and from git."""
from datetime import datetime
import math
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Gtk, Gdk, Pango, PangoCairo
from relay.agents import parsing
from relay.data import insights, tracks, usage
from relay.ui.widgets import box, brand_mark, label as _label

ORDER = ('claude', 'codex', 'agy')
# Chart steps of each harness's colour: the same hues, set darker and more
# saturated than the text accents so that bars stay apart for colour-blind eyes
# and against the dark glass (checked with the palette validator).
CHART = {'claude': '#dc7640', 'codex': '#2fae8c', 'agy': '#8a85f2'}
COMMIT = '#9aa0aa'


def label(title, style='', xalign=0, **kwargs):
    widget = _label(title, style, **kwargs)
    widget.set_xalign(xalign)
    return widget


def _rgb(hexcode, alpha=1):
    c = Gdk.RGBA()
    c.parse(hexcode)
    return c.red, c.green, c.blue, alpha


def _note(text, style='usage-sub', wrap=True):
    line = Gtk.Label(label=text, xalign=0, wrap=wrap, wrap_mode=Pango.WrapMode.WORD_CHAR)
    line.add_css_class(style)
    return line


def _name(provider):
    return parsing.BRANDS[provider].name


def by_harness(found, field, fmt=str):
    return ' · '.join(f'{_name(h.provider)} {fmt(getattr(h, field))}' for h in _sorted(found))


def _sorted(found):
    return sorted(found.harnesses, key=lambda h: ORDER.index(h.provider))


def tile(value, caption, tip=None):
    t = box(True, spacing=2, tooltip_text=tip)
    t.add_css_class('usage-tile')
    t.append(label(value, 'usage-big'))
    t.append(label(caption, 'usage-sub'))
    return t


def stats(found):
    """This project at a glance, above the limits."""
    row = box(homogeneous=True, spacing=10)
    if not found.harnesses:
        row.append(_note('No chats in this project yet', 'usage-stat'))
        return row
    chats = found.total('chats')
    row.append(tile(f'{chats}', 'chats' if chats != 1 else 'chat', by_harness(found, 'chats')))
    row.append(tile(f'{found.total("prompts"):,}', 'prompts sent', by_harness(found, 'prompts', lambda n: f'{n:,}')))
    tokens = found.total('tokens')
    row.append(tile(usage.format_count(tokens) if tokens else '—', 'tokens',
                    'Read and written, cache included · ' + by_harness(found, 'tokens', usage.format_count)
                    + ('\nAntigravity keeps no token counts' if any(h.provider == 'agy' for h in found.harnesses) else '')))
    dollars = found.total('cost')
    priced = [h for h in found.harnesses if h.cost]
    tip = ('What these Claude Code tokens would cost at Anthropic\'s API prices. '
           'A subscription is billed by plan, not by token.')
    if any(h.unpriced for h in found.harnesses):
        tip += '\nNo estimate for ' + ', '.join(f'{_name(h.provider)} ({usage.format_count(h.unpriced)} tokens)'
                                                for h in _sorted(found) if h.unpriced) + ': no price list'
    row.append(tile(insights.money(dollars) if priced else '—', 'at API prices', tip))
    first = found.first
    days = found.active_days
    row.append(tile(insights.since(first) or '—', f'first work · {days} day{"s" if days != 1 else ""} active',
                    datetime.fromtimestamp(first).strftime('%Y-%m-%d') if first else None))
    return row


class Activity(Gtk.DrawingArea):
    """Prompts a day, stacked by harness, with a dot under each day that has commits."""
    BARS = 96
    DOTS = 14
    AXIS = 16

    def __init__(self, found):
        super().__init__(hexpand=True, height_request=self.BARS+self.DOTS+self.AXIS+4,
                         has_tooltip=True)
        self.days = insights.recent_days(found)
        self.hover = None
        self.set_draw_func(self.draw)
        self.connect('query-tooltip', self.tooltip)
        motion = Gtk.EventControllerMotion()
        motion.connect('motion', lambda _c, x, y: self.point(x))
        motion.connect('leave', lambda _c: self.point(None))
        self.add_controller(motion)
        total = sum(sum(v.values()) for _d, v, _c in self.days)
        commits = sum(c for _d, _v, c in self.days)
        self.update_property([Gtk.AccessibleProperty.LABEL],
                             [f'Last {len(self.days)} days: {total} prompts, {commits} commits'])

    def slot(self, x):
        width = self.get_width()
        if x is None or width <= 0:
            return None
        i = int(x/(width/len(self.days)))
        return i if 0 <= i < len(self.days) else None

    def point(self, x):
        i = self.slot(x)
        if i != self.hover:
            self.hover = i
            self.queue_draw()

    def tooltip(self, _w, x, _y, _keyboard, tip):
        i = self.slot(x)
        if i is None:
            return False
        day, counts, commits = self.days[i]
        when = datetime.strptime(day, '%Y-%m-%d').strftime('%a %b %-d')
        lines = [f'{n} {_name(p)}' for p in ORDER if (n := counts.get(p))]
        parts = [when, ', '.join(lines)+(' prompts' if lines else '') or 'No prompts']
        if commits:
            parts.append(f'{commits} commit{"s" if commits != 1 else ""}')
        tip.set_text('\n'.join(parts))
        return True

    def text(self, cr, text, x, y, align=0):
        layout = self.create_pango_layout(text)
        layout.set_font_description(Pango.FontDescription.from_string('Sans 8'))
        w, _h = layout.get_pixel_size()
        cr.move_to(x - w*align, y)
        cr.set_source_rgba(*_rgb('#a8acb5'))
        PangoCairo.show_layout(cr, layout)

    def draw(self, _area, cr, width, height):
        n = len(self.days)
        slot = width/n
        bar = max(2, min(24, slot-2))
        top = max([sum(v.values()) for _d, v, _c in self.days]+[1])
        base = self.BARS
        # Recessive guides: the baseline, and a line at the busiest day.
        cr.set_source_rgba(1, 1, 1, .08)
        cr.rectangle(0, base, width, 1)
        cr.rectangle(0, 14, width, 1)
        cr.fill()
        self.text(cr, f'{top}', 0, 0)
        for i, (_day, counts, commits) in enumerate(self.days):
            x = i*slot + (slot-bar)/2
            if i == self.hover:
                cr.set_source_rgba(1, 1, 1, .06)
                cr.rectangle(i*slot, 0, slot, base+self.DOTS)
                cr.fill()
            y = base
            stack = [(p, counts[p]) for p in ORDER if counts.get(p)]
            for k, (p, value) in enumerate(stack):
                h = (base-15)*value/top
                gap = 2 if k else 0
                y -= gap
                h = max(1, h-gap)
                cr.set_source_rgba(*_rgb(CHART[p]))
                r = min(4, bar/2, h) if k == len(stack)-1 else 0
                self.rounded_top(cr, x, y-h, bar, h, r)
                cr.fill()
                y -= h
            if commits:
                cr.set_source_rgba(*_rgb(COMMIT, .9))
                cr.arc(i*slot+slot/2, base+self.DOTS/2+1, 2.5 if commits < 5 else 3.5, 0, 2*math.pi)
                cr.fill()
        for i, align in ((0, 0), (n//2, .5)):
            when = datetime.strptime(self.days[i][0], '%Y-%m-%d').strftime('%b %-d')
            self.text(cr, when, i*slot + (slot/2 if align else 0), base+self.DOTS+2, align)
        self.text(cr, 'Today', width, base+self.DOTS+2, 1)

    @staticmethod
    def rounded_top(cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.move_to(x, y+h)
        cr.line_to(x, y+r)
        if r:
            cr.arc(x+r, y+r, r, math.pi, 1.5*math.pi)
            cr.arc(x+w-r, y+r, r, 1.5*math.pi, 2*math.pi)
        else:
            cr.line_to(x+w, y)
        cr.line_to(x+w, y+h)
        cr.close_path()


def legend(found):
    row = box(spacing=12)
    for h in _sorted(found):
        item = box(spacing=5)
        swatch = Gtk.Label()
        swatch.set_markup(f'<span foreground="{CHART[h.provider]}">■</span>')
        item.append(swatch)
        item.append(label(h.name, 'usage-sub'))
        row.append(item)
    dot = box(spacing=5)
    mark = Gtk.Label()
    mark.set_markup(f'<span foreground="{COMMIT}">●</span>')
    dot.append(mark)
    dot.append(label('days with commits', 'usage-sub'))
    row.append(dot)
    return row


def section(title):
    return label(title.upper(), 'insight-head')


def harness_table(found):
    grid = Gtk.Grid(column_spacing=16, row_spacing=6)
    heads = ('', 'Chats', 'Prompts', 'Tool calls', 'Tokens', 'API price')
    for col, text in enumerate(heads):
        grid.attach(label(text, 'usage-period', xalign=1 if col else 0), col, 0, 1, 1)
    for row, h in enumerate(_sorted(found), 1):
        name = box(spacing=6)
        name.append(brand_mark(parsing.BRANDS[h.provider]))
        name.append(label(h.name, 'usage-stat', hexpand=True))
        grid.attach(name, 0, row, 1, 1)
        unknown = h.provider == 'agy'
        model = ', '.join(m for m, _n in h.models.most_common(3))
        values = (f'{h.chats}', f'{h.prompts:,}', '—' if unknown else f'{h.tools:,}',
                  '—' if unknown else usage.format_count(h.tokens),
                  insights.money(h.cost) if h.cost else '—')
        tips = (None, None, None,
                'Antigravity keeps no token counts' if unknown else
                f'{usage.format_count(h.input)} input · {usage.format_count(h.output)} output · '
                f'{usage.format_count(h.cache_read)} cache read · {usage.format_count(h.cache_write)} cache write'
                + (f'\n{model}' if model else ''),
                'At Anthropic\'s API prices' if h.cost else 'No price list for this harness')
        for col, (text, tip) in enumerate(zip(values, tips), 1):
            grid.attach(label(text, 'usage-number', xalign=1, tooltip_text=tip), col, row, 1, 1)
    return grid


def track_row(t):
    row = box(True, spacing=2)
    row.add_css_class('insight-row')
    counts = {}
    for e in t.entries:
        if e.open:
            counts[e.kind] = counts.get(e.kind, 0)+1
    open_work = counts.get('task', 0)+counts.get('question', 0)
    parts = [t.harness or 'An agent', tracks.ago(t.updated)]
    for kind, word in (('decision', 'decision'), ('finding', 'finding'), ('ruled_out', 'ruled out')):
        if n := counts.get(kind):
            parts.append(f'{n} {word}{"s" if n != 1 and kind != "ruled_out" else ""}')
    parts.append('settled' if t.settled else f'{open_work} open' if open_work else 'nothing open')
    title = label(t.title or 'Untitled work', 'usage-stat', tooltip_text=t.title or None)
    row.append(title)
    row.append(label(' · '.join(parts), 'usage-sub'))
    return row


def project_page(found):
    page = box(True, spacing=14)
    page.add_css_class('insight-page')
    first = found.first
    facts = [f'since {insights.since(first)}' if first else '',
             f'{found.active_days} day{"s" if found.active_days != 1 else ""} with prompts' if found.days else '',
             f'{found.commits} commit{"s" if found.commits != 1 else ""} on {found.branch}' if found.branch
             else (f'{found.commits} commits' if found.commits else ''),
             f'{found.uncommitted} uncommitted' if found.uncommitted else '']
    head = box(True, spacing=2)
    head.append(label(found.project.name, 'title'))
    head.append(label(' · '.join(filter(None, facts)) or 'Nothing here yet', 'usage-sub'))
    page.append(head)

    chart = box(True, spacing=8)
    chart.add_css_class('usage-card')
    top = box(spacing=8)
    days = insights.span(found)
    top.append(label(f'Prompts a day, last {days//7} weeks' if days % 7 == 0 else f'Prompts a day, last {days} days',
                     'usage-stat', hexpand=True))
    top.append(legend(found))
    chart.append(top)
    chart.append(Activity(found))
    if any(h.provider == 'agy' and h.prompts for h in found.harnesses):
        chart.append(_note('Antigravity keeps no time for each prompt: its prompts are counted on the day its chat last changed.'))
    page.append(chart)

    columns = box(homogeneous=True, spacing=18)
    left, right = box(True, spacing=8), box(True, spacing=8)
    columns.append(left)
    columns.append(right)
    page.append(columns)

    left.append(section('By harness'))
    if found.harnesses:
        left.append(harness_table(found))
    else:
        left.append(_note('No chats in this project yet', 'usage-stat'))
    left.append(section('Lines of work'))
    if found.tracks:
        for t in found.tracks[:6]:
            left.append(track_row(t))
        if len(found.tracks) > 6:
            left.append(_note(f'{len(found.tracks)-6} more in Project history'))
    else:
        left.append(_note('No handoffs yet. Connected agents add to the ledger as they work.'))

    right.append(section('Latest decisions'))
    if found.decisions:
        for e, t in found.decisions[:4]:
            row = box(True, spacing=2)
            row.add_css_class('insight-row')
            text = _note(e.text, 'usage-stat')
            text.set_lines(2)
            text.set_ellipsize(Pango.EllipsizeMode.END)
            text.set_tooltip_text(e.text)
            row.append(text)
            row.append(label(' · '.join(filter(None, (t.title, e.harness, tracks.ago(e.at)))), 'usage-sub',
                             tooltip_text=e.why or None))
            right.append(row)
    else:
        right.append(_note('None recorded yet'))
    right.append(section('Recent commits'))
    if found.recent:
        for c in found.recent[:5]:
            row = box(spacing=8)
            row.append(label(c.sha, 'usage-period'))
            row.append(label(c.subject, 'usage-stat', hexpand=True, tooltip_text=c.subject))
            row.append(label(tracks.ago(c.at, short=True), 'usage-sub'))
            right.append(row)
        if found.added or found.removed:
            right.append(_note(f'+{found.added:,} −{found.removed:,} lines over the last '
                               f'{min(found.commits, 400)} commits'))
    else:
        right.append(_note('Not a git repository' if not found.commits else 'No commits yet'))
    if found.files:
        right.append(section('Most changed files'))
        most = found.files[0][1]
        for path, n in found.files[:6]:
            row = box(spacing=8)
            row.append(label(path, 'usage-stat', hexpand=True, ellipsize=Pango.EllipsizeMode.START,
                             tooltip_text=path))
            meter = Gtk.ProgressBar(fraction=n/most, width_request=60, valign=Gtk.Align.CENTER)
            meter.add_css_class('usage-track')
            meter.add_css_class('neutral')
            row.append(meter)
            row.append(label(f'{n}', 'usage-number', width_chars=3, xalign=1,
                             tooltip_text=f'Changed in {n} commits'))
            right.append(row)
    return page
