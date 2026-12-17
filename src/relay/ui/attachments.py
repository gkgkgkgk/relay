"""Session-local image attachments for the shared agent prompt."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile

import gi
gi.require_version('Gtk','4.0')
from gi.repository import Gtk, Gdk, Gio, GLib, GdkPixbuf
from relay.ui.preview import IMAGES
from relay.ui import fx

_WORKERS = ThreadPoolExecutor(max_workers=2,thread_name_prefix='relay-attachment')
_LIMIT = 20_000_000
_COUNT = 10


def payload(session,text):
    """Only serialize file references at the PTY boundary."""
    if not session.dropped:
        return text
    return ' '.join(filter(None,(text.rstrip(),*session.dropped)))


def _save_png(texture,root):
    data = texture.save_to_png_bytes()
    if data.get_size()>_LIMIT:
        raise ValueError('Image exceeds the size limit')
    with tempfile.NamedTemporaryFile(dir=root,prefix='clip-',suffix='.png',delete=False) as f:
        f.write(data.get_data())
        return Path(f.name)


class Attachments(Gtk.Box):
    """A removable thumbnail strip. The text buffer only holds user input."""
    def __init__(self,view):
        super().__init__(visible=False)
        self.view = view
        self.files = view.session.dropped
        self.pending = 0
        self.previews = {}
        self.cancel = Gio.Cancellable()
        self.strip = Gtk.Box(spacing=8)
        self.append(Gtk.ScrolledWindow(child=self.strip,hexpand=True,
                    hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                    vscrollbar_policy=Gtk.PolicyType.NEVER, min_content_height=64))
        self.drop = Gtk.DropTarget.new(Gdk.FileList,Gdk.DragAction.COPY)
        self.drop.set_gtypes([Gdk.FileList,Gdk.Texture])
        self.drop.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.drop.connect('drop',self._dropped)
        view.add_controller(self.drop)
        self.signal = view.editor.connect('paste-clipboard',self._editor_paste)
        for ref,path in self.files.items():
            self._preview(ref,path)

    def stop(self):
        self.cancel.cancel()
        self.view.editor.disconnect(self.signal)
        self.view.remove_controller(self.drop)

    def _active(self):
        return (not self.cancel.is_cancelled() and not self.view.sending and
                self.view.session.brand is not None)

    def clear(self):
        # A CLI can read a reference after the prompt has already been sent.
        # Clipboard PNGs live in Relay's private runtime directory until exit.
        for ref in list(self.files):
            self._remove(ref)

    def _remove(self,ref):
        self.files.pop(ref,None)
        picture = self.previews.pop(ref,None)
        if picture:
            self.strip.remove(picture.get_parent())
        self.set_visible(bool(self.previews))

    def _preview(self,ref,path):
        tile = Gtk.Overlay()
        picture = Gtk.Picture(can_shrink=True,content_fit=Gtk.ContentFit.CONTAIN,
                              alternative_text='Image attachment')
        picture.set_size_request(74,58)
        tile.set_child(picture)
        remove = Gtk.Button(icon_name='window-close-symbolic',focus_on_click=False,tooltip_text='Remove image',
                            valign=Gtk.Align.START,halign=Gtk.Align.END)
        fx.icon_control(remove,compact=True)
        remove.add_css_class('attachment-remove')
        def clicked(*_):
            if self._active():
                self._remove(ref)
                self.view.editor.grab_focus()
        remove.connect('clicked',clicked)
        tile.add_overlay(remove)
        self.strip.append(tile)
        self.previews[ref] = picture
        self.set_visible(True)
        self.pending += 1
        def ready(task):
            self.pending -= 1
            if self.cancel.is_cancelled() or self.previews.get(ref)!=picture:
                return False
            try:
                picture.set_paintable(Gdk.Texture.new_for_pixbuf(task.result()))
            except (GLib.Error,OSError,ValueError):
                self._remove(ref)
                self.view.window.notice('Could not preview this image.')
            return False
        job = _WORKERS.submit(GdkPixbuf.Pixbuf.new_from_file_at_scale,str(path),148,116,True)
        # Don't let continuous frame callbacks starve a completed attachment.
        job.add_done_callback(lambda task:GLib.idle_add(ready,task,priority=GLib.PRIORITY_DEFAULT))

    def restore(self,ref,path):
        if ref in self.files or len(self.files)>=_COUNT:
            return False
        path = Path(path)
        try:
            if not path.is_file():
                return False
        except OSError:
            return False
        self.files[ref] = path
        self._preview(ref,path)
        return True

    def _add(self,path):
        ref = json.dumps(str(path),ensure_ascii=False)
        if ref in self.files:
            return True
        if len(self.files)>=_COUNT:
            self.view.window.notice('Up to ten images can be attached at once.')
            return False
        self.files[ref] = path
        self._preview(ref,path)
        self.view.editor.grab_focus()
        return True

    def add_files(self,files):
        if not self._active():
            return False
        found = False
        for file in files:
            name = file.get_path()
            if not name or any(ord(c)<32 for c in name):
                continue
            path = Path(name)
            try:
                if path.suffix.lower() in IMAGES and path.is_file() and path.stat().st_size<=_LIMIT:
                    found |= self._add(path)
            except OSError:
                continue
        if not found and len(self.files)<_COUNT:
            self.view.window.notice('Choose local images up to 20 MB each.')
        return found

    def _texture(self,texture):
        if not self._active() or texture is None:
            return False
        if len(self.files)>=_COUNT or texture.get_width()*texture.get_height()>40_000_000:
            self.view.window.notice('Choose up to ten images, each under 40 megapixels.')
            return False
        self.pending += 1
        def ready(task):
            self.pending -= 1
            if self._active():
                try:
                    self._add(task.result())
                except (GLib.Error,OSError,ValueError):
                    self.view.window.notice('Unable to save the image. Choose an image up to 20 MB.')
            return False
        job = _WORKERS.submit(_save_png,texture,self.view.window.app.runtime.name)
        job.add_done_callback(lambda task:GLib.idle_add(ready,task,priority=GLib.PRIORITY_DEFAULT))
        return True

    def _dropped(self,_,value,x,y):
        if isinstance(value,Gdk.Texture):
            return self._texture(value)
        return self.add_files(value.get_files())

    def _editor_paste(self,editor):
        editor.stop_emission_by_name('paste-clipboard')
        self.paste()

    def paste(self):
        if not self._active():
            return
        editor = self.view.editor
        editor.grab_focus()
        clipboard = editor.get_clipboard()
        formats = clipboard.get_formats().union_deserialize_gtypes()
        self.pending += 1
        def pasted(clip,result,kind):
            self.pending -= 1
            if not self._active():
                return
            try:
                if kind=='files':
                    files = clip.read_value_finish(result)
                    self.add_files(files.get_files())
                elif kind=='texture':
                    self._texture(clip.read_texture_finish(result))
                else:
                    text = clip.read_text_finish(result)
                    if text:
                        buf = self.view.session.draft
                        buf.begin_user_action()
                        try:
                            buf.delete_selection(True,True)
                            buf.insert_interactive_at_cursor(text,-1,True)
                        finally:
                            buf.end_user_action()
            except (GLib.Error,ValueError):
                self.view.window.notice('Unable to paste from the clipboard.')
        if formats.contain_gtype(Gdk.FileList):
            clipboard.read_value_async(Gdk.FileList,GLib.PRIORITY_DEFAULT,self.cancel,pasted,'files')
        elif any(t.is_a(Gdk.Texture.__gtype__) for t in (formats.get_gtypes() or ())):
            clipboard.read_texture_async(self.cancel,pasted,'texture')
        else:
            clipboard.read_text_async(self.cancel,pasted,'text')
