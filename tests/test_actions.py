from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
from relay.agents.actions import Action, parse, codex_flags


class ActionsTest(unittest.TestCase):
    def test_markers(self):
        self.assertEqual(parse(' ● ▶ echo hello ◀\n▶ echo hello ◀\n◇ a b.md ◀'),
                         [Action('Run','echo hello'),Action('Preview','a b.md')])
        for line in ('▶ truncated','▶ echo ◀ tail','▶ echo\nmore ◀','▶ echo\u202eabc ◀','prefix ▶ cmd ◀'):
            self.assertEqual(parse(line),[])

    def test_preserves_existing_codex_instructions(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,CODEX_HOME=tmp):
            root=Path(tmp)
            self.assertIn('developer_instructions=',codex_flags(root)[1])
            (root/'config.toml').write_text('developer_instructions="keep"')
            self.assertFalse(codex_flags(root))

    def test_agent_commands(self):
        text = ('● ! npm test\n!git diff --stat\n$ cargo build\n⏺ Bash(git status)\n'
                'Run `pnpm dev` or `uv run pytest`.\n'
                '```bash\n./scripts/start-my-app.sh\n# comment\n```\n'
                'npm test\n```python\nprint(123)\n```')
        items=parse(text)
        self.assertEqual([x.value for x in items],['npm test','git diff --stat','cargo build',
                          'git status','pnpm dev','uv run pytest','./scripts/start-my-app.sh'])
        self.assertTrue(all(x.inferred for x in items))

    def test_file_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'image one.png').touch()
            (root/'report.md').touch()
            self.assertEqual(parse('![plot](image%20one.png)\nRead `report.md`\n![](https://host/image.png)',root),
                [Action('Preview','image one.png'),Action('Preview','report.md')])

    def test_non_commands(self):
        for text in ['  ⎿  test','  ⎿  git status','!!','!=','!','This is just a sentence.','Bash(incomplete',
                     '```sh\nfoo\n','! echo bad\u202e','! echo foo \\']:
            self.assertEqual(parse(text),[],text)

    def test_claude_rendered_tool_rows(self):
        screen = ('⏺︎ Bash(git status --short)\n'
                  '  ⎿  !pnpm test\n'
                  '⏺\xa0Run: npm run build\n'
                  '❯ ! `npm run dev`\n'
                  '╭────────────────────────────────╮\n'
                  '│  $\xa0npm run lint               │\n'
                  '│  ● ▶\ufe0f npm run format ◀\ufe0f         │\n'
                  '╰────────────────────────────────╯')
        items = parse(screen)
        self.assertEqual([a.value for a in items], [
            'git status --short', 'pnpm test', 'npm run build', 'npm run dev',
            'npm run lint', 'npm run format'])
        self.assertTrue(all(a.inferred for a in items[:-1]))
        self.assertFalse(items[-1].inferred)

    def test_claude_annotated_wraps_are_inferred(self):
        screen = ('⏺ Bash(npm run test\n'
                  '    -- --ci)\n'
                  '⏺ ▶ git diff\n'
                  '  --stat ◀\n'
                  '│   ▶ npm run build      │\n'
                  '│     --workspace web ◀  │\n'
                  '⏺ ! pnpm run lint \\\n'
                  '    --fix')
        items = parse(screen)
        self.assertEqual([a.value for a in items], [
            'npm run test -- --ci', 'git diff --stat', 'npm run build --workspace web',
            'pnpm run lint --fix'])
        self.assertTrue(all(a.inferred for a in items))

    def test_claude_boxed_fences(self):
        screen = ('│ ```bash               │\n'
                  '│   my-local-task run   │\n'
                  '│   npm test            │\n'
                  '│ ```                   │')
        self.assertEqual([a.value for a in parse(screen)], ['my-local-task run','npm test'])

    def test_claude_hints_and_truncated_rows_are_not_commands(self):
        for line in ('! for bash mode · ? for shortcuts','! for shell mode','⎿  ! to run a shell command',
                     '⏺ Bash(npm run …)','│ ! npm run build…   │', '⏺ Bash(git diff\nmore)',
                     '⏺ ▶ echo\n   $ npm run build ◀', '▶ npm foo\n  && echo bad\n\n  ◀'):
            self.assertEqual(parse(line),[],line)

    def test_reply_order_and_repeated_commands(self):
        from relay.agents.actions import grouped,screen_replies
        screen = '› setup\n! npm install\n! npm test\n› verify\n! npm test\n! npm run lint\n❯ '
        replies = grouped(screen_replies(screen),Path.cwd())
        self.assertEqual([name for name,_ in replies],['Latest reply   ·   verify','Previous reply   ·   setup'])
        self.assertEqual([[i.value for i in items] for _,items in replies],
                         [['npm test','npm run lint'],['npm install','npm test']])
