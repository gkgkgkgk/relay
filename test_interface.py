import unittest
from interface import prompt_value,response,Scrollback


class AgentPresentation(unittest.TestCase):
    def test_placeholder_requires_matching_cursor(self):
        for line,footer in [('❯\xa0Try "write tests"','─────────\n  ⏵⏵ plan mode on (shift+tab to cycle)'),
                            ('› Ask Codex to do anything','  gpt-5 medium · ~/app\n← for history · ? for shortcuts')]:
            screen = '  answer\n'+line+'\n'+footer
            self.assertEqual(prompt_value(screen,(2,line)),'')
            self.assertNotEqual(prompt_value(screen,(14,line)),'')
            self.assertNotEqual(prompt_value(screen,(2,'other')),'')
            self.assertEqual(response(screen,(2,line)),'  answer')

    def test_custom_status_and_nonempty_draft(self):
        self.assertEqual(prompt_value('❯ my\xa0draft\nbranch main',(10,'❯ my\xa0draft')),'my draft')
        self.assertIsNone(prompt_value('❯ \nWould you like to run this command?\n1. Yes',(1,'1. Yes')))
        self.assertNotEqual(prompt_value('› 1. Yes',(2,'› 1. Yes')),'')

    def test_grid(self):
        logo = ' ▐▛███▛█   Claude Code\n▝▜██████▀  Model\n ▝▝   ▝▝   Folder'
        self.assertEqual(response('\n'+logo+'\n───────\n❯ '),logo)

    def test_scrollback_ignores_rewrites_and_resizes(self):
        h = Scrollback()
        h.update('one\ntwo\nthree\nfour',80)
        self.assertEqual(h.update('two\nthree\nfour\nfive',80),'one\ntwo\nthree\nfour\nfive')
        self.assertEqual(h.update('two\nthree\nfour\nchanged',80),'one\ntwo\nthree\nfour\nchanged')
        self.assertEqual(h.update('three\nfour\nchanged',60),'one\nthree\nfour\nchanged')

    def test_attachment_echo_wrap(self):
        from interface import echoed,mask_images
        ref = '"/tmp/relay/image.png"'
        screen = '› Look at "/tmp/relay/\n  image.png"\n? for shortcuts'
        cursor = (12,'  image.png"')
        self.assertTrue(echoed(screen,cursor,'Look at '+ref))
        self.assertFalse(echoed(screen,cursor,'Look at "/tmp/other.png"'))
        self.assertEqual(mask_images(screen,[ref]),'› Look at [image]\n? for shortcuts')

    def test_agy_input_and_menu(self):
        line = '> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)'
        self.assertEqual(prompt_value(line+'\n────────\n? for shortcuts',(2,line)),'')
        self.assertIsNone(prompt_value('Select login method:\n> Google\n↑/↓ Navigate · enter select',(2,'> Google')))

    def test_thinking_line_hidden_and_parsed(self):
        from interface import parse_screen
        for screen, exp_time, exp_tok in [
            ('Answer so far\n✽ Fermenting… (esc to interrupt · 1m 23s · ↓ 4.2k tokens)\n❯ ', '1m 23s', '4.2k tokens'),
            ('Answer so far\n• Working (12s • esc to interrupt)\n› ', '12s', ''),
            ('Answer so far\n⠋ Orbiting... (8s · 950 tokens)\n> ', '8s', '950 tokens'),
        ]:
            body, footer, info = parse_screen(screen)
            self.assertEqual(body, 'Answer so far')
            self.assertIsNotNone(info)
            self.assertEqual(info.elapsed, exp_time)
            self.assertEqual(info.tokens, exp_tok)

    def test_reflow_prose_preserves_structure_and_colors(self):
        from interface import reflow_prose, line_key
        wrapped = (
            'This is a long sentence that was hard-wrapped by the terminal right in the\n'
            'middle of a phrase so it looks jagged.\n'
            '\n'
            '```python\n'
            'def foo():\n'
            '    return 1\n'
            '```\n'
            '\n'
            'terminal line 0\n'
            'terminal line 1'
        )
        colors = {line_key('This is a long sentence that was hard-wrapped by the terminal right in the'): '#ff8c00'}
        out = reflow_prose(wrapped, columns=80, colors=colors)
        self.assertIn('in the middle of a phrase so it looks jagged.', out)
        self.assertIn('def foo():\n    return 1', out)
        self.assertIn('terminal line 0\nterminal line 1', out)
        self.assertEqual(
            colors.get(line_key('This is a long sentence that was hard-wrapped by the terminal right in the middle of a phrase so it looks jagged.')),
            '#ff8c00',
        )

    def test_multiline_echoed_and_paste_chip(self):
        from interface import echoed
        draft = 'First line\nSecond line\nThird line'
        self.assertTrue(echoed('❯ First line\n  Second line\n  Third line\n? for shortcuts', (12, '  Third line'), draft))
        self.assertTrue(echoed('❯ [Pasted text #1 +3 lines]\n? for shortcuts', (26, '❯ [Pasted text #1 +3 lines]'), draft))
        self.assertFalse(echoed('❯ Something else\n? for shortcuts', (16, '❯ Something else'), draft))

    def test_colors_and_backgrounds(self):
        from interface import line_styles
        html = (
            '<pre><font color="#b52a2a">You&#39;ve hit your usage limit</font>\n'
            '<span style="background-color:#2a2d34">multiline prompt line 2</span></pre>'
        )
        fgs, bgs = line_styles(html)
        self.assertIn("You've hit your usage limit", fgs)
        self.assertIn('multiline prompt line 2', bgs)
