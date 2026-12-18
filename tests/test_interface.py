import unittest
from relay.agents.parsing import prompt_value,response,Scrollback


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
        from relay.agents.parsing import echoed,mask_images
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
        from relay.agents.parsing import parse_screen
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

    def test_codex_background_terminal_wait_is_live_but_history_is_not(self):
        from relay.agents.activity import infer, parse_thinking_line
        from relay.agents.parsing import parse_screen
        wait = '• Waiting for background terminal (14s)'
        self.assertEqual(infer(wait),'working')
        self.assertEqual(parse_thinking_line(wait).elapsed,'14s')
        details = '\n  └ tests\n    line 2\n    line 3\n    line 4\n  1 background terminal running\n› \n  gpt-5'
        for row in (wait,wait+' · running tests','• Waiting for background terminal (14s • esc to interrupt)'):
            self.assertEqual(infer(row+details),'working')
        for row in ('• Waited for background terminal (14s)','• Waiting for background terminal results (14s)',
                    '1 background terminal running','• Waited for background terminal: pytest'):
            self.assertEqual(infer(row+'\n› '),'unknown')
            self.assertIn(row.removeprefix('• '),parse_screen(row+'\n› ')[0])
        self.assertEqual(infer(wait+'\n─ Worked for 15s ─\nDone\n› '),'unknown')
        self.assertEqual(infer(wait+'\nProceed?\n› 1. Yes\n  2. No'),'approval')

    def test_claude_spinner_frames_and_embedded_stop_hint(self):
        from relay.agents.activity import infer
        from relay.agents.parsing import parse_screen
        controls = ('\n          ◐ medium · /effort\n──────────\n❯ \n──────────'
                    '\n  ⏵⏵ auto mode on (shift+tab to cycle) · esc to interrupt · ← for agents')
        self.assertEqual(infer('Answer'+controls),'working')
        for frame in '·✢*✶✻✽':
            for meta in ('',' (5s · ↓ 4 tokens · thinking)'):
                screen = f'Answer\n●\n{frame}\xa0Proofing…{meta}'+controls
                with self.subTest(frame=frame,meta=meta):
                    body,footer,info = parse_screen(screen)
                    self.assertEqual(body,'Answer')
                    self.assertIn('auto mode on',footer)
                    self.assertIn('/effort',footer)
                    self.assertNotIn('interrupt',footer)
                    self.assertEqual(info.verb,'Proofing')
                    self.assertEqual(infer(screen),'working')
                    self.assertEqual(infer(f'{frame} Proofing…{meta}\n❯ '),'working')
        text = '* Unit tests (12s)\n* More details…'
        self.assertEqual(parse_screen(text),(text,'',None))
        self.assertEqual(infer(text),'unknown')

    def test_codex_approval_padding_does_not_become_chat_history(self):
        from relay.agents.parsing import reflow_prose
        before = '✔ You approved codex to run echo test this time'
        padding = '\n  '*18+'\n'
        self.assertEqual(reflow_prose(before+padding+'Result',80,'codex'),before+'\n\nResult')
        code = '```text\nexample'+padding+'another line\n```'
        self.assertEqual(reflow_prose(code,80,'codex'),code)

    def test_reflow_prose_preserves_structure_and_colors(self):
        from relay.agents.parsing import reflow_prose, line_key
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
        from relay.agents.parsing import echoed
        draft = 'First line\nSecond line\nThird line'
        self.assertTrue(echoed('❯ First line\n  Second line\n  Third line\n? for shortcuts', (12, '  Third line'), draft))
        self.assertTrue(echoed('❯ [Pasted text #1 +3 lines]\n? for shortcuts', (26, '❯ [Pasted text #1 +3 lines]'), draft))
        self.assertFalse(echoed('❯ Something else\n? for shortcuts', (16, '❯ Something else'), draft))

    def test_one_line_draft_as_a_chip_or_with_tabs(self):
        # Antigravity turns a long paste into a chip with its size, and shows tabs as spaces.
        from relay.agents.parsing import echoed
        rule = '─'*60
        def screen(line):
            return f'{rule}\n{line}\n{rule}\n                   auto · Gemini 4 Neon · medium',(1,line)
        self.assertTrue(echoed(*screen('> [Pasted text #1 1009 chars]'),'x'*1009))
        self.assertFalse(echoed(*screen('> [Pasted text #1 1009 chars]'),'x'*400))
        self.assertTrue(echoed(*screen('> a tab    there'),'a tab\tthere'))
        self.assertFalse(echoed(*screen('> something else'),'hello there'))
        # An earlier turn with the same words never counts for an empty input.
        self.assertFalse(echoed(f'> hello there\nAnswer\n{rule}\n> \n{rule}\n   auto',(3,'> '),'hello there'))

    def test_colors_and_backgrounds(self):
        from relay.agents.parsing import line_styles
        html = (
            '<pre><font color="#b52a2a">You&#39;ve hit your usage limit</font>\n'
            '<span style="background-color:#2a2d34">multiline prompt line 2</span></pre>'
        )
        fgs, bgs = line_styles(html)
        self.assertIn("You've hit your usage limit", fgs)
        self.assertIn('multiline prompt line 2', bgs)

class ReadingTests(unittest.TestCase):
    def test_code_blocks_get_their_fences_back(self):
        from relay.agents.parsing import code_blocks, fence_code
        reply = ('Here:\n\n```python\ndef ago(s):\n    if s < 60:\n        return "now"\n```\n\n'
                 'and\n\n```diff\n if catch:\n-    elif x:\n+    else:\n```\nsingle `inline` code')
        blocks = code_blocks([reply])
        self.assertEqual([lang for lang,_ in blocks],['python','diff'])
        # The CLI draws them without fences, with its own margin.
        screen = ('Here:\n\n  def ago(s):\n      if s < 60:\n          return "now"\n\n  and\n\n'
                  '   if catch:\n  -    elif x:\n  +    else:\n  single inline code')
        fenced = fence_code(screen,blocks).split('\n')
        self.assertEqual(fenced[2:7],['```python','def ago(s):','    if s < 60:','        return "now"','```'])
        self.assertEqual(fenced[10:15],['```diff',' if catch:','-    elif x:','+    else:','```'])
        self.assertEqual(fenced[-1],'  single inline code')
        # Prose that only starts the same, a block cut short, or one already fenced stays as it is.
        self.assertEqual(fence_code('  def ago(s):\n  is a helper',blocks),'  def ago(s):\n  is a helper')
        self.assertEqual(fence_code('```\ndef ago(s):\n    if s < 60:\n        return "now"\n```',blocks).count('```'),2)
        self.assertEqual(fence_code(screen,[]),screen)

    def test_earlier_turns_come_from_the_log_without_repeats(self):
        from relay.agents.parsing import Scrollback, earlier_turns, render_turns
        turns = [('user','first ask'),('assistant','answer one is long enough'),('compact',''),
                 ('user','second ask that is quite long and wraps on screen'),('assistant','Here is the fix'),
                 ('user','thanks'),('assistant','Done, all tests pass now.')]
        # Placed by the prompts on screen, a wrapped one too.
        shown = ['❯ second ask that is quite long and','  wraps on screen','Here is the fix','❯ thanks']
        self.assertEqual(earlier_turns(turns,shown),turns[:3])
        # A resumed CLI drawing only its last reply, under a tool summary that isn't in the log.
        self.assertEqual(earlier_turns(turns,['Called relay, ran 1 shell command','Done, all tests pass now.']),
                         turns[:6])
        # Reply text above the first prompt is part of an earlier turn.
        self.assertEqual(earlier_turns(turns,['answer one is long enough','❯ second ask that is quite long']),
                         turns[:1])
        # A screen that can't be placed adds nothing, rather than a repeat.
        self.assertIsNone(earlier_turns(turns,['❯ something never said']))
        lines = render_turns([('user','<pasted_content id="a">\nfix\n\nthese\n</pasted_content id="a">'),
                              ('user','<task-notification>done</task-notification>'),
                              ('user','[Request interrupted by user]'),('compact',''),('assistant','ok')])
        self.assertEqual(lines,['❯ fix','','  these','','⎿  Interrupted','','✻ Compacted conversation','','ok',''])
        h = Scrollback()
        h.history = ['now']
        h.prepend(['before'])
        self.assertEqual((h.history,h.prepended),(['before','now'],1))

    def test_lines_painted_as_diff_keep_their_shade(self):
        from relay.agents.parsing import diff_shade, line_styles
        html = ('<pre><span style="background-color:#3d0100">  2 -  old line</span>\n'
                '<span style="background-color:#022800">  2 +  new line</span>\n'
                '<span style="background-color:#2a2d34">a prompt</span></pre>')
        backgrounds = {}
        line_styles(html,None,backgrounds)
        self.assertEqual([diff_shade(backgrounds[k]) for k in ('2 -  old line','2 +  new line','a prompt')],
                         ['removed','added',None])
        self.assertIsNone(diff_shade(None))

    def test_intentional_breaks_and_list_boundaries(self):
        from relay.agents.parsing import reflow_prose
        for text in ('We should keep this clause exactly as written\nand leave its newline in place.',
                     'Some lines include more than seventy-six characters but still finish before the edge.\nNext sentence.',
                     'Make this line an explicit line break that is nearly at the right border.  \nNext line',
                     '- A long item ending here which should be kept.\n- Another item'):
            self.assertEqual(reflow_prose(text,120),text)
        self.assertIn('• one\n• two',response('• Answer\n  • one\n  • two\n› ').replace('  ',''))
    def test_incomplete_redraw_does_not_drop_long_response(self):
        h = Scrollback()
        text = '\n'.join('Reply %d'%i for i in range(140))
        h.capture('› Prompt',80)
        h.capture('\n'.join(text.splitlines()[112:]),80,displaced=['› Prompt']+text.splitlines()[:112])
        self.assertEqual(h.update('\n'.join(text.splitlines()[112:]),80),'› Prompt\n'+text)

class CodexRecovery(unittest.TestCase):
    def test_verified_tail_restores_missing_rows_once(self):
        rows = [f'Result {i:03d} has passed.' for i in range(140)]
        h = Scrollback()
        tail = '\n'.join(rows[-25:])
        h.capture(tail,80)
        self.assertFalse(h.recover_codex('Unrelated reply'))
        self.assertTrue(h.recover_codex('\n'.join(rows)))
        self.assertEqual(h.update(tail,80),'\n'.join(rows))
        self.assertFalse(h.recover_codex('\n'.join(rows)))
        self.assertEqual(len(h.history),115)
        h = Scrollback()
        h.capture('Done',80)
        self.assertFalse(h.recover_codex('This was somebody else.\nDone'))

class InlineCodeAndColors(unittest.TestCase):
    def test_preserves_native_emphasis_without_coloring_whole_sentence(self):
        from relay.agents.parsing import line_styles
        spans = {}
        line = 'All tests passed in 2s'
        fg,_ = line_styles('<pre>• All <b>tests</b> <font color="#75d6ac">passed</font> in 2s</pre>',spans)
        self.assertNotIn(line,fg)
        self.assertEqual(spans[line],[(4,9,'bold'),(10,16,'#75d6ac')])

    def test_web_links_in_reader_escape_attributes(self):
        from relay.ui.preview import markdown,render
        markup = render(markdown('[Guide](https://example.org/?a=1&b=2)'))
        self.assertIn('<a href="https://example.org/?a=1&amp;b=2">Guide</a>',markup)
        self.assertNotIn('href=',render(markdown('[Bad](javascript:example)')))

    def test_table_preview_handles_header_only_and_formatted_cells(self):
        from relay.ui.preview import markdown,render,content
        import tempfile
        from pathlib import Path
        # Header-only table does not crash.
        header_only = render(markdown('| Name | Value |\n| --- | --- |\n'))
        self.assertIn('<b>Name  │  Value</b>',header_only)
        # Formatted cells align by visible width, not markup length.
        formatted = render(markdown('| Col | Val |\n| --- | --- |\n| **A** | 1 |\n| Long | 2 |\n'))
        lines = formatted.removeprefix('<tt>').removesuffix('</tt>\n').splitlines()
        self.assertEqual(lines[1].index('│'),lines[2].index('│')+len('<b></b>'))
        # Non-UTF-8 text files preview cleanly with replacement characters instead of raising.
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/'latin1.txt'
            p.write_bytes(b'caf\xe9\n')
            widget = content(p)
            self.assertIn('caf',widget.get_text())

class StreamingLayout(unittest.TestCase):
    def test_explicit_break_survives_screen_parsing(self):
        from relay.agents.parsing import reflow_prose
        line = 'A Markdown paragraph with an explicit break at the right edge of this row.'
        self.assertEqual(reflow_prose(response(line+'  \nnext line\n› '),80),line+'  \nnext line')

    def test_link_wraps_without_spaces(self):
        from relay.agents.parsing import reflow_prose
        first = 'https://example.org/articles/'+'a'*51
        self.assertEqual(reflow_prose(first+'\n/second',len(first)),first+'/second')

    def test_previous_claude_completion_does_not_end_a_new_turn(self):
        from relay.agents.parsing import finished_turn
        self.assertFalse(finished_turn('✻ Brewed for 1s\n❯ Next task\n❯ '))
        self.assertTrue(finished_turn('❯ Next task\n✻ Brewed for 1s\n❯ '))

    def test_runs_markup_preserves_interior_spaces_matching_trailing_run(self):
        from relay.agents.parsing import runs_markup
        runs = [('Model','weight="bold"'),('  ',''),('Claude','foreground="#f0a77c"'),('  ','')]
        self.assertEqual(
            runs_markup(runs),
            '<span weight="bold">Model</span>  <span foreground="#f0a77c">Claude</span>',
        )
        # Skipping into the final run still trims its trailing whitespace.
        self.assertEqual(runs_markup([('    tail   ','')],skip=4),'tail')
