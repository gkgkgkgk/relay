import unittest
from relay.agents.antigravity import is_placeholder,needs_terminal


class AntigravityTest(unittest.TestCase):
    def test_mode_hints_at_the_caret(self):
        for mode in ('Auto mode: edits & safe commands auto-approved',
                     'Plan mode: research & plan only',
                     'Accept-edits mode: file edits auto-approved'):
            hint = '> '+mode+' (shift+tab to cycle)'
            self.assertTrue(is_placeholder(hint,(2,hint)))
            short = hint[:50]+'...'
            self.assertTrue(is_placeholder(short,(2,short)))
            self.assertFalse(is_placeholder(hint,(13,hint)))
            self.assertFalse(is_placeholder(hint,(2,'> ')))
            self.assertFalse(is_placeholder(hint,None))
            self.assertFalse(needs_terminal('───────\n'+hint+'\n───────\n? for shortcuts    auto · model · high'))

    def test_existing_input_is_preserved(self):
        for line in ('> Auto mode: fix the code', '> Relay local draft check', '> Yes, I trust this folder'):
            self.assertFalse(is_placeholder(line,(2,line)))

    def test_choice_screens_require_native_input(self):
        self.assertTrue(needs_terminal('Select login method:\n > Google\n   ↑/↓ Navigate · enter select'))
        self.assertTrue(needs_terminal('Do you trust the contents of this project?\n'
                                      '> Yes, I trust this folder\n  No, exit\n  ↑/↓ Navigate · enter confirm\n  auto · model · high'))
        self.assertFalse(needs_terminal('Do you trust the contents of this project?\n> new text\n? for shortcuts'))
