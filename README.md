# Relay

A Linux project terminal built with GTK 4, VTE and Python. Run from this directory on NixOS with flakes and nix-command enabled. The first launch builds a local runtime from the nixpkgs registry.

```sh
./relay ~/Code/gnocchi ~/Code/GavBar
```

Use any local directories. Each canonical directory gets one window. Additional launches on the same desktop session route through the GTK application over D-Bus. Without arguments Relay opens the current directory on first launch or brings a hidden project back. Desktop focus and workspace changes depend on compositor policy.

Close a window and choose **Keep running** to retain its shells, scrollback and tabs in memory. The application stays running even when all windows are hidden. Keep the original process alive. Exiting the application or logging out ends this persistence. **Terminate** closes terminals and sends hangup to the shells. Detached processes can survive.

## Keys

Hold Ctrl and Shift for these shortcuts.

| Key | Action |
| --- | --- |
| O | Open a project folder |
| T / W / R | New tab, close, rename |
| B | Toggle sidebar |
| L | Project chats, archive and handoffs |
| U | Unified usage across harnesses |
| M | Read selection or visible terminal as Markdown |
| A / J | Attention list, next request |
| P | Preview a local file |
| F | Search scrollback |
| C / V | Copy, paste |
| H | Shortcut reference |

Ctrl Space opens the project switcher. Search by project, path, name, process or state. Enter expands a project and selects its active tab, or the first matching tab when searching. Press Enter again to open it, or move with the arrow keys. With the search empty, Left collapses the group and Right expands it. Ctrl Tab and Ctrl Shift Tab cycle tabs. Ctrl plus, minus and zero control zoom. Escape dismisses previews and the switcher. Use arrow keys and Enter to choose a result.

## Live agent view

Start Claude Code, Codex or Antigravity in a terminal. Relay opens the agent view automatically for recognized agents. Detected approval menus appear as a card in the agent view, and other prompts it cannot read return to the raw CLI. If the foreground process is a shell or Relay cannot identify the agent, Live opens in read-only mode. Press Escape to type in the terminal. The shared view renders the current terminal screen as the CLI redraws it, with a distinct activity symbol and accent for each agent. Updates follow the display frame clock. A CLI that buffers its response will still appear in bursts. Use **Escape** for the original terminal, scrollback, approval prompts and native menus.

Live renders basic Markdown, unified diffs and up to ten local images inside the working directory. Paste a screenshot or copied image with **Ctrl V** or **Ctrl Shift V**, or drag local image files into the agent pane. Attachments appear as removable thumbnails above your text. Click × to remove one. Up to ten images are allowed per draft. Clipboard images are saved as private temporary PNGs until Relay exits. Sending or transferring the draft passes quoted local file references to the CLI. These can appear in raw terminal output and CLI history. The agent must be able to read the files. Adding an image does not submit the draft. Use **Aa** to change the font, size and motion for this session. **Ctrl Shift M** opens the separate Markdown reader from the terminal.

Prompts (including multiline prompts) have a unified shaded background in the transcript. While an agent works, a per-harness aurora loader, a consistent shimmering thinking pill (with elapsed time and parsed tokens, hiding raw CLI spinner lines), and a stop button appear above the input, and the window's backdrop light brightens. Background tabs that finish without needing approval get an unread dot in the tab bar and sidebar. Working tabs carry a liquid fill and a breathing glow.

**Queueing, stop, and history.** Press **Enter** to send single-line or multiline prompts directly (**Shift Enter** adds a newline). While an agent is working, sending queues your follow-up message in a strip above the input where you can cancel any queued item before it sends; click the stop icon (or press **Escape**) to interrupt the active turn. Press **Up / Down** in the input bar to cycle through previously sent prompts.

**Unified usage.** Click the usage icon in the header bar or press **Ctrl Shift U** to view local rate-limit windows, reset times, and 24h / 7-day activity across Claude Code, Codex and Antigravity in one place.

**Interactive menus.** Approvals, pickers, multi-choice checkbox forms and slash command lists render as clean native cards and palettes with keyboard and click navigation, falling back safely to the raw PTY for unrecognized screens.

Tabs and sidebar rows show the chat's title with the harness as a subtitle. Titles come from the same local indexes as Chats and refresh every 15 seconds.

**Voice.** With Claude Code dictation enabled (`/voice`, hold mode), hold Space in an empty draft or hold the mic button. Relay streams the held key to Claude, which records and transcribes. The transcript then moves into Relay's draft and Claude's input is cleared with Ctrl U. The mic button for Codex runs its `/voice` command.

**Approvals from anywhere.** An approval menu appears as the same card in three places: in the chat, in the Attention list (Ctrl Shift A) and under the session in the sidebar of every window. The sidebar shows short labels: Yes, Always and No. In the chat, keys go to the CLI, so ↑ ↓ and Enter work as they do in the terminal, and the card follows the CLI's highlight. The chat transcript stops above the menu, so the request appears once. In Attention, a digit answers with that option, Enter confirms the highlighted option (marked ↵) and Ctrl Enter opens the chat. Clicking an option or pressing a digit moves the agent's selection one arrow key at a time, re-reads the screen to confirm the highlighted option, and only then presses Enter. If the menu changed, nothing is sent.

**Resume pickers.** Running `claude --resume`, `codex resume` or `agy --conversation` without an ID opens Relay's Chats dialog filtered to that harness. Choosing a chat exits the native picker and resumes it in the same tab. Escape leaves the native picker untouched.

**CLI colors.** Lines the CLI draws in a single color, such as usage-limit warnings, keep that color in the shared view and the pinned status line. Disable motion with **Aa**. AGY login, trust and selection screens use native terminal controls.

The mouse wheel moves through Live in terminal-sized steps. Page Up and Page Down work from the prompt. Scrolling up pauses following until you reach the bottom. Live keeps up to 1,500 displaced lines in memory per session when successive screens overlap. Full redraws and resizes can obscure intermediate lines. Escape opens the original CLI and its own scrollback.

**Shift Enter** adds a line. **Enter** sends single-line or multiline drafts directly (or queues them while the agent is working) when Relay recognizes the foreground agent, sees an empty prompt at the bottom and can verify the echoed text or paste chip. If verification fails, check the terminal before retrying because the draft may already be pasted. **Ctrl Enter** pastes a draft for manual review. With an empty draft it opens command and file actions. Unsent drafts stay with their tab.

## Activity

Relay checks the active shell’s foreground process when output arrives, with a 750 ms background poll across all sessions. It recognizes common executable names for Codex, Claude Code, Gemini, Aider, OpenCode and Antigravity. Wrappers, remote sessions and multiplexers can obscure them. English approval menus and interrupt hints are heuristics. Unrecognized agent screens show **unknown**. Relay keeps screen text in memory and does not write it to disk or send it to a service.

Run `relay-run make test` or `relay-run codex` to report a command's lifecycle. Completion and failure refer to its exit code. An agent hook inheriting the shell environment can call `relay-status approval`, `relay-status waiting`, `relay-status working`, `relay-status completed` or `relay-status failed`. Waiting, approval and failed appear in Attention. Explicit reports persist until replaced, cleared with `relay-status unknown`, or superseded by a newly recognized agent. Each terminal has its own temporary status file. No hooks are installed automatically.

## Previews and tests

Markdown includes basic formatting, code blocks and pipe tables. Preview PNG, JPEG, SVG diagrams and other supported images, unified diff files and plain text. There is no embedded script execution or Mermaid renderer. Text is limited to 200 KB and images to 20 MB.

After building the runtime, run `runtime/bin/relay-python smoke.py` from this directory on an isolated graphical session with Bash. The test starts shells, uses a temporary stand-in for an agent, and closes its windows. The test uses its own GTK application ID.

## Project chats

Open **Chats** with Ctrl Shift L. Relay reads local indexes for the exact project folder and sorts by last update. Hover a row for its timestamp and ID. Type a title, agent or ID, then use the arrow keys. Reopen the dialog to refresh the list.

- **Resume** or Enter starts the original CLI with its saved ID. **Focus** returns to an identified Relay tab.
- **Catch up** or Shift Enter resumes the target with a request to read a private Markdown handoff. The source defaults to the identified current chat, otherwise the most recently updated one. Change **Handoff from** to choose a different source. **Preview** shows the context. The agent buttons start a clean chat by default. Select **Include handoff** to carry that context into a new chat.
- **Draft & focus** pastes a request into an already open agent without sending Enter. Check its prompt before submitting. The action is unavailable for detected working or approval states. External terminals and some manually started agents cannot be matched reliably.

Handoffs are one-way snapshots. Repeat in the opposite direction to bring changes back. The document contains the source title, location, time and up to six recent user and assistant excerpts, or a metadata preview when unavailable. Antigravity uses its CLI summary database and can have only a title or preview. Relay omits separate tool events and reasoning, but chat text can still contain secrets. Review sensitive chats before sharing. The receiving CLI may send context to its provider and may request permission to read the file. On-demand handoffs stay in a private temporary directory until normal shutdown. Archive recovery documents persist separately. Opening history or resuming alone does not trigger a handoff.

Supported indexes are Codex state SQLite plus session logs, Claude Code project JSONL, and Antigravity CLI conversation summaries. Provider schema changes, deleted logs and other project roots can prevent discovery. No provider data is rewritten. The terminal remains available for native pickers.

## Archive and recovery

**Chats** separates Active, Archive and Handoffs. Use the agent filter on any page. Archive a chat manually or let Relay archive it after 14 days of inactivity. Active Relay chats that can be identified are protected. Restoring a chat or resuming activity before expiry resets the timer. Older chats already past the threshold when first discovered get a full 14 days in the archive.

After another 14 days in Archive, Relay saves a private Markdown snapshot before permanently excluding that chat ID from this project in Relay. The original CLI history remains untouched. A failed write leaves the chat archived for retry. In **Handoffs**, preview the snapshot or pick an agent to revive it as a fresh chat. Snapshots contain excerpts or available metadata, never a guaranteed complete transcript.

The library and recovery files live in `$XDG_STATE_HOME/relay` (default `~/.local/state/relay`). Recovery files can contain sensitive text and have no automatic expiry. Relay checks known projects on startup, hourly while running, and when opening Chats. If Relay was closed, maintenance catches up on the next check.

## Appearance and window navigation

Relay uses translucent surfaces with GTK backdrop blur where supported, over soft drifting light in the project and agent colors. The chat runs edge to edge. Only the sidebar and tab bar have borders. The sidebar and tab bar slide and fade. They translate rather than clip, because GTK 4.24 crashes on a collapsing clip region under blur, and the layout changes once per transition so the terminal does not rewrap every frame. Tabs swap immediately and fade in, so two terminal cursors never overlap. On the software (Cairo) renderer, blurred shadows, looping animations and the moving backdrop are turned off. The window has no minimize, maximize or close buttons. Use the keyboard button for shortcuts. Close the window from your desktop, for example with Alt F4, and close a tab with Ctrl Shift W. The version appears at the bottom of the sidebar and in the shortcuts list.

The sidebar replaces the top tab strip when open. Double-click empty space in the session list or tab strip to start a shell in the current project. Middle-click a session in either place to request closing it. Click the color dot beside the window title or any sidebar project to change its color. Relay saves it locally and applies it to selected rows, the pane outline, captions and a subtle window tint. Ctrl Shift T and Ctrl Shift W also work.

Relay briefly shows project names and parent paths when it sees Alt Tab or loses focus with Alt held. Holding Alt alone and using Alt with arrow keys leave the terminal unobstructed. Releasing Alt or returning focus clears them, with a timeout in case the desktop intercepts the release. This helps live Alt Tab thumbnails. Switchers can use cached images or icons, and Relay cannot see Alt presses in other apps.

## Ctrl Enter

Select a trusted single-line command and press **Ctrl Enter**. Relay runs it immediately in a new tab in the source shell's working directory when available. A leading `$ ` prompt is stripped. Multiline, long or control-containing selections open review. The configured shell uses `-c`, so shell-local variables and aliases are not inherited. After exit the tab keeps its output and starts an interactive shell.

With no selection, agent actions are grouped by reply, newest first. Scroll or use the arrow keys to move through earlier replies. Relay reads up to 24 recent replies from the last 768 KB of a matched Claude Code or Codex transcript. Only the current session ID is used. Where no matching log is available, including Antigravity, Relay looks for prompt boundaries on the current terminal screen. Command recognition and message boundaries can be incomplete. Each command runs in the current session directory.

In a shell Relay checks the visible terminal. Explicit markers include `▶ git status ◀` for a command and `◇ README.md ◀` for a file. A single explicit action in a shell runs immediately on Ctrl Enter. Detected agent sessions open the picker for review. Any program can print markers, so check them before using the shortcut.

Relay also recognizes common executable names, Claude-style `! npm test`, `$ git diff`, `Bash(...)`, inline code, shell fences and local Markdown or image references. Inferred commands always open the picker unless explicitly selected. Use Up and Down, then Enter or Escape. A CLI that crops or reflows a command can obscure it during screen detection. The picker shows the command and working directory. No clipboard fallback is used.

**Ctrl Shift M** opens a reading view of the selected text or the current screen. **Ctrl Shift P** opens a file picker. Escape returns to the running terminal. Markdown can embed up to ten local images under the document directory. No remote images are fetched. Shell typing briefly brightens the native caret when GTK animations are enabled. Agent screens control their own cursor.

The Chats launcher passes formatting instructions to Claude Code and to Codex when an existing developer instruction setting is not detected. Antigravity receives them in handoff prompts only. Manually launched CLIs retain their usual configuration. Marker recognition works with any CLI, and emitted formatting depends on the model.

## Build

Run `nix build --impure -f package.nix` to create `result/bin/relay` and a desktop entry under `result/share/applications`. Run `runtime/bin/relay-python -m unittest` for offline history and handoff fixtures. The graphical smoke test additionally exercises command execution, review and a handoff to a stand-in CLI.
