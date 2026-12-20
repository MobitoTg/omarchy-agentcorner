# Agent Corner

A panel in the [Omarchy](https://omarchy.org) bar for your own AI agent: chat with it, answer its questions, Allow or Deny what it wants to do, and send files to your other devices.

![Agent Corner: a permission request, the Files tab and the Machines tab](preview.png)

What it does:

- **Chat with an agent.** Send it a request, see what it is doing, answer its questions, and Allow or Deny each request to change files or run commands. Stop ends the whole task.
- **Files tab.** Files in this conversation by day, Open or Get a copy, Send to a device, files waiting to go out (with Cancel), and a button to send a new file to the agent or a device.
- **Files and machines.** The Machines tab lists your own Tailscale devices and sends a file to one you pick, through Tailscale's own file sending (Taildrop). Files an agent produced in its folder can be sent the same way. Nothing is sent unless you click, and an agent cannot start a send. After a send to an iPhone or iPad the panel adds a note: on iPhone, look in Files, then Tailscale.
- **Your agent, your keys.** The panel holds no keys or sign-ins and starts nothing in the background of its own; the agent keeps its own.

You can also open the same chat from a second computer (see [Use the agent from a second computer](#use-the-agent-from-a-second-computer)).

Not included: a file browser, drag and drop, and progress bars for device sends (Tailscale only reports progress to a terminal; the panel says "Sending").

## Requirements

- Omarchy 4.6.1 or later, with its shell (`omarchy` and `omarchy-shell` commands), git, jq, Python 3.9 or newer, and `systemd-run` (all present on a normal Omarchy install).
- For sending files: Tailscale, signed in, with another device of yours online.
- For chat: an agent on your computer, such as Claude Code, OpenCode or Pi, or any command that speaks ACP.

`./install.sh` checks these and names anything missing before it changes anything.

## Install

From the repository, with Omarchy's own plugin command:

```bash
omarchy plugin add https://github.com/MobitoTg/omarchy-agentcorner.git --enable
```

Or from a release bundle, which has an installer that checks the requirements first and says what it changed. Unpack it, then run the installer from inside it:

    tar xzf agentcorner-0.1.0.tar.gz
    cd agentcorner-0.1.0
    ./install.sh

It uses Omarchy's own `omarchy plugin add`, adds the plugin folder `~/.config/omarchy/plugins/mbito.agentcorner`, turns it on in the bar, and says exactly what it changed. It refuses to touch a different plugin that already has this name. `./install.sh --no-enable` skips the bar step.

Check the download first: `sha256sum -c agentcorner-0.1.0.tar.gz.sha256`.

## First run

The service starts when the icon appears in the bar, as the user unit `agentcorner.service`. Click the icon to open the panel. Choose an agent (if you have made Claude Code agents of your own, also which of them, or plain Claude), choose a folder, read the warning about what that folder can load, and attach. `FIRST-TEST.md` in the bundle (`packaging/FIRST-TEST.md` in the repository) is a checklist to tick off.

![Choosing an agent](assets/choose-agent.png)

Everything in the panel works from the keyboard: Tab moves between buttons, Enter or Space presses one, Alt+1 to Alt+3 switch sections and Escape closes the panel.

## Update

Installed with `omarchy plugin add`: run `omarchy plugin update mbito.agentcorner`, then `systemctl --user stop agentcorner.service` and `omarchy restart shell`, so the service and the panel both run the new version. Your settings and conversation stay.

From a bundle: unpack the new bundle and run `./install.sh --update`. It stops the service, replaces the plugin, puts the icon back where it was and keeps your settings and conversation. The bar restarts once, so the screen flickers for a moment. If the screen is locked the bar can't restart; the installer says so, and you run `omarchy restart shell` after unlocking.

## Uninstall

Installed with `omarchy plugin add`:

    systemctl --user stop agentcorner.service
    omarchy plugin remove mbito.agentcorner

Your settings and the conversation stay in the two folders named below; delete them yourself if you want them gone.

From a bundle:

    ./uninstall.sh

It stops `agentcorner.service` and removes the plugin folder, and says what it did. Your settings and added agents (`~/.config/agentcorner`) and the conversation (`~/.local/state/agentcorner`) stay, and it prints where they are. `./uninstall.sh --purge` deletes those two folders as well.

## Works with

Works with agents that speak ACP, and with any other command through a small script. Tested with Claude Code, OpenCode and Pi.

"Tested" means the panel was run against it and checked that it asks before it changes files or runs commands, and the panel keeps checking that on every start. It does not mean any agent is the default or the best; a local model is as welcome as a hosted one.

Everything else attaches after a plain warning, and its chat shows **"Not tested. May act without asking."** until the ask check has run: when you add an agent, the panel starts it once in an empty private folder, asks it to create one small file, and refuses whatever it asks. If it asked, the label says "Asks before changing files (checked on this PC)."; if it wrote the file anyway, the label warns; if the check couldn't finish, it says why and offers **Retry check**. This uses one short turn of the agent's own account. There are two ways in; both are described in [docs/own-agent.md](docs/own-agent.md):

- **Add another agent**, for anything that speaks ACP: type a name and its start command. No code.
- **A driver script**, for any command you can run with a message as an argument: copy [docs/driver-template](docs/driver-template), change one line.

### Agents with a known ACP command

These are taken from the agents' own pages. None has been tested for asking. The panel suggests the first five when their program is installed. Each is added the same way, as an untested agent.

| Agent | Command | Source |
|---|---|---|
| Antigravity | `agy acp` | Started here with no sign-in. **Only the greeting was tried with the real Antigravity.** No message was sent, no task was run, and asking was not tested |
| Copilot | `copilot --acp --stdio` | [GitHub docs](https://docs.github.com/en/copilot/reference/copilot-cli-reference/acp-server). Public preview |
| Gemini CLI | `gemini --acp` | [Gemini CLI docs](https://geminicli.com/docs/cli/acp-mode/), which also say Antigravity CLI replaced it on 2026-06-18 |
| Kimi | `kimi acp` | [Kimi docs](https://moonshotai.github.io/kimi-code/en/reference/kimi-acp.html) |
| Qwen Code | `qwen --acp` | [Qwen docs](https://qwenlm.github.io/qwen-code-docs/en/users/integration-zed/) |
| Grok | `grok agent stdio` | [Grok docs](https://docs.grok.com/build/cli/headless-scripting). Their example asks the client to start the sign-in, which the panel doesn't do, so it may fail |
| Codex | `npx -y @agentclientprotocol/codex-acp` | [Adapter](https://github.com/agentclientprotocol/codex-acp). Codex has no ACP command of its own in the version checked, and the adapter needs npm |
| Cursor, Kilo, Devin, Goose | `cursor-agent acp`, `kilo acp`, `devin acp`, `goose acp` | [ACP registry](https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json) only |
| Muse | `env MUSE_EXPERIMENTAL_ACP=on muse acp` | ACP registry only |
| Hermes, OpenClaw | `hermes acp`, `openclaw acp` | [ACP's agent list](https://agentclientprotocol.com/get-started/agents) only |
| Aider | none found; use a script | [Aider docs](https://aider.chat/docs/scripting.html): `aider --message` runs once and exits |

Many of these can use a model on your own computer. The panel can't tell for an untested agent, so it shows no model name and claims nothing.

Cannot attach: agents with no command to run (web-only and desktop-only apps); ACP agents that need the client's own file or terminal functions, that need the client to start their sign-in, or that are reached over a network address; a tested agent that fails its check; an agent that only runs on another computer (join it from the Chat tab instead).

## Use the agent from a second computer

The agent keeps running on computer A. On computer B you open the panel, choose "Use an agent on another computer", pick A, press Join, and see the same thread. You can send messages, answer questions and Allow or Deny requests, and press Stop. Messages typed while A is out of reach wait on B and are sent in order when the link returns. Files you attach on B are copied to A's inbox in the agent's folder (checked, and never half a file), and a file row from A can be saved to B's Downloads with Get a copy. The Files tab lists them. A file for an offline device is held (up to 5 GB, for 14 days) and sent when the device is back. Update the plugin on both computers: an older A says so instead of receiving files.

The connection is plain ssh. The plugin never changes ssh, the firewall or Tailscale for you. These steps are for you to run on **computer A** (the one with the agent):

1. Turn on the ssh server: `systemctl enable --now sshd` (it asks for your password)
2. Let port 22 in on the Tailscale interface only, not on the local network. With ufw, run as root: `ufw allow in on tailscale0 to any port 22 proto tcp`
3. On **computer B**, make a key if it has none (`ssh-keygen -t ed25519`) and copy the line from `~/.ssh/id_ed25519.pub`.
4. On A, add that line to `~/.ssh/authorized_keys` with a forced command, so the key reaches the panel and nothing else:

   ```
   restrict,command="python3 ~/.config/omarchy/plugins/mbito.agentcorner/helper/agentcorner connect --peer" ssh-ed25519 AAAA... you@computer-b
   ```

   With this line the key can list the agent, read the thread, send a message, answer questions, **allow or deny what the agent asks to do**, stop it, put files in the agent's inbox folder, and fetch files shown in the chat. It cannot open a shell of its own, copy other files, forward ports, or attach or change agents or folders.

   **Treat this key like a login to A.** Whoever holds it can tell the agent to run a command and then allow it. Make a key just for this, protect it with a passphrase held by an ssh agent, and delete its line from `authorized_keys` if B is lost. Without the forced command the key is a full login.
5. On B, run `ssh <name-of-A>` once in a terminal and accept the host key. The panel refuses unknown hosts. The key must work without a password prompt (an ssh agent holding the key; a key with no passphrase also works, but then a copy of the file is enough to get in).
6. Open the panel on B, choose "Use an agent on another computer" below the agent list, pick A (from your Tailscale computers, or type its ssh name), and press Join on the agent listed there.

"Leave" in the menu removes only B's copy. A computer that has joined an agent never offers it on to a third computer. The plugin must be installed on both, at the same version.

## Privacy

- **No telemetry.** Agent Corner sends nothing about you or your use anywhere and never checks for updates.
- **The panel itself makes one kind of web request.** For an agent set up to use a model on this computer or your local network, it asks that model server whether it is running. It connects only to an address on this computer, your local network or your tailnet, checked after the name is looked up. It follows no redirect and uses no proxy, so it never asks a public server.
- **Your agent talks to the model you chose.** If that is a hosted model, your messages go to that company under its terms, exactly as they would without the panel. The panel holds no keys or sign-ins.
- **Files leave only when you click.** Sends to a device go through Tailscale, and to a second computer through ssh. An agent cannot start a send.
- **What stays on this computer:** the conversation in `~/.local/state/agentcorner` (older conversations as `thread-<time>.jsonl`, up to 256 MB together, after which the oldest are deleted; copies of files waiting for an offline device or computer, for up to 14 days; and read-only copies of files you opened), and settings and added agents in `~/.config/agentcorner`. Only you can read them. The service log records states and ids, never message text. Detaching an agent keeps the conversation; uninstalling keeps both folders until you delete them (`./uninstall.sh --purge` from a bundle).

## What protects you, and what doesn't

- A tested agent asks before it runs a command, changes a file or goes online. It reads files in the folder you chose without asking.
- Files that usually hold passwords, keys or saved logins ask first, even inside that folder (`.env`, `.ssh`, `.aws`, `.git-credentials`, browser profiles and others; the list is `helper/drivers/secrets.json`). The check goes by name. A secret saved under an ordinary name is not noticed, so choose a project folder, not your home folder.
- "Allow once" covers that one request. A second button can cover more, for this chat only, and says what: all commands, all edits in the work folder, or one online tool. Files outside the folder, files that usually hold secrets, anything under a dot-name (`.git`, `.vscode`, `.claude`) and files an agent takes its own settings or instructions from (`opencode.json`, `CLAUDE.md`, `AGENTS.md`) still ask every time. "All edits" does include files your own tools run, such as a `Makefile` or `package.json`, so look at the changes before you build or run the project. "Allow all commands" means every command, so use it only when you would let the agent work alone.
- **Read a command before you allow it.** An allowed command runs as you, with everything you can reach. One written to do harm could leave the panel's control and then answer the panel's later questions itself. The panel refuses connections from the agent it started, but nothing can hold back a program you allowed to run freely.
- Claude Code runs the hooks and tool servers in a folder's own settings as soon as you trust the folder. The trust step lists what it finds; look at it.
- "Tested" beside an agent on another computer is that computer's word. This one can't check it.
- Files open only if they are plain documents, pictures, sound or video. Anything else is shown in its folder. What opens is a read-only copy made from the file that was checked, so the agent can't change it in between. Edits you make there are not saved back to the folder: to edit a file, open it from the folder. Files over 100 MB are shown in their folder. The copies are kept in `~/.local/state/agentcorner/opened`, at most 10, and those over a day old are removed the next time you open a file.

## Know this before you use an untested agent

- It runs as you and can reach all your files, not only the folder you choose.
- **A program that calls `setsid` escapes cleanup.** The panel ends an agent's whole process group when you detach, when it fails, and when the service stops. Anything the agent started in a group of its own keeps running.
- Anything that runs as you, an agent included, can edit the list of added agents (`added.json`), the saved fingerprint, the program an added command points to, or the plugin itself. The panel's checks catch mistakes and unintended changes; they cannot stop a program that already runs as you.
- The check is a single observation, not a promise: a request in a chat never changes the label, and an agent that asked once can still act later. The result is only as trustworthy as `added.json` (yours alone).

## Tests

The repository has the tests (run `python3 -m unittest discover -s tests` from the top folder) and a screenshot harness; the release bundle leaves them out. The wire protocol is in [docs/contract.md](docs/contract.md).

## License

MIT. See [LICENSE](LICENSE).
