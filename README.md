# Relay

Relay is a Linux terminal for working with AI coding agents across many projects at once. Claude Code, Codex and Antigravity run in their own CLIs, unchanged. Relay reads their screens and turns each one into a calm chat view, with approvals, activity and voice where you can see and reach them.

![Relay showing a Claude Code reply with a rendered diff, while another project waits on an approval and a third is working](docs/screenshots/relay-live-view.png)

![An approval from Claude Code, answerable from the chat or straight from the sidebar](docs/screenshots/relay-approval.png)

## Features

- **One window per project.** Each folder gets a window with its own tabs, and the sidebar shows every open project. Ctrl Space jumps between them by name, path, process or state.
- **Live agent view.** Markdown, code, diffs and local images render as a readable chat. The CLI still owns the session, so its commands, tools and permissions all work as usual.
- **Approvals anywhere.** Answer a permission prompt in the chat, from the sidebar of any window, or from the Attention list.
- **Real activity.** A thinking pill shows what the agent is doing, for how long and how many tokens. Working tabs animate, and finished work you haven't seen gets a dot.
- **Native voice.** Start a provider's two-way call from the composer. The call pill follows Codex's own microphone meter when available. For calls started in Relay, a local PipeWire meter can animate the orb when the provider has no meter. Switching away requests mute when Relay recognizes the shortcut. Returning requests unmute only for a mute Relay made. Check the call indicator for confirmation.
- **Local dictation.** whisper.cpp runs on your machine, and the text lands in your draft, never sent until you send it.
- **Interactive CLI screens.** Slash menus, choices and forms become controls. A CLI's own pages, such as `/config`, `/effort` or Codex's `/status`, open as cards in the chat with the CLI's colours and key hints, and close back to your draft.
- **Relay connection.** Agents started in a Relay terminal can ask Relay which tab and project they're in and what the other agents there are doing. A chip in each tab lists every question and Relay's answer. With your permission, agents can also read and type into the same terminals you use, so a server they start is one you can see and stop. And an agent can show you a chart, a diff or a screenshot beside the chat, without interrupting you.
- **Chats and handoffs.** Browse every local Claude Code, Codex and Antigravity chat for a project. Resume one, or catch another agent up on its work: agents keep a small handoff ledger as they go, so any chat, in any harness, can pick the work up.
- **Usage and project insights.** Quota and token use across harnesses side by side, this project's totals with an API-price estimate, and a Project page of the work done here: activity by day, per-harness totals, handoffs, decisions and commits.
- **Plain terminals too.** Shells and other programs run in a normal VTE terminal, with Ctrl Enter to run commands an agent suggested.

The [guide](docs/guide.md) covers every key, panel and behaviour in detail.

## Why I built it

<!-- A first draft drawn from Relay's design principles. Rewrite it in your own words. -->

I work with several agents across several projects at once, and a row of terminals makes that hard to follow. I couldn't tell which agent was waiting on me, what a tool had actually run, or where a useful thread of context lived. Agent apps that hide the CLI lose the parts that make each harness good.

Relay keeps each CLI exactly as it is and adds what's missing around it:

- **Transparency.** Show what ran, what changed and what's unknown.
- **Tactility.** Every status is a way into the work, and nothing loses your draft or your place.
- **Efficiency.** No extra model calls, no new workflow to learn, and context moves only when you choose.

## Running it

Relay uses GTK 4, VTE and Python on Linux. Use Nix with flakes enabled for the bundled runtime, or [use your distribution's packages](docs/guide.md#linux-without-nix).

```sh
./relay --check-runtime                      # check dependencies without starting a session
./relay ~/Code/project-a ~/Code/project-b    # run from a checkout
nix build --impure -f package.nix            # or build result/bin/relay and a desktop entry
```

The code lives in `src/relay`: `agents/` reads CLI screens, `data/` reads local chat history and usage, and `ui/` holds the widgets. Run the tests with `runtime/bin/relay-python -m unittest`.

Licensed under [Apache 2.0](LICENSE).
