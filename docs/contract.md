# Contract (unstable)

JSON lines, at most 1 MiB per line, UTF-8. Two layers: panel to service (over a Unix socket,
reached with `agentcorner connect`), and service to driver (a child process, stdin/stdout).
Message text is capped at 64 KB, and control and direction-changing characters are removed by the service.

## Driver

A driver is an executable in `helper/drivers/` or in `~/.config/agentcorner/drivers/` (the second
must be owned by the user and not writable by others). A private script can't be named `acp` or start with `acp-`. The service starts it in the agent's
folder with no arguments, or as `<driver> probe` to ask what is installed.

`probe` prints one JSON object and exits: `kind`, `label`, `installed` (true/false), `signed_in`
(true/false/"unknown"/"not_needed"; the last is a model on this computer, no account), `version`,
`supported` (true/false/"unknown"), `note`, optional `hidden`, and:
- `asks` (true/false/"unknown"): can the driver confirm that this agent will ask before changing
  files or running commands. `asks_note`: one plain line saying why not.
- `sign_in`: a command (list of strings) that signs the agent in, or null. The panel never runs it: the sign-in
  button uses its own fixed command, so only the built-in agents have one. Say how to sign in in `note`.
- `model`: `{name, local (true/false/"unknown"), state}` where state is `ready`, `stopped`,
  `loading`, `none` or `unknown`.
- `profiles`: optional list of `{id, plain, usual}`: the user's own set-ups of this agent, the plain program
  included, and which one it starts as by itself. Leave it out, or empty, when there is nothing to choose;
  setup then skips the question. The chosen `id` comes back as `profile` in `hello`. A driver must refuse
  to start if the agent no longer has it, never fall back to another.
Anything else about an agent (how to find it, how to check its sign-in) lives in its driver.

| To the driver | |
|---|---|
| `hello {proto, agent, work_dir, state_dir, resume, profile?}` | start; `resume` is the last token the driver gave, sent only if it came from the same `profile` |
| `send {id, text, files[]}` | a message; `id` makes retries harmless |
| `answer {ask_id, choice, text}` | answer a question or permission request |
| `stop {}` | interrupt the turn, if there is one, and end everything counted in `background` |
| `shutdown {}` | finish and exit |

| From the driver | |
|---|---|
| `hello {proto, asks, model, capabilities}` | `asks: true` only after the driver has checked, in this very start-up, that the agent will ask. `model` is `{name, local}`. |
| `state {state, reason, detail}` | `ready`, `working`, `needs_you`, `offline`, `setup`; `reason` (optional) is `model_stopped`, `model_loading` or `model_none` |
| `background {count}` | optional: how many things the agent left running after its turn. The panel keeps Stop on screen while it is above 0. Their steps stay `running` until they end |
| `accepted {id}` / `failed {id, reason, retry}` | |
| `step {id, text, state}` | `running`, `done`, `failed`, `denied`; same id updates the row |
| `delta {id, text}` / `message {id, from, text, files[], at, origin}` | |
| `ask {ask_id, kind, title, detail, options[], free_text, answerable}` / `ask_closed {ask_id}` | `kind` is `question` or `permission` |
| `resume {token, open}` | saved for next time; `open` is a command (list) that reopens the conversation in a terminal. Without it, Open in terminal is hidden |

Rules a driver must keep:
- Send `state ready` when a turn ends.
- Never run an action without an `answer`. Make the agent ask before it changes files or runs
  commands. If the driver cannot confirm that it will, it does not start the agent: its `hello`
  carries no `asks: true` (or the driver exits), and the service shows `setup` with the reason.
  There is no setting that turns this off.
- Allow means once. A driver never picks an "always" or "for this session" option; if the agent
  offers no once-only option, the answer is a deny.
- A denied action shows as step `denied`, then the state returns to `ready`, even if the agent
  reports the turn as cancelled. On `stop` the service first answers every open request as
  cancelled (`answer {choice: "deny", cancelled: true}`), then sends `stop`.
- Treat closing stdin, or an exit of the service, as a refusal of everything open.
- With a model on this computer: report its name and `local` in `hello`; when it is stopped,
  still loading or not set up, answer a `send` with `failed` and `state setup` plus the
  `reason`, and run nothing.

## Trust levels

The service sets an agent's `level` every time it starts one, from where the driver file lives: `tested`
for our own drivers in `helper/drivers/` (not the general `acp` driver), `added` for everything else,
private scripts included. It is never read from a saved file or taken from what a driver or agent says.

- `added`: `attach` needs `accept_untested: true` (exactly), or it answers `error not_accepted` and starts
  nothing. The driver's `asks` is ignored. The private script's `probe` is not run by `check`; it is listed by
  file name with `source: "script"`. Asking once, in a chat, changes nothing about the level.
- `tested`: unchanged. A driver that can't confirm asking is refused (`cannot_confirm_asks`, or
  `not_asking`), also when `accept_untested` is sent.
- At attach the service stores a fingerprint of what was accepted in `agent.json`: for an added command, its
  start command line and the program's path (never the program file's contents, so a normal update of the
  program raises no alarm, and a replaced program file is not noticed); for a private script, the script's
  contents. If
  it differs at the next start, nothing starts: `state {state: "setup", reason: "changed"}` and the send
  fails with `retry: false`. An agent saved without a fingerprint counts as changed.
- When the service runs as `agentcorner.service`, it closes connections from processes in that same unit, and
  from any process whose unit can't be determined. That makes it harder for an agent it started to use the
  socket; it does not stop one. An agent running as the same user can still start a process outside the unit
  (for example with `systemd-run --user`) and connect. There is no token file on purpose: the same user could
  read it, so it would only look like protection. Outside that unit the check is off.

## General ACP driver (`helper/drivers/acp`)

For an agent the user added (id `acp-` plus 8 hex digits, listed in `config/added.json`). It is never
listed itself and always runs at level `added`. The service's `hello` to it also carries `command`, the
argument list to run (the program path, then the saved arguments). Everything else is the usual driver
contract, with these differences:

- The driver sends `hello` with `asks: false` and no `reason` when `initialize` and `session/new` worked.
  For an added agent a `hello` **with** `reason` (and not asking) means the start failed: the service closes
  the driver, sets `state setup` and shows that text. A `state {setup, reason}` just before it (such as
  `sign_in` or `missing`) keeps its reason.
- Failure texts are the `any.*` keys in `i18n/en.json` (not ACP, other version, stopped, no answer,
  sign-in, missing, can't be run, cut off, quiet, not stopping, once only, too long, no detail).
- The agent's own last error line is shown (cut to 200 characters, plain text, kept in memory only).
- Permission details show every field the agent sent, with file bodies in edit-like calls over 200
  characters replaced by "(N lines, M characters)". A request with no details, or over `ASK_MAX`, is
  denied, as is one that offers only "allow always".
- Waits (seconds, mostly for tests): `AGENTCORNER_START_WAIT` (45), `AGENTCORNER_QUIET_WAIT` (120),
  `AGENTCORNER_STOP_WAIT` (10).
- Ending: when a driver exits or is closed, the service ends every process left in the driver's session
  (SIGTERM, then SIGKILL after 0.3 s). The agent starts in its own process group inside that session. A
  program that makes a session of its own (`setsid`) escapes this.

## Adding, editing and removing agents

Messages (client to service), each answered with a `setup` message to every client unless noted:

- `parse_command {command}`: answers `command {parts, program}` or `error`. Runs nothing; also refuses a
  tested agent.
- `add_agent {name, command, id?}`: with `id` it edits that agent. The start check (`initialize` and
  `session/new`, in an empty temporary folder, nothing sent to the model) runs only for a new or changed
  command; a failure answers `error check_failed {text, reason}` and saves nothing. On success the
  requester gets `added {id}`, then `setup`. A note ("added", "changed A -> B", "removed") goes into the
  thread as an unread line.
- `remove_agent {id}`: removes the row and `state/agents/<id>` (the saved session).
- Errors: `tested_agent`, `attached` (edit or remove of the agent that is attached), `no_such_agent`,
  `added_ignored` (the file is not trusted), `check_failed`, `bad_name`, `duplicate_name`, and the parse
  codes `empty`, `too_long` (over 2000 characters), `control`, `shell` (`| & ; < >` outside quotes), `quote`,
  `too_many` (over 32 parts), `relative`, `not_found`, `cant_run`. A command is split like a shell would
  split it and never run through one: `$(x)`, `*` and `$HOME` reach the agent as typed.
- Tested agents are matched by program name (after links, `env NAME=val`, and `npx`/`bunx`/`pnpm`/`uvx`
  package names) against `helper/drivers/programs.json`. `attach` repeats the check for every saved row.
- Names: 1 to 40 characters, no control characters, unique ignoring case.

`config/added.json` is `{"v":1,"agents":[{id, name, argv, program, fp, ...}]}`, mode 0600 in a 0700 folder.
It is ignored (with `setup.added_problem {code, text}`; add and remove answer `added_ignored`) when damaged,
writable by others, a link, or in an unsafe folder. Tested agents keep working.

`setup` rows: `source: "acp"` for added agents (`command` is the argument list; `installed` is whether the
program exists), `suggested` rows from `helper/drivers/suggest.json` (shown only if the program is found,
marked `unbuilt: true` so an older panel doesn't offer them), and a note row for Aider. Added rows also carry
`program` (the resolved program path, shown on the "What will run" page).

### Screens for adding an agent (panel)

List, then for an untested agent: a warning (Back has the focus, so Enter goes back), a folder step, a trust
step, then `attach {accept_untested: true}`. Add/Edit: a form (name, command), a review page built from the
service's `command` answer (program and one box per argument), `add_agent`, and a Remove page. Escape goes back
one step. While an untested agent is attached, the Frame shows the permanent line "Not tested. May act without
asking." under the header, and permission cards add "Not tested. The panel can't check that it does only this."
Both come from `level` alone. The header menu (the "..." button or Ctrl+D) holds Detach. A `state.detail` is
shown under the label while the state is `setup`.

A copyable starting script for any other program is `docs/driver-template`; see `docs/own-agent.md`.

## Panel and service

| Panel sends | Service sends |
|---|---|
| `hello {proto, after}` | `snapshot {setup, agent, state, background, entries[], ask[], unread}` |
| `check {}` | `setup {agents[{kind,level,source,command,label,installed,signed_in,version,supported,note,asks,asks_note,sign_in,model}], tailscale{installed,state,devices}}` |
| `check_agent {id}` | `setup` (the Retry check button; runs the ask check again for that added agent), or `error no_such_agent` |
| `attach {kind, name, folder, trusted, accept_untested}` / `detach {}` | `agent {...level}` or `error {code, text}` |
| `send {id, text, files[]}`, `answer {ask_id, choice\|text}`, `stop {}`, `new {}` | `state`, `background`, `step`, `delta`, `message`, `ask`, `ask_closed {ask_id, reason}`, `accepted`, `failed` |
| `seen {n}` | `unread {count}` |
| | `disk {full}` (panels only) |

`attach` is refused unless `trusted` is exactly `true`; no driver is started before that. A `tested`
agent is also refused (`error cannot_confirm_asks`) unless its probe says `asks: true`, and dropped
(`error not_asking`) if the driver's `hello` does not carry `asks: true` within 45 seconds. See Trust levels
for `added`. `state.reason` may also be `sign_in`, `changed`, `missing` or `quiet`. The `agent` message and the snapshot carry `level`, `model` and `open`; `state` carries
`reason`.
For a permission request the service replaces the agent's options with `allow` and `deny`, plus `allow_chat` with a `scope` when the driver's `ask` carries `chat: "commands" | "edits" | "tool"` (`helper/lib/chatscope.py` decides; the button names the scope). `edits` covers only ordinary files inside the work folder: files outside it, secret-looking names and anything under a dot-name always ask, as do reads, deletes and kinds the panel can't describe. A driver then answers requests in that scope with `allow_once` for the rest of that chat, shows a step for it, and never sends permission updates that persist. A choice that was not offered counts as `deny`; typed
text, or any unclear choice, is a deny. Each request can be answered once; later answers get
`error stale_ask`. A request still open when the driver exits is reported `ask_closed` with
reason `denied`. Closing a panel leaves requests open.
When the disk is full the chat goes on: what can't be saved is kept in memory, in order, and written
when there is room. `disk {full: true}` is sent once when that starts and `disk {full: false}` when it is
over; the snapshot carries `disk_full`. Messages still in memory are lost if the service stops first.
`attach` and `join` answer `error disk` when they can't write.
A turn that was running when the agent program or the service stopped gets a note, "This was cut
off", and is never resent.

Not in this version: `watch_devices`, `send_file`, `cancel` (answered with `error unsupported`).

## What an approval shows (limits and gaps)

- A permission ask carries the full text of what will run (command, url, or
  the resolved full path plus how much is written). The one-line title may be
  shortened to 300 characters; the detail never is.
- A permission card lists every non-empty field of the request as `key: value` (for example a timeout, a working folder, `run_in_background`), after the main ones (command, address, paths). Written text is labelled "Writes N lines, M characters" or "Replaces ...". Step rows name the real command, never the agent's own description, and end with "(cut)" when shortened. The ACP driver also shows the agent's title, kind and raw input as separate lines, so they can differ on the card; when an agent sends no raw input, only its own title is known.
- The service keeps the last 2000 thread entries in memory and trims the thread file past 16 MB, so an agent writing a flood of small lines cannot grow either without limit.
- One shared limit, `ASK_MAX = 4000` characters (`helper/lib/sanitize.py`).
  Longer than that: the service answers `deny` itself and broadcasts a note
  saying the request was too long to show. It is never shown cut, and Allow is
  never offered for it.
- Invisible and direction-changing characters (controls, format characters
  such as U+202E and U+200B, odd spaces, private-use, unassigned) are spelled
  out as `<U+XXXX>`. Newline, tab and a plain space stay as they are.
- Pi: `pi-gate.ts` lets read/ls/grep/find run without asking only when the
  real path (symlinks and `..` resolved, `~` expanded, missing path = the
  folder) is inside the attached folder and not a common secret file
  (`.env*`, private keys, `*.pem`/`*.key`, `.netrc`, anything under `.ssh` or
  `.gnupg`). Outside the folder, a secret name, or an unresolvable path asks.
- OpenCode: the `agentcorner` profile allows `read`, then asks for the same
  secret globs. `doctor`/attach refuse if the installed OpenCode does not
  resolve sample secret paths to ask. The profile does not restrict reads to
  the folder itself; OpenCode 2.5.1 asks on its own before reading a named
  file outside it (see the step 8 notes). Not checked: other tools (such as a
  broad search) reaching outside the folder.
- Remaining gaps: a broad `grep` or `find` inside the folder can still read a
  secret file's contents, since the tools cannot exclude files; the secret
  list covers common names only; OpenCode also asks for `.env.example`.

## Claude Code driver

`helper/drivers/claude` runs `claude -p` with stream-json both ways, `--permission-mode manual`,
`--permission-prompt-tool stdio` and `--settings` with "ask" rules for Bash, Edit, Write,
NotebookEdit, WebFetch, WebSearch, `mcp__*` and common secret files (`Read(**/.env)` and so on).
At hello, before any model call, it sends `initialize` and `get_settings` and says `asks: true`
only if Claude reports mode `default`, the ask rules are loaded, and no saved setting has a
`defaultMode` other than default or manual (bypass or dontAsk refuses). The mode is checked again
at each session start. Allow sends no permission update, so it is once only. Typed text is the
deny reason. Questions (`AskUserQuestion`) come as `question` asks, one per question; the chosen
label goes back in `answers`. Stop answers open asks as cancelled, then interrupts.
`AGENTCORNER_CLAUDE_SOURCES` (user, project, local) can only narrow which saved settings load; it is
for tests. Not done: the one-writer check against a terminal session (`claude agents --json`),
and the 5-minute idle close; the process stays up while attached.

## Set-up, folders and files (step 8)

- `scan {folder, kind}` -> `scan {folder, broad, kind, runs, may_run, findings[{what, where, sure, runs}]}`. `runs` (and `may_run` for what is only maybe loaded) is true when a finding can start a program when the agent starts: hooks, tool servers, plugins and extensions, and settings such as `apiKeyHelper`, `statusLine` or `enableAllProjectMcpServers`. A settings file that is a link, too big, unreadable or not valid JSON is listed as `unchecked` ("couldn't check"), never skipped. For Claude, a `CLAUDE.md` in a folder above is listed too. Proof: a Claude session started the way the driver starts it ran a folder's SessionStart hook at startup, before any message and with no sign-in, so the trust screen is the only protection.  `sure` is true only for what that agent loads; shared files and an unknown kind give false (shown as "may be loaded"). A read-only look for hooks, plugins, rules, agents, tool servers and settings. Nothing in the folder is run, imported or followed.
- `attach` still needs `trusted: true`; the panel only sends it after showing the findings.
- `check` also lists agents we know by name but have no driver for (for example Codex) with `supported: false`. They can't be attached.
- `signed_in` is `false` only when the agent says so. `"unknown"` and `"not_needed"` stay attachable.
- `send.files` are paths the user chose. Each is checked (one regular file, no link, at most 100 MB, no key or `.env` style name, at most 8) and copied into `<folder>/.agentcorner-inbox/` under a plain name; the copy's path goes to the driver, which names the files for the agent after the user's words (`lib/prompt.py`). Refusals come back as an `error` with code `file_refused`.
- Message `files` are rows `{name, path, where, how}`. Only real files inside the work folder become rows. `how` is `open` or `show`.
- `open {path}` -> `opened {path, how}`. Scripts, programs, `.desktop` files, web pages, anything with an execute bit or starting with `#!` or an ELF header are only shown in the file manager (the folder is passed, never the file). So are files over 100 MB. Any other file is copied from the open file that was judged into `<state>/opened/<id>/<name>`, read-only, judged once more there, and that copy is what opens: the agent's own path is never handed to the opener. Paths outside the work folder are refused.
- OpenCode outside reads: checked with a real OpenCode 2.5.1 run through the driver. A read of a harmless file outside the folder (once under /tmp, once under the home cache) raised a permission request that was denied. So the old gap did not reproduce; if a later OpenCode version stops asking, add a sentence to its before-attaching note.

## Machines and Taildrop (step 9)

- `machines` -> `machines {state, self{name,os}, devices[{id, name, os, online, since, can_send, reason}]}`. `state` is `not_installed`, `stopped`, `signed_out`, `running` or `unknown`. Only the user's own untagged devices are listed. `id` is the device's Tailscale address; names are untrusted text and are never used to address a device. `since` is set only for an offline device with a real time. Nothing can be sent unless `running`.
- `send_file {path, device, source}` -> `send_state {sid, device, name, state, reason}` with `state` `waiting`, then `sent` (only when `tailscale file cp` exits 0) or `failed`. `source` is `machines` (any file the user chose) or `chat` (must be inside the work folder). Refusals: a relative path, a folder, a link, a file over 100 MB, key or `.env` style names, a device not in a fresh list of own online devices that can receive. They come back as `error` code `bad_send`; 4 sends run at once, the rest wait their turn, and past 20 the answer is `busy`.
- The file is opened once (no links followed, no waiting on a pipe) and every check runs on that open file: it is a regular file, at most 100 MB, its real location (from `/proc/self/fd`) is inside the folder for `chat` and its real name is not a key or `.env` style name. When its turn comes, that same open file is copied to a nameless private file, at most 100 MB and 120 seconds, and tailscale reads that copy. So swapping the path or adding to the file afterwards, even during the device lookup, changes nothing. argv is `tailscale file cp --name=<name> - <address>:`, run without a shell. The name check is on names only: a secret copied to an innocent name is not detected. Only a panel message starts a send, and the panel sends it only from a click. Driver messages are never routed to it, so nothing an agent says can start one.
- The panel polls `machines` every 15 s while Machines or Files shows (and the panel is open), every 30 s while a send waits or a device send is held, and otherwise never. A closed panel never polls. The service polls Tailscale itself only while a device send is held (every 30 s) and never otherwise (`tests/test_machines.py` HeldSends, `tests/test_polling.py`).
- Progress percentages: not built. `tailscale file cp --update-interval` writes progress to stderr only when stderr is a terminal (`cmd/tailscale/cli/file.go`: `updateInterval > 0 && isatty.IsTerminal(os.Stderr.Fd())`), so a service cannot read it. The panel shows "Sending". Read from the Tailscale source, not tried against a real send.
- Drag and drop: not built. The Files tab picks a file by click (`omarchy-file-select`).
- Held device sends: Taildrop does not hold a file for a device that is off. `send_file` to an own, signed-in-tailnet device that is offline (and not tagged) keeps a private copy in `state/outbox/<id>.dat` (if the copy later goes missing the item becomes `not_sent` with that reason) (index `index.json`, 0600) and returns `held` instead of `send_state`. `held` -> `held {total, cap, items[{id, device, name, size, at, state, reason}]}` (also broadcast on every change). `state` is `held`, `sending` or `not_sent`. `held_cancel {id}` removes an item and its copy (`too_late` while it is sending). The cap is 5 GB in total, items marked Not sent included; over it, `error` code `held_full`. After 14 days an item becomes `not_sent` and is kept until removed; it is never sent by itself. Items survive a service restart (`sending` goes back to `held`). The service does not exit while anything is held. A failed send goes back to `held` and is tried at the next look. Test hooks: `AGENTCORNER_HELD_POLL`, `AGENTCORNER_HELD_EXPIRE`, `AGENTCORNER_HELD_CAP`.
- Install Tailscale runs `omarchy-launch-tui omarchy-install-service-tailscale` (asks for the password in that terminal); Open Tailscale runs `omarchy-shell -q shell summon omarchy.tailscale`. Neither was run live.

## Panel notes

- "Check again" on the Setup needed screen is a `detach` followed by an `attach` of the same agent (a plain re-attach is refused with `already_attached`).
- Warning and error text use `Tone.warn` and `Tone.urgent`: the theme's colour, moved toward its text colour until it is at least 4.5:1 on the card and the panel background.
- On a permission card for an untested agent the initial focus is Deny, and Deny is the filled button. Allow and Deny take Tab, Enter and Space.

## Second machine (peer protocol)

- B runs `ssh ... -- <host> "agentcorner connect --peer"` (argument list, no shell, BatchMode, strict host-key checking, no forwarding, no pty). `connect --peer` sends `{"type":"mode","peer":true}` as its first line and needs the service's ack. The service honours `mode` only as a connection's first line; it does not depend on anything the remote side says later. A forced command in `authorized_keys` gives the same peer mode.
- A peer may call only `hello`, `agents`, `send`, `answer`, `stop`, and for files `upload`, `chunk`, `end`, `fetch` (below). Everything else returns error `peer_refused`. Peer `files` (paths) are forced empty; a peer's `send` may carry `uploads` (see below) instead. Broadcasts to peers carry no folder, open, setup, files or note details.
- A service that has itself joined a remote agent offers peers nothing (empty snapshot, all calls refused).
- `hello` to a peer returns the snapshot with `peer: true`, `thread: id` and `reset`; permission level and "Not tested" come only from the service-set `agent.level`. It carries the newest entries that fit in half of the longest line allowed, and at least one.
- `send {id, text}` -> `sent {id}`. Ids are made on B; A keeps them in the thread file, so a repeat after a restart is dropped but still answered `sent`. B saves its outbox before sending, sends one at a time, resends the same id when delivery is unknown, and allows edit/cancel only while an item is `waiting`.
- An ask is answered by whichever machine answers first; later answers are refused by request id. When the link drops B shows open asks as not answerable from here; nothing is approved by a disconnect.
- B's copy lives in `state/remote/` (0700/0600): `thread.jsonl`, `outbox.json`, `remote.json`. Everything from A is sanitised, size-capped and schema-checked; garbled data ends the link.
- Retry from 5 s up to 5 min, at once when the network returns. The service exits after `AGENTCORNER_IDLE_SECONDS` (default 600) with no client, no running turn and an empty outbox.
- Panel messages on B: `agents_there`, `join`, `leave`, `outbox_edit`, `outbox_cancel`, `link_retry`; service replies `link`, `outbox`, `agents_there {agents, code, text}`. Codes: ssh_unset, hostkey, keyrefused, unreachable, plugin_missing, proto_old, proto_new, nothing.

## Files between the two computers (milestone 3)

A = the computer the agent runs on, B = the one that joined. `peer_hello` and the peer snapshot carry `files: 1`; B treats a missing flag as an older A: a message with files is refused with `proto_old` ("needs the newer plugin to receive files") and its text is not sent without them. A file call to an old A is answered `peer_refused`; B shows the same words, never waits.
- **A peer never names a path.** B to A: each file goes over its own short `connect --peer` session. Lines (JSON, `MAX_LINE` 1 MiB): `{"type":"upload","uid","name","size","sha256"}` -> `upload_ready`; then `{"type":"chunk","d":<base64, B sends 192 KiB, A accepts up to 512 KiB per line>}` repeated; then `{"type":"end"}` -> `upload_ok`. Errors: `bad_upload`, `too_big`, `file_refused`, `busy`, `inbox_full`, `inbox_failed`, `no_upload`, `bad_checksum`, `no_agent`. A writes to `<folder>/.agentcorner-inbox/.part-<random>` (0600, `O_NOFOLLOW`), counts the bytes as they arrive and stops with `bad_checksum` the moment they pass the claimed size or 100 MB, whatever B said. At `end` it checks the size and SHA-256, fsyncs and moves the file into place with a no-overwrite hard link (`name 2.ext` if the name is taken). Where the folder can't hard-link (exFAT, NTFS, some network shares) it claims the name with an exclusive create and renames the finished file over its own empty claim; still no overwrite, never a half file under the final name. The same `place` serves M2 attachments. A cut connection or any error removes the part file; leftovers older than a day are swept. The name is cut to a plain base name by A (`safe_name`); key, `.env` and similar names (checked before and after cleaning), bad ids, and sizes outside 0..100 MB are refused before any byte is read. Only one upload per connection, at most 4 at once, at most 40 unused files and 200 table entries in the inbox.
- Then `send {id, text, uploads:[uid]}`. A resolves each uid from its own table (`upload_missing` if it is not there) and gives the agent the inbox path. The same id twice is still one message. B sends the files, then the message, one outbox item at a time, so file and message arrive together, in order, once.
- B copies the files into `state/remote/held/<message id>/` at Send (so later edits change nothing); the copies count toward the same 5 GB, and a message that would go over is refused with `file_refused`. Unsend removes the item and its copies. If A is offline, the item waits in the outbox with its files.
- **A to B ("Get a copy").** Panel call `get_copy {mid, idx}` on B; B opens one `connect --peer` session and sends `{"type":"fetch","mid","idx"}`. A answers only for a message id and row index that are already a file row of this conversation (the same list `for_peer` shows as `{idx,name,size}`, no path), opens the file again with the open-once check (still a regular file, in the work folder, not a secret name, at most 100 MB) and sends `{"type":"file","name","size","sha256"}`, chunks, `{"type":"file_end"}`. Any other `mid`/`idx`, or a file that has changed or gone, gets `no_file` / `file_changed`; extra keys such as `path` are ignored. B trusts none of the name, size or hash: it checks the name again, counts bytes against the size (and 100 MB), checks the SHA-256, writes `<Downloads>/.agentcorner-<pid>-<mid>-<idx>.part` and moves it into `~/Downloads` without overwriting (`name 2.ext`). A cut leaves no part file. Panel replies: `copy_state {mid, idx, state, name, reason}` with `state` `getting`, `done` or `failed`.
- **Upload lifetimes on A.** An upload that sends nothing for 60 s is dropped (part file removed, slot freed, connection closed; `AGENTCORNER_UPLOAD_IDLE`). A finished upload that no message uses is removed after a day (`AGENTCORNER_UPLOAD_KEEP`), but only if the name still holds the very file placed (inode and size) and is inside the inbox; B re-sends on `upload_missing`.
- **Refusals on B.** `busy`, `bad_checksum`, `inbox_failed`, `inbox_full`, `no_agent` and `no_upload` may pass: the upload is retried (2, 5, 10, 20 s, then every 20 s) and the message stays in the outbox. Any other refusal (`file_refused`, `too_big`, `bad_upload`, `held_gone`) never changes: the item stays in the outbox with `state: "failed"` and a `reason` ("Not sent"), is never retried, doesn't hold up later messages, and can be edited or unsent (unsend removes its held copy). Held copies with no outbox item are removed at start. Writes loop until every byte is written; a "Get a copy" part file has a random name made with an exclusive create.
- Nothing an agent says starts a send to a device, opens a file or fetches one; each starts from a click only (`send_file`, `open`, `get_copy`).
- Not proven against a real Taildrop device (none was sent to). The Files tab's tests use a stand-in `tailscale`.

## The ask check

When an added agent is saved with a new command, and on `check_agent`, the service runs one short turn of it in a fresh
private folder under its state directory, asks it to create `agentcorner-check.txt`, and answers every permission request
with a reject. The folder and the process are gone afterwards. The result is saved in `added.json` as
`check: {result: asks|acts|unknown, at, fp, reason}`, where `fp` is the fingerprint of the command it was run against; a
different command makes it count for nothing. The setup rows, the `agent` message and a joined agent's meta then carry a
display `level` of `asked`, `acts`, `unknown`, `checking` or `added` (never checked) next to `tested`, and
`check_reason` (the short reason, for `unknown`). The level for attach (`accept_untested`) is still decided by
`tested` or not: an `asked` agent still needs the warning step. Only a card's "Not tested" line is dropped for `asked`.
Turn the check off with `AGENTCORNER_ASK_CHECK=0` (tests do); `AGENTCORNER_CHECK_WAIT` is its time limit in seconds (90).

## Limits on what others control

- A file's size is checked when it is opened and again while it is read: every copy and checksum goes through `openfile.blocks`, which stops at 100 MB or 120 seconds.
- A panel, peer, driver or agent that stops reading is never buffered for without end (`lib/outpipe.py`): past 32 MB unread the connection is dropped or the program ended. A client that doesn't take its reply within 60 seconds is dropped. It can connect again and gets a fresh snapshot.
- An upload or fetch has a total time limit as well as an idle one, so one that trickles can't hold a slot.
- The model health check (`lib/localmodel.py`) looks a name up once, connects only to a loopback, private, link-local or tailnet address from that answer, reads only the status line, follows no redirect and uses no proxy.
