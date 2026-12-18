"""Answerable messages. These are chat replies, never terminal menu actions."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import unicodedata
import time

from relay.data import chats


@dataclass(frozen=True)
class Request:
    thread: str
    id: str
    questions: tuple


def safe(text):
    return (isinstance(text,str) and 0<len(text.strip())<=2000 and
            not any(unicodedata.category(c) in ('Cc','Cf','Cs','Zl','Zp') for c in text))


def question_event(record,thread,previous):
    """Only a structured event in the identified thread can open an async request."""
    if not isinstance(record,dict) or record.get('type')!='event_msg':
        return previous
    data = record.get('payload')
    if not isinstance(data,dict) or data.get('thread_id',thread)!=thread:
        return previous
    if data.get('type') in ('user_message','turn_aborted','task_started'):
        return None
    item = data.get('item')
    if data.get('type')!='item_completed' or not isinstance(item,dict):
        return previous
    if item.get('type')=='UserMessage':
        return None
    if item.get('type')!='AgentMessage' or item.get('delivery')!='async':
        return previous
    batch = item.get('questions')
    if not isinstance(batch,list) or not 1<=len(batch)<=12 or not safe(item.get('id')):
        return previous
    questions = []
    for q in batch:
        if not isinstance(q,dict) or not safe(q.get('title')):
            return previous
        options = q.get('options') or []
        if not isinstance(options,list) or len(options)>20 or not all(map(safe,options)):
            return previous
        questions.append((q['title'],tuple(options)))
    return Request(thread,item['id'],tuple(questions))


class CodexEvents:
    """Follow appended records in the live Codex thread. Never guess by recency."""
    def __init__(self):
        self.since = int(time.time())
        self.thread = self.path = self.pending = self.turn = None
        self.offset = 0

    def read(self,pid,project):
        key = chats.live_key(pid)
        thread = key[1] if key and key[0]=='codex' else None
        if thread!=self.thread:
            self.thread = thread
            self.path = self.pending = self.turn = None
            self.offset = 0
        if not thread:
            return None
        if not self.path:
            root = Path(os.getenv('CODEX_HOME',Path.home()/'.codex'))
            self.path = next((c.log for c in chats.codex(project,root) if c.id==thread),None)
            if not self.path:
                return None
        with self.path.open('rb') as f:
            size = os.fstat(f.fileno()).st_size
            if size<self.offset or size-self.offset>512_000:
                self.pending = self.turn = None
                self.offset = max(0,size-512_000)
                if self.offset:
                    f.seek(self.offset-1)
                    if f.read(1)!=b'\n':
                        f.readline(512_000)
                        self.offset = f.tell()
            f.seek(self.offset)
            for line in f.read(512_000).splitlines(keepends=True):
                if not line.endswith(b'\n'):
                    break
                self.offset += len(line)
                if b'"event_msg"' not in line:
                    continue
                try:
                    record = json.loads(line)
                    self.pending = question_event(record,thread,self.pending)
                    data = record.get('payload') if isinstance(record,dict) else None
                    if not isinstance(data,dict) or data.get('thread_id',thread)!=thread:
                        continue
                    kind = data.get('type')
                    if kind=='task_started':
                        # A resumed log may end in an interrupted, older turn.
                        started = data.get('started_at')
                        self.turn = data.get('turn_id') if isinstance(started,(int,float)) and started>=self.since else None
                    elif kind in ('task_complete','turn_aborted') and data.get('turn_id',self.turn)==self.turn:
                        self.turn = None
                except (ValueError,RecursionError):
                    continue
        return self.pending


_LIST = re.compile(r'^([-*•]|[1-9][.)]|[A-H][.)])\s+(.+)$')


def reply_choices(text):
    """A short, contiguous list at the very end of a question in a reply."""
    if '?' not in text or text.count('```')%2 or text.count('~~~')%2:
        return None
    rows = [line.strip() for line in text.rstrip().splitlines()[-12:] if line.strip()]
    choices = []
    while rows and (match:=_LIST.fullmatch(rows[-1])):
        choices.insert(0,match.groups())
        rows.pop()
    if not rows or not 2<=len(choices)<=8:
        return None
    title = rows[-1].strip('*')
    if not title.endswith('?') or title.startswith(('›','❯','>')) or not safe(title):
        return None
    marker = choices[0][0]
    for i,(prefix,value) in enumerate(choices):
        expected = marker if len(marker)==1 else chr(ord(marker[0])+i)+marker[1]
        if prefix!=expected or marker[0] not in '-*•1A' or not safe(value) or len(value)>240:
            return None
    return Request('','',((title,tuple(value for _,value in choices)),))
