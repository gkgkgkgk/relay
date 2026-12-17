# Ideas

A living list of what Relay could become. Ideas move between sections as they firm up, and leave when they ship or are dropped. Each one should answer to the design principles in the [README](../README.md): transparency, tactility and efficiency.

- **Building** — agreed, designed well enough to start.
- **Shaping** — worth doing, with open questions to settle first.
- **Seeds** — unformed, kept so they don't slip away.

## Building

### Relay connection

One local MCP server that Claude Code, Codex and Antigravity all connect to. Relay tells each CLI which tab, project and agent it is, so every call has a known author. Every call appears in the chat as a chip you can open, so nothing happens out of sight. Most ideas below are small tools on top of this.

- Done: the socket, the `relay-mcp` bridge, identity from the process tree, the call chip, and `whoami` and `list_tabs`. Claude Code and Codex connect per launch.
- Done too: **Connect all harnesses** in Settings → Agents registers Relay in each CLI's global config, which is the only way Antigravity connects. It shows which harnesses are connected.
- Done too: `open_tab` opens a terminal or a new agent chat with a command or prompt typed in. The user sends it, unless Relay has asked and the user allowed a terminal command to run.
- Done too: agents learn at launch that they're in Relay. Claude Code loads Relay's tools up front instead of behind its tool search, and Codex gets a short note.
- Left: reading another agent's chat, which belongs with **Agents talking to each other**.

### Shared terminals

Agents use the same terminals you do: they read them, type into them, and run servers and builds there instead of in the background, so you can see, rerun or stop them yourself.

- Done: `read_tab` and `send_to_tab`, and `open_tab` with run. The first time an agent views or uses a terminal, Relay asks you, with Deny focused. Each link between a thread and a terminal is Off, View or Run. You set it from a small pill in the terminal's corner or from the agent's Relay chip, and it applies from the agent's next call. After a no, the agent can't ask again. The pill brightens while an agent reads or types, and the sidebar marks the terminal. A link ends when its agent process stops.
- Left: waiting for a pattern, such as a server's "ready on port", rather than for output to settle. You can't share a terminal with an agent before it asks.

### Show a display

An agent shows you something it would rather show than describe. It's a way for the model to communicate, not a place to build UI.

- Done: `show`, for Markdown with local images, diffs, images, numbered lines of code, and HTML pages, which open in your browser. It opens in the reader only when you're looking at that chat and not typing. Otherwise it waits, counted and highlighted, in the agent's Relay chip, which also lists everything shown so you can reopen it. No new surface: the reader and the chip already existed.
- Tried on six cases: a plan with a comparison table, a benchmark chart, a proposed diff, before and after screenshots, lines of code to point at, and an HTML mockup. Charts, diffs and before/after screenshots are clearly better than the terminal. Plans and tables are better. Code lines help a little. HTML is only a pointer to the browser, which is right, since you'd open it there anyway.
- Verdict: keep it. Watch whether agents overuse it once they have it; its description asks for "when seeing beats reading". If they do, tighten the description before adding rules.
- Left: no live HTML rendering, which would need WebKitGTK and a sandbox. No way back from a display to the chat, such as a comment on a line.

## Shaping

### Handoffs and catch-up

One private handoff document per project. Relay fills in the facts it already reads from transcripts, such as files touched, commands run and limit warnings, with no model calls. The agent writes a short summary only at checkpoints: a finished task, or a limit warning. A new chat picks it up automatically and says so with a chip that opens the document.

Borrowed from [tstack's catch-up skill](https://github.com/t3dotgg/tstack/tree/main/skills/catch-up): check that the work is still needed before resuming it, and the status shape — what it is, where it's at, what's left, next step. Not borrowed: its rebasing, force-pushing and PR closing, which don't fit a commit-to-main workflow or an automatic step.

- Store it privately in Relay's state, or in the repo so other machines see it?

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
