# Relay

Relay is a Linux terminal for working with multiple AI agents across projects. Each agent runs in its own CLI. Relay helps you see what happened, inspect the details, and decide what context goes where.

## Design principles

- **Transparency.** Show which tools ran, which agents were called, and what changed in their context. Make it clear what Relay did and what the CLI reported. When the evidence is incomplete, say what’s unknown.
- **Tactility.** Make a status indicator a way into the work. A click or keystroke should reveal the command, its output, or a subagent’s progress. Give immediate feedback and let people return to their place without losing a draft or scroll position.
- **Efficiency.** Let each harness own its model, tools, permissions, and execution. Keep familiar CLI workflows intact. Make it easy to inspect, select, and pass along relevant context without repeating work or quietly adding model calls.

## Getting started

Relay uses GTK 4, VTE and Python. Run from this directory on NixOS with flakes and nix-command enabled. The first launch builds a local runtime from the nixpkgs registry.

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
| M | Read selection or agent transcript as Markdown |
| A / J | Attention list, next request |
| P | Preview a local file |
| F | Search scrollback |
| C / V | Copy, paste |
| D | Start or stop dictation in an agent view |
| H | Shortcut reference |

Ctrl Space opens the project switcher. Search by project, path, name, process or state. Enter expands a project and selects its active tab, or the first matching tab when searching. Press Enter again to open it, or move with the arrow keys. With the search empty, Left collapses the group and Right expands it. Ctrl Tab and Ctrl Shift Tab cycle tabs. Ctrl plus, minus and zero control zoom. Escape dismisses previews and the switcher. Use arrow keys and Enter to choose a result.

## Live agent view

Run Claude Code, Codex or Antigravity as usual. The CLI owns the session and handles commands, permissions, tools and model requests. Relay reads its terminal screen and displays an agent-specific view. Shells and unrecognized programs stay in VTE. The view updates on the display frame clock, so a CLI that buffers output still appears in bursts.

Live renders Markdown headings, lists, code, unified diffs and up to ten local images inside the working directory. Click an HTTP or HTTPS link to open it in the browser. A Markdown link to a file inside the working directory opens a local preview. Drag to select text without opening a link. Paste a screenshot or copied image with **Ctrl V** or **Ctrl Shift V**, or drag local image files into the agent pane. Attachments appear as removable thumbnails above your text. Click × to remove one. Up to ten images are allowed per draft. Clipboard images are saved as private temporary PNGs until Relay exits. Sending or transferring the draft passes quoted local file references to the CLI. These can appear in raw terminal output and CLI history. The agent must be able to read the files. Adding an image does not submit the draft. Use **Aa** to change the font, size and motion for this session. **Ctrl Shift M** opens the separate Markdown reader from the terminal.

### Reading and replying

- **Thinking pill** shows the CLI's current activity verb, time and token count when available. Relay removes recognized spinner rows from the displayed transcript. Pixel glyphs indicate activity and a dithered edge moves along the working tab. Only a successful prompt submission pulses the input border. A dot marks unread output when work settles outside the focused tab. Requests for intervention go to Attention.
- **Enter** sends a draft after Relay verifies the foreground agent, an empty prompt and the echoed text or paste indicator. **Shift Enter** adds a line. If Relay cannot verify a paste, check the input before pressing Enter again. **Ctrl Enter** transfers your draft to an empty CLI prompt for manual review. If the CLI already has text, it opens that input for review and keeps your Relay draft separate. With an empty draft it opens command and file actions. **Up / Down** recall sent prompts and restore an unfinished draft.
- **Ctrl C** copies selected response or draft text. With no selection it sends one Ctrl C to the foreground agent, allowing the CLI to interrupt work or ask for a second press to exit. During voice recording it cancels dictation. **Ctrl Shift C** only copies.
- **Queue** a follow-up by pressing Enter during work. Cancel with ×. Queued messages stay with their session and can send while another tab is active. **Escape** or the stop icon interrupts work and pauses the queue. A second stop within 2.5 seconds sends Ctrl C if still working. Resume with the play button.
- **Scroll** up to pause following output. Switching tabs preserves your reading position. Return to the bottom to follow again. Page Up and Page Down also work from the composer. Relay keeps up to 50,000 displaced lines per session. Codex sessions launched from Chats use `--no-alt-screen` to preserve terminal scrollback. Commands typed into the shell are passed through unchanged. On a full-screen Codex redraw, Relay can restore missing rows from the most recent local reply if it can identify the conversation and match the visible ending. Missing logs, full redraws and resizes can still obscure intermediate lines.
### Voice

The **microphone** or **Ctrl Shift D** toggles local dictation in every agent view. The waveform uses the microphone audio, and a temporary line in the composer previews the latest phrase roughly once a second. Preview words can change as you speak. Stop recording to transcribe the whole clip and append it to the editable draft once. **Escape** cancels. Relay never submits dictation automatically. Recording stops on focus loss, a tab switch or after two minutes.

PipeWire captures mono audio. The bundled whisper.cpp English tiny model runs locally. Set `RELAY_VOICE_MODEL` to use another compatible model. Relay removes temporary WAVs after processing. Only the text you submit goes to your agent.

The **phone plus** button appears with an empty draft for harnesses with two-way voice. It starts the CLI's native call in the current session. Your provider handles the microphone, playback, access and any usage charges. The call bar shows the provider, elapsed time since detection, mute and hangup. The orb follows the CLI's reported state. It breathes while listening, pulses outward while speaking and stops when muted. Relay doesn't open a second audio stream for the animation.

Switching tabs, hiding a project or leaving its window asks the CLI to mute the outgoing call. The call stays connected. A crossed-out microphone on the tab means the CLI confirmed mute. **Unmute** explicitly when you return. A pending change or **Check mic** means silence isn't confirmed. Relay won't blindly repeat a toggle or change the system microphone. If a menu obscures the controls, check that call before speaking privately.

| Harness | Start or end | Mute or unmute |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/developer-commands?surface=cli) | F8 | F9 |
| [Antigravity](https://antigravity.google/docs/cli/commands/voice/) | F6 starts, Esc ends | F6 during a call |

Relay forwards the default function keys and reads status from visible CLI controls. Availability depends on your build, key bindings, account and audio devices. If the state is unclear, use `/voice stop` in the CLI. [Claude Code](https://code.claude.com/docs/en/voice-dictation) documents dictation only, so Relay shows the local microphone there.

### Commands and approvals

Type **/** in an empty draft to see the CLI's own completions. Relay renders recognized commands, choices, checkbox forms and section tabs as GTK controls. Arrow keys, Tab, Space, Enter and Escape go to the live CLI as appropriate. When Relay cannot identify the selection, use keyboard navigation. Unfamiliar interactive screens stay in the transcript with keyboard input routed to the CLI.

Answer approvals in chat, the sidebar of any window or **Attention** (Ctrl Shift A). Enter confirms the highlighted option. A digit chooses a numbered option. In Attention, Ctrl Enter opens the chat. A click on another option steps the CLI selection and waits for a matching redraw before confirming. A changed question, command or option list cancels the pending action.

Running `claude --resume`, `codex resume` or `agy --conversation` without an ID opens Chats filtered by harness. Choose a conversation to resume it in that shell. Escape leaves the CLI picker open. Chat titles come from the local indexes, with the first sent prompt as a fallback. The harness appears below the title.

### Status and usage

The fixed footer keeps recognized limit messages outside the transcript. Live text retains CLI colors and emphasis where the terminal provides matching text ranges. Usage warnings without a readable color get an amber fallback. **Ctrl Shift U** opens three columns of local usage. The 24-hour and 7-day activity summaries stay visible as you scroll through quota details. Each bar fills as quota is used. The label above shows the percentage used, and the line below shows what is left and when the limit resets, if known. Provider coverage varies. Claude token figures sample recent log entries. Codex and Antigravity show lifetime totals for chats active within each period. Only locally reported quota windows appear. A missing meter means the data was unavailable.

## Activity

Relay checks the active shell’s foreground process when output arrives, with a 750 ms background poll across all sessions. For Claude Code, the first recognized spinner or interrupt control triggers an immediate status check. The thinking pill shows the activity and available timing and token details, including during short gaps between redraws. Relay recognizes common executable names for Codex, Claude Code, Gemini, Aider, OpenCode and Antigravity. Wrappers, remote sessions and multiplexers can obscure them. English approval menus and interrupt hints are heuristics. Unrecognized agent screens show **unknown**. Relay keeps screen text in memory and does not write it to disk or send it to a service.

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

A project shows one Relay panel at a time. Opening another panel replaces the previous one. Escape returns directly to the session. Confirmation dialogs and native system pickers still require a response.

The launcher uses [relay.svg](icons/relay.svg), with a [multi-size ICO](icons/relay.ico) for other desktops.

Relay uses translucent surfaces with GTK backdrop blur where supported. Project color fades from the upper left into neutral glass. The active row, tab and header carry that same accent. Harness colors stay on agent controls, activity indicators and messages. Terminal zoom follows the desktop DPI and rounds to whole pixels. Relay keeps the cell grid aligned while allowing glyph outlines to render without forced hinting. The chat runs edge to edge. Only the sidebar and tab bar have borders. The sidebar and tab bar slide and fade. They translate rather than clip, because GTK 4.24 crashes on a collapsing clip region under blur, and the layout changes once per transition so the terminal does not rewrap every frame. Tabs swap immediately and fade in, so two terminal cursors never overlap. The software renderer (Cairo) limits blurred shadows and looping animations. The window has no minimize, maximize or close buttons. Use the keyboard button for shortcuts. Close the window from your desktop, for example with Alt F4, and close a tab with Ctrl Shift W. The version appears at the bottom of the sidebar and in the shortcuts list.

The sidebar replaces the top tab strip when open. Double-click empty space in the session list or tab strip to start a shell in the current project. Middle-click a session in either place to request closing it. Click the colored Relay icon beside the window title or any sidebar project to change its color. Relay saves your color locally. If another open project already uses it, Relay picks a temporary accent and keeps your preference for a future launch. Ctrl Shift T and Ctrl Shift W also work.

Relay briefly shows project names and parent paths when it sees Alt Tab or loses focus with Alt held. Holding Alt alone and using Alt with arrow keys leave the terminal unobstructed. Releasing Alt or returning focus clears them, with a timeout in case the desktop intercepts the release. This helps live Alt Tab thumbnails. Switchers can use cached images or icons, and Relay cannot see Alt presses in other apps.

## Ctrl Enter

Select a trusted single-line command and press **Ctrl Enter**. Relay runs it immediately in a new tab in the source shell's working directory when available. A leading `$ ` prompt is stripped. Multiline, long or control-containing selections open review. The configured shell uses `-c`, so shell-local variables and aliases are not inherited. After exit the tab keeps its output and starts an interactive shell.

With no selection, agent actions are grouped by reply, newest first. Scroll or use the arrow keys to move through earlier replies. Relay reads up to 24 recent replies from the last 768 KB of a matched Claude Code or Codex transcript. Only the current session ID is used. Where no matching log is available, including Antigravity, Relay looks for prompt boundaries on the current terminal screen. Command recognition and message boundaries can be incomplete. Each command runs in the current session directory.

In a shell Relay checks the visible terminal. Explicit markers include `▶ git status ◀` for a command and `◇ README.md ◀` for a file. A single explicit action in a shell runs immediately on Ctrl Enter. Detected agent sessions open the picker for review. Any program can print markers, so check them before using the shortcut.

Relay also recognizes common executable names, Claude-style `! npm test`, `$ git diff`, `Bash(...)`, inline code, shell fences and local Markdown or image references. Inferred commands always open the picker unless explicitly selected. Use Up and Down, then Enter or Escape. A CLI that crops or reflows a command can obscure it during screen detection. The picker shows the command and working directory. No clipboard fallback is used.

**Ctrl Shift M** opens a reading view of the selected text, the agent transcript or the current shell screen. **Ctrl Shift P** opens a file picker. Escape returns to the running terminal. Markdown can embed up to ten local images under the document directory. No remote images are fetched. Shell typing briefly brightens the native caret when GTK animations are enabled. Agent screens control their own cursor.

The Chats launcher passes formatting instructions to Claude Code and to Codex when an existing developer instruction setting is not detected. Antigravity receives them in handoff prompts only. Manually launched CLIs retain their usual configuration. Marker recognition works with any CLI, and emitted formatting depends on the model.

## Build

Run `nix build --impure -f package.nix` to create `result/bin/relay` and a desktop entry under `result/share/applications`.

### Verifying CLI compatibility

Relay follows the visible screen and foreground process. `activity.py` recognizes work indicators, `approvals.py` reads menu structure, and `interface.py` separates the transcript, draft and footer. A CLI update that changes its prompt layout, keyboard bindings or local history schema can need an adapter change. The tests cover representative screens and delayed repaints. When testing a new release, check the installed CLI's own trust and login prompts before sending anything.

Run `runtime/bin/relay-python -m unittest` to check the parsers, queue delivery, file ownership, local usage readers and history fixtures. Use an isolated X display for `smoke.py`. It creates temporary projects, runs stand-in agents, and exercises keyboard navigation, remote approval, slash menus, attachments, follow mode, the thinking pill and handoffs. Set `RELAY_TEST_PACKAGE=1` to exercise the Nix build. Set `SHOT` to the ImageMagick `import` executable on a dedicated 1200×800 X display to also check rendered terminal strokes across repeated draws.
