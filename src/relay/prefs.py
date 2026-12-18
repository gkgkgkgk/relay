"""Relay-wide settings, saved in $XDG_CONFIG_HOME/relay/settings.json."""
import json
import os
from pathlib import Path

DEFAULTS = {'read_size':15,'read_family':1,'animate':True,'layouts':{}}
FAMILIES = ('sans-serif','monospace','serif')


def config_dir():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'relay'


class Prefs:
    def __init__(self,path=None):
        self.path = Path(path) if path else config_dir()/'settings.json'
        self.values = dict(DEFAULTS)
        self.listeners = []
        try:
            saved = json.loads(self.path.read_text())
        except (OSError,ValueError):
            saved = {}
        for key,default in DEFAULTS.items():
            value = saved.get(key) if isinstance(saved,dict) else None
            if type(value) is type(default):
                self.values[key] = value
        self.values['read_size'] = min(26,max(11,self.values['read_size']))
        self.values['read_family'] = min(len(FAMILIES)-1,max(0,self.values['read_family']))

    def __getattr__(self,key):
        try:
            return self.__dict__['values'][key]
        except KeyError:
            raise AttributeError(key) from None

    def set(self,key,value):
        if key not in DEFAULTS:
            raise KeyError(key)
        if key=='read_size':
            value = min(26,max(11,int(value)))
        if self.values[key]==value:
            return
        self.values[key] = value
        self.save()
        for listener in list(self.listeners):
            listener(key)

    def save(self):
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.values,indent=1)+'\n')
            tmp.replace(self.path)
        except OSError:
            pass    # Settings still apply for this run.
