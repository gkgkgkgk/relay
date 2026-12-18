# Relay guide

Everything Relay does, in detail. For an overview, see the [README](../README.md).

## Getting started

Relay uses GTK 4, VTE and Python on Linux. When Nix is available, the first launch builds a local runtime from the nixpkgs registry. Enable flakes and nix-command for this path. You can also [run without Nix](#linux-without-nix).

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
| E | Settings: appearance, the agents' connection and shortcuts |
| H | Shortcut reference, in Settings |

Ctrl Space opens the project switcher. Search by project, path, name, process or state. Enter expands a project and selects its active tab, or the first matching tab when searching. Press Enter again to open it, or move with the arrow keys. With the search empty, Left collapses the group and Right expands it. Ctrl Tab and Ctrl Shift Tab cycle tabs. Ctrl plus, minus and zero control zoom. Escape dismisses previews and the switcher. Use arrow keys and Enter to choose a result.

## Live agent view

Run Claude Code, Codex or Antigravity as usual. The CLI owns the session and handles commands, permissions, tools and model requests. Relay reads its terminal screen and displays an agent-specific view. Shells and unrecognized programs stay in VTE. The view updates on the display frame clock, so a CLI that buffers output still appears in bursts.

Live renders Markdown headings, lists, code, unified diffs and up to ten local images inside the working directory. Click an HTTP or HTTPS link to open it in the browser. A Markdown link to a file inside the working directory opens a local preview. Drag to select text without opening a link. Paste a screenshot or copied image with **Ctrl V** or **Ctrl Shift V**, or drag local image files into the agent pane. Attachments appear as removable thumbnails above your text. Click × to remove one. Up to ten images are allowed per draft. Clipboard images are saved as private temporary PNGs until Relay exits. Sending or transferring the draft passes quoted local file references to the CLI. These can appear in raw terminal output and CLI history. The agent must be able to read the files. Adding an image does not submit the draft. Text size, font and motion are Relay-wide settings, under **Appearance** in Settings (**Ctrl Shift E**). They apply to every chat and are kept between runs. **Ctrl +**, **Ctrl −** and **Ctrl 0** change the size from any chat. **Ctrl Shift M** opens the separate Markdown reader from the terminal.

### Reading and replying

- **Thinking pill** shows the CLI's current activity verb, time and token count when available. During a voice call the call bar takes over: its title shows the verb, the detail line shows elapsed time and tokens, and the orb shows thinking. Relay removes recognized spinner rows from the displayed transcript. Pixel glyphs indicate activity and a dithered edge moves along the working tab. Only a successful prompt submission pulses the input border. A dot marks unread output when work settles outside the focused tab. Requests for intervention go to Attention.
- **Enter** sends a draft after Relay verifies the foreground agent, an empty prompt and the echoed text or paste indicator. **Shift Enter** adds a line. If the agent can't take a message yet, because it's asking a question or the CLI hasn't drawn its prompt, the message waits in the queue with the reason, and sends itself once the agent is ready. If Relay cannot verify a paste, check the input before pressing Enter again. **Ctrl Enter** transfers your draft to an empty CLI prompt for manual review. If the CLI already has text, it opens that input for review and keeps your Relay draft separate. With an empty draft it opens command and file actions. **Up / Down** recall sent prompts and restore an unfinished draft. **Alt Left / Right** move by word and **Alt Up / Down** to the start or end of a paragraph; add **Shift** to select. **Alt Backspace** and **Alt Delete** remove a word.
- **Ctrl C** copies selected response or draft text. With no selection it sends one Ctrl C to the foreground agent, allowing the CLI to interrupt work or ask for a second press to exit. During voice recording it cancels dictation. **Ctrl Shift C** only copies.
- **Queue** a follow-up by pressing Enter during work. A message sent while the CLI is still starting waits the same way and goes as soon as its prompt is ready. Cancel with ×. Queued messages stay with their session and can send while another tab is active. **Escape** or the stop icon interrupts work and pauses the queue. A second stop within 2.5 seconds sends Ctrl C if still working. Resume with the play button.
- **Scroll** up to pause following output. Switching tabs preserves your reading position. Return to the bottom to follow again. Page Up and Page Down also work from the composer. Relay keeps up to 50,000 displaced lines per session. Codex sessions launched from Chats use `--no-alt-screen` to preserve terminal scrollback. Commands typed into the shell are passed through unchanged. On a full-screen Codex redraw, Relay can restore missing rows from the most recent local reply if it can identify the conversation and match the visible ending. Missing logs, full redraws and resizes can still obscure intermediate lines.
### Voice

The **microphone** or **Ctrl Shift D** toggles local dictation in every agent view. The waveform follows the microphone level and scrolls at your display's frame rate, and a temporary line in the composer previews the latest phrase roughly once a second. Preview words can change as you speak. Stop recording to transcribe the whole clip and append it to the editable draft once. **Escape** cancels. Relay never submits dictation automatically. Recording stops on focus loss, a tab switch or after two minutes.

PipeWire captures mono audio. The bundled whisper.cpp English tiny model runs locally. Set `RELAY_VOICE_MODEL` to use another compatible model. Relay removes temporary WAVs after processing. Only the text you submit goes to your agent.

The **phone plus** button appears with an empty draft for harnesses with two-way voice. It starts the CLI's native call in the current session. Your provider handles the microphone, playback, access and any usage charges. The call bar shows the provider, elapsed time since detection, mute and hangup. The orb follows the CLI's reported state. It breathes while listening, pulses outward while speaking and stops when muted. Ordinary activity labels animate between words. Microphone states and warnings appear immediately.

When Codex shows microphone levels, the orb follows those levels directly, including on calls started with `/voice`. The call pill replaces the terminal controls and meter in the chat. On very narrow screens Codex can hide its microphone state. **Voice connected** means Relay sees the call but cannot confirm whether the microphone is live.

If the CLI has no meter and you started the call with Relay's phone button or shortcut, Relay can measure volume locally. It opens a second reader on the default PipeWire microphone while the CLI shows live listening controls. Each 10 ms of audio becomes one level and is discarded. Relay saves and sends none of that audio. The local meter requires the visible tab, a focused window, animations enabled and no pending change or warning. It stops when the controls disappear or another panel takes over the CLI. Turn off motion in **Aa** to disable the meter.

Switching tabs, hiding a project or leaving its window asks the CLI to mute the outgoing call when Relay recognizes the mute shortcut. If Codex hides or remaps F9, Relay disables mute and skips automatic toggles. The call stays connected. A crossed-out microphone on the tab means the CLI confirmed mute. When you come back, Relay asks the CLI to unmute once, and only if Relay made that mute. A call you muted yourself stays muted. Relay doesn't unmute while local dictation is recording. A pending change or **Check mic** means silence isn't confirmed. Relay won't blindly repeat a toggle or change the system microphone. If a menu obscures the controls, check that call before speaking privately.

| Harness | Start or end | Mute or unmute |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/developer-commands?surface=cli) | F8 | F9 |
| [Antigravity](https://antigravity.google/docs/cli/commands/voice/) | F6 starts, Esc ends | F6 during a call |

Relay forwards the default function keys and reads status from visible CLI controls. Availability depends on your build, key bindings, account and audio devices. If the state is unclear, use `/voice stop` in the CLI. [Claude Code](https://code.claude.com/docs/en/voice-dictation) documents dictation only, so Relay shows the local microphone there.

### Commands and approvals

Type **/** in an empty draft to see the CLI's own completions. Relay renders recognized commands, choices, checkbox forms and section tabs as GTK controls. Arrow keys, Tab, Space, Enter and Escape go to the live CLI as appropriate. When Relay cannot identify the selection, use keyboard navigation. A picker's own keys and settings appear with it, such as **s** to use a model for this session only, or the effort level and ← → under Claude Code's `/model`.

When a CLI opens its own page with key hints, such as Claude Code's `/config`, `/effort` or `/buddy`, Codex's `/status` or warnings, or Antigravity's `/help` and `/model`, Relay shows it as a card. The card keeps the CLI's colours, takes its title from the page and rewrites the page's key hints in Relay's style. Every key goes to the CLI while the card is open. A page that fills the screen gets the whole pane. Otherwise the transcript stays readable above the card. Some pages take two presses of Escape: the first leaves a search field, the second closes the page. When the CLI's prompt returns, the chat view comes back with your draft. Relay holds the last frame while the CLI redraws between screens, so the raw terminal never shows through.

**Ctrl Enter** with a draft moves it into the CLI's own input for review. Enter sends it from there. Escape returns it to your draft. When Enter sends it from the CLI's input, Relay clears the draft that went into it. Relay verifies the caret is at the end before clearing the CLI. If the CLI ignores End, move to the end of the last line and press Escape again. If clearing stalls, Relay keeps a recovery copy in the draft. Review any text remaining in the CLI before sending.

Answer approvals in chat, the sidebar of any window or **Attention** (Ctrl Shift A). Enter confirms the highlighted option. A digit chooses a numbered option. In Attention, Ctrl Enter opens the chat. A click on another option steps the CLI selection and waits for a matching redraw before confirming. A changed question, command or option list cancels the pending action.

Running `claude --resume`, `codex resume` or `agy --conversation` without an ID opens Chats filtered by harness. Choose a conversation to resume it in that shell. Escape leaves the CLI picker open. Chat titles come from the local indexes, with the first sent prompt as a fallback. The harness appears below the title.

### Status and usage

The fixed footer keeps recognized limit messages outside the transcript. It shows a CLI's key hint only when that key works from the chat. Shift Tab cycles Claude Code's and Antigravity's modes, Codex's F2 opens its warnings, and other F keys or Ctrl keys a CLI advertises go straight to it. Ctrl A, C, V, X, Y and Z stay with Relay's editor, and hints for keys Relay can't pass on, such as `? for shortcuts`, are hidden. Live text retains CLI colors and emphasis where the terminal provides matching text ranges. Usage warnings without a readable color get an amber fallback. **Ctrl Shift U** opens three columns of local usage. The 24-hour and 7-day activity summaries stay visible as you scroll through quota details. Each bar fills as quota is used. The label above shows the percentage used, and the line below shows what is left and when the limit resets, if known. Provider coverage varies. Claude token figures sample recent log entries. Codex and Antigravity show lifetime totals for chats active within each period. Only locally reported quota windows appear. A missing meter means the data was unavailable. A reading taken before its window reset shows a dash and **Reset since this reading**, because it no longer describes your usage. Antigravity keeps no quota on disk and shows it only in its status line, with **Model quota** and **Quota reset time** turned on under **Usage Indicators** in its `/config`. Relay reads that from an open Antigravity tab and remembers the last reading, labelled with its age. A quota error in Antigravity's local log shows as a full meter until its reset.

## Relay connection

Claude Code and Codex started in a Relay terminal get Relay as an MCP server named `relay`. Small launch wrappers add it for that launch only, so Claude Code's and Codex's own settings files are not changed. Subcommands such as `claude mcp` and `codex login` run unchanged. Set `RELAY_CONNECT=0` before starting Relay to leave it out. To connect every chat, including ones started outside Relay, open **Agents** in Settings and choose **Connect all harnesses**. Relay runs each installed CLI's own `mcp add`, which changes `~/.claude.json`, `~/.codex/config.toml` and `~/.gemini/config/mcp_config.json`. Antigravity only reads MCP servers from that global file, so this is how it connects. A different server already named `relay` is left alone, and **Remove from all** removes only Relay's. Once a harness is set up this way, the launch wrappers step aside. Each harness shows its state: **connected now** in some number of tabs, **set up** for new chats, or not connected. Chats already running connect when restarted.

Each CLI shows the server in its `/mcp` page, and its own permission rules decide whether a tool call needs approval. Agents learn at launch that they're in Relay: Claude Code loads Relay's tools up front instead of behind its tool search, and Codex gets a short note when you haven't set your own instructions. The tools:

- **whoami**: the agent's tab, harness and project.
- **list_tabs**: the project's tabs, with each one's id, the agent's state (working, waiting, needs approval), plain terminals, and which agent opened a tab.
- **open_tab**: opens a terminal, or a new Claude Code, Codex or Antigravity chat, in the project. It types a command at the terminal's prompt, or puts a prompt in the chat's message box, and **nothing runs or sends until you press Enter there**. Relay doesn't switch to the new tab, so a keypress meant for the chat you're in can't send it. The tab gets an unread dot, and a notice names the agent that opened it. With **run**, a terminal command runs straight away, but only after Relay asks you. A command must be one line. The folder must be inside the project. Each agent can open five tabs in two minutes.
- **show**: shows you something, with a line about it, over the chat: Markdown, such as a plan or a table, with local images; a diff; an image or chart; or some lines of a code file, numbered. Not HTML pages, which belong in your browser. An image that won't draw, such as an SVG that isn't valid XML, goes back to the agent to fix.
- **read_tab**: the latest output of a terminal, and what's running in it.
- **send_to_tab**: types a line into a terminal and presses a key, such as Enter, or Ctrl C to stop a server. It replies with the output once it settles.

Ask an agent, for example, "run the tests in a new terminal", "start the dev server where I can see it" or "ask Codex in a new chat to review this diff".

### Shown to you

When an agent shows you something, it rises in a sheet from the message box, with a line from the agent on top, such as "Here is the bar chart you asked for." The conversation above stays in view, and the message box keeps your keys, so you can keep typing your reply. While the sheet is open, your message is about it: Relay tells the agent which display you mean, and quotes any text you selected in it, such as lines of code or a diff, with their line numbers. The sheet closes when you send, so the answer shows. **Page Up** and **Page Down** scroll the sheet. **Esc**, or a click on the darkened chat, closes it. Esc never reaches the CLI while a sheet is open. Something shown in another tab marks it unread and opens when you go there.

What an agent shows lasts as long as its chat. Agents save things made only to show, such as charts and screenshots, in the chat's own temporary folder (`$RELAY_SCRATCH`). When the agent stops or the tab closes, Relay empties that folder and the chat's list. Ask the agent to keep something and it saves it in the project instead. Relay never deletes files it didn't make. Files must be in the project, the chat's folder or a temporary folder.

The agent's Relay chip, at the top right of the chat, has three parts: Relay's mark with the number of calls, a terminal with the number of terminals the agent may use, and a screen with the number of things shown. A green dot means something new. **Ctrl Shift S** opens it, as does clicking it; clicking a part opens its tab.

- **Tab** and **Shift Tab** cycle through Shown, Terminals and Calls.
- **↑ ↓** move between rows.
- **Enter** opens what was shown, or unfolds a call's answer. On a terminal, it opens the terminal's choices below it: Off, View, Run, and Go to it. **↑ ↓** and **Enter** pick one, and **Esc** steps back.
- **Esc** closes it, back to the message box. So does **Ctrl Shift S** again.

While it's open, no key reaches the CLI.

### Shared terminals

The first time an agent wants to view or use a terminal, Relay asks you. **Deny** has the focus, so a stray Enter can't allow it. **View** lets the agent read the terminal, including its history. **Run** also lets it type there. An unanswered question goes away after two minutes. After a no, the agent can't ask again: turn it on yourself if you change your mind. A question never replaces a panel you have open: it waits until you close it. A panel you open over a question sets it aside, and it comes back afterwards.

Every tab has the same header line: what runs there, with the pill or chip at its end. A terminal shared with agents shows a pill there, with each agent's mark. It brightens while an agent reads or types, and the terminal's sidebar row carries the same marks. Click the pill to see each thread with access and its level. Click a thread to open its choices below it: **Off**, **View**, **Run**, or go to that thread. The agent's own Relay chip lists the project's terminals the same way. That includes ones it hasn't asked for, so you can share one first: **Ctrl Shift S**, **Tab** to Terminals, **Enter** on the terminal, then **Enter** on View. The agent sees it in `list_tabs`. Choosing Off before it asks means it can't. A change applies from the agent's next call. A link belongs to one agent process: quitting that agent, or closing either tab, ends it, and a new chat in the same tab asks again. Agents only see terminals in their own project, never another agent's tab, and only when Relay is sure which tab is asking.

Relay identifies the calling tab from the operating system's record of which process connected, traced up to the tab's shell, not from anything the caller sends. If a CLI starts its server outside the tab's process tree, Relay falls back to the only agent of that harness in the folder. The answer and the call record say so. With no clear match, Relay answers nothing.

A **Relay** chip appears in the tab's header after the agent's first call, or as soon as the project has a terminal to share, with a count. It glows briefly on each new call. Click it to see each call, its time and Relay's answer. The bridge runs from `~/.local/state/relay/bin/relay-mcp`, which Relay rewrites at each start. Outside Relay it offers no tools.

## Activity

Relay checks the active shell’s foreground process when output arrives, with a 750 ms background poll across all sessions. For Claude Code, the first recognized spinner or interrupt control triggers an immediate status check. The thinking pill shows the activity and available timing and token details, including during short gaps between redraws. Relay recognizes common executable names for Codex, Claude Code, Gemini, Aider, OpenCode and Antigravity. Wrappers, remote sessions and multiplexers can obscure them. English approval menus and interrupt hints are heuristics. Unrecognized agent screens show **unknown**. Relay keeps screen text in memory and does not write it to disk or send it to a service.

Run `relay-run make test` or `relay-run codex` to report a command's lifecycle. Completion and failure refer to its exit code. An agent hook inheriting the shell environment can call `relay-status approval`, `relay-status waiting`, `relay-status working`, `relay-status completed` or `relay-status failed`. Waiting, approval and failed appear in Attention. Explicit reports persist until replaced, cleared with `relay-status unknown`, or superseded by a newly recognized agent. Each terminal has its own temporary status file. No hooks are installed automatically.

## Previews and tests

Markdown includes basic formatting, code blocks and pipe tables. Preview PNG, JPEG, SVG diagrams and other supported images, unified diff files and plain text. There is no embedded script execution or Mermaid renderer. Text is limited to 200 KB and images to 20 MB.

After building the runtime, run `runtime/bin/relay-python tests/smoke.py` from the repository root on an isolated graphical session with Bash. The test starts shells, uses a temporary stand-in for an agent, and closes its windows. The test uses its own GTK application ID.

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

The launcher uses [relay.svg](../src/relay/icons/relay.svg), with a [multi-size ICO](../src/relay/icons/relay.ico) for other desktops. The window title shows the [mark](../src/relay/icons/relay-mark.svg) alone.

Relay uses translucent surfaces with GTK backdrop blur where supported. Project color fades from the upper left into neutral glass. The active row, tab and header carry that same accent. Harness colors stay on agent controls, activity indicators and messages. Terminal zoom follows the desktop DPI and rounds to whole pixels. Relay keeps the cell grid aligned while allowing glyph outlines to render without forced hinting. The chat runs edge to edge. Only the sidebar and tab bar have borders. The sidebar and tab bar slide and fade. They translate rather than clip, because GTK 4.24 crashes on a collapsing clip region under blur, and the layout changes once per transition so the terminal does not rewrap every frame. Tabs swap immediately and fade in, so two terminal cursors never overlap. The software renderer (Cairo) limits blurred shadows and looping animations. The window has no minimize, maximize or close buttons. The settings button opens Settings, which also lists every shortcut. Close the window from your desktop, for example with Alt F4, and close a tab with Ctrl Shift W. The version appears at the bottom of the sidebar and in Settings under Shortcuts.

The sidebar replaces the top tab strip when open. Double-click empty space in the session list or tab strip to start a shell in the current project. Middle-click a session in either place to request closing it. Click the colored Relay icon beside the window title or any sidebar project to change its color. Relay saves your color locally. If another open project already uses it, Relay picks a temporary accent and keeps your preference for a future launch. Ctrl Shift T and Ctrl Shift W also work.

Relay briefly shows project names and parent paths when it sees Alt Tab or loses focus with Alt held. Holding Alt alone and using Alt with arrow keys leave the terminal unobstructed. Releasing Alt or returning focus clears them, with a timeout in case the desktop intercepts the release. This helps live Alt Tab thumbnails. Switchers can use cached images or icons, and Relay cannot see Alt presses in other apps.

## The wall: several tabs at once

The three icons at the top right show the project's tabs **One** at a time, **Two** side by side, or in a **Grid** of up to four. Each project remembers its layout.

Usually two side by side is best, such as an agent beside the server it runs. Use the grid to watch several agents at once. Each tile stays large enough to read.

The tiles are your tabs; there's nothing to set up. One tile is focused, with an outline in the project's colour, and there's one message box at the bottom. It types into the focused tile, and the line above it says where: "To tests", or "Typing in dev server" for a terminal. The other tiles keep running and show their state. A tile that needs you gets an amber outline.

**Ctrl Shift G** opens Arrange. A bar shows the keys and the tiles get dashed edges. Arrange uses plain keys, so nothing clashes with your desktop's shortcuts, and no key reaches a CLI. **Enter** or **Esc** goes back to typing.

| To | Arrange (Ctrl Shift G) | Mouse |
| --- | --- | --- |
| Change the layout | **Tab** steps One, Two, Grid | The icons at the top right |
| Move between tiles | Arrows. Outside Arrange, **Ctrl Tab** steps through the tiles | Click a tile |
| Show another tab | **1–9**, or **Ctrl 1–9** any time: it goes into the focused tile, or a free one in the grid | Click it in the sidebar, or drag it onto a tile |
| Swap or reorder | **Shift** arrows move the focused tile that way | Drag a tile by its title onto another |
| Take a tile off | **Delete**. The tab stays open; taking one off Two leaves One | The ✕ on its title |

Tiles stay where you put them, across layouts too. The sidebar marks the tabs on the wall. An agent's sheet and Relay chip belong to its own tile.

## Ctrl Enter

Select a trusted single-line command and press **Ctrl Enter**. Relay runs it immediately in a new tab in the source shell's working directory when available. A leading `$ ` prompt is stripped. Multiline, long or control-containing selections open review. The configured shell uses `-c`, so shell-local variables and aliases are not inherited. After exit the tab keeps its output and starts an interactive shell.

With no selection, agent actions are grouped by reply, newest first. Scroll or use the arrow keys to move through earlier replies. Relay reads up to 24 recent replies from the last 768 KB of a matched Claude Code or Codex transcript. Only the current session ID is used. Where no matching log is available, including Antigravity, Relay looks for prompt boundaries on the current terminal screen. Command recognition and message boundaries can be incomplete. Each command runs in the current session directory.

In a shell Relay checks the visible terminal. Explicit markers include `▶ git status ◀` for a command and `◇ README.md ◀` for a file. A single explicit action in a shell runs immediately on Ctrl Enter. Detected agent sessions open the picker for review. Any program can print markers, so check them before using the shortcut.

Relay also recognizes common executable names, Claude-style `! npm test`, `$ git diff`, `Bash(...)`, inline code, shell fences and local Markdown or image references. Inferred commands always open the picker unless explicitly selected. Use Up and Down, then Enter or Escape. A CLI that crops or reflows a command can obscure it during screen detection. The picker shows the command and working directory. No clipboard fallback is used.

**Ctrl Shift M** opens a reading view of the selected text, the agent transcript or the current shell screen. **Ctrl Shift P** opens a file picker. Escape returns to the running terminal. Markdown can embed up to ten local images under the document directory. No remote images are fetched. Shell typing briefly brightens the native caret when GTK animations are enabled. Agent screens control their own cursor.

The Chats launcher passes formatting instructions to Claude Code and to Codex when an existing developer instruction setting is not detected. Antigravity receives them in handoff prompts only. Manually launched CLIs retain their usual configuration. Marker recognition works with any CLI, and emitted formatting depends on the model.

## Build

Run `nix build --impure -f package.nix` to create `result/bin/relay` and a desktop entry under `result/share/applications`.

### Linux without Nix

The checkout launcher uses system Python when Nix is absent. Set `RELAY_PYTHON` to choose a specific interpreter even if Nix is installed. This path requires Python 3.10+, GTK 4, PyGObject with Cairo, GTK 4 VTE (introspection namespace 3.91), Graphene, GdkPixbuf with SVG support and Mistune 3. The runtime check probes the GTK and VTE methods Relay uses. For example, on Debian 13 the corresponding packages are available with

```sh
sudo apt install python3-gi python3-gi-cairo python3-mistune gir1.2-gtk-4.0 gir1.2-vte-3.91 librsvg2-common
export RELAY_PYTHON=/usr/bin/python3
./relay --check-runtime
./relay
```

The check opens no window or microphone and starts no agent. It checks imports and tools locally. It cannot verify desktop integration, the audio device or the installed CLIs. The system-Python path is experimental. For local dictation, install `pw-record` and `whisper-cli`, then set `RELAY_VOICE_MODEL` to an existing whisper.cpp model file. The default executables can be overridden with `RELAY_RECORDER` and `RELAY_WHISPER`. The normal shell and agent views work without local voice tools.

### Verifying CLI compatibility

Run the focused checks from the repository root with `runtime/bin/relay-python -m unittest tests.test_cli_screens tests.test_approvals tests.test_interactions tests.test_voice_ui`. Substitute your chosen Python on a system installation. They replay sanitized VTE text, cursor and styled HTML captures from the three harnesses, plus generated variations in key labels, spacing, wrapping and separators. No provider calls are made. Passing them verifies the captured layouts. It does not certify a new CLI release.

For an upstream change, start with the smallest failing screen in `tests/fixtures`. Preserve terminal columns and cursor position, remove account and project details, and add a test for both the changed screen and a similar-looking ordinary reply. Keep uncertain actions pending. A missing prompt must never drain a queued message, a moved selection must be verified again before confirmation, and reply text alone must never open the local mic meter.

Relay follows the visible screen and foreground process. `agents/activity.py` recognizes work indicators, `agents/approvals.py` reads menu structure, and `agents/parsing.py` separates the transcript, draft and footer. A CLI update that changes its prompt layout, keyboard bindings or local history schema can need an adapter change. The tests cover representative screens and delayed repaints. When testing a new release, check the installed CLI's own trust and login prompts before sending anything.

Run `runtime/bin/relay-python -m unittest` to check the parsers, queue delivery, file ownership, local usage readers and history fixtures. Use an isolated X display for `tests/smoke.py`. It creates temporary projects, runs stand-in agents, and exercises keyboard navigation, remote approval, slash menus, attachments, follow mode, the thinking pill and handoffs. Set `RELAY_TEST_PACKAGE=1` to exercise the Nix build. Set `SHOT` to the ImageMagick `import` executable on a dedicated 1200×800 X display to also check rendered terminal strokes across repeated draws.
