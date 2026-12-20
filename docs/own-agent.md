# Use your own agent

The panel works with agents that speak ACP, and with any other command through a small script. There are three routes. Route 1 is for the agents the panel already knows. Routes 2 and 3 need nothing from us, and neither makes the agent "tested".

**An agent you add or script yourself is not tested.** The panel can't check that it asks before it changes files or runs commands. It shows "Not tested. May act without asking." for as long as you talk to it, and it runs as you, with access to everything you can reach, not only the folder you pick. Only attach what you would run in a terminal.

## Route 1: the panel already knows it

Claude Code, OpenCode and Pi have drivers that were tested for asking before acting. If one is installed, it is in the list when no agent is attached: choose it and attach. Nothing to add. For anything else, use route 2 or 3.

## Route 2: it speaks ACP (no code)

Many agents have a mode that speaks the Agent Client Protocol over its own input and output: `copilot --acp --stdio`, `gemini --acp`, `kimi acp`, `qwen --acp`, a local-model agent with its own ACP flag, and so on. Look in the agent's own documentation for "ACP". The panel's list suggests a few that are installed on your computer. We have not tested any of them for asking, and with the real Antigravity only the greeting was tried: it started and answered, nothing more.

1. Open the panel with no agent attached and choose **Add another agent**. A suggested agent has **Add** next to it; that fills this in for you.
2. Type a name (up to 40 characters) and the command that starts the agent in ACP mode. Don't put passwords or keys in it: it is saved in a plain file, `~/.config/agentcorner/added.json`.
3. **Next** shows exactly what will run: the program, then one argument per line. Nothing goes through a shell, so `$HOME` or `*` reach the program as typed.
4. **Check and add** starts it once, in an empty folder, and asks it to open a session. Nothing is sent to a model. If that works the agent is added. If not, you get the reason and nothing is saved.
5. Pick it in the list, read the warning, accept it, choose a folder and trust it.

To change or remove one, use **Edit** or **Remove** on its row (not while it is attached: detach it first, from the menu at the top right or with Ctrl+D).

What doesn't work: agents with no command to run (web and desktop apps); agents that need the panel to offer file or terminal functions, or to start their sign-in (sign in with the agent's own program first); ACP over a network address; an agent on another computer.

If a request to run something comes from an added agent, you see it in the panel with **Allow once** and **Deny**. "Allow" only ever means once. If the agent only offers "always", the panel says no for you.

## Route 3: any command that prints a reply

If an agent has no ACP mode but you can run it from a command line with the message as an argument (for example a one-shot `--message` option), use the template, `docs/driver-template`. It is a short Python file with the command on one line near the top. About 10 minutes, start to finish.

1. **Copy it** (the folder must be yours alone):

   ```
   mkdir -p ~/.config/agentcorner/drivers
   chmod 700 ~/.config/agentcorner ~/.config/agentcorner/drivers
   cp docs/driver-template ~/.config/agentcorner/drivers/my-agent
   chmod 700 ~/.config/agentcorner/drivers/my-agent
   ```

   The name you give the file is the name the panel shows. It can't start with `acp`.

2. **Try it as it is.** The template's command is `echo "You said:"`, so it needs no agent. Open the panel, pick **my-agent** (it says "Your script, not tested"), accept the warning, choose a folder, and send "hello". You should get "You said: hello" back. If you do, everything between the panel and the script works.

3. **Point it at your agent.** Edit the `COMMAND` line. Your message is added after the last item as one extra argument, and the output comes back as the reply. For example, a command that takes its message as the last argument:

   ```python
   COMMAND = ["my-agent-program", "--print"]
   ```

   Run that command yourself in a terminal first, with a sample message, and make sure it ends by itself and doesn't wait for you to type anything. Aider's documentation, for one, describes `aider --message "..."` as running once and exiting; we have not tried it with the panel.

4. **Attach again.** After you edit the file, the panel won't start it until you pick it and accept the warning again. This is on purpose: a changed script is treated as a new, unaccepted one.

What the template does, for every message: runs the command once, in the folder you chose, with your text as one argument and no shell; closes its input; sends everything it printed back as one reply, with colour codes removed; and when you press Stop, ends the command and everything in its process group (a polite stop, then a forced one after about 2 seconds, even if the command itself has already exited). It gives up after 10 minutes (`TIMEOUT`).

What it cannot do:

- **It can't ask you before the command acts.** There is no Allow or Deny card for a script. Choose a command and options that are read-only or that you trust. Don't add options that answer yes to everything (`--yes`, `--yolo`, `--dangerously-...`, `--auto-approve`): the panel can't see or limit what happens then.
- **Each message starts fresh.** The command remembers nothing between messages unless it has its own option for that, often called "continue" or "resume". Add it to `COMMAND`.
- **It shows no steps or streaming.** You get the reply when the command ends.
- **Stop only reaches the process group.** A program that calls `setsid` (or starts a daemon that does) leaves that group, and Stop, detach and closing the service don't end it. This goes for added agents too.

## What "not tested" means, and what it does not protect against

- The label and the warning are the panel's only notice for an added agent. It does not look at what the agent does, and an agent that never asks gives you no card at all.
- For an added command the panel remembers the start command and the program's location, not the program's contents. A program that is updated or replaced in place is not noticed. Only a private script's own contents are checked.
- Anything that runs as you can change `~/.config/agentcorner/added.json`, the saved fingerprints, your driver scripts, the program an added command points to, or the plugin itself. The checks in the panel catch mistakes and changes you did not make on purpose; they do not stop a program that already runs as you from rewriting them.

## When it doesn't work

| You see | Try |
|---|---|
| The script isn't in the list | It must be in `~/.config/agentcorner/drivers/`, owned by you, with no group or other write permission, executable, and its name must not start with `acp`. The folders above it must not be writable by others. |
| "Can't find a program called ..." (route 2) | Check the spelling, or type the full path. |
| The check fails (route 2) | Run the same command in a terminal. If it doesn't start an ACP session there, the panel can't either. |
| The reply is empty or "(no output)" | Run the command yourself with the same message. Some programs print only to a terminal. |
| "Can't start ..." | The program in `COMMAND` isn't found from the folder you chose. Use a full path. |
| The panel says the script changed | Expected after an edit. Detach, pick it again and accept the warning. |
