import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from relay.data import chats


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.project = self.home/'My project'
        self.project.mkdir()
        env = patch.dict(os.environ, CODEX_HOME=str(self.home/'.codex'),
                         CLAUDE_CONFIG_DIR=str(self.home/'.claude'))
        env.start()
        self.addCleanup(env.stop)

    def test_project_history(self):
        from re import sub
        project = self.project
        root = self.home/'.codex'
        (root/'sessions').mkdir(parents=True)
        log = root/'sessions'/'session.jsonl'
        log.write_text('{}')
        db = sqlite3.connect(root/'state_5.sqlite')
        db.execute('create table threads(id, cwd, title, archived, rollout_path, source, updated_at)')
        for folder,archived,kind in [(project,0,'cli'),(project,1,'cli'),(project,0,'subagent'),
                                     (project.parent,0,'cli')]:
            db.execute('insert into threads values(?,?,?,?,?,?,?)',
                       (str(uuid4()),str(folder),'Task',archived,str(log),kind,3000))
        db.commit()
        db.close()
        folder = self.home/'.claude/projects'/sub('[^a-zA-Z0-9]','-',str(project))
        folder.mkdir(parents=True)
        for path in (project,project.parent):
            key = str(uuid4())
            (folder/(key+'.jsonl')).write_text(json.dumps(dict(sessionId=key,cwd=str(path),type='user',
                                                            message={'content':'Test title'}))+'\n{')
        agy = self.home/'.gemini/antigravity-cli'
        agy.mkdir(parents=True)
        db = sqlite3.connect(agy/'conversation_summaries.db')
        db.execute('create table conversation_summaries(conversation_id,title,preview,last_modified_time,workspace_uris,nesting_depth)')
        for depth in (0,1):
            db.execute('insert into conversation_summaries values(?,?,?,?,?,?)',
                       (str(uuid4()),'','Preview','2020-01-01 01:02:03+00:00',json.dumps([project.as_uri()]),depth))
        db.commit()
        db.close()
        items,errors = chats.history(project,self.home)
        self.assertFalse(errors)
        self.assertEqual([c.provider for c in items],['claude','agy','codex'])
        self.assertEqual(items[0].title,'Test title')
        self.assertIn('Metadata only',chats.handoff(items[1]))
        for c in (items[0],items[2]):
            messages = [('user','build'),('assistant','! npm run build'),('user','test'),('assistant','! npm test')]
            rows = [dict(type=role,sessionId=c.id,cwd=str(project),message={'content':body})
                    if c.provider=='claude' else dict(type='response_item',payload=dict(type='message',
                       role=role,content=[dict(type='output_text',text=body)])) for role,body in messages]
            c.log.write_text('\n'.join(map(json.dumps,rows)))
            self.assertEqual(chats.recent_replies(project,c.key),[('test','! npm test'),('build','! npm run build')])
            self.assertEqual(chats.recent_replies(project,(c.provider,str(uuid4()))),[])
        for c,flag in zip(items,['--resume','--conversation','resume']):
            self.assertEqual(chats.command(c.provider,c)[:3],[c.provider,flag,c.id])
            self.assertIn(chats.prompt(log),chats.command(c.provider,c,log)[-1])

    def test_no_tools_or_instructions_in_handoff(self):
        data = [{'type':'response_item','payload':dict(type='message',role=role,
                 content=[dict(type='input_text',text=text)])} for role,text in
                [('developer','secret'),('user','<environment_context>secret'),('user','hello'),
                 ('assistant','world')]]
        data.append(dict(type='response_item',payload=dict(type='function_call_output',output='secret')))
        f = self.home/'log'
        f.write_text('\n'.join(json.dumps(r) for r in data))
        chat = chats.Chat('codex',str(uuid4()),self.project,'task',3000,f)
        text = chats.handoff(chat)
        self.assertIn('hello',text)
        self.assertIn('world',text)
        self.assertNotIn('secret',text)
        note = chats.document(self.home,text)
        self.assertEqual(note.stat().st_mode & 0o777,0o600)
        self.assertNotIn('hello',str(chats.command('claude',note=note)))
        self.assertIsNone(chats.message(dict(type='user',message={'content':[{'type':'tool_result','text':'secret'}]})))
        self.assertEqual(chats.message(dict(type='assistant',message={'content':[{'type':'text','text':'OK'}]})),('assistant','OK'))

if __name__=='__main__':
    unittest.main()
