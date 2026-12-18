import unittest
from relay.agents import approvals

CLAUDE = """
⏺ I'll clean the build directory.

╭──────────────────────────────────────────────╮
│ Bash command                                 │
│                                              │
│   rm -rf build                               │
│   Remove the stale build output              │
│                                              │
│ Do you want to proceed?                      │
│ ❯ 1. Yes                                     │
│   2. Yes, and don't ask again for rm commands │
│      in /home/me/project                     │
│   3. No, and tell Claude what to do          │
│      differently (esc)                       │
╰──────────────────────────────────────────────╯
"""

CODEX = """
  Would you like to run the following command?

  $ cargo test --all

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for this command (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

REPLY = """
Here is the plan:
1. Read the config
2. Update the parser
3. Run the tests
❯ """


class Approvals(unittest.TestCase):
    def test_claude_box(self):
        menu = approvals.parse(CLAUDE)
        self.assertEqual(menu.question, 'Do you want to proceed?')
        self.assertIn('rm -rf build', menu.context)
        self.assertNotIn('clean the build directory', menu.context)
        self.assertTrue(CLAUDE.rstrip().splitlines()[menu.start].lstrip().startswith('╭'))
        self.assertEqual([o.number for o in menu.options], [1, 2, 3])
        self.assertEqual(menu.selected.number, 1)
        self.assertIn('/home/me/project', menu.options[1].label)
        self.assertTrue(menu.options[1].always and menu.options[2].negative)
        self.assertEqual(menu.options[2].short, 'No')
        self.assertEqual([o.short for o in menu.options], ['Yes', 'Always', 'No'])
        self.assertTrue(menu.options[2].label.endswith('differently (esc)'))

    def test_codex_list(self):
        menu = approvals.parse(CODEX)
        self.assertEqual(menu.question, 'Would you like to run the following command?')
        self.assertEqual(menu.context, '$ cargo test --all')
        self.assertEqual(menu.options[0].short, 'Yes')
        self.assertEqual(approvals.steps(menu, 3), [approvals.DOWN, approvals.DOWN])
        self.assertEqual(approvals.steps(menu, 1), [])

    def test_codex_reason_and_command_stay_in_card(self):
        screen = 'Earlier answer\n'+CODEX.replace('  $','  Reason: May I run the tests?\n\n  $')
        menu = approvals.parse(screen)
        self.assertEqual(menu.question,'Would you like to run the following command?')
        self.assertEqual(menu.context,'Reason: May I run the tests?\n$ cargo test --all')
        self.assertEqual(screen.splitlines()[:menu.start],['Earlier answer',''])

    def test_codex_long_prefix_keeps_three_real_options(self):
        prefix = 'commands that start with `cargo test' + ''.join(
            f'\n     --package crate-{n}' for n in range(7)) + '`'
        screen = CODEX.replace('this command',prefix)
        menu = approvals.parse(screen)
        self.assertEqual(menu.kind,'approval')
        self.assertEqual([o.short for o in menu.options],['Yes','Always','No'])
        self.assertIn('crate-6',menu.options[1].label)
        moved = approvals.parse(screen.replace('› 1.', '  1.').replace('  3. No','› 3. No'))
        self.assertEqual(moved.signature,menu.signature)
        self.assertEqual(moved.selected.number,3)
        self.assertIsNone(approvals.parse(screen+'\n› '))

    def test_codex_questions_notes_and_free_text(self):
        from relay.agents import parsing
        from relay.ui.live_view import menu_header,picker_notes
        head = 'Previous answer\n  Question 1/2 (2 unanswered)\n  Choose a\n  location.\n\n'
        choices = '  › 1. Home    Local folder\n    2. Other   Shared folder\n\n'
        footer = 'enter to submit answer | ←/→ to navigate questions | esc to interrupt'
        for body,field,count in [(choices+'  tab to add notes | ',None,2),
                                 (choices+'  › Office 42\n\n  tab or esc to clear notes | ','Office 42',2),
                                 ('  › My choice 2\n\n  ','My choice 2',0)]:
            screen = head+body+footer
            menu = approvals.parse(screen)
            self.assertIsNotNone(menu)
            self.assertEqual(menu.kind,'question')
            self.assertEqual(menu.answer,field)
            self.assertEqual(len(menu.options),count)
            self.assertEqual(menu_header(menu,screen,None),('Choose a location.','',1))
            self.assertFalse(picker_notes(menu,screen))
            self.assertFalse(parsing.cli_owns_screen(screen,None,parsing.BRANDS['codex']))
            self.assertIsNone(approvals.parse(screen+'\n› '))
        self.assertEqual(approvals.parse(head+choices+footer).selected.number,1)
        timed = (head+choices+footer).replace('unanswered)','unanswered) · auto-resolves in 20s')
        self.assertEqual(approvals.parse(timed).signature,approvals.parse(timed.replace('20s','19s')).signature)

    def test_moved_selection(self):
        menu = approvals.parse(CODEX.replace('› 1.', '  1.').replace('  2. Yes, and', '› 2. Yes, and'))
        self.assertEqual(menu.selected.number, 2)
        self.assertEqual(approvals.steps(menu, 1), [approvals.UP])

    def test_plain_numbered_reply_is_not_a_menu(self):
        self.assertIsNone(approvals.parse(REPLY))
        self.assertIsNone(approvals.parse('nothing here'))

    def test_activity_detects_framed_and_plain_menus(self):
        from relay.agents.activity import infer
        self.assertEqual(infer(CLAUDE), 'approval')
        self.assertEqual(infer(CODEX), 'approval')
        self.assertEqual(infer(REPLY), 'unknown')
        picker = '  Select model\n❯ 1. Opus\n  2. Sonnet\n  3. Haiku'
        self.assertEqual(infer(picker), 'unknown')
        self.assertEqual(infer('✽ Fermenting… (42s · ↓ 1.2k tokens)'), 'working')
        self.assertEqual(infer('• Working (12s • esc to interrupt)'), 'working')

    def test_cancellation_hints_are_not_always_activity(self):
        from relay.agents.activity import infer
        self.assertEqual(infer(CODEX+'\n› '),'unknown')
        self.assertEqual(infer('Select model\n❯ 1. Opus\n  2. Sonnet\nEsc to cancel'),'unknown')
        self.assertEqual(infer('You can press Esc to cancel the menu.\n❯ '),'unknown')
        self.assertEqual(infer('❯ what does esc to interrupt mean?'),'unknown')
        self.assertEqual(infer('Esc to interrupt'),'working')
        self.assertEqual(infer('ctrl+c to stop · 7s'),'working')

    def test_completed_unnumbered_choices_do_not_return(self):
        from relay.agents.activity import infer
        for popup in ('Allow action?\n❯ Yes\n  No\nEsc to cancel',
                      'Pick options\n❯ [x] One\n  [ ] Two\nEnter to confirm'):
            self.assertIsNotNone(approvals.parse(popup))
            for prompt in ('❯ ', '› ', '> '):
                screen = popup+'\n'+prompt
                self.assertIsNone(approvals.parse(screen))
                self.assertEqual(infer(screen),'unknown')

    def test_unnumbered_and_multiselect_forms(self):
        unnumbered = (
            'Allow running git push?\n'
            '  > Allow once\n'
            '    Allow always\n'
            '    Deny\n'
            '↑/↓ navigate · enter select'
        )
        m = approvals.parse(unnumbered)
        self.assertIsNotNone(m)
        self.assertEqual(m.kind, 'approval')
        self.assertEqual([o.label for o in m.options], ['Allow once', 'Allow always', 'Deny'])
        self.assertEqual(m.selected.number, 1)
        self.assertFalse(m.options[0].explicit_number)

        form = (
            '←  [1/2 Features]  Confirm  →\n'
            'Which modules should be enabled?\n'
            '❯ 1. [x] Authentication\n'
            '  2. [ ] Caching\n'
            '  3. [✓] Logging\n'
            'Space to toggle · Enter to submit'
        )
        fm = approvals.parse(form)
        self.assertIsNotNone(fm)
        self.assertTrue(fm.multi)
        self.assertEqual(fm.kind, 'choice')
        self.assertIn('[1/2 Features]', fm.tabs)
        self.assertEqual([o.checked for o in fm.options], [True, False, True])
        self.assertEqual([o.label for o in fm.options], ['Authentication', 'Caching', 'Logging'])

    def test_slash_menu_below_and_above_prompt(self):
        claude_slash = (
            'Previous reply\n'
            '❯ /co\n'
            '  /compact   Compact conversation to save context\n'
            '❯ /config    Open settings panel\n'
            '  /cost      Show token usage\n'
        )
        sm = approvals.parse_slash(claude_slash, (5, '❯ /co'))
        self.assertIsNotNone(sm)
        self.assertEqual(sm.query, '/co')
        self.assertEqual([i.command for i in sm.items], ['/compact', '/config', '/cost'])
        self.assertEqual(sm.selected_index, 1)

        codex_slash = (
            '  /model     Switch active model\n'
            '› /mcp       Inspect MCP servers\n'
            '› /m\n'
        )
        sm2 = approvals.parse_slash(codex_slash, (4, '› /m'))
        self.assertIsNotNone(sm2)
        self.assertEqual(sm2.query, '/m')
        self.assertEqual([i.command for i in sm2.items], ['/model', '/mcp'])
        self.assertEqual(sm2.selected_index, 1)


if __name__ == '__main__':
    unittest.main()


RULE = '▔'*100
MODEL = '\n'.join([
    "  Should I cut the bullet now? Or do you want to rewrite it?",
    "",
    "✻ Brewed for 10s · done 10:36 AM",
    RULE,
    "  Select model",
    "  Your pick is the default for new sessions. For other models, use --model.",
    "",
    "    1.  Default (recommended)  Opus 5.5 · Best for everyday, complex tasks",
    "{2}2.  Opus 5.5 ✔             For complex work and everyday tasks",
    "    3.  Sonnet 5.5             Most efficient for simpler tasks",
    "    4.  Fable 5.2              For your toughest challenges",
    "    5.  Haiku 5.5              Fastest for quick answers",
    "{more}{arrow}   More models",
    "{extra}",
    "  ● High effort ←/→ to adjust",
    "",
    "  ↑/↓ to navigate · s to use this session only · enter to save · esc to cancel",
])


def model_screen(on_more=False, expanded=False):
    extra = '\n'.join(f'    {n}.  Model {n}              Older' for n in range(6, 9)) if expanded else ''
    return (MODEL.replace('{2}', '    ' if on_more else '  ❯ ')
            .replace('{more}', '  ❯ ' if on_more else '    ').replace('{arrow}', '▾' if expanded else '▸')
            .replace('{extra}', extra))


class ClaudePickers(unittest.TestCase):
    def test_a_row_that_opens_more_options_is_an_option(self):
        menu = approvals.parse(model_screen())
        self.assertEqual([o.number for o in menu.options], [1, 2, 3, 4, 5, 5.5])
        self.assertEqual(menu.selected.number, 2)
        self.assertFalse(menu.options[-1].explicit_number)
        menu = approvals.parse(model_screen(on_more=True))
        self.assertEqual(menu.selected.label, '▸ More models')
        self.assertEqual(approvals.steps(menu, 2), [approvals.UP]*4)
        menu = approvals.parse(model_screen(on_more=True, expanded=True))
        self.assertEqual([o.number for o in menu.options], [1, 2, 3, 4, 5, 5.5, 6, 7, 8])

    def test_the_title_comes_from_inside_the_picker(self):
        menu = approvals.parse(model_screen())
        self.assertEqual(menu.question, 'Select model')
        self.assertNotIn('Brewed', menu.context)

    def test_an_echoed_command_above_the_picker_is_not_its_cursor(self):
        screen = '\n'.join(["❯ /resume", "  ⎿  Resume cancelled", RULE, "  Theme",
                            "  Choose the text style that looks best with your terminal", "",
                            "      Auto (match terminal)", "  ❯ ✔ Dark mode", "      Light mode", "",
                            "  ↑/↓ to navigate · enter to select · esc to cancel"])
        menu = approvals.parse(screen)
        self.assertEqual(menu.question, 'Theme')
        self.assertEqual(len(menu.options), 3)
        self.assertEqual(menu.selected.label, '✔ Dark mode')
