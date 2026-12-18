"""Handoffs: the lines of work chats carry, kept as a typed ledger so another
chat, in any harness, can pick one up now or months later.

A track belongs to the chat carrying it; parallel chats carry their own.
It's loose when its chat is gone, stuck at a usage limit or wrapped up,
with tasks or questions open: only then do other chats offer it.

The ledger keeps knowledge, not just changes: what the user asked, decisions
with their why and what was rejected, findings, ideas ruled out, tasks and
open questions. Agents send only what's new and refer to entries by number,
so nothing is rewritten and nothing drifts. Nothing is ever deleted: entries
close (done, superseded, answered, dropped) and stay as the project's history.
What an agent reads is a view Relay builds without a model: open and current
entries first, newest first, within a fixed budget, with the rest one call
away. Facts come from git and transcripts, never from a model.
"""
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time

from relay.data import chats

KINDS = ('ask','decision','finding','ruled_out','task','question')
TITLES = {'ask':'The user asked','decision':'Decisions','task':'Open tasks','question':'Open questions',
          'finding':'Findings','ruled_out':'Ruled out'}
# Open entries a track may hold of each kind. Past this, the agent must close
# or merge some first, so the view stays honest instead of growing.
CAPS = {'ask':10,'decision':24,'task':15,'question':8,'finding':40,'ruled_out':40}
BUDGET = 3200           # characters an agent reads by default: about 800 tokens
CLOSED = {'task':('done','dropped'),'question':('answered','dropped'),'decision':('superseded','dropped'),
          'ask':('dropped',),'finding':('superseded','dropped'),'ruled_out':('dropped',)}

# A CLI that has stopped at a limit, not one warning that it's close.
STOPPED = re.compile(r'(?:usage|rate|session|weekly|daily|\d+[- ]?h(?:our)?)?\s*limits?\s+(?:reached|hit|exceeded)'
                     r'|(?:hit|reached|exceeded|used up)\s+(?:your|the)\s+(?:[\w-]+\s+){0,2}limit'
                     r'|quota\s+(?:exceeded|exhausted|reached)|exhausted\s+(?:your\s+)?(?:\w+\s+)?(?:quota|capacity)'
                     r'|out of (?:usage|credits|tokens)',re.I)
# One warning that it's close: time to hand off while the agent still can.
NEAR = re.compile(r'approaching\s+(?:your\s+|the\s+)?(?:[\w-]+\s+){0,2}limit'
                  r'|(?:usage|rate|weekly|5-hour|session)\s+limit\s+(?:almost|nearly)\s+(?:reached|used)'
                  r'|\b(?:[0-9]|10)%\s+(?:of\s+(?:your\s+)?(?:[\w-]+\s+)?(?:usage|limit|quota)\s+)?(?:left|remaining)\b'
                  r'(?!.*context)',re.I)


def _bottom(screen):
    return [r.strip(' │┃|╰╯╭╮─') for r in (screen or '').rstrip().splitlines()[-16:]]


def stopped_at_limit(screen):
    """The limit line a CLI stopped at, if one shows near the bottom of its screen."""
    for row in reversed(_bottom(screen)):
        if row and STOPPED.search(row):
            return ' '.join(row.split())[:160]
    return None


def near_limit(screen):
    """A warning that the CLI's usage limit is close."""
    for row in reversed(_bottom(screen)):
        if row and not re.search(r'(?i)context|compact',row) and NEAR.search(row):
            return ' '.join(row.split())[:160]
    return None


def ago(at,short=False):
    seconds = max(0,int(time.time()-at))
    for size,unit in ((86400,'d'),(3600,'h'),(60,'m')):
        if seconds>=size:
            return f'{seconds//size}{unit}' if short else f'{seconds//size}{unit} ago'
    return 'now' if short else 'just now'


def day(at):
    return datetime.fromtimestamp(at).strftime('%b %-d')


@dataclass
class Entry:
    num: int
    kind: str
    text: str
    why: str = ''
    rejected: str = ''
    detail: str = ''
    state: str = 'open'
    at: float = 0
    harness: str = ''
    chat_title: str = ''
    commit: str = ''
    closed_at: float = 0
    closed_by: int = 0
    key: bool = False       # pinned by its writer: always in view
    files: tuple = ()       # what it's about, so Relay can tell when it may be out of date
    chat: str = ''
    hashes: dict = field(default_factory=dict)  # those files' contents when it was written

    @property
    def open(self):
        return self.state=='open'


@dataclass
class Span:
    harness: str
    chat: str
    chat_title: str
    started: float
    last: float


@dataclass
class Track:
    id: int
    project: Path
    title: str
    harness: str
    chat: str               # 'provider:id' when known
    chat_title: str
    tab: str                # the carrier's Relay tab key
    process: str            # 'pid:start' while the carrier runs
    started: float
    updated: float
    start_commit: str
    stuck: str
    released: float
    settled: float
    settled_why: str
    entries: list = field(default_factory=list)
    spans: list = field(default_factory=list)
    status: Entry = None
    next: Entry = None

    def live(self,kind=None):
        return [e for e in self.entries if e.open and (kind is None or e.kind==kind)]

    @property
    def left(self):
        """What's still to do: open tasks and questions."""
        return [e.text for e in self.entries if e.open and e.kind in ('task','question')]

    def carried_by(self,carrier):
        return bool(carrier) and (self.tab==carrier.get('tab') or
                                  bool(self.chat) and self.chat==carrier.get('chat'))

    def why_loose(self,alive):
        """Why no chat is carrying this work, or None if one is, or it's finished."""
        if self.settled:
            return None
        if self.stuck:
            return f'{self.harness} stopped at a limit'
        if not self.left:
            return None
        if self.released:
            return f'{self.harness} wrapped up'
        if not alive(self.process):
            return f'{self.harness}\'s chat ended'
        return None


class Tracks:
    def __init__(self,path):
        self.path = path
        self.version = 0        # bumps on every write, so views know to redraw
        with closing(self.connect()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS tracks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, project TEXT, title TEXT,
                    harness TEXT, chat TEXT, chat_title TEXT, tab TEXT, process TEXT,
                    started REAL, updated REAL, start_commit TEXT, stuck TEXT,
                    released REAL, settled REAL, settled_why TEXT);
                CREATE TABLE IF NOT EXISTS track_entries (
                    track INTEGER, num INTEGER, kind TEXT, text TEXT, why TEXT, rejected TEXT,
                    detail TEXT, state TEXT, at REAL, harness TEXT, chat TEXT, chat_title TEXT,
                    commit_at TEXT, closed_at REAL, closed_by INTEGER, key INTEGER, files TEXT,
                    PRIMARY KEY(track,num));
                CREATE TABLE IF NOT EXISTS track_spans (
                    track INTEGER, harness TEXT, chat TEXT, chat_title TEXT, tab TEXT,
                    started REAL, last REAL);
                CREATE TABLE IF NOT EXISTS track_dismissed (
                    track INTEGER, who TEXT, PRIMARY KEY(track,who));
            ''')
            self.migrate(db)

    def migrate(self,db):
        """Notes from Relay 0.25's first build become ledger entries."""
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='track_notes'").fetchone():
            return
        for track,at,harness,kind,commit,body in db.execute(
                'SELECT track,at,harness,kind,commit_at,body FROM track_notes ORDER BY at').fetchall():
            try:
                body = json.loads(body or '{}')
            except ValueError:
                continue
            if kind!='note':
                continue
            items = [('status',body.get('where')),('next',body.get('next')),('finding',body.get('what'))]
            items += [('task',x) for x in body.get('left') or []]
            items += [('finding',x) for x in body.get('confirmed') or []]
            items += [('question','Unverified: '+x) for x in body.get('unverified') or []]
            for k,text in items:
                if text:
                    self.add(db,track,{'kind':k,'text':text},
                             {'harness':harness or '','chat':'','title':''},commit or '',at)
        db.execute('DROP TABLE track_notes')

    def connect(self):
        return sqlite3.connect(self.path,timeout=4)

    def changed(self):
        self.version += 1

    # Reading

    def all(self,project,settled=False):
        with closing(self.connect()) as db:
            rows = db.execute('SELECT * FROM tracks WHERE project=?'+('' if settled else ' AND settled IS NULL')
                              +' ORDER BY updated DESC,id DESC',(str(project),)).fetchall()
            return [self.load(db,r) for r in rows]

    def load(self,db,r):
        t = Track(r[0],Path(r[1]),r[2] or '',r[3] or '',r[4] or '',r[5] or '',r[6] or '',r[7] or '',
                  r[8] or 0,r[9] or 0,r[10] or '',r[11] or '',r[12] or 0,r[13] or 0,r[14] or '')
        for row in db.execute('''SELECT num,kind,text,why,rejected,detail,state,at,harness,chat_title,
                                 commit_at,closed_at,closed_by,key,files,chat FROM track_entries WHERE track=?
                                 ORDER BY num''',(t.id,)):
            e = Entry(*[v if v is not None else d for v,d in
                        zip(row,(0,'','','','','','open',0,'','','',0,0,0,'[]',''))])
            e.key = bool(e.key)
            try:
                cited = json.loads(e.files or '[]')[:8]
                e.files = tuple(str(f[0] if isinstance(f,list) else f) for f in cited)
                e.hashes = {str(f[0]):str(f[1]) for f in cited if isinstance(f,list) and len(f)==2}
            except (ValueError,TypeError,IndexError):
                e.files = ()
            if e.kind in ('status','next'):
                if e.open:
                    setattr(t,e.kind,e)
                continue
            t.entries.append(e)
        t.spans = [Span(*row) for row in db.execute(
            'SELECT harness,chat,chat_title,started,last FROM track_spans WHERE track=? ORDER BY started',(t.id,))]
        return t

    def get(self,project,track_id):
        with closing(self.connect()) as db:
            row = db.execute('SELECT * FROM tracks WHERE id=? AND project=?',(track_id,str(project))).fetchone()
            return self.load(db,row) if row else None

    def past(self,project,limit=5):
        """Finished or settled tracks, newest first: the project's history."""
        done = [t for t in self.all(project,settled=True) if t.settled or not t.left and not t.stuck]
        return done[:limit]

    def search(self,project,words,limit=15):
        """Entries anywhere in the project, open or closed, that hold every
        word: the cheap stand-in for asking a model what's relevant."""
        words = [w.lower() for w in re.findall(r'[\w.-]{2,}',words or '')][:6]
        if not words:
            return []
        found = []
        for t in self.all(project,settled=True):
            for e in t.entries:
                hay = ' '.join((e.text,e.why,e.rejected,e.detail,' '.join(e.files))).lower()
                if all(w in hay for w in words):
                    found.append((t,e))
        found.sort(key=lambda te: -te[1].at)
        return found[:limit]

    def dismissed(self,who):
        with closing(self.connect()) as db:
            return {r[0] for r in db.execute('SELECT track FROM track_dismissed WHERE who=?',(who,))}

    def handoffs(self,project,me,alive):
        """Prefer this chat's work, then the newest available handoff.
        Alternatives stay in recency order, including hidden and parallel work."""
        hidden = self.dismissed(me.get('chat') or me['tab'])
        rows = []
        for t in self.all(project):
            if t.carried_by(me):
                rows.append((t,'mine',''))
            elif why := t.why_loose(alive):
                rows.append((t,'dismissed' if t.id in hidden else 'loose',why))
            elif t.left:
                rows.append((t,'other',''))
        for role in ('mine','loose'):
            for i,(_,kind,_) in enumerate(rows):
                if role==kind:
                    return rows.pop(i),rows
        return None,rows

    def for_carrier(self,project,carrier):
        return next((t for t in self.all(project) if t.carried_by(carrier)),None)

    def for_chat(self,project,chat):
        """The newest track a chat ('provider:id') carried, if any."""
        with closing(self.connect()) as db:
            row = db.execute('''SELECT * FROM tracks WHERE project=? AND (chat=? OR id IN
                                (SELECT track FROM track_spans WHERE chat=?)) ORDER BY updated DESC LIMIT 1''',
                             (str(project),chat,chat)).fetchone()
            return self.load(db,row) if row else None

    def adopt(self,project,tab,chat):
        """A chat's ID became known after its track began: record it, so the
        chat finds its own track again when it's resumed in another tab."""
        if not (tab and chat):
            return
        with closing(self.connect()) as db, db:
            cur = db.execute('''UPDATE tracks SET chat=? WHERE project=? AND tab=? AND (chat IS NULL OR chat='')''',
                             (chat,str(project),tab))
            db.execute('''UPDATE track_spans SET chat=? WHERE tab=? AND (chat IS NULL OR chat='')''',(chat,tab))
        if cur.rowcount:
            self.changed()

    # Writing

    def carry(self,db,track_id,carrier,now=None):
        now = now or time.time()
        db.execute('''UPDATE tracks SET harness=?,chat=?,chat_title=?,tab=?,process=? WHERE id=?''',
                   (carrier['harness'],carrier.get('chat') or '',carrier.get('title') or '',
                    carrier['tab'],carrier.get('process') or '',track_id))
        last = db.execute('SELECT rowid,tab,chat FROM track_spans WHERE track=? ORDER BY started DESC LIMIT 1',
                          (track_id,)).fetchone()
        if last and (last[1]==carrier['tab'] or last[2] and last[2]==carrier.get('chat')):
            db.execute('UPDATE track_spans SET last=?,chat_title=? WHERE rowid=?',
                       (now,carrier.get('title') or '',last[0]))
        else:
            db.execute('INSERT INTO track_spans VALUES (?,?,?,?,?,?,?)',
                       (track_id,carrier['harness'],carrier.get('chat') or '',carrier.get('title') or '',
                        carrier['tab'],now,now))

    def start(self,db,project,carrier,title,commit):
        now = time.time()
        cur = db.execute('''INSERT INTO tracks (project,title,harness,chat,chat_title,tab,process,started,
                            updated,start_commit) VALUES (?,?,?,?,?,?,?,?,?,?)''',
                         (str(project),title,carrier['harness'],carrier.get('chat') or '',
                          carrier.get('title') or '',carrier['tab'],carrier.get('process') or '',now,now,commit))
        self.carry(db,cur.lastrowid,carrier,now)
        return cur.lastrowid

    def add(self,db,track_id,item,carrier,commit,at=None,project=None):
        num = (db.execute('SELECT MAX(num) FROM track_entries WHERE track=?',(track_id,)).fetchone()[0] or 0)+1
        files = [str(f).strip() for f in item.get('files') or () if str(f).strip()][:8]
        if project is not None:
            files = [[f,file_hash(project,f)] for f in files]
        db.execute('''INSERT INTO track_entries (track,num,kind,text,why,rejected,detail,state,at,harness,chat,
                      chat_title,commit_at,key,files) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                   (track_id,num,item['kind'],item['text'].strip(),(item.get('why') or '').strip(),
                    (item.get('rejected') or '').strip(),(item.get('detail') or '').strip(),'open',
                    at or time.time(),carrier.get('harness') or '',carrier.get('chat') or '',
                    carrier.get('title') or '',commit,1 if item.get('key') else 0,json.dumps(files)))
        return num

    def close(self,db,track_id,num,state,by=None):
        db.execute('''UPDATE track_entries SET state=?,closed_at=?,closed_by=? WHERE track=? AND num=?
                      AND state='open' ''',(state,time.time(),by,track_id,num))

    def write(self,project,carrier,delta,commit='',handing_off=False):
        """Apply what's new from the carrier: entries added, closed or
        superseded, and a new status or next step. Returns (track id, what
        changed). Raises ValueError, changing nothing, if it doesn't fit."""
        now = time.time()
        title = (delta.get('title') or '').strip()
        changed = []
        with closing(self.connect()) as db, db:
            track = self.for_carrier(project,carrier)
            if track is None:
                track_id = self.start(db,project,carrier,title or carrier.get('title') or 'Untitled work',commit)
                track = self.load(db,db.execute('SELECT * FROM tracks WHERE id=?',(track_id,)).fetchone())
            else:
                track_id = track.id
                self.carry(db,track_id,carrier,now)
                if title:
                    db.execute('UPDATE tracks SET title=? WHERE id=?',(title,track_id))
            known = {e.num:e for e in track.entries}
            for key in ('status','next'):
                text = (delta.get(key) or '').strip()
                current = getattr(track,key)
                if text and not (current and current.text==text):
                    if current:
                        self.close(db,track_id,current.num,'superseded')
                    self.add(db,track_id,{'kind':key,'text':text},carrier,commit,now)
                    changed.append(key)
            for num in delta.get('done') or []:
                e = known.get(num)
                if e is None or e.kind!='task':
                    raise ValueError(f'#{num} is not a task in this handoff; done takes task numbers.')
                if e.open:
                    self.close(db,track_id,num,'done')
                    changed.append(f'done #{num}')
            for num in delta.get('drop') or []:
                e = known.get(num)
                if e is None:
                    raise ValueError(f'There is no #{num} in this handoff.')
                if e.open:
                    self.close(db,track_id,num,'dropped')
                    changed.append(f'dropped #{num}')
            live = {(e.kind,' '.join(e.text.lower().split())) for e in track.live()}
            for item in delta.get('add') or []:
                kind,text = item.get('kind'),(item.get('text') or '').strip()
                if kind not in KINDS or not text:
                    raise ValueError(f'Each entry needs a kind ({", ".join(KINDS)}) and text.')
                if (kind,' '.join(text.lower().split())) in live:
                    continue        # already there: never write the same thing twice
                old = known.get(item.get('replaces')) if item.get('replaces') else None
                if item.get('replaces') and old is None:
                    raise ValueError(f'There is no #{item["replaces"]} to replace.')
                num = self.add(db,track_id,item,carrier,commit,now,project)
                changed.append(f'+#{num} {kind}')
                if old is not None and old.open:
                    self.close(db,track_id,old.num,'answered' if old.kind=='question' else
                               'done' if old.kind=='task' else 'superseded',num)
                    changed.append(f'#{old.num} {"answered" if old.kind=="question" else "replaced"} by #{num}')
            counts = dict(db.execute('''SELECT kind,COUNT(*) FROM track_entries WHERE track=? AND state='open'
                                        GROUP BY kind''',(track_id,)).fetchall())
            for kind,cap in CAPS.items():
                if counts.get(kind,0)>cap:
                    nums = [r[0] for r in db.execute('''SELECT num FROM track_entries WHERE track=? AND kind=?
                                                        AND state='open' ORDER BY num''',(track_id,kind))]
                    raise ValueError(f'That would leave {counts[kind]} open {kind} entries; the most is {cap}. '
                                     f'Close or merge some of #{", #".join(map(str,nums))} with done, drop or '
                                     'replaces, then send this again.')
            db.execute('UPDATE tracks SET updated=?,stuck=NULL,released=?,settled=NULL WHERE id=?',
                       (now,now if handing_off else None,track_id))
        self.changed()
        return track_id,changed

    def stuck(self,project,carrier,line,commit=''):
        """A chat stopped at a usage limit: its work is loose, ledger or not."""
        with closing(self.connect()) as db, db:
            track = self.for_carrier(project,carrier)
            if track is None:
                track_id = self.start(db,project,carrier,carrier.get('title') or 'Untitled work',commit)
            elif track.stuck==line:
                return track.id
            else:
                track_id = track.id
            db.execute('UPDATE tracks SET stuck=?,updated=?,settled=NULL WHERE id=?',(line,time.time(),track_id))
        self.changed()
        return track_id

    def unstuck(self,project,carrier):
        """Working again after its limit reset."""
        track = self.for_carrier(project,carrier)
        if track is None or not track.stuck:
            return
        with closing(self.connect()) as db, db:
            db.execute('UPDATE tracks SET stuck=NULL WHERE id=?',(track.id,))
        self.changed()

    def take(self,project,track_id,carrier):
        """Another chat picks the work up and carries it from now on."""
        with closing(self.connect()) as db, db:
            mine = self.for_carrier(project,carrier)
            if mine is not None and mine.id!=track_id and not mine.entries:
                # A limit-only track this chat had: it now carries the one it took.
                db.execute('DELETE FROM tracks WHERE id=?',(mine.id,))
                db.execute('DELETE FROM track_spans WHERE track=?',(mine.id,))
            self.carry(db,track_id,carrier)
            db.execute('UPDATE tracks SET stuck=NULL,released=NULL,settled=NULL,updated=? WHERE id=?',
                       (time.time(),track_id))
        self.changed()

    def settle(self,track_id,why):
        with closing(self.connect()) as db, db:
            db.execute('UPDATE tracks SET settled=?,settled_why=? WHERE id=?',(time.time(),why,track_id))
        self.changed()

    def dismiss(self,track_id,who):
        with closing(self.connect()) as db, db:
            db.execute('INSERT OR IGNORE INTO track_dismissed VALUES (?,?)',(track_id,who))
        self.changed()


# Facts: what Relay can check itself.

def git(project,*args,timeout=2):
    try:
        out = subprocess.run(['git','-C',str(project),*args],capture_output=True,text=True,timeout=timeout,
                             env={**os.environ,'GIT_OPTIONAL_LOCKS':'0'})
    except (OSError,subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode==0 else None


def snapshot(project):
    """(commit, uncommitted files) right now, or ('', 0) outside git."""
    commit = (git(project,'rev-parse','--short','HEAD') or '').strip()
    status = git(project,'status','--porcelain')
    return commit,len([l for l in (status or '').splitlines() if l.strip()])


def claude_commands(project,chat_id,since,limit=12):
    """Commands a Claude Code chat ran since a time, from its transcript."""
    root = Path(os.getenv('CLAUDE_CONFIG_DIR',Path.home()/'.claude'))
    log = root/'projects'/re.sub('[^a-zA-Z0-9]','-',str(project))/f'{chat_id}.jsonl'
    if not log.is_file() or log.is_symlink():
        return []
    found = []
    for r in chats.records(log,True,4_000_000):
        try:
            at = datetime.fromisoformat(str(r.get('timestamp','')).replace('Z','+00:00')).timestamp()
        except ValueError:
            continue
        if at<since:
            continue
        content = (r.get('message') or {}).get('content')
        for block in content if isinstance(content,list) else ():
            if isinstance(block,dict) and block.get('type')=='tool_use' and block.get('name')=='Bash':
                command = str((block.get('input') or {}).get('command') or '').strip().splitlines()
                if command:
                    found.append(command[0][:120]+(' …' if len(command)>1 else ''))
    return found[-limit:]


def git_line(track):
    """One line of git facts: a pointer, not a dump. The agent can run git for more."""
    commit,dirty = snapshot(track.project)
    if not commit:
        return ''
    parts = [f'now at {commit}, {dirty} uncommitted']
    if track.start_commit and track.start_commit!=commit:
        count = (git(track.project,'rev-list','--count',f'{track.start_commit}..HEAD') or '').strip()
        files = git(track.project,'diff','--name-only',track.start_commit)
        parts.append(f'{count or "?"} commits and {len((files or "").split())} files changed since this work '
                     f'started at {track.start_commit} (git log {track.start_commit}..HEAD)')
    return 'Git: '+'; '.join(parts)+'.'


# Views: what an agent reads, and what the user can explore.

def clip(text,size):
    text = ' '.join(text.split())
    return text if len(text)<=size else text[:size-1].rstrip()+'…'


def line(e,many,full=False,changed=None):
    """One entry as a line: its number, its words, and when. Ideas ruled out
    read shortest: what and why is enough to not propose them again."""
    size,why,nay = (10000,10000,10000) if full else (120,100,0) if e.kind=='ruled_out' else (200,160,120)
    text = clip(e.text,size)
    if e.why:
        text += f' Why: {clip(e.why,why)}'
    if e.rejected and nay:
        text += f' Not: {clip(e.rejected,nay)}'
    who = f'{e.harness} ' if many and e.harness else ''
    marks = []
    if e.key and not full:
        marks.append('key')
    if changed:
        marks.append(f'may be out of date: {", ".join(changed[:3])} changed since')
    if e.detail and not full:
        marks.append('+detail')
    return f'- #{e.num} {text} ({who}{ago(e.at,True)})'+(f' [{"; ".join(marks)}]' if marks else '')


def file_hash(project,path):
    """A cited file's contents, to tell later whether it changed: '' if absent."""
    try:
        target = (Path(project)/path).resolve()
        if Path(project).resolve() not in target.parents or not target.is_file():
            return ''
        return hashlib.sha1(target.read_bytes()).hexdigest()[:16]
    except OSError:
        return ''


def staleness(project,entries):
    """Files each entry cites that changed since it was written: Copilot's
    trick of checking a memory against the code before trusting it. Compared
    by contents, so uncommitted work at the time doesn't count as a change."""
    since = {}
    found = {}
    for e in entries:
        if e.hashes:
            hit = [f for f,h in e.hashes.items() if file_hash(project,f)!=h]
            if hit:
                found[e.num] = hit
            continue
        if not (e.files and e.commit):
            continue
        if e.commit not in since:
            out = git(project,'diff','--name-only',e.commit)
            since[e.commit] = set((out or '').split()) if out is not None else set()
        hit = [f for f in e.files if any(c==f or c.startswith(f.rstrip('/')+'/') for c in since[e.commit])]
        if hit:
            found[e.num] = hit
    return found


def spans_line(track):
    if not track.spans:
        return ''
    parts = []
    for s in track.spans[-4:]:
        name = f'{s.harness} "{clip(s.chat_title,30)}"' if s.chat_title else s.harness
        parts.append(f'{name} {day(s.started)}'+(f'–{day(s.last)}' if day(s.last)!=day(s.started) else ''))
    more = f'{len(track.spans)-4} earlier, then ' if len(track.spans)>4 else ''
    return 'Chats: '+more+' → '.join(parts)


def state_line(track,alive):
    why = track.why_loose(alive)
    if track.settled:
        return f'Settled: {track.settled_why}'
    if why:
        return f'Loose: {why}'
    if not track.left:
        return 'Finished: nothing open'
    return f'Open: {track.harness} is carrying it'


ORDER = ('ask','task','question','decision','finding','ruled_out')


def view(track,alive,budget=BUDGET,kind=None,tools=True):
    """What an agent reads: open entries, pinned ones first and then newest
    first within each kind, until the budget is spent. What doesn't fit is
    counted and one call away; closed entries are counted as history.
    Without tools, for an agent not connected to Relay, it names no calls."""
    many = len({e.harness for e in track.entries if e.harness})>1
    head = [f'# Handoff · {track.title}',
            f'Track {track.id} · {state_line(track,alive)} · started {ago(track.started)}']
    if track.status and not kind:
        head.append(f'**Status** ({ago(track.status.at,True)}): {clip(track.status.text,400)}')
    if track.next and not kind:
        head.append(f'**Next:** {clip(track.next.text,240)}')
    used = sum(len(x)+2 for x in head)
    kinds = (kind,) if kind else ORDER
    stale = staleness(track.project,[e for e in track.live() if e.kind in kinds])
    shown,hidden = {k:[] for k in kinds},{}
    for k in kinds:
        for e in sorted(track.live(k),key=lambda e: (not e.key,-e.at)):
            text = line(e,many,changed=stale.get(e.num))
            # Pinned entries, and the newest of each kind, show even a little past the budget.
            if used+len(text)+1>budget and not ((e.key or not shown[k]) and used<budget*1.25):
                hidden[k] = hidden.get(k,0)+1
                continue
            used += len(text)+1
            shown[k].append((e.num,text))
    out = list(head)
    for k in kinds:
        rows = [text for _n,text in sorted(shown[k])]
        if rows or hidden.get(k):
            more = ([f'- +{hidden[k]} more: read_handoff with track {track.id} and kind {k}' if tools
                     else f'- +{hidden[k]} more, not shown'] if hidden.get(k) else [])
            out.append(f'## {TITLES[k]}\n'+'\n'.join(rows+more))
    if not kind:
        closed = {}
        for e in track.entries:
            if not e.open:
                closed[(e.kind,e.state)] = closed.get((e.kind,e.state),0)+1
        if closed:
            words = ', '.join(f'{n} {k.replace("_"," ")} {s}' for (k,s),n in sorted(closed.items()))
            out.append(f'History: {words}.'+(' read_handoff with history true for all of it, entry N for one '
                       'in full, or search for words across the project.' if tools else ''))
        for extra in (git_line(track),spans_line(track)):
            if extra:
                out.append(extra)
    return '\n\n'.join(out)+'\n'


def entry_text(track,num):
    """One entry in full, with its detail and where it came from."""
    e = next((e for e in track.entries if e.num==num),None)
    if e is None:
        raise ValueError(f'There is no #{num} in handoff {track.id}.')
    when = datetime.fromtimestamp(e.at).strftime('%Y-%m-%d %H:%M')
    out = [line(e,False,full=True),
           f'{e.kind.replace("_"," ")} · {e.state} · from {e.harness or "an agent"}'
           + (f' in "{e.chat_title}"' if e.chat_title else '')+f' · {when}'+(f' · at {e.commit}' if e.commit else '')]
    if e.files:
        out.append('About: '+', '.join(e.files))
    if e.closed_by:
        out.append(f'Replaced by #{e.closed_by}.')
    if e.detail:
        out.append(e.detail)
    return '\n\n'.join(out)


def entries_md(track,kinds=ORDER,many=True):
    out = []
    for k in kinds:
        rows = []
        for e in (e for e in track.entries if e.kind==k):
            mark = '' if e.open else f' — {e.state}'+(f' by #{e.closed_by}' if e.closed_by else '')
            rows.append(line(e,many)+mark)
        if rows:
            out.append(f'### {HISTORY_TITLES[k]}\n'+'\n'.join(rows))
    return out


HISTORY_TITLES = {**TITLES,'task':'Tasks','question':'Questions'}


def history(track,alive,kind=None,level='#'):
    """Everything, open and closed, grouped by kind with where each came
    from: the audit history, for the user to explore and for agents on request."""
    out = [f'{level} {track.title}',f'Track {track.id} · {state_line(track,alive)} · started '
           f'{day(track.started)}'+(f' at {track.start_commit}' if track.start_commit else '')]
    if spans_line(track):
        out.append(spans_line(track))
    if track.status:
        out.append(f'**Status:** {track.status.text}')
    if track.next:
        out.append(f'**Next:** {track.next.text}')
    # Name who wrote each entry only when more than one harness did.
    out += entries_md(track,(kind,) if kind else ORDER,len({e.harness for e in track.entries if e.harness})>1)
    if level=='#':
        found = git_line(track)
        if found:
            out.append(found)
        if track.chat.startswith('claude:'):
            commands = claude_commands(track.project,track.chat.split(':',1)[1],track.started)
            if commands:
                out.append('Commands Claude Code ran: '+'; '.join(f'`{c}`' for c in commands))
    if track.stuck:
        out.append(f'{track.harness} stopped at a limit: "{track.stuck}"')
    return '\n\n'.join(out)+'\n'


def project_history(store,project,alive):
    """Every line of work in the project, newest first: what was asked,
    decided, found and ruled out, built or not."""
    every = store.all(project,settled=True)
    if not every:
        return 'No handoffs in this project yet.\n'
    count = sum(len(t.entries) for t in every)
    out = [f'{len(every)} line{"s" if len(every)!=1 else ""} of work · {count} entries · newest first']
    for t in every:
        out.append(history(t,alive,level='##'))
    return '\n\n'.join(out)+'\n'


def search_text(found):
    if not found:
        return 'Nothing in this project\'s handoffs has all those words.'
    return '\n'.join(f'{line(e,True)} — track {t.id} "{clip(t.title,40)}"'
                     + ('' if e.open else f', {e.state}') for t,e in found)
