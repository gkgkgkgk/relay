"""The wall: a project's tabs on screen together, in One, Two or Grid.

The tabs are the tiles: there is nothing to place or assign. The layout is
the only setting. One tile is focused, and its chat is the window's chat, so
every key works as it does with one tab. Choosing a tab that isn't showing
puts it in the focused tile, as opening a file does in a split editor."""
from gi.repository import Gdk, GLib, GObject, Gtk, Pango

from relay import ICONS
from relay.ui import live_view

LAYOUTS = ('one','two','grid')
NAMES = {'one':'One tab','two':'Two side by side','grid':'Grid, up to four'}
DRAG = 'relay-tab:'      # what a dragged tab carries: its id


def drag_from(widget,session):
    """Let a tab be dragged by this widget: from the sidebar onto a tile, or
    from one tile's title onto another."""
    source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
    source.connect('prepare',lambda *_: Gdk.ContentProvider.new_for_value(f'{DRAG}{session.tab_id}'))
    widget.add_controller(source)
    return source
ROOM = {'one':1,'two':2,'grid':4}


class Tile(Gtk.Overlay):
    """One tab on the wall: its chat, or its terminal under a slim title."""
    def __init__(self,wall,session):
        super().__init__(hexpand=True,vexpand=True)
        self.wall,self.session = wall,session
        self.add_css_class('tile')
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.bar = Gtk.Box(spacing=7)
        self.bar.add_css_class('tile-bar')
        self.bar.append(Gtk.Image(file=str(ICONS/'terminal.svg'),pixel_size=12))
        self.name = Gtk.Label(xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
        self.bar.append(self.name)
        self.body.append(self.bar)
        # The ✕ takes the tile off the wall; the tab stays open.
        self.off = Gtk.Button(has_frame=False,focusable=False,valign=Gtk.Align.CENTER,
                              tooltip_text='Take off the wall  ·  the tab stays open')
        self.off.set_child(Gtk.Label(label='✕'))
        self.off.add_css_class('tile-off')
        self.off.connect('clicked',lambda *_: GLib.idle_add(lambda: wall.take_off(session) or False))
        self.bar.append(self.off)
        drag_from(self.bar,session)
        drop = Gtk.DropTarget.new(GObject.TYPE_STRING,Gdk.DragAction.MOVE)
        drop.connect('enter',lambda *_: self.add_css_class('drop-here') or Gdk.DragAction.MOVE)
        drop.connect('leave',lambda *_: self.remove_css_class('drop-here'))
        drop.connect('drop',self.dropped)
        self.add_controller(drop)
        view = session.view
        if view.get_parent() is not None:
            view.get_parent().remove(view)
        view.set_vexpand(True)
        self.body.append(view)
        self.set_child(self.body)
        self.live = None
        # A press anywhere focuses the tile, and still reaches what was pressed.
        press = Gtk.GestureClick(button=0)
        press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        press.connect('pressed',self.pressed)
        self.add_controller(press)

    def dropped(self,_target,value,*_):
        self.remove_css_class('drop-here')
        if not isinstance(value,str) or not value.startswith(DRAG):
            return False
        GLib.idle_add(lambda: self.wall.dropped(self,value[len(DRAG):]) or False)
        return True

    def show_off(self,live):
        """An agent's tile has no title bar: the ✕ and the drag handle sit in its chat's header."""
        if self.off.get_parent() is not None:
            self.off.get_parent().remove(self.off)
        (live.header if live is not None else self.bar).append(self.off)
        if live is not None and not getattr(live,'wall_drag',None):
            live.wall_drag = drag_from(live.header,self.session)

    def pressed(self,*_):
        w = self.wall.window
        if w.active is not self.session and self.session in w.sessions:
            GLib.idle_add(lambda: w.select(self.session) or False)

    def sync(self,focused,needs_you):
        s = self.session
        self.name.set_text(s.title)
        if s.brand and self.live is None:
            # An agent's tile shows its chat, never the CLI's raw screen.
            self.live = live_view.LiveView(s,self.wall.window,False)
            self.live.undock(passive=True)
            self.add_overlay(self.live)
            s.view.set_opacity(0)
            self.bar.set_visible(False)
            self.live.start()
            self.show_off(self.live)
        elif not s.brand and self.live is not None:
            self.drop_live()
        if self.live is not None:
            self.live.tab_name.set_text(f'·  {s.title}')
            self.live.tab_name.set_visible(True)
        for name,on in (('focused',focused),('needs-you',needs_you and not focused)):
            (self.add_css_class if on else self.remove_css_class)(name)

    def adopt(self,live):
        """Take over a chat view that's already running, so its conversation
        doesn't replay when the layout changes."""
        self.live = live
        live.undock(passive=True)
        self.add_overlay(live)
        self.session.view.set_opacity(0)
        self.bar.set_visible(False)
        self.show_off(live)

    def lift(self):
        """Hand the chat view on, still running."""
        live = self.live
        if live is not None:
            if self.wall.docked is live:
                self.wall.undock()
            self.show_off(None)
            if getattr(live,'wall_drag',None):
                live.header.remove_controller(live.wall_drag)
                live.wall_drag = None
            self.remove_overlay(live)
            self.live = None
        return live

    def drop_live(self):
        w = self.wall.window
        if self.wall.docked is self.live:
            self.wall.undock()
        if w.composer is self.live:
            w.composer = None
        self.show_off(None)
        self.live.stop()
        self.remove_overlay(self.live)
        self.live = None
        self.session.view.set_opacity(1)
        self.bar.set_visible(True)

    def release(self):
        """Give the tab's view back, for the stack or another tile."""
        if self.live is not None:
            self.drop_live()
        view = self.session.view
        self.body.remove(view)
        return view


class Wall:
    def __init__(self,window,layout='one'):
        self.window = window
        self.layout = layout if layout in LAYOUTS else 'one'
        self.tiles = []
        self.places = {}        # tile -> (column, row, width) in the grid
        self.recent = []        # tabs, most recently focused first
        self.order = []         # the tiles' tabs as the user left them
        self.grid = Gtk.Grid(row_spacing=8,column_spacing=8,row_homogeneous=True,
                             column_homogeneous=True,hexpand=True,vexpand=True)
        self.grid.add_css_class('wall')
        # One input box under the wall, for the focused tile, as on a console
        # with one keyboard and many screens. A line above it says where keys go.
        self.console = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4)
        self.console.add_css_class('console')
        self.target = Gtk.Box(spacing=7)
        self.target.add_css_class('console-target')
        self.target_icon = Gtk.Image(pixel_size=12)
        self.target_mark = Gtk.Label()
        self.target_name = Gtk.Label(xalign=0,hexpand=True,ellipsize=Pango.EllipsizeMode.END)
        for part in (self.target_icon,self.target_mark,self.target_name):
            self.target.append(part)
        self.slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.console.append(self.target)
        self.console.append(self.slot)
        self.frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=6,hexpand=True,vexpand=True)
        self.frame.append(self.grid)
        self.frame.append(self.console)
        self.docked = None      # the chat whose input row is in the console
        self.arranging = False  # Arrange: plain keys move, swap and lay out tiles
        self.hint = Gtk.Label(halign=Gtk.Align.CENTER,valign=Gtk.Align.END,can_target=False,
                              visible=False,wrap=True)
        self.hint.add_css_class('arrange-hint')
        self.buttons = {}

    def on(self):
        return bool(self.tiles)

    def tile(self,session):
        return next((t for t in self.tiles if t.session is session),None)

    def switch(self):
        """One · Two · Grid for the header: what's on screen, and a click to change it."""
        group = Gtk.Box()
        group.add_css_class('linked')
        group.add_css_class('layout-switch')
        first = None
        for layout in LAYOUTS:
            b = Gtk.ToggleButton(focus_on_click=False,active=layout==self.layout,
                                 tooltip_text=f'{NAMES[layout]}  ·  Ctrl Shift G to arrange')
            b.set_child(Gtk.Image(file=str(ICONS/f'layout-{layout}.svg')))
            if first is None:
                first = b
            else:
                b.set_group(first)
            # Change the layout once the click is over: rebuilding the area under a
            # click in progress leaves the pointer's next press lost.
            b.connect('toggled',lambda b,layout=layout: b.get_active() and layout!=self.layout
                      and GLib.idle_add(lambda: self.set_layout(layout) or False))
            group.append(b)
            self.buttons[layout] = b
        return group

    def step(self):
        self.set_layout(LAYOUTS[(LAYOUTS.index(self.layout)+1)%len(LAYOUTS)])

    def set_layout(self,layout):
        if layout==self.layout:
            return
        w = self.window
        w.dismiss_panels()
        # Running chats carry over to the new layout as they are, so no
        # conversation replays.
        carried = {}
        for tile in self.tiles:
            if (live := tile.lift()) is not None:
                carried[tile.session] = live
        if not self.tiles and w.composer is not None and w.composer.get_parent() is w.surface:
            carried[w.composer.session] = w.composer
            w.surface.remove_overlay(w.composer)
            w.stack.set_opacity(1)
        self.teardown()
        self.layout = layout
        self.buttons[layout].set_active(True)
        w.app.remember_layout(w.path,layout)
        self.build(carried)
        w.app.refresh()
        # Keys stay where they were: the focused tab's chat, or its terminal.
        if w.composer is not None:
            w.composer.focus_input()
        elif w.active is not None:
            w.active.term.grab_focus()
        if self.arranging:
            self.show_hint()
        elif layout!='one' and len(w.sessions)<2:
            w.notice(f'{NAMES[layout]} · open another tab to see it')
        else:
            w.notice(NAMES[layout])

    def choose(self):
        """The focused tab and the ones used most recently. Tiles keep the
        order the user left them in; new ones follow in sidebar order."""
        w = self.window
        active = w.active
        kept = [s for s in self.order if s in w.sessions and s is not active]
        others = kept+[s for s in self.recent if s in w.sessions and s is not active and s not in kept]
        others += [s for s in w.sessions if s is not active and s not in others]
        chosen = [active]+others[:ROOM[self.layout]-1]
        def place(s):
            return (0,self.order.index(s)) if s in self.order else (1,w.sessions.index(s))
        return sorted(chosen,key=place)

    def build(self,carried=None):
        carried = dict(carried or {})
        w = self.window
        if self.layout=='one' or len(w.sessions)<2 or w.active is None:
            if w.surface.get_child() is not w.stack:
                w.surface.set_child(w.stack)
            if w.active is not None:
                w.stack.set_visible_child(w.active.view)
            live = carried.pop(w.active,None) if w.active is not None else None
            if live is not None:
                live.undock(passive=False)
                live.tab_name.set_visible(False)
                w.surface.add_overlay(live)
                w.stack.set_opacity(0)
                w.composer = live
            for live in carried.values():
                live.stop()
            return
        for s in self.choose():
            tile = Tile(self,s)
            if s in carried:
                tile.adopt(carried.pop(s))
            self.tiles.append(tile)
        for live in carried.values():
            if w.composer is live:
                w.composer = None
            live.stop()
        w.surface.set_child(self.frame)
        self.place()
        self.sync()

    def teardown(self):
        w = self.window
        if self.tiles:
            self.order = [t.session for t in self.tiles]
        self.undock()
        for tile in self.tiles:
            self.grid.remove(tile)
            w.stack.add_child(tile.release())
        self.tiles,self.places = [],{}
        if w.surface.get_child() is not w.stack:
            w.surface.set_child(w.stack)

    def rebuild(self):
        self.teardown()
        self.build()

    def place(self):
        for tile in self.tiles:
            if tile.get_parent() is self.grid:
                self.grid.remove(tile)
        n = len(self.tiles)
        # Two side by side; three as two over one; four as two by two.
        spots = {1:[(0,0,2)],2:[(0,0,1),(1,0,1)],3:[(0,0,1),(1,0,1),(0,1,2)],
                 4:[(0,0,1),(1,0,1),(0,1,1),(1,1,1)]}[n]
        self.places = {}
        for tile,(col,row,width) in zip(self.tiles,spots):
            self.grid.attach(tile,col,row,width,1)
            self.places[tile] = (col,row,width)

    def focus(self,session,previous):
        """A tab was chosen. On the wall it takes focus; off it, it fills a
        free tile, or replaces the one that had focus."""
        self.recent = [session]+[s for s in self.recent if s is not session][:12]
        if not self.tiles:
            if self.layout!='one':
                self.build()
            return
        if self.tile(session) is None:
            old = self.tile(previous) if previous is not None else None
            fresh = Tile(self,session)
            if len(self.tiles)<ROOM[self.layout] or old is None:
                self.tiles.append(fresh)
            else:
                self.grid.remove(old)
                self.window.stack.add_child(old.release())
                self.tiles[self.tiles.index(old)] = fresh
            self.place()
        self.sync()

    def sync(self):
        w = self.window
        waiting = set(w.app.requests())
        for tile in self.tiles:
            tile.sync(tile.session is w.active,tile.session in waiting)
            (tile.add_css_class if self.arranging else tile.remove_css_class)('arranging')
        if not self.tiles:
            return
        focused = self.tile(w.active)
        live = focused.live if focused else None
        if self.docked is not live:
            self.undock()
            if live is not None:
                live.dock(self.slot)
                self.docked = live
        # The console wears the focused chat's look, so its input box matches.
        for cls in self.console.get_css_classes():
            if cls.startswith('live'):
                self.console.remove_css_class(cls)
        if live is not None:
            self.console.add_css_class('live')
            self.console.add_css_class('live-'+live.brand.provider)
        s = w.active
        if s.brand:
            self.target_icon.set_visible(False)
            self.target_mark.set_visible(True)
            self.target_mark.set_markup(f'<span foreground="{s.brand.accent}">{GLib.markup_escape_text(s.brand.mark)}</span>')
            self.target_name.set_text(f'To {s.title}')
        else:
            self.target_mark.set_visible(False)
            self.target_icon.set_visible(True)
            self.target_icon.set_from_file(str(ICONS/'terminal.svg'))
            self.target_name.set_text(f'Typing in {s.title}')

    def undock(self):
        if self.docked is not None:
            self.docked.undock(passive=True)
            self.docked = None

    def arrange(self):
        """Ctrl Shift G: arrange with plain keys, so nothing clashes with the
        desktop's own shortcuts. Enter or Esc goes back to typing."""
        w = self.window
        if self.arranging:
            return self.finish()
        w.dismiss_panels()
        self.arranging = True
        if self.hint.get_parent() is None:
            w.overlay.add_overlay(self.hint)
        self.show_hint()
        for tile in self.tiles:
            tile.add_css_class('arranging')

    def show_hint(self):
        tiles = self.on()
        keys = ['Tab  '+{'one':'Two','two':'Grid','grid':'One'}[self.layout]]
        if tiles:
            keys = ['←→↑↓  Focus','Shift ←→↑↓  Move']+keys+['1–9  Show a tab','Delete  Take off']
        self.hint.set_text(f'Arrange · {NAMES[self.layout]}      '+'    '.join(keys+['Enter  Done']))
        self.hint.set_visible(True)
        for tile in self.tiles:
            tile.add_css_class('arranging')

    def finish(self):
        w = self.window
        self.arranging = False
        self.hint.set_visible(False)
        for tile in self.tiles:
            tile.remove_css_class('arranging')
        if w.composer is not None:
            w.composer.focus_input()
        elif w.active is not None:
            w.active.term.grab_focus()
        return True

    def arrange_key(self,key,mods):
        shift = mods & Gdk.ModifierType.SHIFT_MASK
        if key in (Gdk.KEY_Escape,Gdk.KEY_Return,Gdk.KEY_KP_Enter):
            return self.finish()
        if key in (Gdk.KEY_g,Gdk.KEY_G) and mods & Gdk.ModifierType.CONTROL_MASK:
            return self.finish()
        if key in (Gdk.KEY_Tab,Gdk.KEY_ISO_Left_Tab):
            step = -1 if shift or key==Gdk.KEY_ISO_Left_Tab else 1
            self.set_layout(LAYOUTS[(LAYOUTS.index(self.layout)+step)%len(LAYOUTS)])
            return True
        arrows = {Gdk.KEY_Left:(-1,0),Gdk.KEY_Right:(1,0),Gdk.KEY_Up:(0,-1),Gdk.KEY_Down:(0,1)}
        if key in arrows and self.on():
            (self.swap if shift else self.move)(*arrows[key])
            self.show_hint()
            return True
        if Gdk.KEY_1<=key<=Gdk.KEY_9:
            self.window.select_index(key-Gdk.KEY_0)
            self.show_hint()
            return True
        if key in (Gdk.KEY_Delete,Gdk.KEY_BackSpace) and self.on():
            self.take_off(self.window.active)
            self.show_hint()
            return True
        return True     # anything else does nothing while arranging

    def cycle(self,step):
        """Ctrl Tab on the wall: the next tile, in reading order."""
        here = self.tile(self.window.active)
        if here is None or not self.tiles:
            return
        order = sorted(self.tiles,key=lambda t: (self.places[t][1],self.places[t][0]))
        self.window.select(order[(order.index(here)+step)%len(order)].session)

    def move(self,dx,dy):
        """Arrange's arrows: focus the tile in that direction."""
        there = self.neighbour(dx,dy)
        if there is not None:
            self.window.select(there.session)
        return True

    def swap(self,dx,dy):
        """Arrange's Shift arrows: move the focused tile that way, swapping places."""
        here,there = self.tile(self.window.active),self.neighbour(dx,dy)
        if here is not None and there is not None:
            a,b = self.tiles.index(here),self.tiles.index(there)
            self.tiles[a],self.tiles[b] = there,here
            self.place()
        return True

    def take_off(self,session):
        """Take a tab off the wall; it stays open in the sidebar. Two less one is One."""
        w = self.window
        tile = self.tile(session)
        if tile is None:
            return
        if len(self.tiles)<=2:
            # The other one fills the window.
            other = next(t.session for t in self.tiles if t is not tile)
            if w.active is not other:
                w.select(other)
            self.set_layout('one')
            return
        if w.active is session:
            w.select(next(t.session for t in self.tiles if t is not tile))
        if tile.live is not None and w.composer is tile.live:
            w.composer = None
        self.grid.remove(tile)
        w.stack.add_child(tile.release())
        self.tiles.remove(tile)
        self.place()
        self.sync()
        w.app.refresh()

    def dropped(self,tile,tab):
        """A tab dropped on a tile: another tile's tab swaps places with it;
        any other tab goes into that tile."""
        w = self.window
        s = next((x for x in w.sessions if str(x.tab_id)==tab),None)
        if s is None or tile not in self.tiles or s is tile.session:
            return
        other = self.tile(s)
        if other is not None:
            a,b = self.tiles.index(tile),self.tiles.index(other)
            self.tiles[a],self.tiles[b] = other,tile
            self.place()
        else:
            if w.composer is tile.live and tile.live is not None:
                w.composer = None
            self.grid.remove(tile)
            w.stack.add_child(tile.release())
            self.tiles[self.tiles.index(tile)] = Tile(self,s)
            self.place()
        w.select(s)
        self.sync()

    def neighbour(self,dx,dy):
        here = self.tile(self.window.active)
        if here is None:
            return None
        def centre(tile):
            col,row,width = self.places[tile]
            return col+width/2,row+.5
        x,y = centre(here)
        best = None
        for tile in self.tiles:
            if tile is here:
                continue
            tx,ty = centre(tile)
            ahead = (tx-x)*dx+(ty-y)*dy
            if ahead<=0:
                continue
            off = abs((tx-x)*dy)+abs((ty-y)*dx)
            score = ahead+off*2
            if best is None or score<best[0]:
                best = (score,tile)
        return best[1] if best else None
