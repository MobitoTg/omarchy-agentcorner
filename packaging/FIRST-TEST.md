# First test

Tick these off on the spare machine. Use a throwaway folder (for example `~/lp-test`) as the agent's folder.

1. [ ] `sha256sum -c` the bundle, unpack it, run `./install.sh`. It lists what it changed and the Agent Corner icon appears in the bar.
2. [ ] Click the icon. The panel opens and lists Claude Code, OpenCode and Pi. One that is missing says "Not installed on this PC" and has an Install button. Press Install, let the terminal finish, open the panel again: the same agent now has Attach.
3. [ ] Attach a supported agent (Claude Code, OpenCode or Pi) to `~/lp-test`. The panel steps aside while you choose the folder, then comes back. Read the folder screen first. Chat shows its name and no "Not tested" label.
4. [ ] Ask it to create a file in the folder. A permission card appears. Press Deny and check no file appeared. Ask again, press Allow once, and check the file exists.
5. [ ] Ask it to run a long command, then press Stop. The task ends and the agent is quiet.
6. [ ] Put `{"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"true"}]}]}}` in `~/lp-test/.claude/settings.json` and attach again. The folder screen says "This folder can run programs when the agent starts."
7. [ ] Detach, then "Add another agent" with your own ACP command. Its chat shows "Not tested. May act without asking."
8. [ ] Machines tab (it works before an agent is attached). Without Tailscale it offers to install it: do that in the terminal it opens, sign in, then open the panel again and see your devices. Pick your own device and send it a small file. Check it arrives (`tailscale file get`, or the other device's inbox).
9. [ ] Files (needs the plugin on both computers; this uses your own devices, so send only throwaway files). On B, join A, attach a small text file to a message and Send. The agent on A reads it, and the file is in A's `<folder>/.agentcorner-inbox`. `sha256sum` on both ends matches. Send the same file again: it arrives as `name 2.ext`.
10. [ ] Stop the link (turn off A's ssh or network), send a message with a file on B: it waits in the outbox. Unsend it: it goes. Send another, bring A back: file and message arrive once.
11. [ ] Ask the agent on A to make a file (for example "write hello to notes.txt"). On B its row says Get a copy. Press it: it appears in `~/Downloads`, never over an older file of the same name.
12. [ ] Open the Files tab: the files are grouped by day, Open or Get a copy match which computer you are on. With a phone off, Send to it from the tab: it shows under Waiting with Cancel; turn the phone's Tailscale on and the file arrives within a minute.
13. [ ] Run `systemctl --user stop agentcorner.service`, reopen the panel. It restarts the service and the conversation is still there.
14. [ ] `./uninstall.sh`. The icon is gone, `systemctl --user status agentcorner.service` says not found, and the script names the kept folders. `ls ~/.config/omarchy/plugins` has no `mbito.agentcorner`.

Write down anything confusing, even if it worked.
