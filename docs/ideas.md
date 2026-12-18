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

### Handoffs and catch-up

Abandon a chat without losing anything, and start a new one, in any harness, already up to date.

Relay already has half of this. **Chats** can catch up a chat from another, and it archives a chat after 14 days with a recovery snapshot. Both carry only about six recent message excerpts: no facts, and nothing about what's left to do.

Researched: [tstack's catch-up](https://github.com/t3dotgg/tstack/tree/main/skills/catch-up) (MIT), community handoff skills such as [robertguss's](https://github.com/robertguss/claude-code-toolkit/tree/main/skills/handoff) and [davila7's](https://github.com/davila7/claude-code-templates/tree/main/cli-tool/components/skills/enterprise-communication/session-handoff), and cross-agent tools such as [handoff-agent](https://pypi.org/project/handoff-agent/).
- From tstack: before resuming, check that the work is still needed against what changed since. And its 15-second status shape: what this is, where it's at, what's left, next step. Not its PR closing, rebasing and force pushes, which don't fit committing to main.
- From the community skills: chain each handoff to the one before it, and keep what's confirmed apart from guesses, so a guess doesn't arrive as a fact.
- Not taken: skill files. They only reach Claude Code, depend on the model remembering to write, and leave files in the repo. Relay already reads all three harnesses' transcripts and speaks to all three over MCP, so it's the right place.

Each chat carries its own line of work. The chip shows that work or, in a fresh chat, the newest available handoff, with Catch up here on Enter. Up to three other handoffs show below it; more fold under **Other handoffs**. Only the suggested handoff lights the chip.

Second round of research, on keeping handoffs small, cheap to keep up to date, and holding reasoning as well as changes:
- [ACE](https://arxiv.org/abs/2510.04618) and [Factory](https://factory.ai/news/evaluating-compression): rewriting one summary loses detail over time; merging small itemized updates holds up. Factory also found summaries track touched files poorly, so facts come from git.
- [JetBrains](https://blog.jetbrains.com/research/2025/12/efficient-context-management/): plain mechanical trimming matches model summaries at half the cost, so compression needs no model. [Manus](https://manus.im/blog/Context-Engineering-for-AI-Agents-Lessons-from-Building-Manus): keep it restorable, and keep updates rare and cheap.
- [Letta](https://docs.letta.com/advanced/memory-management): hard limits the agent can see. [Cline](https://docs.cline.bot/best-practices/memory-bank) and decision records ([O'Reilly](https://oreilly.com/radar/coding-agents-love-decision-records/), [Copes](https://flaviocopes.com/project-decisions/)): keep decisions with their why and the options rejected, or a new agent proposes them again.
- [Graphiti](https://mintlify.com/getzep/graphiti/concepts/temporal-model) and [Mem0](https://zby.github.io/commonplace/agent-memory-systems/reviews/mem0/): never delete, invalidate; and only explicit operations change entries. [Copilot memory](https://docs.github.com/en/copilot/concepts/agents/copilot-memory): cite the code and check it before trusting a memory. [Beads](https://github.com/steveyegge/beads): fold old closed work. [Generative Agents](https://arxiv.org/pdf/2304.03442): pick by recency, importance and relevance within a budget.
- PreCompact hook tools ([issue 43733](https://github.com/anthropics/claude-code/issues/43733)): asking the agent to remember to save state fails; the harness has to trigger it.

So the handoff is a typed ledger: asks, decisions (why, rejected), findings (with detail kept aside), ideas ruled out, tasks and questions, plus a status and next step that replace themselves. Agents send only what's new and close entries by number; caps per kind make them merge rather than pile up. Nothing is deleted. The view an agent reads is built by Relay within about 800 tokens: open entries first, pinned ones always, newest first, the rest counted and one call away by kind, number or search across the project. Entries record time, commit, chat and the files they're about, so changes since are flagged. At 95% of a 5-hour or weekly limit the chip offers to hand off, once a window.
- **Facts, with no model calls:** commits and changed files since the work started, from git; commands Claude Code ran, from its transcript (Codex now runs commands as code, so its log can't be read reliably); the limit a chat stopped at.
- **Catch up:** a new chat spends nothing until you ask. Then it reads the view, checks git since, marks done what's done, and gives the 15-second summary before doing anything. One path everywhere: the chip, typing "catch up", and Chats all use the handoff when there is one. An agent without Relay's tools gets the view in the message; only chats that never kept a handoff fall back to message excerpts.
- **Rejoining:** a chat finds its own work again when it's resumed, after a restart too. A new Antigravity chat has no ID until its first message, so Relay looks it up then from Antigravity's own record of the folder's newest conversation, and only when no other Antigravity runs in that folder.
- **History:** every line of work stays browsable in the sheet, with closed entries and which chat wrote what: an audit trail of what was discussed, decided and not built.
- Left: archiving a chat could also mark its track loose, and the 14-day recovery snapshot could include its handoff. Watch how often agents write unprompted and whether they pick the right kinds; the tool description is where to tune it. Limit readings for Claude Code come from its cached utilization, which can lag; the on-screen warning covers the gap.

## Shaping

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
