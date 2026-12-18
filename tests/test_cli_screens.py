"""CLI-owned screens, footer hints and particle effects, from real CLI captures.

Each fixture pair is one moment of a real CLI in Relay's VTE: the text grid
(.txt), the HTML export (.html) and the caret (.cursor), with personal details
replaced by same-width placeholders."""
import ast
from types import SimpleNamespace as NS
import unittest
from pathlib import Path

from relay.agents import approvals, parsing

FIXTURES = Path(__file__).parent/'fixtures'


def capture(name):
    text = (FIXTURES/f'{name}.txt').read_text()
    html = (FIXTURES/f'{name}.html').read_text()
    cursor = ast.literal_eval((FIXTURES/f'{name}.cursor').read_text())
    return text,html,cursor


class CliScreens(unittest.TestCase):
    def test_unknown_caret_and_prompt_cannot_accept_a_paste(self):
        for provider,mark in (('claude','❯'),('codex','›'),('agy','>')):
            brand = parsing.BRANDS[provider]
            self.assertFalse(parsing.prompt_ready('Example\n'+mark+' ',(0,'Settings'),brand))
            self.assertFalse(parsing.prompt_ready('New CLI\n⚡ ',(2,'⚡ '),brand))

    def test_controls_survive_wrapping_and_keycap_changes(self):
        from relay.agents.activity import voice_status
        for key in ('F6 mute','[F6] mute','F6: mute','F6 to mute'):
            screen = '> \nLIVE 00:42 · Listening\n  '+key
            self.assertEqual(voice_status('agy',screen),'Listening')
        for key in ('F9 mute','[F9] mute','F9: mute','F9 to mute'):
            screen = '› \nVOICE ● listen\n  '+key
            self.assertEqual(voice_status('codex',screen),'Listening')
        self.assertIsNone(voice_status('codex','› \nYou can end a call using /voice stop'))

    def test_braille_in_real_drafts_and_replies_survives(self):
        for brand,mark in [('claude','❯'),('codex','›'),('agy','>')]:
            line = mark+' ⠋'
            self.assertFalse(parsing.prompt_is_empty(line,(3,line),parsing.BRANDS[brand]))
            self.assertEqual(parsing.response('Letter ⠋ here\n'+mark+' ',(2,mark+' ')),'Letter ⠋ here')

    def test_navigation_hints_survive_minor_cli_changes(self):
        for separators in (' · ','  |  ',' • ','  │  '):
            hints = separators.join(['[↑/↓] navigate','[Enter] choose','[Esc] cancel'])
            self.assertTrue(parsing.cli_owns_screen('Options\nOne\nTwo\n'+hints,None,parsing.BRANDS['codex']))
        self.assertFalse(parsing.cli_owns_screen('Here is how to proceed\nUse Enter to confirm when ready.\nDone.',
                                                  None,parsing.BRANDS['codex']))

    def test_prompts_are_not_cli_screens(self):
        for name,brand in (('claude-prompt','claude'),('codex-prompt','codex'),('agy-prompt','agy')):
            text,_,cursor = capture(name)
            with self.subTest(name=name):
                self.assertFalse(parsing.cli_owns_screen(text,cursor,parsing.BRANDS[brand]))
                self.assertTrue(parsing.prompt_is_empty(text,cursor,parsing.BRANDS[brand]))
                self.assertTrue(parsing.prompt_ready(text,cursor,parsing.BRANDS[brand]))

    def test_claude_effort_slider_is_an_inline_card(self):
        text,html,cursor = capture('claude-effort')
        self.assertTrue(parsing.cli_owns_screen(text,cursor,parsing.BRANDS['claude']))
        rows = text.splitlines()
        start,end,hints,full = parsing.cli_region(text)
        self.assertFalse(full)
        self.assertEqual(rows[start].strip(),'Effort')
        self.assertTrue(all('Claude Code v' not in r for r in rows[start:end]))
        self.assertEqual(parsing.relay_hints(rows[hints:end]),
                         '← →  adjust     s  use this session only     Enter  save     Esc  cancel')
        # The HTML export lines up with the text grid, and keeps the selection's emphasis.
        runs = parsing.screen_runs(html)
        for i in range(start,hints):
            self.assertEqual(''.join(t for t,_ in runs[i]).rstrip(),rows[i].rstrip())
        levels = next(i for i in range(start,hints) if 'medium' in rows[i] and 'xhigh' in rows[i])
        chosen = [(t,a) for t,a in runs[levels] if 'weight="bold"' in a]
        self.assertEqual([t.strip() for t,_ in chosen],['high'])
        self.assertIn('foreground="#',chosen[0][1])

    def test_buddy_is_a_full_page_with_its_title(self):
        text,html,cursor = capture('claude-buddy')
        self.assertTrue(parsing.cli_owns_screen(text,cursor,parsing.BRANDS['claude']))
        rows = text.splitlines()
        start,end,hints,full = parsing.cli_region(text)
        self.assertTrue(full)
        title,hint = parsing.cli_title(rows[start])
        self.assertEqual(title,'cc-plugin-buddy buddy')
        self.assertTrue(hint.startswith('esc to close'))
        self.assertIn('Enter  close',parsing.relay_hints(rows[hints:end]+[hint]))
        self.assertIn('Esc  close',parsing.relay_hints(rows[hints:end]+[hint]))

    def test_codex_warnings_name_keys_without_to(self):
        text,html,cursor = capture('codex-warnings')
        self.assertTrue(parsing.hint_row('k keep & next · esc dismiss & close · ^o copy'))
        self.assertTrue(parsing.cli_owns_screen(text,cursor,parsing.BRANDS['codex']))
        before,_,_ = capture('codex-prompt')
        start,end,hints,full = parsing.cli_region(text,before)
        self.assertTrue(any('Warnings' in r for r in text.splitlines()[start:hints]))
        # Plain prose with separators is not a key hint.
        self.assertFalse(parsing.hint_row('auto · Gemini 4 Neon · medium'))
        self.assertFalse(parsing.hint_row('Opus 5.5 with high effort · Claude Pro'))

    def test_antigravity_help_is_a_cli_screen(self):
        text,_,cursor = capture('agy-help')
        self.assertTrue(parsing.cli_owns_screen(text,cursor,parsing.BRANDS['agy']))
        start,end,hints,full = parsing.cli_region(text)
        self.assertTrue(any('Quick Reference' in r for r in text.splitlines()[start:end]))

    def test_codex_particles_never_read_as_input(self):
        # Codex's dismiss effect scatters braille dots over its prompt and footer.
        text = (FIXTURES/'codex-particles.txt').read_text()
        cursor = ast.literal_eval((FIXTURES/'codex-particles.cursor').read_text())
        self.assertTrue(any('\u2801'<=c<='\u28ff' for c in cursor[1]))
        codex = parsing.BRANDS['codex']
        self.assertTrue(parsing.prompt_is_empty(text,cursor,codex))
        body,footer = parsing.split_screen(text,cursor)
        self.assertFalse(any('\u2801'<=c<='\u28ff' for c in footer))
        self.assertIn('GPT-6.3-Astra high',footer)
        self.assertEqual(parsing.without_particles('›⠁Ask Codex   ⠈  ⠂⠁ x'),'› Ask Codex        x')
        # Spinners lead their line before a word, and art comes in runs: both stay.
        for kept in ('⠋ Orbiting... (8s · 950 tokens)','      ⠙ Working','⣿⣿⣿⡿⠏ art'):
            self.assertEqual(parsing.without_particles(kept),kept)


class FooterHints(unittest.TestCase):
    def shown(self,footer):
        parts,keys = parsing.footer_hints(footer)
        return ' | '.join(s for _,s in parts),sorted(keys)

    def test_only_honored_hints_are_shown(self):
        cases = {
            '● high · /effort   ·   ⏵⏵ auto mode on (shift+tab to cycle) · ← for agents':
                ('● high · /effort | ⏵⏵ auto mode on (shift+tab to cycle)',['shift+tab']),
            '⚠ 1 warning · f2 to view': ('⚠ 1 warning · f2 to view',['f2']),
            '? for shortcuts   ·   auto · Gemini 4 Neon · medium': ('auto · Gemini 4 Neon · medium',[]),
            'esc to interrupt · ctrl+t to show todos': ('esc to interrupt · ctrl+t to show todos',['ctrl+t']),
            '⏸ plan mode · enter to return · space to reply · hold space to speak · ctrl+x to remove · ? for short…':
                ('⏸ plan mode',[]),
            'press F6 to start voice': ('press F6 to start voice',[]),
            '↑/↓ to navigate · esc to cancel': ('↑/↓ to navigate · esc to cancel',['esc']),
        }
        for footer,expected in cases.items():
            with self.subTest(footer=footer):
                self.assertEqual(self.shown(footer),expected)

    def test_status_colors_use_the_original_text(self):
        parts,_ = parsing.footer_hints('⏵⏵ auto mode on (shift+tab to cycle) · ← for agents')
        self.assertEqual(parts[0][0],'⏵⏵ auto mode on (shift+tab to cycle) · ← for agents')


class SlashDismissal(unittest.TestCase):
    def test_completed_command_keeps_a_trailing_space(self):
        # Antigravity completes "/status" to "/statusline " with the caret past a space.
        screen = '> /statusline\n'
        menu = approvals.parse_slash(*parsing.prompt_frame(screen,(14,'> /statusline')))
        self.assertEqual(menu.query,'/statusline')
        self.assertEqual(menu.items,())



class PagesAndPickers(unittest.TestCase):
    def test_antigravity_keyboard_row_and_footer(self):
        page = ('Settings\n  Search: ____\n\n> Agent Mode    auto\n  Animation     medium\n\n'
                'Keyboard: ↑/↓ Navigate  ←/→ Change  enter Select  esc Clear Search/Exit\n\n'
                + ' '*60 + 'auto · Gemini 4 Neon · medium')
        rows = page.splitlines()
        self.assertTrue(parsing.hint_row(rows[6]))
        start,end,hints,full = parsing.cli_region(page)
        self.assertEqual(rows[end-1],rows[6])
        self.assertEqual(parsing.relay_hints(rows[hints:end]),
                         '↑ ↓  navigate     ← →  change     Enter  select     Esc  clear search/exit')
        self.assertTrue(parsing.cli_owns_screen(page,(0,''),parsing.BRANDS['agy']))

    def test_hint_styles_read_the_same(self):
        self.assertEqual(parsing.relay_hints(['enter select · esc back']),'Enter  select     Esc  back')
        self.assertEqual(parsing.relay_hints(['/ to search · ctrl+e to explain · ^o copy']),
                         '/  search     Ctrl E  explain     Ctrl O  copy')
        # Scroll counters are not keys.
        self.assertFalse(parsing.hint_row('↓ 31 more'))
        self.assertFalse(parsing.hint_row('↓'))

    def test_settings_list_is_a_page_and_numbered_picker_a_menu(self):
        claude = parsing.BRANDS['claude']
        config = ('▔'*60+'\n  Settings  Status  Config\n  ⌕ Search settings…\n  ❯ Auto-compact   on\n'
                  '    Show tips      on\n  ↓ to navigate · ↑ to switch tabs · esc to go back')
        self.assertTrue(parsing.cli_owns_screen(config,(0,''),claude))
        picker = ('▔'*60+'\n  Select model\n  Your pick is the default.\n\n  ❯ 1. Default ✔\n    2. Sonnet\n\n'
                  '  ● High effort ←/→ to adjust\n\n  ↑/↓ to navigate · enter to save · esc to cancel')
        self.assertFalse(parsing.cli_owns_screen(picker,(0,''),claude))
        menu = approvals.parse(picker)
        self.assertEqual((menu.question,menu.context),('Select model','Your pick is the default.'))
        self.assertEqual(picker.splitlines()[menu.start][:1],'▔')

    def test_frameless_picker_title_comes_from_what_changed(self):
        from relay.ui.live_view import menu_header, picker_notes
        before = 'Welcome\nTry one of these commands:\n  /init - set up\n  /model - choose\n\n› Ask Codex\n  gpt high'
        screen = ('Welcome\nTry one of these commands:\n  /init - set up\n  /model - choose\n\n'
                  '  Select Model and Effort\n› 1. Astra (current)  Capable\n  2. Sol  Fast\n↓\n  enter select · esc back')
        menu = approvals.parse(screen)
        question,context,start = menu_header(menu,screen,before)
        self.assertEqual((question,context),('Select Model and Effort',''))
        # The transcript keeps the commands list; the card has the title.
        self.assertEqual(screen.splitlines()[:start][-1].strip(),'/model - choose')
        self.assertEqual(picker_notes(menu,screen),())

    def test_echoed_command_is_not_an_open_palette(self):
        page = '❯ /help\n  ⎿ shown\n▔▔▔▔\n  Commands\n  /clear  Clear\n  ←/→ to switch · esc to close'
        self.assertIsNone(approvals.parse_slash(page,(9,'  ⌕ help')))
        self.assertIsNotNone(approvals.parse_slash('❯ /he\n  /help  Show help',(5,'❯ /he')))


class StartupQueue(unittest.TestCase):
    def test_message_sent_while_the_cli_starts_waits_for_its_prompt(self):
        from relay.app import Project
        text = ['hello agent']
        buf = NS(get_text=lambda *a:text[0],get_bounds=lambda:(0,0),set_text=lambda t:text.__setitem__(0,t))
        brand = parsing.BRANDS['agy']
        session = NS(draft=buf,dropped=[],queue=[],queue_paused=False,update=lambda:None,
                     agent_active=lambda:True,brand=brand,state='unknown',direct=None,sending=False,
                     cursor_line=lambda:(0,''))
        notices = []
        view = NS(session=session,sending=False,brand=brand,attachments=NS(pending=False,clear=lambda:None),
                  voice=NS(state=None),render_queue=lambda:None,editor=NS(grab_focus=lambda:None))
        banner = '      ▄▀▀▄        Antigravity CLI 1.5.29\n     ▀▀▀▀▀▀       Gemini 4 Neon (Medium)\n'
        w = NS(composer=view,active=session,visible_text=lambda:banner,notice=notices.append,
               _submit_payload=lambda *a:self.fail('sent before the prompt was up'))
        w.enqueue = lambda *a: Project.enqueue(w,*a)
        Project.send_live(w)
        self.assertEqual([m['payload'] for m in session.queue],['hello agent'])
        self.assertEqual(text[0],'')
        self.assertEqual(notices,['Queued · will send when Antigravity is ready.'])


if __name__ == '__main__':
    unittest.main()


class SendConfirmation(unittest.TestCase):
    LONG = ('can you take a look at the sidebar layout and tell me whether the spacing between project rows feels '
            'consistent with the tab bar, and also whether the accent colors read well')

    def agy_screen(self,text):
        words,rows,row = text.split(),[],'>'
        for word in words:
            if len(row)+1+len(word)>60:
                rows.append(row)
                row = ' '
            row += ' '+word
        rows.append(row)
        # Antigravity keeps its input near the top, with empty rows below in a tall window.
        return '\n'.join(['Antigravity CLI','─'*60,*rows,'─'*60,' '*40+'auto · Gemini 4 Neon']+['']*25),rows[-1]

    def test_long_message_wrapped_in_a_tall_terminal_is_echoed(self):
        screen,last = self.agy_screen(self.LONG)
        self.assertGreater(len(screen.splitlines())-screen.splitlines().index(last),12)
        self.assertTrue(parsing.echoed(screen,(10,last),self.LONG))
        self.assertFalse(parsing.echoed(screen,(10,last),self.LONG.replace('sidebar','header')))

    def test_one_busy_frame_does_not_fail_the_send(self):
        from unittest.mock import Mock, patch
        from relay.app import Project, GLib
        adj = NS(get_page_size=lambda:20,get_upper=lambda:20,get_value=lambda:0)
        term = Mock()
        term.get_vadjustment.return_value = adj
        screens = iter(['• Working (1s · esc to interrupt)\n› hello',  # a spinner frame mid-paste
                        '› hello'])
        current = ['› ']
        session = NS(term=term,pid=5,brand=parsing.BRANDS['codex'],queue=[],settle=None,
                     agent_active=lambda:True,state='unknown',direct=None,sending=False,image_refs=[],
                     screen=lambda:current[0],cursor_line=lambda:(2,current[0]),queue_after=0,
                     queue_paused=False,dropped={},draft=NS(set_text=lambda t:None),inserted='')
        w = NS(composer=None,_record_sent=Mock(),notice=Mock())
        with patch.object(GLib,'timeout_add') as timer:
            Project._submit_payload(w,None,session,'hello','hello',[])
            confirm = timer.call_args.args[1]
            current[0] = next(screens)
            self.assertTrue(confirm(),'keeps waiting through a busy frame')
            current[0] = next(screens)
            confirm()
        term.feed_child.assert_called_once_with(b'\r')
        w._record_sent.assert_called_once_with(session,'hello')

    def test_enter_in_the_cli_input_clears_the_draft_it_came_from(self):
        from unittest.mock import Mock
        from relay.app import Project, GLib
        text = ['hello agent']
        draft = NS(get_text=lambda *a:text[0],get_bounds=lambda:(0,0),set_text=lambda t:text.__setitem__(0,t))
        session = NS(draft=draft,inserted='hello agent',input_sent_at=0)
        w = NS(composer=None,_record_sent=Mock())
        Project.input_done(w,session)          # Closed without Enter, such as Esc.
        self.assertEqual(text[0],'hello agent')
        session.input_sent_at = GLib.get_monotonic_time()
        Project.input_done(w,session)
        self.assertEqual((text[0],session.inserted),('',''))
        w._record_sent.assert_called_once_with(session,'hello agent')


class ClaudePages(unittest.TestCase):
    """Claude's pages and pickers replace its input: a highlighted "❯ item"
    in them, or a command echoed above them, is never the CLI's prompt."""
    RULE = '▔'*100
    CLAUDE = parsing.BRANDS['claude']

    def test_a_highlighted_row_above_menu_keys_is_not_the_prompt(self):
        hooks = '\n'.join([self.RULE, "  Hooks", "", "    SessionStart  when a new session is started",
                           "  ❯ [User] bash '/home/u/.claude/hooks/state.sh'   ^(startup|resume)$", "",
                           "    All events", "", "  ↑/↓ to navigate · enter to view · esc to close"])
        privacy = '\n'.join([self.RULE, "  Data privacy", "", "    Help improve our AI models: ON",
                             "  ❯ Help improve our AI models: OFF ✔", "", "  enter to confirm · esc to cancel"])
        for screen in (hooks, privacy):
            self.assertEqual(parsing.prompt_row(screen, None), (None, None))
            self.assertIsNotNone(approvals.parse(screen))

    def test_a_command_echoed_above_a_page_is_not_the_prompt(self):
        screen = '\n'.join(["  ⎿  Closed memory", "", "❯ /plugin", self.RULE,
                            "  Installing the Claude Code extension in VS Code… (esc to stop waiting)"])
        self.assertEqual(parsing.prompt_row(screen, None), (None, None))

    def test_a_page_taller_than_the_pane_is_still_open(self):
        screen = '\n'.join(["  ⎿  Closed memory", self.RULE, "  Settings  Status   Config   Usage   Stats", "",
                            "  Current session", "  ████████████┃██████    72% used",
                            "  Resets 5:30pm · 2h 25m of 5h", "", "  Usage credits",
                            "  You're out of usage credits · /usage-credits to buy more        ↓"])
        self.assertTrue(parsing.claude_page(screen))
        self.assertTrue(parsing.cli_owns_screen(screen, None, self.CLAUDE))
        # The prompt back under its rules: the page has closed.
        closed = '\n'.join(["  ⎿  Status dialog dismissed", '─'*100, "❯ ", '─'*100, "  ? for shortcuts"])
        self.assertFalse(parsing.claude_page(closed))
        self.assertFalse(parsing.cli_owns_screen(closed, None, self.CLAUDE))
