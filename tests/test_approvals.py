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
