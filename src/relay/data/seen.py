"""Images an agent looked at, read from its CLI's log: screenshots it took and
pictures it opened. The CLI only says "Read 1 file"; Relay shows what it saw,
beside the turn where it looked."""
import base64
import binascii
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

KEEP = 40                       # images per chat; older ones are let go
FIRST_READ = 48_000_000         # how far back a log is read the first time
LARGEST = 20_000_000            # bytes of one decoded image
SUFFIX = {'image/png':'.png','image/jpeg':'.jpg','image/jpg':'.jpg','image/gif':'.gif','image/webp':'.webp'}
_DATA_URL = re.compile(r'data:(image/[a-z+.-]+);base64,(.*)',re.S)
_VIEWED = re.compile(r'view_image\(\s*\{\s*path\s*:\s*"((?:[^"\\]|\\.)*)"')


def _text(blocks,kinds):
    if isinstance(blocks,str):
        return blocks
    return '\n'.join(b.get('text','') for b in blocks or () if isinstance(b,dict) and b.get('type') in kinds)


def _said(text):
    """Words on screen just above a tool row: the agent's or the user's, not
    the CLI's own notes."""
    text = (text or '').strip()
    return text if text and not text.startswith(('<','# AGENTS.md')) else None


def sources(name,args):
    """The files a tool call opened, in order, where its input names them."""
    if isinstance(args,str):
        found = [json.loads(f'"{p}"') for p in _VIEWED.findall(args)]
        if found:
            return found
        try:
            args = json.loads(args)
        except ValueError:
            return []
    if isinstance(args,dict):
        path = args.get('file_path') or args.get('path')
        return [path] if isinstance(path,str) else []
    return []


def when(stamp):
    try:
        return datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp()
    except (AttributeError,TypeError,ValueError):
        return time.time()


def title(name,source):
    if source:
        return Path(source).name[:80]
    return 'Screenshot' if re.search(r'screenshot|computer|browser|chrome',name or '',re.I) else 'Image'


class Reader:
    """Reads a chat's log as it grows, from where it left off. Images go to
    folder as files, so they open like anything an agent shows."""
    def __init__(self,folder):
        self.folder = Path(folder)
        self.log = self.offset = None
        self.items,self.tools,self.anchor,self.count = [],{},None,0
        self.dirty = False

    def read(self,log):
        """The images so far, oldest first: the same list object when nothing new."""
        log = Path(log)
        size = log.stat().st_size
        if log!=self.log or size<(self.offset or 0):
            self.forget()
            self.log,self.offset = log,max(0,size-FIRST_READ)
            skip = self.offset>0
        else:
            skip = False
        if size==self.offset:
            return self.items
        with log.open('rb') as f:
            f.seek(self.offset)
            data = f.read(size-self.offset)
        if skip:
            # Started inside a line: begin with the next whole one.
            cut = data.find(b'\n')
            data = data[cut+1:] if cut>=0 else b''
            self.offset += cut+1 if cut>=0 else 0
        end = data.rfind(b'\n')
        if end<0:
            return self.items
        self.offset += end+1
        # A new list, so the one Relay is drawing from never changes under it.
        old = self.items
        self.items,self.dirty = list(old),False
        for line in data[:end].split(b'\n'):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except (ValueError,RecursionError):
                continue
            if isinstance(record,dict):
                self.take(record)
        if not self.dirty:
            self.items = old
            return old
        for item in self.items[:-KEEP]:
            Path(item['path']).unlink(missing_ok=True)
        self.items = self.items[-KEEP:]
        return self.items

    def forget(self):
        for item in self.items:
            Path(item['path']).unlink(missing_ok=True)
        self.items,self.tools,self.anchor = [],{},None

    def said(self,text):
        """Words the agent or you said. They follow the images looked at
        since the last words: those go between the two."""
        text = _said(text)
        if not text:
            return
        self.anchor = text
        for n in range(len(self.items)-1,-1,-1):
            if 'next' in self.items[n]:
                break
            self.items[n] = dict(self.items[n],next=text)
            self.dirty = True

    def take(self,record):
        if record.get('isSidechain') or record.get('isMeta') or record.get('isCompactSummary'):
            return
        kind = record.get('type')
        if kind=='response_item':
            self.take_codex(record.get('payload') or {},record.get('timestamp'))
            return
        message = record.get('message')
        if kind not in ('user','assistant') or not isinstance(message,dict):
            return
        content = message.get('content')
        if kind=='user' and isinstance(content,str):
            self.said(content)
            return
        for block in content if isinstance(content,list) else ():
            if not isinstance(block,dict):
                continue
            if block.get('type')=='text':
                self.said(block.get('text'))
            elif block.get('type')=='tool_use':
                self.tools[block.get('id')] = (block.get('name'),block.get('input'))
            elif block.get('type')=='tool_result':
                images = []
                for part in block.get('content') if isinstance(block.get('content'),list) else ():
                    source = part.get('source') if isinstance(part,dict) and part.get('type')=='image' else None
                    if isinstance(source,dict) and source.get('type')=='base64':
                        images.append((source.get('media_type'),source.get('data')))
                self.found(block.get('tool_use_id'),images,record.get('timestamp'))

    def take_codex(self,payload,at):
        kind = payload.get('type')
        if kind=='message':
            if payload.get('role') in ('user','assistant'):
                self.said(_text(payload.get('content'),('input_text','output_text')))
        elif kind in ('function_call','custom_tool_call'):
            self.tools[payload.get('call_id')] = (payload.get('name'),payload.get('arguments',payload.get('input')))
        elif kind in ('function_call_output','custom_tool_call_output'):
            output = payload.get('output')
            images = []
            for part in output if isinstance(output,list) else ():
                url = part.get('image_url') if isinstance(part,dict) and part.get('type')=='input_image' else None
                found = _DATA_URL.match(url) if isinstance(url,str) else None
                if found:
                    images.append((found[1],found[2]))
            self.found(payload.get('call_id'),images,at)

    def found(self,call,images,at):
        if not images:
            return
        name,args = self.tools.get(call,(None,None))
        paths = sources(name,args)
        for n,(mime,data) in enumerate(images):
            suffix = SUFFIX.get((mime or '').lower())
            if not suffix or not isinstance(data,str) or len(data)>LARGEST*4//3+4:
                continue
            try:
                raw = base64.b64decode(data,validate=False)
            except (binascii.Error,ValueError):
                continue
            self.count += 1
            self.dirty = True
            self.folder.mkdir(parents=True,exist_ok=True)
            path = self.folder/f'{self.count}{suffix}'
            fd = os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
            with os.fdopen(fd,'wb') as f:
                f.write(raw)
            source = paths[n] if n<len(paths) else None
            self.items.append({'id':f'{call}:{n}','anchor':self.anchor,'path':str(path),'source':source,
                               'title':title(name,source),'tool':name or '','at':when(at)})
