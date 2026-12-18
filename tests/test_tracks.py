"""Handoffs between chats: tracks, their notes, and the two Relay tools."""
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from relay import connection
from relay.data import tracks


def carrier(n,harness='Claude Code',process=None):
    return {'tab':f'tab{n}','harness':harness,'chat':f'claude:{n}','title':f'chat {n}',
            'process':process if process is not None else f'{100+n}:1'}


class Tracks(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = tracks.Tracks(Path(self.dir.name)/'library.sqlite')
        self.project = Path(self.dir.name)
        self.running = {'101:1','102:1','103:1'}

    def tearDown(self):
        self.dir.cleanup()

    def alive(self,process):
        return process in self.running

    def write(self,n=1,harness='Claude Code',**delta):
        handing = delta.pop('handing_off',False)
        return self.store.write(self.project,carrier(n,harness),delta,'',handing)

    def get(self,track):
        return self.store.get(self.project,track)

    def test_one_primary_and_newest_first_alternatives(self):
        def create(n):
            return self.write(n,title=f'Work {n}',add=[{'kind':'task','text':'Finish'}])[0]
        mine,old,new,parallel = map(create,(1,4,5,2))
        def listing(n):
            primary,others = self.store.handoffs(self.project,carrier(n),self.alive)
            return primary and primary[0].id,[t.id for t,_,_ in others]
        self.assertEqual(listing(1),(mine,[parallel,new,old]))
        self.assertEqual(listing(3),(new,[parallel,old,mine]))
        self.store.dismiss(new,'claude:3')
        self.assertEqual(listing(3),(old,[parallel,new,mine]))
        self.store.settle(old,'finished')
        self.assertEqual(listing(3),(None,[parallel,new,mine]))
        self.assertEqual(listing(6),(new,[parallel,mine]))

    def test_agents_send_only_what_is_new_and_nothing_is_rewritten(self):
        track,changed = self.write(title='Handoffs',status='researching',add=[
            {'kind':'ask','text':'Keep handoffs small'},
            {'kind':'decision','text':'A typed ledger','why':'cheap, no drift','rejected':'a rolling summary'},
            {'kind':'task','text':'Build the ledger'}])
        self.assertEqual(changed,['status','+#2 ask','+#3 decision','+#4 task'])
        # The same entry again is never written twice; a new status replaces the old one.
        again,changed = self.write(status='building',add=[{'kind':'task','text':'build  the LEDGER'}])
        self.assertEqual((again,changed),(track,['status']))
        t = self.get(track)
        self.assertEqual(t.status.text,'building')
        self.assertEqual([e.num for e in t.live()],[2,3,4])
        self.write(done=[4],add=[{'kind':'decision','text':'Ledger with pinned entries','replaces':3}])
        t = self.get(track)
        self.assertEqual([(e.num,e.state,e.closed_by) for e in t.entries],
                         [(2,'open',0),(3,'superseded',6),(4,'done',0),(6,'open',0)])
        self.assertEqual(t.left,[])

    def test_a_bad_update_changes_nothing(self):
        track,_ = self.write(title='Work',add=[{'kind':'finding','text':'it flickers'}])
        with self.assertRaisesRegex(ValueError,'not a task'):
            self.write(status='new',done=[1])
        with self.assertRaisesRegex(ValueError,'There is no #9'):
            self.write(drop=[9])
        self.assertIsNone(self.get(track).status)
        many = [{'kind':'question','text':f'q{i}'} for i in range(9)]
        with self.assertRaisesRegex(ValueError,'the most is 8. Close or merge'):
            self.write(add=many)
        self.assertEqual(len(self.get(track).entries),1)

    def test_parallel_chats_never_warn_each_other(self):
        a,_ = self.write(1,add=[{'kind':'task','text':'tests'}])
        b,_ = self.write(2,add=[{'kind':'task','text':'docs'}])
        self.assertNotEqual(a,b)
        self.assertEqual([t.why_loose(self.alive) for t in self.store.all(self.project)],[None,None])

    def test_switching_harness_after_the_chat_ends(self):
        # Case 1: Claude's chat ends with a task open; Codex picks it up.
        track,_ = self.write(add=[{'kind':'task','text':'tests'}])
        self.running.discard('101:1')
        self.assertEqual(self.get(track).why_loose(self.alive),'Claude Code\'s chat ended')
        self.store.take(self.project,track,carrier(3,'Codex'))
        taken = self.get(track)
        self.assertIsNone(taken.why_loose(self.alive))
        self.assertTrue(taken.carried_by(carrier(3,'Codex')))
        self.assertEqual([s.harness for s in taken.spans],['Claude Code','Codex'])

    def test_finished_work_is_not_offered(self):
        track,_ = self.write(add=[{'kind':'decision','text':'Use sqlite'}])
        self.running.clear()
        self.assertIsNone(self.get(track).why_loose(self.alive))

    def test_a_chat_stopped_at_a_limit_is_loose_while_still_open(self):
        track = self.store.stuck(self.project,carrier(1),'5-hour limit reached ∙ resets 3pm')
        self.assertEqual(self.get(track).why_loose(self.alive),'Claude Code stopped at a limit')
        self.store.unstuck(self.project,carrier(1))
        self.assertIsNone(self.get(track).why_loose(self.alive))
        # A new chat that hit its own limit, then catches up, keeps one track.
        mine = self.store.stuck(self.project,carrier(2),'limit reached')
        self.store.take(self.project,track,carrier(2))
        self.assertIsNone(self.get(mine))

    def test_wrapping_up_hands_it_on(self):
        track,_ = self.write(add=[{'kind':'task','text':'tests'}],handing_off=True)
        self.assertEqual(self.get(track).why_loose(self.alive),'Claude Code wrapped up')

    def test_months_later_it_is_still_there_until_settled(self):
        # Case 3: the chat is long gone; the track waits until picked up or settled.
        track,_ = self.write(add=[{'kind':'question','text':'Which cache?'}])
        self.running.clear()
        self.assertTrue(self.get(track).why_loose(self.alive))
        self.store.dismiss(track,'claude:2')
        self.assertEqual(self.store.dismissed('claude:2'),{track})
        self.assertEqual(self.store.dismissed('claude:3'),set())   # other chats still see it
        self.store.settle(track,'done')
        self.assertIsNone(self.get(track).why_loose(self.alive))

    def test_the_view_stays_small_however_long_the_work(self):
        track,_ = self.write(title='Long',status='going',next='write tests',add=[
            {'kind':'ask','text':'Never drop the user\'s words'},
            {'kind':'finding','text':'The oldest finding, pinned','key':True}])
        for batch in range(3):
            self.write(add=[{'kind':'finding','text':f'finding {batch}-{i} '+'x'*150} for i in range(10)])
        self.write(add=[{'kind':'ruled_out','text':'A rolling summary','why':'it drifts '+'y'*200}])
        self.write(add=[{'kind':'task','text':'t1'},{'kind':'task','text':'t2'}])
        self.write(done=[self.get(track).live('task')[0].num])
        view = tracks.view(self.get(track),self.alive)
        self.assertLess(len(view),tracks.BUDGET+600)
        self.assertIn('**Next:** write tests',view)
        self.assertIn('Never drop the user',view)
        self.assertIn('The oldest finding, pinned',view)
        self.assertIn('[key]',view)
        self.assertRegex(view,r'\+\d+ more: read_handoff with track \d+ and kind finding')
        self.assertIn('History: 1 task done. read_handoff',view)
        self.assertNotIn('y'*120,view)              # ideas ruled out read shortest
        self.assertNotIn('Claude Code',view.split('## ')[1])    # one harness: not named on every line
        full = tracks.view(self.get(track),self.alive,budget=100000,kind='finding')
        self.assertEqual(full.count('- #'),31)

    def test_entries_note_when_their_files_changed_since(self):
        repo = self.project/'repo'
        repo.mkdir()
        def git(*args):
            subprocess.run(['git','-C',str(repo),'-c','user.name=t','-c','user.email=t@t',*args],
                           check=True,capture_output=True)
        git('init','-q')
        (repo/'a.txt').write_text('a')
        (repo/'b.txt').write_text('b')
        git('add','.')
        git('commit','-qm','first')
        commit,_ = tracks.snapshot(repo)
        track,_ = self.store.write(repo,carrier(1),{'title':'Fix','add':[
            {'kind':'finding','text':'a.txt holds the bug','files':['a.txt']},
            {'kind':'finding','text':'b.txt is fine','files':['b.txt']}]},commit)
        (repo/'c.txt').write_text('uncommitted when written')
        self.store.write(repo,carrier(1),{'add':[{'kind':'finding','text':'c.txt is new','files':['c.txt']}]},commit)
        (repo/'a.txt').write_text('changed')
        git('commit','-qam','second')
        view = tracks.view(self.store.get(repo,track),self.alive)
        self.assertIn('a.txt holds the bug (now) [may be out of date: a.txt changed since]',view)
        self.assertIn('b.txt is fine (now)\n',view)
        self.assertIn('c.txt is new (now)\n',view)          # uncommitted then, unchanged since
        self.assertIn(f'1 commits and 1 files changed since this work started at {commit}',view)

    def test_search_and_history_cover_the_whole_project(self):
        a,_ = self.write(1,title='Cache',add=[{'kind':'ruled_out','text':'Redis for the cache','why':'too heavy'}])
        self.store.settle(a,'done')
        self.write(2,title='Sidebar',add=[{'kind':'decision','text':'Keep the sidebar cache in memory'}])
        found = self.store.search(self.project,'cache')
        self.assertEqual([e.text for _t,e in found],['Keep the sidebar cache in memory','Redis for the cache'])
        self.assertEqual(self.store.search(self.project,'redis heavy')[0][1].kind,'ruled_out')
        self.assertIn('track 1 "Cache"',tracks.search_text(found))
        history = tracks.project_history(self.store,self.project,self.alive)
        self.assertIn('2 lines of work',history)
        self.assertIn('### Ruled out\n- #1 Redis for the cache Why: too heavy',history)

    def test_a_chat_learns_its_id_late_and_finds_its_track_when_resumed(self):
        # A new Antigravity chat has no ID until its first message: its track starts with the tab only.
        first = {'tab':'tabA','harness':'Antigravity','chat':'','title':'agy','process':'101:1'}
        track,_ = self.store.write(self.project,first,{'title':'Docs','add':[{'kind':'task','text':'Finish'}]},'')
        self.store.adopt(self.project,'tabA','agy:abc')
        self.assertEqual(self.get(track).chat,'agy:abc')
        self.assertEqual(self.store.for_chat(self.project,'agy:abc').id,track)
        # Resumed later in a new tab, after Relay restarted: the same chat carries it again.
        self.running.discard('101:1')
        again = {'tab':'tabB','harness':'Antigravity','chat':'agy:abc','title':'agy','process':'102:1'}
        primary,_ = self.store.handoffs(self.project,again,self.alive)
        self.assertEqual((primary[0].id,primary[1]),(track,'mine'))
        # A track that already has its chat keeps it.
        self.store.adopt(self.project,'tabA','agy:other')
        self.assertEqual(self.get(track).chat,'agy:abc')
        self.assertIsNone(self.store.for_chat(self.project,'agy:none'))

    def test_a_view_for_an_agent_without_tools_names_no_calls(self):
        track,_ = self.write(title='Long',add=[{'kind':'finding','text':f'Finding {n}'} for n in range(30)])
        view = tracks.view(self.get(track),self.alive,budget=400,tools=False)
        self.assertNotIn('read_handoff',view)
        self.assertIn('more, not shown',view)
        self.assertIn('read_handoff',tracks.view(self.get(track),self.alive,budget=400))

    def test_first_build_notes_become_entries(self):
        import json,sqlite3
        db = sqlite3.connect(self.store.path)
        db.execute("INSERT INTO tracks (id,project,title,harness,started,updated) VALUES (5,?, 'Old','Codex',1,1)",
                   (str(self.project),))
        db.execute('CREATE TABLE track_notes (track INTEGER, at REAL, harness TEXT, kind TEXT, commit_at TEXT, '
                   'dirty INTEGER, body TEXT)')
        db.execute('INSERT INTO track_notes VALUES (5,1,"Codex","note","abc",0,?)',
                   (json.dumps({'where':'half','left':['tests'],'next':'run them'}),))
        db.commit()
        db.close()
        old = tracks.Tracks(self.store.path).get(self.project,5)
        self.assertEqual((old.status.text,old.next.text,old.left),('half','run them',['tests']))

    def test_limits_that_stopped_the_cli_and_warnings_before(self):
        for line in ('5-hour limit reached ∙ resets 3pm',
                     'Claude usage limit reached. Your limit will reset at 5pm.',
                     "■ You've hit your usage limit. Upgrade to Pro or try again at 3:15 PM.",
                     'Quota exceeded for this model.'):
            self.assertTrue(tracks.stopped_at_limit('output\n'+line+'\n> '),line)
        for line in ('Approaching usage limit · resets at 3pm','42% context left','Fix the rate limiter'):
            self.assertIsNone(tracks.stopped_at_limit('output\n'+line+'\n> '),line)
        for line in ('Approaching usage limit · resets at 3pm','⚠ 5% of your weekly limit left'):
            self.assertTrue(tracks.near_limit('output\n'+line+'\n> '),line)
        for line in ('42% context left','5% left until auto-compact','Fix the rate limiter'):
            self.assertIsNone(tracks.near_limit('output\n'+line+'\n> '),line)


class Tools(unittest.TestCase):
    """write_handoff and read_handoff, as agents call them."""
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.project = Path(self.dir.name)
        store = tracks.Tracks(self.project/'library.sqlite')
        window = NS(path=self.project,name='work',sessions=[],tracks_changed=lambda:None)
        self.conn = connection.Connection.__new__(connection.Connection)
        self.conn.app = NS(tracks=store)
        def session(n,harness):
            return NS(key=f'tab{n}',title=f'chat {n}',window=window,brand=NS(name=harness),pid=n,chat=None)
        self.claude,self.codex = session(1,'Claude Code'),session(2,'Codex')
        self.alive = {1,2}
        self.patches = [patch.object(connection,'agent_process',lambda s: (s.pid,'x') if s.pid in self.alive else None),
                        patch.object(connection.chats,'live_key',lambda pid: None),
                        patch.object(connection,'process_alive',lambda p: p[0] in self.alive),
                        patch.object(connection.GLib,'idle_add',lambda f,*a: f(*a))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.dir.cleanup()

    def test_catch_up_takes_over_loose_work_but_not_parallel_work(self):
        done = self.conn.write_handoff(self.claude,{'title':'Fix sidebar','status':'half',
                                                    'add':[{'kind':'task','text':'tests'}]})
        self.assertEqual((done['changed'],done['open']),(['status','+#2 task'],'1/15 task'))
        listed = self.conn.read_handoff(self.codex,{})['handoffs']
        self.assertIn('in parallel',listed[0]['state'])
        parallel = self.conn.read_handoff(self.codex,{'track':done['track']})
        self.assertIn('do not take over',parallel['how'])
        self.alive.discard(1)                                   # Claude's chat ended
        self.codex.carrier_cache = None
        taken = self.conn.read_handoff(self.codex,{'track':done['track']})
        self.assertIn('You carry this work now',taken['how'])
        self.assertIn('# Handoff · Fix sidebar',taken['handoff'])
        self.assertEqual(self.conn.read_handoff(self.codex,{})['handoffs'][0]['state'],'yours')
        # Codex adds to the same ledger from now on.
        more = self.conn.write_handoff(self.codex,{'done':[2]})
        self.assertEqual((more['track'],more['changed']),(done['track'],['done #2']))

    def test_reading_one_entry_one_kind_or_searching(self):
        done = self.conn.write_handoff(self.claude,{'title':'Research','add':[
            {'kind':'finding','text':'Rewriting a summary loses detail','detail':'ACE paper, ICLR 2026.'}]})
        entry = self.conn.read_handoff(self.codex,{'track':done['track'],'entry':1})['entry']
        self.assertIn('ACE paper, ICLR 2026.',entry)
        self.assertIn('finding · open · from Claude Code in "chat 1"',entry)
        kind = self.conn.read_handoff(self.codex,{'track':done['track'],'kind':'finding'})['handoff']
        self.assertIn('[+detail]',kind)
        self.assertIn('Rewriting a summary',self.conn.read_handoff(self.codex,{'search':'summary detail'})['found'])
        with self.assertRaisesRegex(ValueError,'Nothing to add'):
            self.conn.write_handoff(self.claude,{'handing_off':True})

    def test_agent_catch_up_uses_same_primary_as_chip(self):
        def start(chat):
            return self.conn.write_handoff(chat,{'title':chat.title,'add':[{'kind':'task','text':'Review'}]})['track']
        mine = start(self.codex)
        other = start(self.claude)
        self.alive.discard(1)
        listed = self.conn.read_handoff(self.codex,{})
        self.assertEqual(listed['primary'],mine)
        self.assertEqual([t['track'] for t in listed['handoffs']],[mine,other])
        self.conn.app.tracks.settle(mine,'done')
        self.assertEqual(self.conn.read_handoff(self.codex,{})['primary'],other)
        self.conn.app.tracks.dismiss(other,'tab2')
        self.assertNotIn('primary',self.conn.read_handoff(self.codex,{}))

    def test_finished_work_is_listed_as_searchable(self):
        self.conn.write_handoff(self.claude,{'title':'Done','add':[{'kind':'decision','text':'sqlite'}]})
        listed = self.conn.read_handoff(self.codex,{})
        self.assertEqual(listed['handoffs'],[])
        self.assertIn('1 finished line of work',listed['finished'])


class HandoffMenu(unittest.TestCase):
    def test_catch_up_and_disclosure(self):
        from relay.ui.live_view import LiveView,Gdk,Gtk
        from relay.ui.handoffs import TrackRow
        if not Gdk.Display.get_default():
            self.skipTest('Needs a display')
        def loose(n):
            return TrackRow(NS(id=n,title=f'Work {n}',chat='',left=['task'],harness='Codex',updated=1),
                            'loose','chat ended')
        main,old = loose(1),[loose(n) for n in range(2,7)]
        actions = []
        connected = [True]
        class Menu:
            relay_key = LiveView.relay_key
            relay_back = LiveView.relay_back
            relay_opened = LiveView.relay_opened
            relay_rows_here = LiveView.relay_rows_here
            toggle_handoffs = LiveView.toggle_handoffs
            move_relay = LiveView.move_relay
            relay_button = Gtk.MenuButton()
            relay_tabs = {}
            relay_page = 'handoffs'
            relay_want = relay_choosing = None
            other_handoffs = False
            session = NS(displays=[])
            brand = NS(name='Codex')
            window = NS(handoff_choice=lambda s,t,c: actions.append((t.id,c)),
                        settings=lambda page: actions.append(page))
            def render_relay(self,force=False):
                self.relay_rows = LiveView.relay_pages(self,[],[],[],(main,old),past=2,connected=connected[0])
        menu = Menu()
        menu.render_relay()
        menu.relay_opened()
        def kinds():
            return [k for _,k,_ in menu.relay_rows_here()]
        def enter(kind):
            menu.relay_cursor = kinds().index(kind)
            menu.relay_key(Gdk.KEY_Return,0)
        self.assertEqual(kinds(),['catch','track','wrap','others','history'])
        enter('others')
        self.assertEqual(kinds().count('track'),6)
        menu.relay_key(Gdk.KEY_Escape,0)
        self.assertEqual(kinds().count('track'),1)
        enter('others')
        menu.relay_opened()
        self.assertEqual(kinds().count('track'),1)
        enter('track')
        self.assertEqual(menu.relay_rows_here()[menu.relay_cursor][2][1],'read')
        menu.relay_key(Gdk.KEY_Escape,0)
        enter('catch')
        self.assertEqual(actions,[(1,'catch')])
        # A few others show as they are, with nothing to open.
        del old[2:]
        menu.render_relay()
        self.assertEqual(kinds(),['catch','track','wrap','track','track','history'])
        # Without Relay's tools it can still catch up, but can't wrap up: it says where to connect.
        connected[0] = False
        menu.render_relay()
        self.assertEqual(kinds(),['catch','track','connect','track','track','history'])
        enter('connect')
        self.assertEqual(actions[-1],'agents')

    def test_handoff_clears_near_limit_warning(self):
        import tempfile
        from pathlib import Path
        from relay.app import Project
        from relay.data import tracks
        from relay.data.usage import Meter
        from relay.connection import Connection
        from unittest.mock import patch
        class FakeWindow:
            near = Project.near
            ack_near = Project.ack_near
            wrap_up = Project.wrap_up
            reaches = lambda self,s: True
            def __init__(self,project):
                self.path = project
                self.app = NS(limits={'codex':[Meter('5-hour session',96.0,1000.0,'resets in 1h')]})
                self.requests = []
                self.refreshed = 0
            def request(self,s,text,note):
                self.requests.append((s,text,note))
            def tracks_changed(self):
                self.refreshed += 1
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)/'proj'
            project.mkdir()
            store = tracks.Tracks(Path(tmp)/'tracks.sqlite')
            win = FakeWindow(project)
            s = NS(brand=NS(provider='codex',name='Codex'),quota_reading=None,near_line=None,
                   near_ack=None,near_shown=None,key='tab-1',title='Work',pid=0,window=win)
            self.assertIsNotNone(win.near(s))
            win.wrap_up(s)
            self.assertIsNone(win.near(s))
            self.assertEqual(win.refreshed,1)
            # Screen-detected near-limit warnings stay cleared even if wording shifts.
            win.app.limits['codex'] = []
            s2 = NS(brand=NS(provider='codex',name='Codex'),quota_reading=None,
                    near_line='10% of your weekly limit left',near_ack=None,near_shown=None,
                    key='tab-2',title='Work 2',pid=0,window=win)
            self.assertIsNotNone(win.near(s2))
            app = NS(tracks=store,projects={project:win},runtime=NS(name=tmp))
            conn = Connection(app)
            idle = []
            with patch('relay.connection.agent_process',return_value=(123,456)), \
                    patch('relay.connection.GLib.idle_add',side_effect=lambda fn: idle.append(fn) or 1):
                conn.write_handoff(s2,{'title':'Fix','status':'done','handing_off':True})
            for fn in idle:
                fn()
            self.assertIsNone(win.near(s2))
            s2.near_line = '9% of your weekly limit left'
            self.assertIsNone(win.near(s2))

    def test_undock_keeps_reply_card_above_input(self):
        import gi
        gi.require_version('Gtk','4.0')
        from gi.repository import Gtk
        from relay.ui.live_view import LiveView
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        queue_scroll = Gtk.Box()
        reply_card = Gtk.Box()
        bottom = Gtk.Box()
        footer = Gtk.Box()
        for w in (queue_scroll,reply_card,bottom,footer):
            pane.append(w)
        slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        view = NS(pane=pane,queue_scroll=queue_scroll,reply_card=reply_card,bottom=bottom,
                  passive=False,session=NS(direct=None))
        LiveView.dock(view,slot)
        self.assertIs(bottom.get_parent(),slot)
        LiveView.undock(view,passive=False)
        self.assertIs(bottom.get_parent(),pane)
        self.assertIs(reply_card.get_next_sibling(),bottom)
        self.assertIs(bottom.get_next_sibling(),footer)


if __name__=='__main__':
    unittest.main()
