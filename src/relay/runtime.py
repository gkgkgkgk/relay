"""Check the Linux runtime without launching a window, agent or recorder."""
import os
from pathlib import Path
import shutil
import sys

from relay import ROOT, VERSION


def check():
    if not sys.platform.startswith('linux') or not Path('/proc/self/stat').is_file():
        print('Relay requires Linux with procfs for foreground process detection.',file=sys.stderr)
        return 1
    if sys.version_info < (3,10):
        print('Relay needs Python 3.10 or newer.',file=sys.stderr)
        return 1
    try:
        from relay.app import Gtk, Vte
        from gi.repository import GdkPixbuf
        for cls,method in ((Gtk.CssProvider,'load_from_string'),(Gtk,'FileDialog'),
                           (Vte.Terminal,'get_text_format'),(Vte.Terminal,'get_text_range_format')):
            if not hasattr(cls,method):
                raise ImportError(f'Missing {cls.__name__}.{method}')
        if not any(f.get_name()=='svg' for f in GdkPixbuf.Pixbuf.get_formats()):
            raise ImportError('Missing SVG loader for GdkPixbuf')
        for command in ('relay-run','relay-status'):
            if not os.access(ROOT/'bin'/command,os.X_OK):
                raise ImportError(f'Missing executable {command}')
    except (ImportError,ValueError,AttributeError,OSError) as exc:
        print(f'Relay dependency check failed — {exc}. See docs/guide.md.',file=sys.stderr)
        return 1
    print(f'Relay {VERSION} · Python {sys.version.split()[0]} · GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()}'
          f' · VTE {Vte.get_major_version()}.{Vte.get_minor_version()}')
    optional = [exe for key,exe in (('RELAY_RECORDER','pw-record'),('RELAY_WHISPER','whisper-cli'))
                if not shutil.which(os.getenv(key) or exe)]
    if not Path(os.getenv('RELAY_VOICE_MODEL','')).is_file():
        optional.append('RELAY_VOICE_MODEL')
    print('Optional audio dependencies missing — '+', '.join(optional) if optional
          else 'Local dictation tools and model found.')
    return 0
