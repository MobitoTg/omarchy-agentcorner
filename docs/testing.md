# Running the panel without touching the real service

- `tests/preview.sh` starts its own service in a throwaway `AGENTCORNER_HOME` and stops only its own processes.
- Screens: `LP_SCRIPT` steps are separated by `;` and given as the argument of `tests/preview.sh`. Commands in `tests/preview.qml`:
  `rows:<list|long|empty|onlysug|problem>`, `step:`, `form:<name>|<command>`, `click:<objectName>` (calls `clicked()`, or sends a real mouse click when the item has none), `contrast` (logs text/warn/urgent ratios),
  `key:<tab|backtab|enter|escape|space|ctrl-d>` (sent with QtTest, so focus matters), `type:`, `focus`,
  `fakeagent:<name>|<level>|<state>|<detail>|<check reason>`, `thread:`, `ask:<title>|<detail>`, `tab:<n>`, `shot:<png>`, `quit`.
  `LP_THEME=<omarchy theme name>` (reads its colors.toml into a throwaway HOME), `LP_SIZE=<w>x<h>`
  and `LP_LOG=<file>` (copy of the shell log, to look for binding loops and type errors).
- `omarchy agent look plugin <dir>` loads the panel in the real shell session, and the panel's `helper/agentcorner connect` starts `agentcorner.service` against the real home if none is running. Run it as
  `AGENTCORNER_NO_START=1 omarchy agent look plugin <dir>`
  so it can't start one (the panel then shows "Connecting"). If a look run needs a live service, also set `AGENTCORNER_HOME` to a fresh temp directory, start `helper/agentcorner serve` yourself, and stop it by pid afterwards.
- If a real `agentcorner.service` was started by mistake: `systemctl --user stop agentcorner.service`.

# Two machines on one PC

- `tests/sshenv.py` starts an unprivileged sshd on 127.0.0.1 (free high port, throwaway keys and config in a temp dir, `restrict` + forced-command or plain key). `tests/test_remote.py` runs two services, each in its own `AGENTCORNER_HOME`, over that real ssh with the fake driver. The `Fake` class uses a stand-in ssh script for hostile data, version mismatch and drops. Hooks: `AGENTCORNER_SSH`, `AGENTCORNER_SSH_CONFIG`, `AGENTCORNER_IDLE_SECONDS`.
- Preview commands added: `remote:<machine>|<online|offline|hostkey>`, `outbox:<t>|<t>`, `devices`, `there:<json>`.

# Release bundle

`helper/drivers/fake` (the scripted "Demo agent" used by tests and screenshots) must be left out of the release bundle (step 11). It sits in `helper/drivers/`, so the service treats it as a tested driver, and it is only offered when `AGENTCORNER_DEMO=1` is set (the tests and `tests/preview.sh` set it); a normal run neither lists nor starts it. `tests/fakes/` goes too. Note the same for the step 11 bundle.

The test harness starts the service with `AGENTCORNER_ASK_CHECK=0`, so adding an agent does not start it a second time;
`tests/test_askcheck.py` turns it on and shortens its limit with `AGENTCORNER_CHECK_WAIT`.
