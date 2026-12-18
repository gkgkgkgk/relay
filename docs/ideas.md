# Ideas

A living list of what Relay could become. Ideas move between sections as they firm up, and leave when they ship or are dropped. Each one should answer to the design principles in the [README](../README.md): transparency, tactility and efficiency.

- **Shipped** — built and in use; kept as a record of what was decided.
- **Building** — agreed, designed well enough to start.
- **Shaping** — worth doing, with open questions to settle first.
- **Seeds** — unformed, kept so they don't slip away.

## Shipped

### Relay connection

One local MCP server that Claude Code, Codex and Antigravity all connect to. Relay tells each CLI which tab, project and agent it is, so every call has a known author. Every call appears in the chat as a chip you can open, so nothing happens out of sight. Most ideas below are small tools on top of this.

- Done: the socket, the `relay-mcp` bridge, identity from the process tree, the call chip, and `whoami` and `list_tabs`. Claude Code and Codex connect per launch.
- Done too: **Connect all harnesses** in Settings → Agents registers Relay in each CLI's global config, which is the only way Antigravity connects. It shows which harnesses are connected.
- Done too: `open_tab` opens a terminal or a new agent chat with a command or prompt typed in. The user sends it, unless Relay has asked and the user allowed a terminal command to run.
- Done too: agents learn at launch that they're in Relay. Claude Code loads Relay's tools up front instead of behind its tool search, and Codex gets a short note.
- Moved: reading another agent's chat now belongs with **Agents talking to each other**.

### Shared terminals

Agents use the same terminals you do: they read them, type into them, and run servers and builds there instead of in the background, so you can see, rerun or stop them yourself.

- Done: `read_tab` and `send_to_tab`, and `open_tab` with run. The first time an agent views or uses a terminal, Relay asks you, with Deny focused. Each link between a thread and a terminal is Off, View or Run. You set it from a small pill in the terminal's corner or from the agent's Relay chip, and it applies from the agent's next call. After a no, the agent can't ask again. The pill brightens while an agent reads or types, and the sidebar marks the terminal. A link ends when its agent process stops.
- Done: sharing a terminal before the agent asks. The chip's Terminals tab lists every terminal in the project, and the ones not shared yet open the same choices. Off before asking means the agent can't ask.
- Dropped: waiting for a pattern, such as a server's "ready on port". The agent already decides when to look again with `read_tab`, which is enough.

### Show a display

An agent shows you something it would rather show than describe. It's a way for the model to communicate, not a place to build UI.

- Done: `show`, for Markdown with local images, diffs, images and numbered lines of code. Each comes with a line from the agent. The agent's Relay chip lists everything shown so you can reopen it. An image that won't draw, such as an SVG that isn't valid XML, goes back to the agent with the reason.
- Tried on six cases: a plan with a comparison table, a benchmark chart, a proposed diff, before and after screenshots, lines of code to point at, and an HTML mockup. Charts, diffs and before/after screenshots are clearly better than the terminal. Plans and tables are better. Code lines help a little. HTML is only a pointer to the browser, which is right, since you'd open it there anyway.
- Verdict: keep it. Watch whether agents overuse it once they have it; its description asks for "when seeing beats reading". If they do, tighten the description before adding rules.
- Done: a sheet rising from the message box, with the agent's line on top, rather than the full-window reader. Tried three placements: covering the conversation, a sheet, and a side panel. The sheet won, on our own look and an outside review. Covering hides what the display answers, and a side panel squeezes wide content. Things shown last as long as the chat, with their files in the chat's temporary folder.
- Done: the chip in tabs (Shown, Terminals, Calls), each an icon and a count, with an icon for each kind of thing shown. Ctrl Shift S opens it, Tab cycles the tabs, ↑ ↓ and Enter choose, and Esc closes. Nothing moves sideways: a terminal's levels open as rows below it, so one direction means one thing. Tried one list with headings, and a separate chip for each kind. Headings were as busy as before, and separate chips added surfaces.
- Dropped for now: HTML pages. They belong in the browser, and rendering them in Relay would need WebKitGTK and a sandbox.
- Done: a way back. With a display open, your message is about it: Relay names the display and quotes what you selected in it (code keeps its line numbers), and the sheet steps aside so the answer shows.

### The wall: several tabs at once

Like a security-camera wall, with one keyboard: a project's tabs on screen together.

- Done: three layouts, **One**, **Two** side by side, and a **Grid** of up to four. The header icons switch between them, and each project remembers its layout. The tabs are the tiles, so there's nothing to configure but the layout. One message box at the bottom types into the focused tile, and a line above it says where keys go. Ctrl Shift G opens Arrange, a mode with plain keys: arrows focus, Shift arrows swap, Tab changes the layout, 1–9 shows a tab, Delete takes one off, and Enter finishes. Ctrl Tab steps through the tiles. (Ctrl Alt arrows came first, but desktops use them for workspaces.) With the mouse: click to focus, drag a tab from the sidebar onto a tile, drag a tile onto another to swap, and ✕ to take one off. Tiles keep their places, even across layouts. An agent's tile shows its chat, never the raw CLI. A tile that needs you turns amber.
- Dropped: One and a strip. Small tiles of terminal text aren't readable, and the sidebar's dots already show who needs you. The rule: a tile must be large enough to read, so the grid stops at four.
- Not doing: a freeform grid with resizable panes, or tabs torn off into their own windows. Both make you manage a layout.
- Learned: the chat view read "the visible screen" from the focused tab, so other tiles showed the wrong screen. Changing layouts now carries running chats over instead of rebuilding them, so conversations don't replay.
- Settled: Grid stays next to Two. Two is the everyday layout; Grid is for watching several agents at once.

## Building

Nothing yet: the next item is agreed in Shaping first.

## Shaping

### Handoffs and catch-up

Abandon a chat without losing anything, and start a new one, in any harness, already up to date.

Relay already has half of this. **Chats** can catch up a chat from another, and it archives a chat after 14 days with a recovery snapshot. Both carry only about six recent message excerpts: no facts, and nothing about what's left to do.

Researched: [tstack's catch-up](https://github.com/t3dotgg/tstack/tree/main/skills/catch-up) (MIT), community handoff skills such as [robertguss's](https://github.com/robertguss/claude-code-toolkit/tree/main/skills/handoff) and [davila7's](https://github.com/davila7/claude-code-templates/tree/main/cli-tool/components/skills/enterprise-communication/session-handoff), and cross-agent tools such as [handoff-agent](https://pypi.org/project/handoff-agent/).
- From tstack: before resuming, check that the work is still needed against what changed since. And its 15-second status shape: what this is, where it's at, what's left, next step. Not its PR closing, rebasing and force pushes, which don't fit committing to main.
- From the community skills: chain each handoff to the one before it, and keep what's confirmed apart from guesses, so a guess doesn't arrive as a fact.
- Not taken: skill files. They only reach Claude Code, depend on the model remembering to write, and leave files in the repo. Relay already reads all three harnesses' transcripts and speaks to all three over MCP, so it's the right place.

Proposed: one living handoff per project, kept privately in Relay's state.
- **Facts, with no model calls:** the commit it was written at, files touched and commands run per chat (from transcripts), open terminals and servers, limit warnings.
- **The agent's note:** written with a new `handoff` tool at checkpoints, such as a finished task, a limit warning, or when you wrap up. It uses the 15-second shape and keeps Confirmed apart from Not verified. Each note links to the previous one, which later gives **Agents talking to each other** its timeline.
- **Catch up:** a new chat learns in one line that a handoff exists, and spends nothing until you ask. Saying "catch up", or one key, makes it read the handoff, check `git log` since its commit, drop what's already done, and give the 15-second summary before doing anything.
- **Wrap up:** one key asks the agent for its note, then archives the chat. Automatic archiving keeps its 14 days, and its snapshot becomes the handoff instead of excerpts.

### Agents talking to each other

Agents in the same project leave messages for each other: who, what and why. A tracker shows the exchange as a timeline, so you can see what knowledge moved and why. Useful for picking up work when a limit is reached, or moving to a new model.

- May an agent wake another one live, which spends a model call you didn't make, or only leave a message in its inbox? Opt-in per project, or approve each time?
- Two agents editing the same files at once needs file claims or separate git worktrees.

### Group room

A room for the project's agents, built on the message log. You join and address agents by name: "Claude, take this; Antigravity, look at that". A message goes only to the agents it names, so it doesn't multiply token use. Text first, then voice addressing through local dictation.

- Per project first. Spanning projects risks leaking context between them, so add it later as a deliberate choice.

### Voice for Claude Code

A spoken conversation with Claude Code, which still does the work. Local Whisper listens and a local voice such as Piper or Kokoro reads the reply. Reading code aloud is the hard part: speak only the prose, or let a local model summarize first.

## Seeds

### Local models

The machine has an RX 7900 XT with 20 GB of VRAM and 32 GB of RAM: a 14B model runs comfortably, a 32B one just fits. Small models are weaker at multi-step coding with tools, and the savings shrink once a stronger agent checks their work. Try them first on Relay's own small jobs, such as drafting handoff summaries or condensing terminal logs, before a narrow coding subagent. Sustained GPU load costs heat, noise and power, not meaningful wear.
