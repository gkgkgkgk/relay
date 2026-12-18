import os
import sys
from pathlib import Path as _Path
_root = _Path(__file__).resolve().parent.parent
import subprocess
_source = _root/('result/lib/python' if os.environ.get('RELAY_TEST_PACKAGE') else 'src')
sys.path.insert(0,str(_source))
import relay
assert _Path(relay.__file__).resolve().is_relative_to(_source.resolve()), 'Unexpected Relay package'
import tempfile
test_state = tempfile.TemporaryDirectory()
os.environ['XDG_STATE_HOME'] = test_state.name
# Relay's own settings stay in the test folder too.
os.environ['XDG_CONFIG_HOME'] = str(_Path(test_state.name)/'config')
# Nothing in this test may open the real microphone: the call orb's level meter
# and dictation both read this stand-in tone unless a step patches in its own.
_tone = _Path(test_state.name)/'tone-recorder'
_tone.write_text('#!'+sys.executable+'\nimport sys,time\nwhile True:\n sys.stdout.buffer.write(bytes([0,24,0,232])*160)\n sys.stdout.flush()\n time.sleep(.01)\n')
_tone.chmod(0o700)
os.environ['RELAY_RECORDER'] = str(_tone)
from relay import ICONS
from relay.app import Relay, GLib, Gtk, Path, Vte, content
from relay.agents.activity import infer
assert infer('text')=='unknown'
assert infer('Would you like to run this command?\n› 1. Yes, proceed')=='approval'
assert infer('Esc to interrupt')=='working'
app = Relay()
app.set_application_id('dev.relay.Smoke.p'+str(os.getpid()))
passed = False


def agent_args(path):
    """A stand-in agent's arguments, without the Relay connection Relay's shims add."""
    args = path.read_text().splitlines()
    if '--mcp-config' in args:
        i = args.index('--mcp-config')
        assert Path(args[i+1]).is_file(), 'the shim names a written MCP config'
        del args[i:i+2]
    return args

def check_glyphs(w):
    # A text-buffer assertion can't detect a lost top stroke. Paint the same
    # glyphs over multiple frames, then compare their actual ink on screen.
    from gi.repository import GdkPixbuf
    t = w.active.term
    t.feed(b'\x1b[2J\x1b[H\x1b[?25l')
    yield 100
    for _ in range(4):
        t.feed(b'TTTTTTTT\r\n'*3+b'TTTTTTTT        AGENTS.md\r\n'*2)
        yield 75
    dest = str(Path(test_state.name)/'strokes.png')
    subprocess.run([os.environ['SHOT'],'-window','root',dest],check=True)
    image = GdkPixbuf.Pixbuf.new_from_file(dest)
    stride,channels = image.get_rowstride(),image.get_n_channels()
    data = image.get_pixels()
    x,y = map(round,t.translate_coordinates(w,0,0))
    runs = []
    current = []
    for row in range(y,y+20*t.get_char_height()):
        start = stride*row+x*channels
        ink = sum(r>115 for r in data[start:start+channels*(8*t.get_char_width()+24):channels])
        if ink:
            current.append(ink)
        elif current:
            runs.append(current)
            current = []
    samples = [r for r in runs if len(r)>4]
    assert len(samples)==20, (x,y,samples)
    assert len(set(map(len,samples)))==1 and all(r[0]>2*r[len(r)//2] for r in samples), (
        'clipped T crossbars',[(len(r),r[0]) for r in samples])
    t.feed(b'\x1b[2J\x1b[H\x1b[?25h')

def steps():
    global passed
    w = app.projects[Path.cwd()]
    a = w.active
    assert a.pid
    assert Gtk.IconTheme.get_for_display(w.get_display()).has_icon('relay')
    if os.environ.get('RELAY_MOUSE_TEST'):
        import runpy
        helpers=runpy.run_path(os.environ['RELAY_MOUSE_TEST'])
        helpers['click'](510,180,1,1)
        yield 150
        assert not w.composer
        a.glide.duration=850000
        helpers['type_a']()
        yield 150
        assert 0 < a.glide.progress < 1
        if os.environ.get('SHOT'):
            subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-typing.png'],check=True)
        a.glide.duration=92000
        yield 140
        assert a.glide.progress>=1
        a.term.feed_child(b'\x15')
    if os.environ.get('SHOT'):
        yield from check_glyphs(w)
    for _ in range(3):
        w.sidebar()
        yield 300
        assert not w.side.get_mapped()
        w.sidebar()
        yield 300
        assert w.side.get_mapped()
    for _ in range(4):
        w.sidebar()
        yield 50
    yield 340
    assert w.side.get_mapped() and not w.strip.get_mapped()
    if os.environ.get('RELAY_MOUSE_TEST'):
        import runpy
        click = runpy.run_path(os.environ['RELAY_MOUSE_TEST'])['click']
        assert not w.strip.get_mapped()
        w.sidebar()
        yield 250
        assert w.strip.get_mapped()
        click(760,72,1,2)
        yield 450
        assert len(w.sessions)==2,'failed to open with double click'
        click(55,72,2,1)
        yield 300
        assert w.dialog,'middle click did not open close confirmation'
        w.dialog.response(2)
        yield 250
        assert len(w.sessions)==1 and w.active!=a
        w.sidebar()
        yield 250
        click(100,350,1,2)
        yield 350
        assert len(w.sessions)==2, 'Double click on empty sidebar failed'
        w.remove(w.active)
        yield 200
        click(100,135,2,1)
        yield 200
        assert w.dialog, "Sidebar middle click failed"
        w.dialog.response(0)
        yield 150
        a=w.active
    a.term.feed_child(b'printf "test-%d\\n" 417; relay-status approval\n')
    yield 700
    app.poll()
    assert 'test-417' in str(a.term.get_text_format(Vte.Format.TEXT))
    assert app.requests()==[a]
    import tempfile, shutil
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp)/'codex'
        exe.write_text('#!' + os.environ['SHELL'] + '\nsleep 2\n')
        exe.chmod(0o700)
        a.term.feed_child(f'relay-status unknown; {exe} 2\n'.encode())
        yield 900
        app.poll()
        assert a.name=='Codex' and a.state=='unknown', (a.name,a.state)
        assert w.composer
        app.refresh()
        assert w.composer
        yield 1250
    a.term.feed_child(b'relay-status approval\n')
    yield 900
    app.poll()
    w.new()
    app.open_path('tests')
    yield 600
    assert len(app.projects)==2 and len(w.sessions)==2
    other = app.projects[Path.cwd()/'tests']
    assert w.accent!=other.accent
    assert app.library.accent(w.path)==w.accent
    from relay.app import Gdk
    ctrl = Gdk.ModifierType.CONTROL_MASK
    # Alt keys reach the agent's editor untouched.
    assert not other.key(None,Gdk.KEY_Left,0,Gdk.ModifierType.ALT_MASK)
    other.switch()
    other.key(None,Gdk.KEY_Return,0,0)
    original = w.active
    other.key(None,Gdk.KEY_Return,0,0)
    assert w.active is original and other.switch_results is None
    other.select(other.active)
    yield 150
    assert other.key(None,Gdk.KEY_space,0,ctrl)
    yield 200
    assert not any(d.get_transient_for()==other for d in Gtk.Window.list_toplevels())
    results = other.switch_results
    if os.environ.get('SHOT'):
        subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-switch.png'],check=True)
    assert len(list(results))==2 and all(not r.session for r in results)
    assert results.get_selected_row().target==w
    other.key(None,Gdk.KEY_Return,0,0)
    yield 180
    assert results.get_selected_row().session==w.active
    if os.environ.get('SHOT'):
        subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-expanded.png'],check=True)
    target = next(row for row in results if row.session==a)
    results.emit('row-activated',target)
    yield 200
    assert w.active is target.session and other.switch_results is None
    assert w.get_focus() == w.active.term
    other.jump()
    assert w.active is a
    w.ask_close()
    w.dialog.response(1)
    assert not w.get_visible()
    app.open_path('.')
    assert w.get_visible() and w.active is a
    a.term.feed_child(b'relay-run false\n')
    yield 500
    app.poll()
    assert a.state=='failed'
    yield 200
    readme = content('README.md')
    parts = []
    child = readme.get_first_child()
    while child:
        parts.append(child); child = child.get_next_sibling()
    # The README's screenshots embed as pictures between its text blocks.
    assert 'Relay' in parts[0].get_text()
    assert sum(isinstance(x,Gtk.Picture) for x in parts)==2, [type(x).__name__ for x in parts]
    assert content(str(ICONS/'sidebar-show.svg')).get_paintable()
    w.show_file('README.md')
    yield 100
    assert w.reader is not None
    w.key(None,Gdk.KEY_Escape,0,0)
    assert w.reader is None
    if os.environ.get('SHOT'):
        subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay.png'],check=True)
    for fn in [w.help,w.usage,w.find,w.rename]:
        w.attention()
        assert w.switch_results is not None
        fn()
        yield 120
        assert w.switch_results is None and w.overlay.get_child().is_sensitive(), 'stacked attention underneath '+fn.__name__
        d = next(d for d in Gtk.Window.list_toplevels() if d.get_transient_for()==w)
        if fn == w.find:
            d.get_child().get_first_child().set_text('test')
        if fn == w.usage:
            stack = d.get_child().get_last_child()
            assert [p.get_name() for p in stack.get_pages()]==['usage','project']
            assert stack.get_visible_child_name()=='usage'
            page = stack.get_child_by_name('usage')
            summary = list(page)[2]
            totals = list(list(page)[0])[1]
            for _ in range(120):
                if len(list(summary))==3 and not isinstance(totals.get_first_child(),Gtk.Label):
                    break
                yield 25
            assert len(list(summary))==3 and summary.get_homogeneous()
            assert summary.get_orientation()==Gtk.Orientation.HORIZONTAL
            # This project's totals sit above the limits, and the Project page fills in.
            assert totals.get_first_child() is not None and not isinstance(totals.get_first_child(),Gtk.Label)
            assert not isinstance(stack.get_child_by_name('project').get_child().get_child(),Gtk.Label)
        d.close()
    if w.composer:
        buf = w.composer.editor.get_buffer()
        saved = buf.get_text(*buf.get_bounds(),True)
        w.composer.editor.grab_focus()
        yield 40
        buf.set_text('fix the sidebar now')
        buf.place_cursor(buf.get_end_iter())
        alt = Gdk.ModifierType.ALT_MASK
        assert w.key(None,Gdk.KEY_Left,0,alt) and buf.get_iter_at_mark(buf.get_insert()).get_offset()==16
        assert w.key(None,Gdk.KEY_Left,0,alt|Gdk.ModifierType.SHIFT_MASK) and buf.get_has_selection()
        assert w.key(None,Gdk.KEY_BackSpace,0,alt) and buf.get_text(*buf.get_bounds(),True)=='fix the now'
        assert w.key(None,Gdk.KEY_Left,0,alt) and w.key(None,Gdk.KEY_BackSpace,0,alt)
        assert buf.get_text(*buf.get_bounds(),True)=='the now', buf.get_text(*buf.get_bounds(),True)
        buf.set_text(saved)
    w.settings('agents')
    yield 80
    stack = w.panel_window.get_child().get_last_child()
    assert stack.get_visible_child_name()=='agents' and not w.panel_window.get_resizable()
    rows = stack.get_child_by_name('agents').get_first_child().get_next_sibling().get_next_sibling()
    assert len(list(rows))==3, 'one row per harness'
    w.panel_window.close()
    w.help()
    yield 80
    assert w.panel_window.get_child().get_last_child().get_visible_child_name()=='shortcuts'
    old = w.panel_window
    assert w.panel_shortcut(Gdk.KEY_a,ctrl|Gdk.ModifierType.SHIFT_MASK)
    assert not old.get_visible() and w.switch_results is not None
    assert w.key(None,Gdk.KEY_u,0,ctrl|Gdk.ModifierType.SHIFT_MASK)
    assert w.switch_results is None and w.panel_window.get_title()=='Usage'
    w.show_reader('Example',Gtk.Label(label='A preview'))
    assert w.panel_window is None and w.reader
    w.find()
    assert not w.reader and w.panel_window.get_title()=='Find in scrollback'
    w.dismiss_panels()
    assert w.overlay.get_child().is_sensitive()
    from relay.data import chats
    from unittest.mock import patch
    from uuid import uuid4
    saved_path = os.environ['PATH']
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,PATH=''):
        os.environ['PATH'] = tmp+':'+saved_path
        from gi.repository import GdkPixbuf
        icon=GdkPixbuf.Pixbuf.new_from_file_at_scale(str(ICONS/'folder-open.svg'),128,128,True)
        icon.savev(str(Path(tmp)/'example.png'),'png',[],[])
        for provider in ('claude','codex','agy'):
            exe = Path(tmp)/provider
            exe.write_text('#!'+os.environ['SHELL']+r"""
printf '\033[?1049h\033[?25l\033[H\033[2J'
printf '❯ Can you check the sidebar?\r\n## Project tests\r\n\r\nThe terminal redraw passes.\r\n'
while [ ! -f "$0.next" ]; do sleep 0.03; done
printf '\140\140\140diff\r\n-old title\r\n+new title\r\n\140\140\140\r\n'
printf 'The **sidebar** and `cursor` are working.\r\n![Folder](example.png)\r\n'
printf '⏺ Bash(echo test)\r\n'
printf '  ⎿  All checks passed\r\n\r\nTry the following command\r\n  ! echo hello\r\n'
printf '❯ '
IFS= read -r reply
printf '%s' "$reply" > "$0.received"
printf 'Streaming the'
while [ ! -f "$0.finish" ]; do sleep 0.03; done
printf ' rest.\r\n❯ '
sleep 10
""")
            exe.chmod(0o700)
            w.new(chats.command(provider,project=Path(tmp)),cwd=Path(tmp))
            yield 300
            src=w.active
            app.poll()
            assert src.brand.provider==provider
            assert w.composer and w.composer.brand.provider==provider
            w.key(None,Gdk.KEY_Escape,0,0)
            assert w.composer
            yield 160
            view=w.composer
            # Re-selecting the active tab must not tear down and recreate LiveView.
            w.select(src)
            assert w.composer is view
            assert 'terminal redraw' in view.last and 'echo hello' not in view.last
            if provider in ('agy','codex'):
                codex = provider=='codex'
                transcript = src.screen().rstrip()+'\n'
                prompt = '› ' if codex else '> '
                if codex:
                    live = ' voice ● listening    f9 mute   /voice stop\n   mic ▁▃▅█  codex ▁▁▁▁\n\n'+prompt
                    muted = ' voice ◌ muted    f9 unmute   /voice stop\n   mic ▁▁▁▁  codex ▁▁▁▁\n\n'+prompt
                else:
                    live = prompt+'\nLive 00:01 · listening · f6 mute · esc hang up'
                    muted = live.replace('mute','unmute')
                with patch.object(w,'is_active',return_value=True) as focused, \
                     patch.object(src.term,'get_text_format',return_value=prompt) as screen, \
                     patch.object(src.term,'feed_child') as feed,patch.object(src,'cursor_line',return_value=(2,prompt)):
                    assert view.call_start.get_visible()
                    view.call_start.emit('clicked')
                    feed.assert_called_once_with(b'\x1b[19~' if codex else b'\x1b[17~')
                    screen.return_value = transcript+live
                    src.update()
                    view.indicator()
                    assert view.call_bar.get_visible() and not view.mic.get_sensitive()
                    assert src.call=='Listening' and not src.call_pending
                    assert view.orb.state=='Listening' and not view.call_start.get_visible()
                    assert view.call_title.label.get_text()=='Listening'
                    if src.animate and view.get_settings().get_property('gtk-enable-animations'):
                        if codex:
                            assert view.orb.source is src.voice_call and view.orb.source.current_level==1
                            assert getattr(view,'mic_meter',None) is None
                            meter = None
                        else:
                            assert view.mic_meter.running and view.orb.source is view.mic_meter
                            meter = view.mic_meter
                    else:
                        meter = None
                    if not codex:
                        screen.return_value = screen.return_value.replace('listening','speaking')
                        src.update()
                        view.indicator()
                        assert view.orb.state=='Speaking'
                    yield 170
                    if os.environ.get('SHOT'):
                        subprocess.run([os.environ['SHOT'],'-window','root',f'/tmp/relay-call-{provider}.png'],check=True)
                    if codex:
                        focused.return_value = False
                        w.focus_changed()
                    else:
                        w.select(w.sessions[1])
                        assert not view.running
                    src.update()
                    assert feed.call_count==2 and src.call_pending=='mute'
                    if view.running:
                        view.indicator()
                    # Leaving the tab or window stops the meter at once.
                    assert not (meter and meter.running) and view.orb.source is None
                    feed.assert_called_with(b'\x1b[20~' if codex else b'\x1b[17~')
                    screen.return_value = transcript+muted
                    src.update()
                    assert src.call=='Muted' and src.voice_call.paused
                    def away():
                        if codex:
                            focused.return_value = False
                            w.focus_changed()
                        else:
                            w.select(w.sessions[1])
                    def back():
                        if codex:
                            focused.return_value = True
                            w.focus_changed()
                        else:
                            w.select(src)
                        return w.composer
                    view = back()
                    src.update()
                    src.update()
                    view.indicator()
                    # Returning undoes Relay's own mute once, never a second time per poll.
                    assert feed.call_count==3 and src.call_pending=='unmute'
                    feed.assert_called_with(b'\x1b[20~' if codex else b'\x1b[17~')
                    assert view.call_title.target=='Unmuting…'
                    screen.return_value = transcript+live
                    src.update()
                    view.indicator()
                    assert src.call=='Listening' and not src.call_pending and not src.voice_call.paused
                    # A mute you choose stays on across a switch.
                    view.call_mute.emit('clicked')
                    assert feed.call_count==4
                    screen.return_value = transcript+muted
                    src.update()
                    assert src.call=='Muted' and not src.voice_call.paused
                    away()
                    src.update()
                    view = back()
                    src.update()
                    view.indicator()
                    assert feed.call_count==4 and view.orb.state=='Muted'
                    assert view.call_title.label.get_text()=='Muted'
                    if os.environ.get('SHOT') and not codex:
                        yield 140
                        subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-call-muted.png'],check=True)
                    view.call_mute.emit('clicked')
                    screen.return_value = transcript+live
                    src.update()
                    view.indicator()
                    assert feed.call_count==5 and src.call=='Listening'
                    view.call_bar.get_last_child().emit('clicked')
                    feed.assert_called_with(b'\x1b[19~' if codex else b'\x1b')
                    assert view.call_title.target=='Ending…'
                    screen.return_value = ('Voice conversation ended\n'+prompt if codex else
                                           '🎤 Stopped voice chat · 00:01\n'+live)
                    src.update()
                    src.update()
                    view.indicator()
                    assert not src.call and not view.call_bar.get_visible()
                    if codex:
                        # A /voice call starts inside Codex, without a Relay button press.
                        src.direct = 'slash'
                        view.slash_grace = 0
                        screen.return_value = transcript+live+'\n  42% context left\n  ? for shortcuts'
                        view.refresh()
                        src.update()
                        view.indicator()
                        assert not src.direct and not src.voice_call.started_here
                        assert view.call_bar.get_visible() and view.orb.state=='Listening'
                        assert '/voice stop' not in view.last and 'mic ▁' not in view.last
                        assert feed.call_count==6
                        screen.return_value = transcript+'Voice conversation ended\n'+prompt
                        src.update()
                        view.indicator()
                        assert not src.call and not view.call_bar.get_visible()
                src.update()
                view.indicator()
                assert not src.call and not view.call_bar.get_visible()
            else:
                assert view.call_start is None
            prompt = view.buf.get_start_iter().forward_search('Can you check',Gtk.TextSearchFlags.TEXT_ONLY,None)
            assert prompt and prompt[0].has_tag(view.buf.get_tag_table().lookup('user'))
            with patch.object(w,'visible_text',return_value='Intro\n❯ First line\n  Second line\nAnswer\n─ Worked for 1s ───\n› \n  gpt-5 high · 42% context left'):
                view.refresh()
                assert view.footer.get_visible() and '42%' in view.footer.get_text()
                assert '42%' not in view.last
                u2 = view.buf.get_start_iter().forward_search('Second line',Gtk.TextSearchFlags.TEXT_ONLY,None)
                assert u2 and u2[0].has_tag(view.buf.get_tag_table().lookup('user'))
                meta = view.buf.get_start_iter().forward_search('Worked for',Gtk.TextSearchFlags.TEXT_ONLY,None)
                assert meta and meta[0].has_tag(view.buf.get_tag_table().lookup('meta'))
            # Every line wraps, as in a terminal: a wide table row or box edge
            # never makes the transcript wider than its pane, or scroll it sideways.
            wide = 'Intro\n│ '+'a wide table cell '*30+'│\n╭'+'─'*400+'╮\nAnswer\n› \n'
            with patch.object(w,'visible_text',return_value=wide):
                view.refresh()
                yield 200
                view.to_bottom()
                yield 150
                h = view.scroll.get_hadjustment()
                h.set_value(200)
                assert h.get_value()==0 and h.get_upper()<=h.get_page_size()+1,(h.get_value(),h.get_upper(),h.get_page_size())
            view.refresh()
            if provider=='codex':
                with patch.object(src.term,'get_text_format',return_value='• Waiting for background terminal (18s)\n› ') as grid:
                    src.update()
                    view.refresh()
                    assert src.state=='working' and view.agent_activity()[0]=='Waiting for background terminal'
                    grid.return_value = 'Running tests\n› '
                    src.last_work = 0
                    src.codex_turn = 'turn-7'
                    src.update()
                    assert src.state=='working' and view.agent_activity()
                    grid.return_value = 'Proceed?\n› 1. Yes\n  2. No'
                    src.update()
                    assert src.state=='approval' and not view.agent_activity()
                    src.codex_turn = None
                    grid.return_value = '─ Worked for 19s ─\nDone\n› '
                    src.update()
                    assert src.state!='working' and not view.agent_activity()
                src.update()
                view.refresh()
            # Some questions arrive as messages with only the regular
            # composer on screen. Answering must leave the draft untouched.
            from relay.data import questions as reply_questions
            mark = {'codex':'›','claude':'❯','agy':'>'}[provider]
            prompt_line = mark+' '
            text = 'Which check?\n1. Unit tests\n2. Smoke test\n'+prompt_line
            if provider=='codex':
                text = 'Previous reply\n'+prompt_line
                src.question = reply_questions.Request('test-thread','request-7',
                                                       (('Which check?',('Unit tests','Smoke test')),))
            with patch.object(src.term,'get_text_format',return_value=text), \
                    patch.object(src,'cursor_line',return_value=(2,prompt_line)), \
                    patch.object(w,'_submit_payload') as deliver:
                src.draft.set_text('unfinished draft')
                view.refresh()
                assert view.reply_card.get_visible() and view.bottom.get_visible(),provider
                assert view.reply_card.get_next_sibling() is view.bottom,provider
                form = view.reply_card.get_child().get_child()
                options = [b for b in form if isinstance(b,Gtk.ToggleButton)]
                assert len(options)==2 and not form.get_last_child().get_sensitive()
                options[1].emit('clicked')
                assert form.get_last_child().get_sensitive()
                form.get_last_child().emit('clicked')
                deliver.assert_called_once()
                assert deliver.call_args.args[2]=='My answer: Smoke test'
                assert src.draft.get_text(*src.draft.get_bounds(),True)=='unfinished draft'
                src.draft.set_text('')
                src.question = None
            view.refresh()
            # Exercise each harness through the live chat, with no real answer sent.
            questions = {
                'codex': '  Question 1/1 (1 unanswered)\n  What next?\n\n  › 1. Test\n    2. Build\n\n'
                         '  tab to add notes | enter to submit answer | esc to interrupt',
                'claude': 'What next?\n❯ 1. Test\n  2. Build\nEnter to select',
                'agy': 'What next?\n > Test\n   Build\n↑/↓ navigate · enter select',
            }
            with patch.object(src.term,'get_text_format',return_value='Previous reply\n'+questions[provider]) as grid, \
                    patch.object(src.term,'feed_child') as feed:
                view.refresh()
                assert view.choice.get_visible() and view.current_menu and src.direct=='choice',provider
                assert 'What next?' not in view.last and 'Previous reply' in view.last
                card = view.choice.get_first_child()
                choices = next(child for child in card if isinstance(child,Gtk.Box) and
                               isinstance(child.get_first_child(),Gtk.Button))
                assert len(list(choices))==2
                choices.get_first_child().emit('clicked')
                feed.assert_called_once_with(b'\r')
                if provider=='codex':
                    feed.reset_mock()
                    card.get_last_child().get_first_child().emit('clicked')
                    feed.assert_called_once_with(b'\t')
                    grid.return_value = grid.return_value.replace('tab to add notes','› Office 12\n  tab or esc to clear notes')
                    view.refresh()
                    assert view.current_menu.answer=='Office 12' and 'Office 12' not in view.last
                    feed.reset_mock()
                    view.choice.get_first_child().get_last_child().get_last_child().emit('clicked')
                    feed.assert_called_once_with(b'\r')
                    grid.return_value = ('Previous reply\n  Would you like to run the following command?\n'
                                         '  Reason: May I run tests?\n  $ cargo test\n› 1. Yes, proceed (y)\n'
                                         '  2. Yes, and don’t ask again for commands that start with `cargo test'
                                         +'\n     --package example'*24+'` (a)\n  3. No, cancel (esc)\n'
                                         '  Press enter to confirm or esc to cancel')
                    view.refresh()
                    assert view.choice.get_visible() and view.current_menu.kind=='approval'
                    assert 'Reason:' not in view.last and 'Would you like' not in view.last
                    # A short tile must be able to shrink below the card's
                    # natural height, without moving the controls off-screen.
                    minimum = view.pane.measure(Gtk.Orientation.VERTICAL,420).minimum
                    assert minimum<260, ('approval minimum',minimum)
                    yield 90
                    ok,bounds = view.choice_scroll.compute_bounds(view)
                    assert ok and bounds.get_y()>=0 and bounds.get_y()+bounds.get_height()<=view.get_height()+1
                    complete = grid.return_value
                    grid.return_value = complete.split('  2. Yes')[0]
                    view.refresh()
                    assert view.choice.get_visible() and 'Would you like' not in view.last
                    feed.reset_mock()
                    view.choice.get_first_child().answer_target.emit('clicked')
                    feed.assert_not_called()
                    grid.return_value = complete.replace('› 1.', '  1.').replace('  3. No','› 3. No')
                    view.refresh()
                    yield 100
                    target = view.choice.get_first_child().answer_target
                    ok,row = target.compute_bounds(view.choice_scroll)
                    assert ok and row.get_y()>=-1 and row.get_y()+row.get_height()<=view.choice_scroll.get_height()+1, (
                        row.get_y(),row.get_height(),view.choice_scroll.get_height())
            view.show_panel(None,src.screen(),src.cursor_line())
            view.refresh()
            if provider=='claude':
                # Settings can switch directly to a numbered picker, without
                # an intervening chat prompt or a second redraw.
                picker = '▔'*60+'\n  Select model\n  ❯ 1. Default\n    2. Sonnet\n↑/↓ to navigate · enter to save · esc to cancel'
                with patch.object(w,'visible_text',return_value=picker),patch.object(src,'cursor_line',return_value=(2,'  ❯ 1. Default')):
                    src.direct = 'screen'
                    view.refresh()
                    assert src.direct=='choice' and view.current_menu.selected.number==1
                view.show_panel(None,src.screen(),src.cursor_line())
                view.refresh()
                # A transient missing spinner should neither unpin the pill
                # nor flag completion. An actual end-of-turn row wins at once.
                with patch.object(src.term,'get_text_format',return_value='* Proofing…\n❯ ') as grid:
                    # A contents-changed redraw precedes the 750ms status poll.
                    view.refresh()
                    assert view.pill.shown and view.pill_words=='Proofing'
                    assert src.state=='working'
                    grid.return_value='✳ Proofing… (12s)\n❯ '
                    view.refresh()
                    assert '12s' in view.pill_meta.get_text() and 'Proofing' not in view.last
                    grid.return_value='\n❯ '
                    src.update()
                    assert src.state=='working'
                    grid.return_value='✻ Brewed for 12s\n❯ '
                    src.update()
                    assert src.state!='working'
                with patch.object(w,'visible_text',return_value='## Results\n\n- Read [docs](README.md)\n- Visit https://example.org/path.\n❯ '):
                    view.refresh()
                    yield 100
                    assert len(view.links)==2
                    with patch.object(view,'open_link') as launched:
                        for offset,(_,url) in view.links.items():
                            rc = view.output.get_iter_location(view.buf.get_iter_at_offset(offset))
                            x,y = view.output.buffer_to_window_coords(Gtk.TextWindowType.WIDGET,rc.x,rc.y)
                            view.link_pressed(None,1,x+1,y+3)
                            view.link_released(None,1,x+1,y+3)
                            launched.assert_called_with(url)
                    with patch.object(src.term,'feed_child') as feed:
                        for buf in (view.buf,src.draft):
                            if buf is src.draft:
                                buf.set_text('draft selection')
                            buf.select_range(*buf.get_bounds())
                            assert w.key(None,Gdk.KEY_c,0,ctrl)
                            feed.assert_not_called()
                            buf.place_cursor(buf.get_end_iter())
                        src.draft.set_text('')
                        for n in (1,2):
                            assert w.key(None,Gdk.KEY_c,0,ctrl)
                            assert feed.call_count==n and feed.call_args.args[0]==b'\x03'
                view.refresh()
                # Exercise native interactive surfaces without sending a live approval.
                with patch.object(w,'visible_text',return_value='Earlier reply\nDo you want to proceed?\n  $ pytest\n❯ 1. Yes\n  2. No') as screen:
                    view.refresh()
                    yield 120
                    assert view.choice.get_visible() and not view.panel.get_visible()
                    assert 'Earlier reply' in view.last and '1. Yes' not in view.last
                    # Confirm from another window and from the keyboard with a fake PTY.
                    with patch.object(src,'screen',return_value=screen.return_value), patch.object(src.term,'feed_child') as feed:
                        from relay.agents import approvals
                        previous = other.active
                        compact = other.approval_card(src,compact=True,menu=view.current_menu)
                        compact.get_last_child().get_first_child().get_child().emit('clicked')
                        feed.assert_called_once_with(approvals.ENTER)
                        assert other.active is previous and w.active is src
                        src.confirmed = None
                        assert w.key(None,Gdk.KEY_Return,0,0)
                        assert feed.call_count==2
                        src.confirmed = None
                    if os.environ.get('SHOT'):
                        subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-approval.png'],check=True)
                    screen.return_value = 'Earlier reply\nWhich options?\n❯ 1. [x] One\n  2. [ ] Two\nSpace to toggle · Enter to submit'
                    view.refresh()
                    assert view.current_menu.multi and not view.panel.get_visible()
                    src.direct = 'slash'
                    screen.return_value = 'Earlier reply\n❯ /co\n  /cost  Check usage\n❯ /config  Settings'
                    with patch.object(src,'cursor_line',return_value=(5,'❯ /co')):
                        view.refresh()
                        yield 120
                        assert view.slash_box.get_visible() and not view.panel.get_visible()
                        assert view.current_slash.selected_index==1 and not view.choice.get_visible()
                        if os.environ.get('SHOT'):
                            subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-slash.png'],check=True)
                    with patch.object(src,'cursor_line',return_value=(3,'❯ /')):
                        stable = view.last
                        for index in (0,8,23,3):
                            rows = [('❯ ' if n==index else '  ')+f'/cmd-{n}  Details' for n in range(24)]
                            screen.return_value = 'Earlier reply\n❯ /\n'+'\n'.join(rows)
                            view.refresh()
                            yield 90
                            selected = list(view.slash_listing)[index]
                            adj = view.slash_scroll.get_vadjustment()
                            a = selected.get_allocation()
                            assert selected.has_css_class('selected')
                            assert adj.get_value()<=a.y and a.y+a.height<=adj.get_value()+adj.get_page_size()+1
                            assert view.last==stable
                        yield 250  # A pause between arrows must not weaken repaint protection.
                        screen.return_value = ''
                        view.refresh()
                        assert view.slash_box.get_visible() and view.last==stable
                    screen.return_value = 'Earlier reply\n❯ '
                    view.refresh()
                    assert view.slash_box.get_visible() and view.last==stable
                    yield 310
                    assert not src.direct and view.bottom.get_visible()
                # Feed a synthetic stream to the same button used on the desktop.
                recorder = Path(tmp)/'audio-fixture'
                recorder.write_text('#!'+sys.executable+'\nimport sys,time,signal\nsignal.signal(signal.SIGINT,lambda *_:sys.exit())\nwhile True:\n sys.stdout.buffer.write(bytes([0,8,0,248])*400)\n sys.stdout.flush()\n time.sleep(.05)\n')
                recorder.chmod(0o700)
                with patch.dict(os.environ,RELAY_RECORDER=str(recorder),RELAY_VOICE_MODEL=str(recorder)), patch('relay.ui.dictation.transcribe',return_value='Mic test') as transcribe:
                    view.mic.emit('clicked')
                    yield 1250
                    assert view.voice.recording and view.waveform.get_mapped()
                    assert view.voice_preview.get_text()=='Mic test' and not src.draft.get_char_count()
                    assert max(view.waveform.samples)>0 and view.mic.has_css_class('recording')
                    view.mic.emit('clicked')
                    yield 300
                    assert not view.voice.state and src.draft.get_text(*src.draft.get_bounds(),True)=='Mic test'
                    assert w.key(None,Gdk.KEY_D,0,ctrl|Gdk.ModifierType.SHIFT_MASK)
                    yield 150
                    assert view.voice.recording
                    w.key(None,Gdk.KEY_Escape,0,0)
                    yield 180
                    assert not view.voice.state and transcribe.call_count==2
                    assert not view.voice_preview.get_visible()
                    src.draft.set_text('')
                    # Leave while dictating and come back during transcription.
                    import threading
                    gate = threading.Event()
                    transcribe.side_effect = lambda *_: gate.wait(4) and 'Returned draft'
                    view.mic.emit('clicked')
                    yield 280
                    voice = view.voice
                    assert voice.recording and voice.last_signal
                    w.select(w.sessions[0])
                    w.select(src)
                    view = w.composer
                    try:
                        assert view.voice is voice and voice.state=='transcribing'
                        assert not view.mic.get_sensitive()
                    finally:
                        gate.set()
                    for _ in range(50):
                        if not voice.state:
                            break
                        yield 25
                    assert src.draft.get_text(*src.draft.get_bounds(),True)=='Returned draft'
                    assert view.mic.get_sensitive()
                    src.draft.set_text('')
                # An existing CLI draft must survive both Enter and explicit review.
                src.draft.set_text('Separate draft')
                with patch.object(src,'screen',return_value='❯ Already here'), patch.object(
                        src,'cursor_line',return_value=(14,'❯ Already here')), patch.object(
                        src.term,'paste_text') as paste, patch.object(src.term,'feed_child') as send:
                    w.send_live()
                    assert not src.direct and view.bottom.get_visible()
                    w.insert_draft()
                    assert src.direct=='input' and 'Already here' in view.menu_label.get_text()
                    assert src.draft.get_text(*src.draft.get_bounds(),True)=='Separate draft'
                    paste.assert_not_called()
                    send.assert_not_called()
                src.draft.set_text('')
                view.show_panel(None,'❯ ',(2,'❯ '))
                logo = ' ▐▛███▛█   Claude Code\n▝▜██████▀  Model\n ▝▝   ▝▝   Folder'
                with patch.object(w,'visible_text',return_value=logo+'\n❯ ') as screen:
                    view.refresh()
                    yield 100
                    assert view.buf.get_text(*view.buf.get_bounds(),True)==logo
                    view.page(False)
                    assert view.follow, 'Page Up on a short response blocked following'
                    screen.return_value='\n'.join('terminal line '+str(i) for i in range(100))
                    view.refresh()
                    yield 200
                    adj = view.scroll.get_vadjustment()
                    assert adj.get_upper()>adj.get_page_size()
                    assert adj.get_value()+adj.get_page_size()>=adj.get_upper()-1,(adj.get_value(),adj.get_page_size(),adj.get_upper(),view.follow)
                    # A CLI can clear and rebuild its grid in several frames.
                    stable = screen.return_value
                    last,offset = view.last,adj.get_value()
                    for incomplete in ('', '\n'.join(stable.splitlines()[:-6])):
                        screen.return_value = incomplete
                        view.refresh()
                        yield 45
                        assert view.last==last and abs(adj.get_value()-offset)<2
                    screen.return_value = stable+'\nStreaming'
                    view.refresh()
                    assert view.last.endswith('Streaming')
                    yield 200
                    assert adj.get_value()+adj.get_page_size()>=adj.get_upper()-1
                    from types import SimpleNamespace
                    wheel = SimpleNamespace(get_unit=lambda:Gdk.ScrollUnit.WHEEL)
                    bottom = adj.get_value()
                    view.wheel(wheel,0,-1)
                    yield 150
                    assert adj.get_value()<bottom and not view.follow
                    view.wheel(wheel,0,1)
                    yield 150
                    assert view.follow
                    w.key(None,Gdk.KEY_Page_Up,0,0)
                    yield 100
                    pos = adj.get_value()
                    assert not view.follow
                    stable = screen.return_value
                    screen.return_value = ''
                    view.refresh()
                    yield 45
                    assert abs(adj.get_value()-pos)<2
                    screen.return_value = stable+'\nnew output'
                    view.refresh()
                    yield 160
                    assert abs(adj.get_value()-pos)<2,(pos,adj.get_value())
                    w.select(w.sessions[0])
                    w.select(src)
                    view = w.composer
                    yield 250
                    adj = view.scroll.get_vadjustment()
                    assert not view.follow and abs(adj.get_value()-pos)<2,(pos,adj.get_value())
                    w.key(None,Gdk.KEY_Page_Down,0,0)
                    w.key(None,Gdk.KEY_Page_Down,0,0)
                    assert view.follow
                view.refresh()
            Path(str(exe)+'.next').touch()
            yield 180
            assert 'echo hello' in view.last
            assert '## ' not in view.buf.get_text(*view.buf.get_bounds(),True)
            added = view.buf.get_start_iter().forward_search('+new title',Gtk.TextSearchFlags.TEXT_ONLY,None)
            assert added and added[0].has_tag(view.buf.get_tag_table().lookup('added'))
            assert len(view.images)==1 and view.images[0][1].get_paintable()
            assert 'echo hello' in view.buf.get_text(*view.buf.get_bounds(),True)
            from gi.repository import Gio
            src.draft.set_text('First line\nSecond line\nThird line')
            src.draft.place_cursor(src.draft.get_end_iter())
            view.editor.scroll_mark_onscreen(src.draft.get_insert())
            yield 180
            assert view.editor.get_vadjustment().get_value()==0
            src.draft.set_text('')
            assert view.attachments.add_files([Gio.File.new_for_path(str(Path(tmp)/'example.png'))])
            assert not src.draft.get_char_count()
            yield 180
            assert next(iter(view.attachments.previews.values())).get_paintable()
            view.attachments.clear()
            assert not view.attachments.get_visible()
            clipboard = w.get_clipboard()
            clipboard.set(Gdk.Texture.new_for_pixbuf(icon))
            w.key(None,Gdk.KEY_v,0,ctrl)
            yield 250
            assert len(src.dropped)==1 and not src.draft.get_char_count()
            assert next(iter(view.attachments.previews.values())).get_paintable()
            assert next(iter(src.dropped.values())).stat().st_mode & 0o777==0o600
            clipboard.set('What should I test next?')
            w.key(None,Gdk.KEY_V,0,ctrl|Gdk.ModifierType.SHIFT_MASK)
            yield 160
            assert src.draft.get_text(*src.draft.get_bounds(),True)=='What should I test next?'
            src.status.write_text('working')
            app.poll()
            view.indicator()
            yield 80
            phase=view.pill_loader.t
            yield 90
            assert view.pill_loader.get_visible() and phase!=view.pill_loader.t,(phase,view.pill_loader.t,src.state,view.pill_loader.get_visible(),view.get_mapped())
            assert view.pill.shown and view.pill_words=='Thinking','working pill hidden'
            assert not view.pill_text.get_layout().is_ellipsized()
            adj = view.scroll.get_vadjustment()
            assert view.follow and adj.get_value()+adj.get_page_size()>=adj.get_upper()-1,(
                provider,adj.get_value(),adj.get_page_size(),adj.get_upper(),view.follow)
            assert not view.status.get_text()
            assert view.stop_btn.get_visible(),'stop button hidden while working'
            for widget in (w.alerts,w.color_button,view.insert,view.mic,view.stop_btn):
                assert widget.get_width()==widget.get_height()>=22, (
                    widget.get_tooltip_text(),widget.get_width(),widget.get_height())
            assert w.cache[('row',src)].liquid.active,'working row has no liquid'
            if provider=='claude':
                with patch.object(w,'visible_text',return_value='Answer\n✽ Fermenting… (21s · 1.2k tokens)\n❯ '):
                    view.refresh()
                    view.indicator()
                    assert view.pill_words=='Fermenting' and '1.2k tokens' in view.pill_meta.get_text()
                    assert 'Fermenting' not in view.last and not view.status.get_text()
                view.refresh()
                # Queue a follow-up while working, then cancel it cleanly.
                saved_draft = src.draft.get_text(*src.draft.get_bounds(),True)
                saved_dropped = dict(src.dropped)
                original = Path(tmp)/'example.png'
                assert view.attachments.add_files([Gio.File.new_for_path(str(original))])
                for _ in range(40):
                    if not view.attachments.pending:
                        break
                    yield 25
                assert not view.attachments.pending
                src.draft.set_text('Queued follow-up\nsecond line')
                w.send_live()
                assert len(src.queue)==1 and view.queue_box.get_visible(), (
                    src.state,src.direct,src.sending,view.sending,view.voice.state,
                    view.attachments.pending,src.agent_active(),w.composer is view,len(src.queue))
                w.cancel_queued(src,src.queue[0]['id'])
                assert not src.queue and not view.queue_box.get_visible()
                assert original.exists() and all(path.exists() for path in saved_dropped.values())
                assert view.attachments.strip.get_parent() is not None
                for path in saved_dropped.values():
                    assert view.attachments.add_files([Gio.File.new_for_path(str(path))])
                yield 150
                assert view.attachments.get_visible()
                src.draft.set_text(saved_draft)
            if os.environ.get('SHOT'):
                subprocess.run([os.environ['SHOT'],'-window','root',f'/tmp/relay-live-{provider}.png'],check=True)
            src.status.write_text('unknown')
            app.poll()
            if provider!='claude':
                view.attachments.clear()
            from relay.ui import attachments
            expected = attachments.payload(src,'What should I test next?')
            view.indicator()
            view.actions()
            yield 100
            assert {row.action_item.value for row in w.action_list if isinstance(row,Gtk.ListBoxRow)}=={'echo test','echo hello','example.png'}
            w.key(None,Gdk.KEY_Escape,0,0)
            w.message_actions('› setup\n! npm install\n! npm test\n› verify\n! npm test\n! npm run lint\n❯ ',Path(tmp))
            yield 180
            assert w.action_list.get_selected_row().action_item.value=='npm test'
            assert w.action_list.get_row_at_index(0).get_header().get_text().startswith('Latest reply')
            assert w.action_list.get_row_at_index(2).get_header().get_text().startswith('Previous reply')
            if os.environ.get('SHOT'):
                subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-groups.png'],check=True)
            w.key(None,Gdk.KEY_Up,0,0)
            assert w.action_list.get_selected_row().action_item.value=='npm test'
            w.key(None,Gdk.KEY_Escape,0,0)
            if provider=='codex':
                with patch.object(chats,'live_key',return_value=(provider,str(uuid4()))), patch.object(
                        chats,'recent_replies',return_value=[('latest','! npm test'),('old','! npm install')]):
                    w.run_selection()
                    for _ in range(80):
                        yield 25
                        if w.action_list is not None and w.action_list.get_row_at_index(1) is not None:
                            break
                    assert w.action_list.get_selected_row().action_item.value=='npm test'
                    assert w.action_list.get_row_at_index(1).action_item.value=='npm install'
                    w.dismiss_actions()
            if not w.composer:
                w.compose()
            assert w.composer.editor.get_buffer().get_char_count()>0
            yield 180
            assert not w.composer.attachments.pending
            w.send_live()
            yield 220
            for _ in range(40):
                if Path(str(exe)+'.received').exists():
                    break
                yield 25
            assert Path(str(exe)+'.received').read_text()==expected
            assert not src.dropped and 'clip-' not in w.composer.last
            for _ in range(40):
                if w.composer and 'Streaming the' in w.composer.last:
                    break
                yield 25
            assert w.composer and 'Streaming the' in w.composer.last
            Path(str(exe)+'.finish').touch()
            for _ in range(40):
                yield 25
                if 'Streaming the rest.' in w.composer.last:
                    break
            assert 'Streaming the rest.' in w.composer.last
            if provider=='claude':
                # Up arrow recalls sent prompt; Down restores unsent draft.
                src.draft.set_text('in progress')
                src.draft.place_cursor(src.draft.get_start_iter())
                assert w.navigate_history(True)
                assert src.draft.get_text(*src.draft.get_bounds(),True)=='What should I test next?'
                assert w.navigate_history(False)
                assert src.draft.get_text(*src.draft.get_bounds(),True)=='in progress'
                src.draft.set_text('')
            src.draft.set_text('Leave this prompt for review')
            w.insert_draft()
            for _ in range(80):
                yield 25
                if w.composer and src.direct=='input' and not src.draft.get_char_count():
                    break
            # Input mode must survive the moment before the CLI echoes the paste.
            for _ in range(12):
                yield 25
                assert src.direct=='input'
            assert w.composer and src.direct=='input' and not src.draft.get_char_count()
            w.run_selection()
            assert w.action_list is not None
            w.remove(src)
            assert not w.action_list and w.active.term.is_sensitive()
        # Prove that updates larger than a terminal viewport survive in both
        # VTE scrollback and a verified alternate-screen conversation.
        lines = [f'Answer line {i:03d}.' for i in range(1,141)]
        for alternate in (False,True):
            exe = Path(tmp)/'codex'
            exe.write_text('#!'+os.environ['SHELL']+'\n'+
                    ('printf "\\033[?1049h"\n' if alternate else '')+
                    'printf "› Question\\r\\n"\nwhile [ ! -f "$0.burst" ]; do sleep 0.03; done\n'+
                    'printf "'+'\\r\\n'.join(lines)+'\\r\\n› "\nsleep 8\n')
            exe.chmod(0o700)
            start = Path(str(exe)+'.burst')
            with patch.object(chats,'live_key',return_value=('codex',str(uuid4()))), patch.object(
                    chats,'recent_replies',return_value=[('Question','\n'.join(lines))]):
                w.new(['codex'],cwd=Path(tmp))
                yield 330
                assert w.composer and w.composer.brand.provider=='codex'
                start.touch()
                for _ in range(60):
                    yield 35
                    if w.composer.last.count('Answer line')==140:
                        break
                assert w.composer.last.splitlines()[-140:]==lines, (alternate,len(w.composer.last))
                w.remove(w.active)
                start.unlink()
    w.new([os.environ['SHELL'],'-c','echo "$ echo relay-run-ok"; sleep 8'],w.path/'tests')
    yield 450
    src = w.active
    clipboard = w.get_clipboard()
    clipboard.set('clipboard-original')
    src.term.select_all()
    assert src.term.get_text_selected(Vte.Format.TEXT).strip()=='$ echo relay-run-ok'
    assert w.key(None,Gdk.KEY_Return,0,ctrl)
    yield 700
    cmd = w.active
    assert 'relay-run-ok' in cmd.term.get_text_format(Vte.Format.TEXT)
    assert cmd.pid and cmd.argv is None
    assert cmd.directory()==w.path/'tests'
    contents = []
    clipboard.read_text_async(None, lambda c,res:contents.append(c.read_text_finish(res)))
    yield 150
    assert contents==['clipboard-original']
    w.remove(cmd)
    w.remove(src)
    w.new([os.environ['SHELL'],'-c','echo "▶ echo first ◀"; echo "▶ echo chosen ◀"; sleep 10'])
    yield 400
    src = w.active
    w.key(None,Gdk.KEY_Return,0,ctrl)
    assert w.action_list and len(list(w.action_list))==2
    w.key(None,Gdk.KEY_Down,0,0)
    w.key(None,Gdk.KEY_Return,0,0)
    yield 500
    assert 'chosen' in w.active.term.get_text_format(Vte.Format.TEXT) and w.active!=src
    w.remove(w.active)
    w.remove(src)
    w.new([os.environ['SHELL'],'-c','echo "▶ echo single ◀"; sleep 10'])
    yield 350
    src = w.active
    w.key(None,Gdk.KEY_Return,0,ctrl)
    yield 450
    assert w.active!=src and 'single' in w.active.term.get_text_format(Vte.Format.TEXT)
    w.remove(w.active)
    w.remove(src)
    with tempfile.TemporaryDirectory() as tmp:
        from gi.repository import GdkPixbuf
        root=Path(tmp)
        pix=GdkPixbuf.Pixbuf.new_from_file_at_scale(str(ICONS/'folder-open.svg'),128,128,True)
        pix.savev(str(root/'folder.png'),'png',[],[])
        report = root/'report.md'
        report.write_text('# Session report\n\n**Relay** ran the tests. Here is the `folder.png` asset.\n\n'
                          '![Local image](folder.png)\n\n| Feature | Result |\n|---|---|\n| Preview | Passed |\n'
                          '\n```bash\nnpm test\n```')
        w.new([os.environ['SHELL'],'-c','printf "%s\\n" "! echo claude-ok" "![Asset](folder.png)" "[Report](report.md)"; sleep 20'],root)
        yield 400
        src=w.active
        w.key(None,Gdk.KEY_Return,0,ctrl)
        assert [row.action_item.kind for row in w.action_list]==['Run','Preview','Preview']
        if os.environ.get('SHOT'):
            yield 220
            subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-options.png'],check=True)
        w.key(None,Gdk.KEY_Down,0,0)
        w.key(None,Gdk.KEY_Return,0,0)
        yield 230
        child=w.read_scroll.get_child().get_child()
        assert isinstance(child,Gtk.Picture) and child.get_paintable()
        w.key(None,Gdk.KEY_Escape,0,0)
        w.key(None,Gdk.KEY_Return,0,ctrl)
        w.key(None,Gdk.KEY_Up,0,0)
        w.key(None,Gdk.KEY_Return,0,0)
        yield 350
        view=w.read_scroll.get_child().get_child()
        assert any(isinstance(item,Gtk.Picture) and item.get_paintable() for item in view)
        assert any(isinstance(item,Gtk.Label) and 'Session report' in item.get_text() for item in view)
        if os.environ.get('SHOT'):
            subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-report.png'],check=True)
        w.key(None,Gdk.KEY_Escape,0,0)
        w.key(None,Gdk.KEY_Return,0,ctrl)
        w.key(None,Gdk.KEY_Return,0,0)
        yield 450
        assert w.active!=src and 'claude-ok' in w.active.term.get_text_format(Vte.Format.TEXT)
        w.remove(w.active)
        w.key(None,Gdk.KEY_M,0,ctrl|Gdk.ModifierType.SHIFT_MASK)
        assert w.reader and w.active==src
        w.key(None,Gdk.KEY_Escape,0,0)
        w.remove(src)
    w.run_text('echo first\necho second',w.path,True)
    dialog = next(d for d in Gtk.Window.list_toplevels() if d.get_transient_for()==w)
    assert dialog.get_title()=='Run in a new terminal'
    dialog.destroy()
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp)/'claude'
        exe.write_text('#!'+os.environ['SHELL']+'\nprintf "%s\\n" "$@" > "'+tmp+'/args"\nsleep 8\n')
        exe.chmod(0o700)
        items = [chats.Chat(p,str(uuid4()),w.path,title,__import__('time').time()-age,None,'Example')
                 for p,title,age in [('codex','Build artifact previews',45),('claude','Terminal search and navigation',3600),
                                      ('agy','Investigate workspace focus',88000)]]
        with patch.dict(os.environ,PATH=tmp+':'+os.environ['PATH']), patch.object(chats,'history',return_value=(items,[])):
            w.history()
            yield 500
            d = next(d for d in Gtk.Window.list_toplevels() if d.get_transient_for()==w)
            panel = d.get_child()
            search = panel.get_first_child()
            controls = search.get_next_sibling()
            results = controls.get_next_sibling().get_next_sibling().get_child()
            if isinstance(results,Gtk.Viewport):
                results = results.get_child()
            assert results.get_row_at_index(2).chat==items[2]
            if os.environ.get('SHOT'):
                subprocess.run([os.environ['SHOT'],'-window','root','/tmp/relay-chats.png'],check=True)
            results.get_row_at_index(2).get_child().get_last_child().get_prev_sibling().get_prev_sibling().emit("clicked")
            assert results.get_row_at_index(2) is None
            controls.get_first_child().get_next_sibling().emit("clicked")
            assert results.get_row_at_index(0).chat==items[2]
            results.get_row_at_index(0).get_child().get_last_child().emit("clicked")
            controls.get_first_child().emit("clicked")
            assert results.get_row_at_index(2).chat==items[2]
            search.set_text('Claude')
            row = results.get_row_at_index(0)
            assert row.chat==items[1]
            row.get_child().get_last_child().emit('clicked')
            yield 550
            args = agent_args(Path(tmp)/'args')
            # No handoff kept: it reads the last messages, from a snapshot it's allowed to open.
            assert args[:2]==['--resume',items[1].id] and 'excerpts from an earlier chat at' in args[-1]
            snapshot = Path(args[-1].split(' at ',1)[1].split(', for this project')[0])
            assert f'--add-dir={snapshot.parent}' in args and list(snapshot.parent.iterdir())==[snapshot]
            assert w.active.chat==items[1]
            w.remove(w.active)
            from relay.data.archive import FORTNIGHT
            recovery = chats.Chat('codex',str(uuid4()),w.path,'Previous design',1,None,'Recovery fixture')
            app.library.sync(w.path,[recovery],now=1)
            app.library.sync(w.path,[recovery],now=1+2*FORTNIGHT)
            w.history()
            yield 450
            d = next(d for d in Gtk.Window.list_toplevels() if d.get_transient_for()==w)
            controls = d.get_child().get_first_child().get_next_sibling()
            controls.get_first_child().get_next_sibling().get_next_sibling().emit('clicked')
            results = controls.get_next_sibling().get_next_sibling().get_child()
            if isinstance(results,Gtk.Viewport):
                results = results.get_child()
            row = results.get_row_at_index(0)
            assert row.chat.title==recovery.title
            assert 'Recovery fixture' in row.chat.path.read_text()
            row.get_child().get_last_child().get_prev_sibling().emit('clicked')
            yield 450
            args = agent_args(Path(tmp)/'args')
            # A copy alone in its own folder, so the agent sees no other snapshot.
            copy = Path(args[-1].split(' at ',1)[1].split(', for this project')[0])
            assert args[0]=='--append-system-prompt' and copy!=row.chat.path
            assert copy.read_text()==row.chat.path.read_text() and f'--add-dir={copy.parent}' in args
            assert w.active.chat is None
            w.remove(w.active)
    w.close_tab()
    w.dialog.response(2)
    assert len(w.sessions)==1
    other.ask_close()
    other.dialog.response(2)
    assert len(app.projects)==1
    passed = True
    app.quit()
it=steps()
def tick():
    try:
        GLib.timeout_add(next(it),tick)
    except StopIteration:
        pass
    except Exception:
        app.quit()
        raise
    return False
GLib.timeout_add(900,tick)
app.run(['smoke'])
assert passed
print('Smoke passed')
