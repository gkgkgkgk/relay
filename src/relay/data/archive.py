"""Relay-local retention. Provider indexes and original transcripts remain read-only."""
from contextlib import closing
from dataclasses import dataclass
import hashlib
import colorsys
import os
from pathlib import Path
import sqlite3
import time

from relay.data import chats

FORTNIGHT = 14 * 86400


@dataclass(frozen=True)
class Recovery:
    provider: str
    title: str
    saved: float
    path: Path


class Library:
    def __init__(self, root=None):
        self.root = root or Path(os.environ.get('XDG_STATE_HOME', Path.home()/'.local/state'))/'relay'
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.path = self.root/'library.sqlite'
        with closing(self.connect()) as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS library (
                    project TEXT, provider TEXT, id TEXT, touched REAL, archived REAL,
                    removed REAL, note TEXT, title TEXT, PRIMARY KEY(project,provider,id)
                );
                CREATE TABLE IF NOT EXISTS accents (path TEXT PRIMARY KEY, rgb TEXT);
                CREATE TABLE IF NOT EXISTS projects (path TEXT PRIMARY KEY);
            ''')

    def connect(self):
        return sqlite3.connect(self.path,timeout=4)

    def accent(self, project, rgb=None, *, occupied=()):
        palette = ('#91b5ed','#edac83','#88cfb1','#bea0e8','#e599ae','#d9c27c',
                   '#83ced9','#aacc87','#9498eb','#df8f84','#b7bbca','#e5a4db')
        with closing(self.connect()) as db, db:
            known = dict(db.execute('SELECT path,rgb FROM accents'))
            key = str(project)
            if rgb is None:
                taken = {c.lower() for c in occupied}
                if key in known and known[key].lower() not in taken:
                    return known[key]
                start = hashlib.sha256(bytes(project)).digest()[0] % len(palette)
                choices = [c for c in palette[start:]+palette[:start] if c not in taken]
                if not choices:
                    # Expand the palette for people with many simultaneous projects.
                    for i in range(len(taken)+1):
                        rgb = colorsys.hls_to_rgb((start/12+i*.618034)%1,.71,.59)
                        candidate = '#' + ''.join(f'{round(v*255):02x}' for v in rgb)
                        if candidate not in taken:
                            choices.append(candidate)
                def contrast(c):
                    def channels(s):
                        return tuple(bytes.fromhex(s[1:]))
                    return min((sum((a-b)**2 for a,b in zip(channels(c),channels(t)))
                                for t in taken), default=0)
                fresh = [c for c in choices if c not in known.values()]
                rgb = max(fresh or choices,key=contrast)
                if key in known:
                    return rgb  # Keep the user's preferred color for the next launch.
            db.execute('INSERT OR REPLACE INTO accents VALUES(?,?)',(key,rgb))
            return rgb

    def projects(self):
        with closing(self.connect()) as db:
            return [Path(row[0]) for row in db.execute('SELECT path FROM projects')]

    def change(self, c, archive, now=None):
        now = time.time() if now is None else now
        with closing(self.connect()) as db, db:
            db.execute('''UPDATE library SET archived=?, touched=?
                        WHERE project=? AND provider=? AND id=? AND removed IS NULL''',
                       (now if archive else None,max(now,c.updated),str(c.project),*c.key))

    def save(self, c):
        folder = self.root/'handoffs'/hashlib.sha256(bytes(c.project)).hexdigest()[:20]
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        text = chats.handoff(c)
        note = chats.document(folder,text)
        with note.open('rb') as stream:
            os.fsync(stream.fileno())
        fd = os.open(folder, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return str(note.relative_to(self.root))

    def sync(self, project, items, live=(), now=None):
        now = time.time() if now is None else now
        active, archived, warnings = [], {}, []
        path = str(project)
        with closing(self.connect()) as db, db:
            db.execute('INSERT OR IGNORE INTO projects VALUES (?)',(path,))
            for c in items:
                key = (path,*c.key)
                old = db.execute('''SELECT touched,archived,removed FROM library
                                    WHERE project=? AND provider=? AND id=?''',key).fetchone()
                if old and old[2] is not None:
                    continue
                touched, since = old[:2] if old else (c.updated,None)
                if c.updated > touched or c.key in live:
                    touched = max(c.updated,now if c.key in live else touched)
                    since = None
                if since is None and now-touched >= FORTNIGHT:
                    # An old chat imported today gets a full recovery window.
                    since = touched+FORTNIGHT if old else now
                db.execute('''INSERT OR REPLACE INTO library
                              (project,provider,id,touched,archived) VALUES (?,?,?,?,?)''',
                           (*key,touched,since))
                if since is None:
                    active.append(c)
                    continue
                if now-since >= FORTNIGHT:
                    try:
                        note = self.save(c)
                    except (OSError,ValueError,TypeError,AttributeError,KeyError) as error:
                        warnings.append(f'Handoff failed. Chat kept in archive. {error}')
                    else:
                        db.execute('''UPDATE library SET removed=?,note=?,title=? WHERE
                                      project=? AND provider=? AND id=?''',(now,note,c.title,*key))
                        continue
                archived[c] = since
            notes = [Recovery(p,t,s,self.root/n) for p,t,s,n in db.execute(
                '''SELECT provider,title,removed,note FROM library WHERE project=?
                   AND removed IS NOT NULL ORDER BY removed DESC''',(path,))]
        return active,archived,notes,warnings
