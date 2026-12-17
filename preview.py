from html import escape
from pathlib import Path
import mistune
from urllib.parse import unquote, urlparse
from gi.repository import GLib
from gi.repository import Gtk, Pango, GdkPixbuf

markdown = mistune.create_markdown(renderer='ast', plugins=['table'])

def render(nodes, depth=0):
    result = []
    for node in nodes:
        kind = node['type']
        children = node.get('children', [])
        s = escape(node.get('raw', '')) or render(children, depth+1)
        if kind == 'heading':
            size = {1:'xx-large', 2:'x-large'}.get(node['attrs']['level'], 'large')
            s = f'<span size="{size}" weight="bold" foreground="#b0dacd">{s}</span>\n'
        elif kind == 'block_code':
            s = '<tt>' + escape(node.get('raw','')) + '</tt>\n'
        elif kind == 'codespan':
            s = f'<tt><span foreground="#eec292">{s}</span></tt>'
        elif kind == 'strong':
            s = f'<b>{s}</b>'
        elif kind == 'emphasis':
            s = f'<i>{s}</i>'
        elif kind in ('softbreak','linebreak','blank_line'):
            s = '\n'
        elif kind == 'paragraph':
            s += '\n'
        elif kind == 'list_item':
            s = '  '*max(0,depth-1) + '•  ' + s.rstrip() + '\n'
        elif kind == 'link':
            target = node.get('attrs',{}).get('url','')
            if target.startswith(('https://','http://')):
                s = f'<a href="{escape(target,quote=True)}">{s}</a>'
        elif kind == 'table':
            head,body = children
            rows = [[render(c['children']) for c in row['children']] for row in [head,*body['children']]]
            widths = [max(map(len,col)) for col in zip(*rows)]
            lines = ['  │  '.join(v.ljust(w) for v,w in zip(row,widths)) for row in rows]
            lines[0] = '<b>'+lines[0]+'</b>'
            s = '<tt>'+'\n'.join(lines)+'</tt>\n'
        result.append(s)
    return ''.join(result)

IMAGES = {'.jpg','.jpeg','.png','.gif','.webp','.svg','.bmp'}


def formatted(text):
    label = Gtk.Label(selectable=True, xalign=0, yalign=0, wrap=True,
                      wrap_mode=Pango.WrapMode.WORD_CHAR)
    label.set_markup(text)
    return label


def picture(path, embedded=False):
    if not path.is_file() or path.stat().st_size>20_000_000:
        raise ValueError('Image unavailable or over 20 MB')
    pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 1200 if embedded else 1600,
                                                  640 if embedded else 1600, True)
    widget = Gtk.Picture.new_for_pixbuf(pix)
    widget.set_content_fit(Gtk.ContentFit.CONTAIN)
    if embedded:
        widget.set_size_request(-1,min(280,pix.get_height()))
    return widget


def document(raw, folder):
    nodes = markdown(raw)
    pieces = []
    pending = []
    def flush():
        if pending:
            pieces.append(formatted(render(pending).strip()))
            pending.clear()
    images = 0
    for node in nodes:
        children = node.get('children',[])
        if node['type']!='paragraph' or not any(c['type']=='image' for c in children):
            pending.append(node)
            continue
        for c in children:
            if c['type']!='image':
                pending.append(c)
                continue
            flush()
            url = urlparse(c['attrs']['url'])
            alt = render(c['children'])
            try:
                path = (folder/unquote(url.path)).resolve()
                if (url.scheme or url.netloc or not path.is_relative_to(folder.resolve())
                        or path.suffix.lower() not in IMAGES or images>=10):
                    raise ValueError('Unsupported embed')
                pieces.append(picture(path,True))
                images += 1
            except (OSError,ValueError,GLib.Error,RuntimeError):
                pieces.append(formatted('<i>Image unavailable · '+(alt or 'local images only')+'</i>'))
    flush()
    if len(pieces)==1:
        return pieces[0]
    view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=14)
    for item in pieces:
        view.append(item)
    return view


def content(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > 20_000_000:
        raise ValueError('Choose a regular file under 20 MB.')
    if path.suffix.lower() in IMAGES:
        return picture(path)
    with path.open('rb') as stream:
        data = stream.read(200001)
    if len(data)>200000 or b'\0' in data:
        raise ValueError('Preview supports images and text up to 200 KB.')
    raw = data.decode()
    label = Gtk.Label(selectable=True, xalign=0, yalign=0, wrap=True,
                      wrap_mode=Pango.WrapMode.WORD_CHAR)
    if path.suffix.lower() in ('.md','.markdown'):
        return document(raw,path.parent)
    elif path.suffix.lower() in ('.patch','.diff') or raw.startswith('diff --git'):
        def paint(line):
            color = {'+':'#83d9ac','-':'#fb919a','@':'#90baff'}.get(line[:1], '#d4d9df')
            return f'<span foreground="{color}">{escape(line)}</span>'
        label.set_markup('<tt>'+'\n'.join(map(paint,raw.splitlines()))+'</tt>')
    else:
        label.set_markup('<tt>'+escape(raw)+'</tt>')
    return label
