"""relay-mcp: the MCP server an agent CLI starts to reach Relay.

It speaks MCP over stdio to the CLI and passes tool calls to the Relay
process that owns the agent's terminal. Outside Relay it offers no tools.
Standard library only, so it runs under any Python 3.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

PROTOCOLS = ('2025-11-25','2025-06-18','2025-03-26','2024-11-05')
INSTRUCTIONS = ('Relay is the terminal app this agent runs in. Its tools describe the Relay tab '
                'and project you are in and the other agents working in the same project. When the '
                'user asks you to run something in a new terminal or ask another agent in a new chat, '
                'use open_tab: it types the command or prompt in a new tab for the user to send.')


def candidates():
    """Relay's socket: from the terminal's environment, else the newest one
    running, for CLIs that start MCP servers from a background service."""
    named = os.environ.get('RELAY_SOCKET')
    if named:
        yield named
    base = Path(os.environ.get('XDG_RUNTIME_DIR') or tempfile.gettempdir())/'relay'
    try:
        found = sorted(base.glob('relay-*.sock'),key=lambda p:p.stat().st_mtime,reverse=True)
    except OSError:
        found = []
    for path in found:
        if str(path)!=named:
            yield str(path)


class Relay:
    def __init__(self,harness):
        self.harness = harness
        self.sock = None
        self.file = None
        self.tools = []
        self.instructions = INSTRUCTIONS
        self.next = 0

    def connect(self):
        for path in candidates():
            try:
                sock = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
                sock.settimeout(30)
                sock.connect(path)
            except OSError:
                continue
            self.sock,self.file = sock,sock.makefile('rwb')
            reply = self.request({'method':'hello','harness':self.harness,'cwd':os.getcwd(),
                                  'session':os.environ.get('RELAY_SESSION')})
            if reply and 'tools' in reply:
                self.tools = reply['tools']
                self.instructions = reply.get('instructions') or INSTRUCTIONS
                # A call can wait on the user's answer for two minutes.
                sock.settimeout(180)
                return True
            self.close()
        return False

    def close(self):
        for part in (self.file,self.sock):
            try:
                part and part.close()
            except OSError:
                pass
        self.sock = self.file = None

    def request(self,message):
        self.next += 1
        message['id'] = self.next
        try:
            self.file.write((json.dumps(message)+'\n').encode())
            self.file.flush()
            line = self.file.readline()
        except (OSError,AttributeError):
            return None
        return json.loads(line) if line else None

    def call(self,name,args):
        reply = self.sock and self.request({'method':'call','tool':name,'args':args})
        if reply is None:
            # Relay restarted or closed: try once more, then say so.
            self.close()
            reply = self.connect() and self.request({'method':'call','tool':name,'args':args})
        if not reply:
            return 'Relay is not running, so its tools are unavailable.',True
        if 'error' in reply:
            return reply['error'],True
        return reply.get('text',''),not reply.get('ok')


def respond(rid,result=None,error=None):
    message = {'jsonrpc':'2.0','id':rid}
    if error:
        message['error'] = error
    else:
        message['result'] = result
    sys.stdout.write(json.dumps(message)+'\n')
    sys.stdout.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(prog='relay-mcp',description=__doc__.splitlines()[0])
    parser.add_argument('--harness',default='')
    relay = Relay(parser.parse_args(argv).harness)
    relay.connect()
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message,dict) or 'id' not in message:
            continue    # Notifications need no answer.
        rid,method,params = message['id'],message.get('method'),message.get('params') or {}
        if method=='initialize':
            asked = params.get('protocolVersion')
            respond(rid,{'protocolVersion':asked if asked in PROTOCOLS else PROTOCOLS[0],
                         'capabilities':{'tools':{'listChanged':False}},
                         'serverInfo':{'name':'relay','version':'1'},
                         'instructions':relay.instructions})
        elif method=='tools/list':
            respond(rid,{'tools':relay.tools})
        elif method=='tools/call':
            text,failed = relay.call(params.get('name'),params.get('arguments') or {})
            respond(rid,{'content':[{'type':'text','text':text}],'isError':failed})
        elif method=='ping':
            respond(rid,{})
        else:
            respond(rid,error={'code':-32601,'message':f'Method not found: {method}'})


if __name__=='__main__':
    main()
