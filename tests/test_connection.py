"""Relay's connection for agents: the MCP bridge, tab identity and launch shims."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from relay import ROOT
from relay import connection

BRIDGE = ROOT/'mcp_bridge.py'
SHIMS = ROOT/'bin'/'connect'


def run_bridge(messages,env):
    lines = ''.join(json.dumps(m)+'\n' for m in messages)
    out = subprocess.run([sys.executable,str(BRIDGE),'--harness','claude'],input=lines,
                         capture_output=True,text=True,env=env,timeout=20).stdout
    return {r['id']:r for r in map(json.loads,out.splitlines())}


HANDSHAKE = [{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}},
             {'jsonrpc':'2.0','method':'notifications/initialized'},
             {'jsonrpc':'2.0','id':2,'method':'tools/list'},
             {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'whoami','arguments':{}}}]


class Bridge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {**os.environ,'XDG_RUNTIME_DIR':self.tmp.name,'RELAY_SOCKET':'',
                    'RELAY_SESSION':'tab-key'}

    def tearDown(self):
        self.tmp.cleanup()

    def test_outside_relay_it_offers_nothing(self):
        replies = run_bridge(HANDSHAKE,self.env)
        self.assertEqual(replies[1]['result']['protocolVersion'],'2025-06-18')
        self.assertEqual(replies[2]['result']['tools'],[])
        self.assertTrue(replies[3]['result']['isError'])
        self.assertIn('Relay is not running',replies[3]['result']['content'][0]['text'])

    def test_calls_pass_through_to_relay(self):
        path = Path(self.tmp.name)/'relay'/'relay-1.sock'
        path.parent.mkdir()
        server = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        server.bind(str(path))
        server.listen(1)
        seen = []
        def serve():
            conn,_ = server.accept()
            f = conn.makefile('rwb')
            for line in f:
                request = json.loads(line)
                seen.append(request)
                if request['method']=='hello':
                    reply = {'id':request['id'],'tools':[{'name':'whoami','inputSchema':{'type':'object'}}]}
                else:
                    reply = {'id':request['id'],'ok':True,'text':'{"tab": "Claude"}'}
                f.write((json.dumps(reply)+'\n').encode())
                f.flush()
            f.close()
            conn.close()
        threading.Thread(target=serve,daemon=True).start()
        replies = run_bridge(HANDSHAKE,{**self.env,'RELAY_SOCKET':str(path)})
        server.close()
        self.assertEqual([t['name'] for t in replies[2]['result']['tools']],['whoami'])
        self.assertEqual(replies[3]['result'],{'content':[{'type':'text','text':'{"tab": "Claude"}'}],
                                                'isError':False})
        self.assertEqual((seen[0]['harness'],seen[0]['session']),('claude','tab-key'))
        self.assertEqual((seen[1]['tool'],seen[1]['args']),('whoami',{}))

    def test_unknown_methods_are_errors_and_notifications_are_silent(self):
        replies = run_bridge([{'jsonrpc':'2.0','method':'notifications/cancelled'},
                              {'jsonrpc':'2.0','id':9,'method':'resources/list'}],self.env)
        self.assertEqual(list(replies),[9])
        self.assertEqual(replies[9]['error']['code'],-32601)


class Identity(unittest.TestCase):
    def make(self,sessions):
        conn = connection.Connection.__new__(connection.Connection)
        conn.app = NS(projects={'p':NS(sessions=sessions)})
        conn.tools = {}
        return conn

    def session(self,pid=None,key='k',provider='claude',path='/work'):
        window = NS(path=Path(path),relay_called=lambda s:False,name='work',sessions=[])
        s = NS(pid=pid,key=key,brand=NS(provider=provider,name=provider),window=window,
               relay_calls=[],title=provider)
        window.sessions.append(s)
        return s

    def test_the_process_tree_names_the_tab(self):
        mine = self.session(pid=os.getppid(),key='a')
        other = self.session(pid=1234567,key='b')
        conn = self.make([other,mine])
        # Even a caller claiming another tab's key is placed by its process.
        self.assertEqual(conn.resolve({'pid':os.getpid(),'hello':{'session':'b'}}),(mine,True,[]))

    def test_fallbacks_are_marked_unsure_or_refused(self):
        a = self.session(pid=1234567,key='a',path='/work')
        b = self.session(pid=1234568,key='b',provider='codex',path='/work')
        conn = self.make([a,b])
        far = {'pid':1}
        self.assertEqual(conn.resolve({**far,'hello':{'session':'b'}}),(b,True,[]))
        self.assertEqual(conn.resolve({**far,'hello':{'harness':'codex','cwd':'/work/src'}}),(b,False,[]))
        a2 = self.session(pid=1234569,key='c',provider='codex',path='/work')
        conn = self.make([a,b,a2])
        session,sure,candidates = conn.resolve({**far,'hello':{'harness':'codex','cwd':'/work'}})
        self.assertIsNone(session)
        self.assertEqual(len(candidates),2)

    def test_unknown_tab_gets_no_answer(self):
        conn = self.make([])
        conn.tools = {'whoami':connection.Tool('whoami','',lambda s,a:{'tab':s.title})}
        reply = conn.call({'pid':1},'whoami',{})
        self.assertFalse(reply['ok'])
        self.assertIn('could not tell which tab',reply['text'])

    def test_calls_are_recorded_on_the_tab(self):
        mine = self.session(pid=os.getppid())
        conn = self.make([mine])
        conn.tools = {'whoami':connection.Tool('whoami','',lambda s,a:{'tab':s.title})}
        with patch.object(connection.GLib,'idle_add'):
            reply = conn.call({'pid':os.getpid()},'whoami',{})
        self.assertEqual((reply['ok'],json.loads(reply['text'])),(True,{'tab':'claude'}))
        self.assertEqual([(c.tool,c.ok,c.sure) for c in mine.relay_calls],[('whoami',True,True)])


class Shims(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        fake = Path(self.tmp.name)
        for name in ('claude','codex'):
            (fake/name).write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$@"\n')
            (fake/name).chmod(0o755)
        config = fake/'mcp.json'
        config.write_text('{}')
        launcher = fake/'relay-mcp'
        launcher.write_text('#!/bin/sh\n')
        launcher.chmod(0o755)
        self.env = {**os.environ,'PATH':f'{SHIMS}:{fake}:{os.environ["PATH"]}',
                    'RELAY_MCP_CONFIG':str(config),'RELAY_MCP_COMMAND':str(launcher),
                    'RELAY_SOCKET':'/run/relay.sock','RELAY_SESSION':'k1'}

    def tearDown(self):
        self.tmp.cleanup()

    def args(self,*argv,env=None):
        out = subprocess.run(['bash',str(SHIMS/argv[0]),*argv[1:]],capture_output=True,text=True,
                             env=env or self.env,timeout=10)
        return out.stdout.splitlines()

    def test_claude_gets_the_server_last(self):
        config = self.env['RELAY_MCP_CONFIG']
        self.assertEqual(self.args('claude','--resume'),['--resume','--mcp-config',config])
        self.assertEqual(self.args('claude','-p','hi','--','x'),['-p','hi','--mcp-config',config,'--','x'])
        # Subcommands and missing configuration run unchanged.
        self.assertEqual(self.args('claude','mcp','list'),['mcp','list'])
        self.assertEqual(self.args('claude','x',env={**self.env,'RELAY_MCP_CONFIG':''}),['x'])

    def test_a_relay_inside_another_relay_finds_the_real_cli(self):
        # Another Relay's shims, of any version, come later on PATH: theirs and
        # these must not call each other forever.
        import shutil
        other = Path(self.tmp.name)/'other-relay'
        shutil.copytree(SHIMS,other)
        env = {**self.env,'PATH':f'{SHIMS}:{other}:{self.tmp.name}:{os.environ["PATH"]}'}
        config = self.env['RELAY_MCP_CONFIG']
        self.assertEqual(self.args('claude','--resume',env=env),['--resume','--mcp-config',config])
        self.assertIn('resume',self.args('codex','resume',env=env))

    def test_codex_gets_overrides_first(self):
        got = self.args('codex','resume','--last')
        self.assertEqual(got[-2:],['resume','--last'])
        self.assertIn(f'mcp_servers.relay.command="{self.env["RELAY_MCP_COMMAND"]}"',got)
        self.assertIn('mcp_servers.relay.env={RELAY_SOCKET="/run/relay.sock",RELAY_SESSION="k1"}',got)
        self.assertEqual(self.args('codex','login'),['login'])


if __name__=='__main__':
    unittest.main()


FAKE_MCP = r'''#!PYTHON
import json, os, sys, tomllib
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
if name == 'claude':
    path = Path(os.environ['CLAUDE_CONFIG_DIR'])/'.claude.json'
elif name == 'codex':
    path = Path(os.environ['CODEX_HOME'])/'config.toml'
else:
    path = Path(os.environ['HOME'])/'.gemini'/'config'/'mcp_config.json'
key = 'mcp_servers' if name == 'codex' else 'mcpServers'
try:
    text = path.read_text()
    data = tomllib.loads(text) if name == 'codex' else json.loads(text)
except OSError:
    data = {}
servers = data.setdefault(key, {})
if args[:2] == ['mcp', 'add']:
    rest = args[2:]
    if rest[:2] == ['--scope', 'user']:
        rest = rest[2:]
    server, _, command, *extra = rest
    servers[server] = {'command': command, 'args': extra}
elif args[:2] == ['mcp', 'remove']:
    servers.pop(args[-1], None)
path.parent.mkdir(parents=True, exist_ok=True)
if name == 'codex':
    path.write_text(''.join(f'[mcp_servers.{k}]\ncommand = "{v["command"]}"\n' for k, v in servers.items()))
else:
    path.write_text(json.dumps(data))
'''


class Harnesses(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        bin_dir = root/'bin'
        bin_dir.mkdir()
        (root/'home').mkdir()
        for name in ('claude','codex','agy'):
            (bin_dir/name).write_text(FAKE_MCP.replace('PYTHON',sys.executable))
            (bin_dir/name).chmod(0o755)
        self.env = patch.dict(os.environ,{'PATH':str(bin_dir),'HOME':str(root/'home'),
                                          'CLAUDE_CONFIG_DIR':str(root/'claude'),'CODEX_HOME':str(root/'codex')})
        self.env.start()
        self.launcher = str(root/'state'/'relay-mcp')

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def states(self,live=0):
        return {h.provider:connection.harness_status(h,self.launcher,live)[0] for h in connection.HARNESSES}

    def test_connect_all_sets_up_each_harness_once(self):
        self.assertEqual(self.states(),{'claude':'ready','codex':'ready','agy':'off'})
        results = connection.connect_all(self.launcher)
        self.assertEqual([(h.provider,ok) for h,ok,_ in results],[('claude',True),('codex',True),('agy',True)])
        self.assertTrue(all(h.registered()==self.launcher for h in connection.HARNESSES))
        self.assertEqual(self.states(live=2)['agy'],'live')
        again = connection.connect_all(self.launcher)
        self.assertEqual({m for _,_,m in again},{'Already set up'})
        removed = connection.disconnect_all(self.launcher)
        self.assertEqual(len(removed),3)
        self.assertTrue(all(h.registered() is None for h in connection.HARNESSES))

    def test_another_server_named_relay_is_left_alone(self):
        agy = connection.HARNESSES[2]
        agy.config().parent.mkdir(parents=True)
        agy.config().write_text(json.dumps({'mcpServers':{'relay':{'command':'/opt/other-relay'}}}))
        self.assertEqual(self.states()['agy'],'conflict')
        results = {h.provider:(ok,m) for h,ok,m in connection.connect_all(self.launcher)}
        self.assertFalse(results['agy'][0])
        self.assertEqual(agy.registered(),'/opt/other-relay')
        connection.disconnect_all(self.launcher)
        self.assertEqual(agy.registered(),'/opt/other-relay')

    def test_missing_harnesses_are_skipped(self):
        os.remove(Path(os.environ['PATH'])/'codex')
        self.assertEqual(self.states()['codex'],'missing')
        self.assertNotIn('codex',[h.provider for h,_,_ in connection.connect_all(self.launcher)])


class SetUpEverywhere(Shims):
    def test_shims_step_aside_once_set_up_globally(self):
        claude_dir = Path(self.tmp.name)/'claude-config'
        claude_dir.mkdir()
        (claude_dir/'.claude.json').write_text(json.dumps(
            {'mcpServers':{'relay':{'command':self.env['RELAY_MCP_COMMAND']}}}))
        codex_dir = Path(self.tmp.name)/'codex-home'
        codex_dir.mkdir()
        (codex_dir/'config.toml').write_text(f'[mcp_servers.relay]\ncommand = "{self.env["RELAY_MCP_COMMAND"]}"\n')
        env = {**self.env,'CLAUDE_CONFIG_DIR':str(claude_dir),'CODEX_HOME':str(codex_dir)}
        self.assertEqual(self.args('claude','--resume',env=env),['--resume'])
        # Codex keeps its own server entry, with Relay's longer wait and note.
        codex = self.args('codex','resume',env={**env,'RELAY_AGENT_NOTE':'In "Relay".'})
        self.assertEqual(codex,['-c','developer_instructions="In \\"Relay\\"."',
                                '-c','mcp_servers.relay.tool_timeout_sec=180','resume'])
        (codex_dir/'config.toml').write_text('developer_instructions = "mine"\n'+
                                             (codex_dir/'config.toml').read_text())
        self.assertEqual(self.args('codex','resume',env={**env,'RELAY_AGENT_NOTE':'x'}),
                         ['-c','mcp_servers.relay.tool_timeout_sec=180','resume'])


class Settings(unittest.TestCase):
    def test_saved_clamped_and_shared(self):
        from relay.prefs import Prefs
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'relay'/'settings.json'
            prefs = Prefs(path)
            heard = []
            prefs.listeners.append(heard.append)
            prefs.set('read_size',40)
            prefs.set('animate',False)
            prefs.set('animate',False)
            self.assertEqual((prefs.read_size,heard),(26,['read_size','animate']))
            self.assertEqual(Prefs(path).values,{'read_size':26,'read_family':1,'animate':False,'layouts':{}})
            path.write_text('{"read_size": "big", "read_family": 9}')
            self.assertEqual(Prefs(path).values,{'read_size':15,'read_family':2,'animate':True,'layouts':{}})


class OpenTab(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root/'sub').mkdir()
        self.opened = []
        window = NS(path=self.root,name='work',sessions=[],notice=lambda m:None)
        def new(argv,cwd,title='',select=True):
            tab = NS(window=window,argv=argv,cwd=cwd,title=title,select=select,tab_id=len(self.opened)+2,
                     draft=NS(set_text=lambda t,tab=None:setattr(self,'draft',t)),opened_by=None)
            self.opened.append(tab)
            return tab
        window.new = new
        self.session = NS(window=window,cwd=self.root,tab_id=1,title='claude',opened_tabs=[],
                          brand=NS(name='Claude Code'))
        self.conn = connection.Connection.__new__(connection.Connection)

    def tearDown(self):
        self.tmp.cleanup()

    def open(self,**args):
        with patch.object(connection,'type_at_prompt') as typed:
            result = self.conn.open_tab(self.session,args)
        return result,typed

    def test_terminal_command_is_typed_not_run_and_the_tab_is_not_selected(self):
        result,typed = self.open(kind='terminal',text='  npm test  ',folder='sub')
        tab = self.opened[0]
        self.assertEqual((tab.argv,tab.cwd,tab.select,tab.title),(None,self.root/'sub',False,'npm test'))
        typed.assert_called_once_with(tab,'npm test')
        self.assertEqual((result['sent'],result['opened']),(False,2))
        self.assertEqual(tab.opened_by,{'id':1,'tab':'claude','harness':'Claude Code'})

    def test_agent_prompt_goes_to_the_draft(self):
        with patch.object(connection.shutil,'which',return_value='/bin/codex'):
            _,typed = self.open(kind='codex',text='Review the diff\nfor bugs.',title='Review')
        self.assertEqual(self.opened[0].argv[0],'codex')
        self.assertEqual((self.draft,self.opened[0].title),('Review the diff\nfor bugs.','Review'))
        typed.assert_not_called()

    def test_refusals(self):
        for args in ({'kind':'python'},{'kind':'terminal','text':'ls\nrm -rf x'},
                     {'kind':'terminal','text':'ls\x1b[2J'},{'kind':'claude','text':'hi\x07'},
                     {'kind':'terminal','folder':'/etc'},{'kind':'terminal','folder':'../'},
                     {'kind':'terminal','folder':'missing'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.open(**args)
        self.assertEqual(self.opened,[])
        with patch.object(connection.shutil,'which',return_value=None), self.assertRaises(ValueError):
            self.open(kind='agy')

    def test_an_agent_can_only_open_a_few_tabs_at_a_time(self):
        for _ in range(connection.OPEN_LIMIT):
            self.open(kind='terminal')
        with self.assertRaises(ValueError):
            self.open(kind='terminal')
        self.assertEqual(len(self.opened),connection.OPEN_LIMIT)

    def test_open_tab_says_it_changes_things(self):
        tool = connection.Tool('open_tab','',None,connection.OPEN_SCHEMA,read_only=False)
        self.assertFalse(tool.spec()['annotations']['readOnlyHint'])


class Links(unittest.TestCase):
    """Asking before an agent first views or uses a terminal, and the user's switch."""
    def setUp(self):
        self.asked = []
        window = NS(sessions=[],name='work',path=Path('/tmp'),links_changed=lambda:None,
                    link_used=lambda l:None,relay_called=lambda s:False)
        def ask_link(agent,term,level,command,answer):
            self.asked.append((term,level,command,answer))
            return lambda: answer(None)
        window.ask_link = ask_link
        self.agent = NS(window=window,tab_id=1,title='fix sidebar',brand=NS(name='Claude Code'),state='idle',opened_by=None,
                        relay_calls=[],opened_tabs=[],cwd=Path('/tmp'))
        self.term = NS(window=window,tab_id=2,title='dev server',brand=None,pid=None,opened_by=None)
        window.sessions += [self.agent,self.term]
        self.conn = connection.Connection.__new__(connection.Connection)
        self.conn.links,self.conn.asks,self.conn.asking,self.conn.refreshing = {},[],None,[]
        self.conn.ask_timer = None
        window.can_ask = lambda: True
        window.notice = lambda m: None
        self.redrawn = []
        window.links_changed = lambda: self.redrawn.append(window)
        self.conn.app = NS(projects={'work':window})
        self.timers = []
        self.patches = [patch.object(connection.GLib,'idle_add',lambda f,*a,**k: f(*a)),
                        patch.object(connection.GLib,'timeout_add_seconds',
                                     lambda s,f: self.timers.append(f)),
                        patch.object(connection,'terminal_text',lambda t,**k:'output'),
                        patch.object(connection,'running',lambda t:'shell prompt')]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def read(self):
        got = []
        result = self.conn.read_tab(self.agent,{'id':2})
        if isinstance(result,connection.Pending):
            result.then(got.append)
        else:
            got.append(result)
        return got

    def answer(self,value):
        self.asked.pop(0)[3](value)

    def test_first_view_asks_and_then_never_again(self):
        got = self.read()
        self.assertEqual((len(self.asked),got),(1,[]))
        self.answer('view')
        self.assertEqual(got[0]['output'],'output')
        self.assertEqual(self.read()[0]['output'],'output')
        self.assertEqual(self.asked,[])

    def test_deny_is_remembered_and_the_agent_cannot_ask_again(self):
        got = self.read()
        self.answer('off')
        self.assertIsInstance(got[0],PermissionError)
        with self.assertRaises(PermissionError):
            self.read()
        self.assertEqual(self.asked,[])
        self.conn.set_level(self.agent,self.term,'view')      # The user turns it back on.
        self.assertEqual(self.read()[0]['output'],'output')

    def test_the_user_can_share_a_terminal_before_the_agent_asks(self):
        offered = self.conn.unshared(self.agent)
        self.assertEqual([(l.term,l.shared) for l in offered],[(self.term,False)])
        self.assertEqual(self.conn.list_tabs(self.agent,{})['tabs'][1]['your_access'],'not asked')
        self.conn.set_level(self.agent,self.term,'view')
        self.assertEqual(self.conn.unshared(self.agent),[])
        self.assertEqual(self.conn.list_tabs(self.agent,{})['tabs'][1]['your_access'],'view')
        self.assertEqual(self.read()[0]['output'],'output')
        self.assertEqual(self.asked,[])                        # Already shared: no question.

    def test_off_before_asking_means_it_cannot_ask(self):
        self.conn.set_level(self.agent,self.term,'off')
        with self.assertRaises(PermissionError):
            self.read()
        self.assertEqual(self.asked,[])

    def test_view_does_not_allow_typing(self):
        self.conn.set_level(self.agent,self.term,'view')
        got = []
        self.conn.send_to_tab(self.agent,{'id':2,'text':'npm run dev'}).then(got.append)
        term,level,_,_ = self.asked[0]
        self.assertEqual((term,level),(self.term,'run'))
        self.answer('view')                                    # "View only"
        self.assertIsInstance(got[0],PermissionError)
        self.assertEqual(self.conn.link(self.agent,self.term).level,'view')

    def test_turning_off_applies_to_the_next_call(self):
        self.conn.set_level(self.agent,self.term,'run')
        self.read()
        self.conn.set_level(self.agent,self.term,'off')
        with self.assertRaises(PermissionError):
            self.read()

    def test_unanswered_question_goes_away(self):
        got = self.read()
        self.timers[0]()
        self.assertIsInstance(got[0],TimeoutError)
        self.assertIsNone(self.conn.asking)
        self.assertIsNone(self.conn.link(self.agent,self.term))

    def test_targets(self):
        for tab_id in (1,99,True):
            with self.subTest(tab_id=tab_id), self.assertRaises((LookupError,ValueError)):
                self.conn.terminal(self.agent,{'id':tab_id})
        self.term.brand = NS(name='Codex')
        with self.assertRaises(ValueError):
            self.conn.terminal(self.agent,{'id':2})

    def test_send_takes_one_line(self):
        self.conn.set_level(self.agent,self.term,'run')
        for args in ({'id':2,'text':'a\nb'},{'id':2,'text':'x\x1b[A'},{'id':2,'key':'f13'},
                     {'id':2,'text':'','key':'none'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.conn.send_to_tab(self.agent,args)

    def test_a_guessed_tab_gets_no_terminals(self):
        self.conn.tools = {'read_tab':connection.Tool('read_tab','',self.conn.read_tab)}
        with patch.object(self.conn,'resolve',return_value=(self.agent,False,[])):
            reply = self.conn.call({},'read_tab',{'id':2})
        self.assertFalse(reply['ok'])
        self.assertEqual(self.asked,[])

    def test_closing_a_tab_ends_its_links_and_redraws(self):
        self.conn.set_level(self.agent,self.term,'run')
        self.redrawn.clear()
        self.term.window.sessions.remove(self.term)
        self.conn.prune()
        self.assertEqual((self.conn.links,len(self.redrawn)),({},1))

    def test_a_link_ends_when_its_agent_stops(self):
        agent = subprocess.Popen(['sleep','30'])
        try:
            start = Path(f'/proc/{agent.pid}/stat').read_text().rsplit(')',1)[1].split()[19]
            self.conn.set_level(self.agent,self.term,'run')
            self.conn.links[(1,2)].process = (agent.pid,start)
            self.conn.prune()
            self.assertEqual(len(self.conn.links),1)
        finally:
            agent.kill()
            agent.wait()
        self.conn.prune()
        self.assertEqual(self.conn.links,{})
        got = self.read()                       # A new agent in the tab asks again.
        self.assertEqual((len(self.asked),got),(1,[]))


class SetAside(Links):
    def test_a_question_set_aside_by_another_panel_comes_back(self):
        got = self.read()
        self.answer('later')                    # The user opened Settings over it.
        self.assertEqual(got,[])
        self.assertEqual(len(self.asked),1)     # Asked again, not dropped.
        self.answer('view')
        self.assertEqual(got[0]['output'],'output')

    def test_a_question_waits_while_a_panel_is_open(self):
        open_ = [True]
        self.agent.window.can_ask = lambda: not open_[0]
        retries = []
        with patch.object(connection.GLib,'timeout_add',lambda ms,f: retries.append(f)):
            got = self.read()
            self.assertEqual((self.asked,len(retries)),([],1))
            open_[0] = False
            retries.pop()()
        self.answer('view')
        self.assertEqual(got[0]['output'],'output')


SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>'


class Show(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp')
        root = Path(self.tmp.name)
        (root/'project').mkdir()
        (root/'project'/'chart.svg').write_text(SVG)
        (root/'project'/'app.py').write_text('a\nb\nc\n')
        self.shown = []
        window = NS(path=root/'project',shown=lambda s,item: self.shown.append(item) or True)
        self.session = NS(window=window,cwd=root/'project',key='k1',display_process=None)
        self.conn = connection.Connection.__new__(connection.Connection)
        self.conn.app = NS(runtime=NS(name=str(root/'runtime')))

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_kind(self):
        self.conn.show(self.session,{'message':'Look.','title':'Plan','markdown':'# Plan'})
        self.conn.show(self.session,{'message':'Look.','title':'Change','diff':'--- a\n+++ b\n'})
        reply = self.conn.show(self.session,{'message':'Look.','title':'Chart','path':'chart.svg'})
        self.conn.show(self.session,{'message':'Look.','title':'Code','path':'app.py','lines':'2-3'})
        self.assertEqual([i['kind'] for i in self.shown],['markdown','diff','path','path'])
        self.assertEqual(self.shown[2]['path'],str(self.session.cwd/'chart.svg'))
        self.assertEqual(self.shown[3]['lines'],(2,3))
        self.assertEqual((reply['shown'],reply['opened']),(True,True))

    def test_refusals(self):
        outside = Path.home()/'.relay-show-test-does-not-exist'
        for args in ({'title':'x','markdown':'a'},{'message':'Look.','title':'x'},{'message':'Look.','title':'x','markdown':'a','diff':'b'},{'message':' ','markdown':'a'},
                     {'message':'Look.','title':'x','path':'missing.txt'},{'message':'Look.','title':'x','path':str(outside)},
                     {'message':'Look.','title':'x','path':'/etc/hostname'},{'message':'Look.','title':'x','path':'app.py','lines':'a-b'},
                     {'message':'Look.','title':'x','markdown':7}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.conn.show(self.session,args)
        self.assertEqual(self.shown,[])

    def test_temporary_files_can_be_shown(self):
        with tempfile.NamedTemporaryFile('w',suffix='.svg',dir='/tmp') as f:
            f.write(SVG)
            f.flush()
            self.conn.show(self.session,{'message':'Look.','title':'Shot','path':f.name})
        self.assertEqual(self.shown[0]['path'],str(Path(f.name).resolve()))

    def test_broken_images_and_html_are_refused_with_a_reason(self):
        root = Path(self.session.cwd)
        (root/'broken.svg').write_text(SVG.replace('<rect','<text>a &le; b</text><rect'))
        (root/'page.html').write_text('<p>hi</p>')
        with self.assertRaisesRegex(ValueError,"can't draw broken.svg.*le"):
            self.conn.show(self.session,{'message':'Look.','path':'broken.svg'})
        with self.assertRaisesRegex(ValueError,'HTML'):
            self.conn.show(self.session,{'message':'Look.','path':'page.html'})
        self.assertEqual(self.shown,[])

    def test_message_title_and_type(self):
        self.conn.show(self.session,{'message':'Here is the chart you asked for.','path':'chart.svg'})
        self.conn.show(self.session,{'message':'Here.','title':'Page','path':'app.py'})
        self.assertEqual([(i['title'],i['type']) for i in self.shown],
                         [('Here is the chart you asked for.','image'),('Page','code')])
        self.assertEqual(self.conn.whoami(NS(window=NS(name='p',path=Path('/x')),title='t',tab_id=1,brand=None,key='k1'),{})
                         ['scratch_folder'],str(Path(self.tmp.name)/'runtime'/'shown'/'k1'))

    def test_the_chat_takes_what_it_showed_with_it(self):
        scratch = self.conn.scratch(self.session)
        (scratch/'chart.png').write_bytes(b'png')
        agent = subprocess.Popen(['sleep','30'])
        start = Path(f'/proc/{agent.pid}/stat').read_text().rsplit(')',1)[1].split()[19]
        ended = []
        self.session.window.display_ended = ended.append
        self.session.displays = [{'title':'x'}]
        self.session.display_process = (agent.pid,start)
        self.conn.sessions = lambda: [self.session]
        with patch.object(connection.GLib,'idle_add',lambda f,*a: f(*a)):
            self.conn.end_chats()
            self.assertEqual(len(self.session.displays),1)
            agent.kill()
            agent.wait()
            self.conn.end_chats()
        self.assertEqual((self.session.displays,list(scratch.iterdir()),ended),([],[],[self.session]))
