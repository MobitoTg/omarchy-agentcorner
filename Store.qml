import QtQuick
import Quickshell.Io

// Runs "agentcorner connect" and keeps what the service says. Sections read
// this and call its functions; none of them talk to the service themselves.
Item {
  id: root

  property string helper: Qt.resolvedUrl("helper/agentcorner").toString().replace("file://", "")
  property bool active: true

  property bool connected: false
  property var agent: null
  property string agentState: "none"
  property int background: 0        // things the agent left running after its turn
  property string reason: ""
  property string stream: ""        // text of a reply still arriving
  property var asks: []             // open permission requests and questions, oldest first
  property int unread: 0
  property string error: ""
  property string errorCode: ""
  property bool diskFull: false     // the service could not save the newest messages yet
  property string detail: ""        // what the service says about a setup state: sign-in, changed command, ...
  property var parsed: null         // answer to parse_command: {parts, program}, or null
  property var formError: null      // {code, text, reason} from parse_command or add_agent
  property bool checking: false     // add_agent is waiting for the start check
  property string addedId: ""       // set when add_agent succeeded
  property var setup: null          // what check() found: agents, and Tailscale
  property var scanResult: null     // what scan() found in a folder
  property var machines: null       // this PC and the user's own devices, from the last read
  property bool panelOpen: true     // false while the popup is closed, when nothing needs polling
  property bool machinesOpen: false // the Machines section is showing: one of the two times we poll
  property bool filesOpen: false    // the Files section is showing
  property bool chatOpen: false     // the Chat section is showing in the open panel
  property int lastN: 0             // number of the newest entry in the thread
  property var held: ({ total: 0, cap: 0, items: [] })  // device sends the service is holding for offline devices
  property var copies: ({})         // "mid:idx" -> {state: getting|done|failed, name, reason}
  property var sends: []            // Taildrop sends this session: {sid, device, name, state, reason}
  property string sendPath: ""      // a file from a chat row, waiting for the user to pick a device
  property string sendName: ""
  // Another computer: where the agent lives, the state of the link, and what is waiting to be sent.
  property var link: null           // {state, code, text, retry}; only while the agent is on another computer
  property var outbox: []           // [{id, text, state: waiting|sending}]
  property var there: null          // the Join screen's last answer: {host, machine, agents, code, text}
  property bool looking: false
  readonly property bool remote: agent !== null && !!agent.remote
  readonly property string machineName: remote ? String(agent.remote.machine || agent.remote.host || "") : ""
  readonly property bool linkUp: !remote || (link !== null && link.state === "online")
  readonly property bool tailscaleOk: !!setup && !!setup.tailscale && setup.tailscale.state === "running"
  signal wantMachines()
  readonly property bool sendWaiting: sends.some(function(x) { return x.state === "waiting" })
    || held.items.some(function(x) { return x.state === "held" })
  // Read by the preview tests: true only while the timer below is running.
  readonly property bool polling: poll.running
  readonly property int pollMs: poll.interval
  readonly property bool needsYou: asks.length > 0 || agentState === "needs_you"
  readonly property string agentName: agent && agent.name ? agent.name : ""
  // The label is drawn from the service's level alone. A missing level counts as not tested.
  readonly property bool untested: agent !== null && agent.level !== "tested" && agent.level !== "asked"
  // Any added agent shows a line about the ask check; builtins show nothing here.
  readonly property string level: agent && agent.level ? agent.level : ""
  readonly property bool labelShown: agent !== null && agent.level !== "tested"

  readonly property ListModel thread: ListModel {}
  readonly property int maxRows: 1000   // an agent that never stops must not fill the desktop's memory
  property int counter: 0

  // Poll Tailscale only while Machines or Files is open (15 s), or slowly while a send is waiting (30 s).
  Timer {
    id: poll
    interval: (root.machinesOpen || root.filesOpen) ? 15000 : 30000
    repeat: true
    running: root.connected && root.panelOpen && (root.machinesOpen || root.filesOpen || root.sendWaiting)
    onTriggered: root.refreshMachines()
  }

  function write(obj) {
    if (proc.running) proc.write(JSON.stringify(obj) + "\n")
  }

  function check() { write({ type: "check" }) }
  // Runs the ask check again for an added agent.
  function checkAgent(id) { write({ type: "check_agent", id: id }) }
  // Agents get installed and signed in outside the panel, so look again each time it opens without one.
  onPanelOpenChanged: if (panelOpen && connected && !agent) check()
  function scan(folder, kind) { scanResult = null; write({ type: "scan", folder: folder, kind: kind }) }
  function refreshMachines() { write({ type: "machines" }) }
  // Only called from a click. No message from an agent reaches this.
  function sendFile(path, deviceId, source) { write({ type: "send_file", path: path, device: deviceId, source: source }) }
  function offerFile(path, name) { sendPath = path; sendName = name; wantMachines() }
  function clearOffer() { sendPath = ""; sendName = "" }
  function getCopy(mid, idx) { write({ type: "get_copy", mid: mid, idx: idx }) }
  function heldCancel(id) { write({ type: "held_cancel", id: id }) }
  function copyOf(mid, idx) { return copies[mid + ":" + idx] || null }
  function openFile(path) { write({ type: "open", path: path }) }
  function send(text, files) {
    var t = String(text).trim()
    if (t === "") return false
    error = ""; errorCode = ""
    counter++
    write({ type: "send", id: "p" + Date.now() + "-" + counter, text: t, files: files || [] })
    return true
  }
  function answer(askId, choice, text) {
    var m = { type: "answer", ask_id: askId }
    if (choice) m.choice = choice
    if (text) m.text = text
    error = ""; errorCode = ""
    write(m)
  }
  function stop() { write({ type: "stop" }) }
  function attach(kind, name, folder, acceptUntested, profile) {
    var m = { type: "attach", kind: kind, name: name, folder: folder, trusted: true }
    if (acceptUntested === true) m.accept_untested = true
    if (profile) m.profile = profile
    error = ""; errorCode = ""
    write(m)
  }
  function detach() { write({ type: "detach" }) }
  function lookThere(host, machine) { there = null; looking = true; write({ type: "agents_there", host: host, machine: machine || "" }) }
  function join(host, machine, kind) { there = null; looking = true; write({ type: "join", host: host, machine: machine || "", kind: kind }) }
  function leave() { write({ type: "leave" }) }
  function clearThere() { there = null; looking = false }
  function editOutbox(id, text) { write({ type: "outbox_edit", id: id, text: text }) }
  function cancelOutbox(id) { write({ type: "outbox_cancel", id: id }) }
  function retryLink() { write({ type: "link_retry" }) }
  // Try the attached agent again, in the same folder: detach, then attach it as it was.
  function recheck() {
    if (!agent) return
    var a = agent
    detach()
    attach(a.kind, a.name, a.folder, true, a.profile)
  }
  function parseCommand(command) { parsed = null; formError = null; write({ type: "parse_command", command: command }) }
  function addAgent(id, name, command) {
    formError = null; addedId = ""; checking = true
    var m = { type: "add_agent", name: name, command: command }
    if (id) m.id = id
    write(m)
  }
  function removeAgent(id) { formError = null; write({ type: "remove_agent", id: id }) }
  function clearForm() { parsed = null; formError = null; checking = false; addedId = "" }

  // What shows in an open Chat counts as read: tell the service, which clears the count.
  function markSeen() { if (chatOpen && unread > 0 && lastN > 0) write({ type: "seen", n: lastN }) }
  onUnreadChanged: markSeen()
  onChatOpenChanged: markSeen()
  onLastNChanged: markSeen()

  function put(e) {
    if (typeof e.n === "number" && e.n > lastN) lastN = e.n
    var row = {
      kind: String(e.type),
      eid: String(e.id === undefined ? "" : e.id),
      who: e.from ? String(e.from) : "",
      text: e.text ? String(e.text) : "",
      detail: e.detail ? String(e.detail) : "",
      st: e.state ? String(e.state) : "",
      at: typeof e.at === "number" ? e.at : 0,
      filesJson: e.files && e.files.length ? JSON.stringify(e.files.map(function(f) {
        return typeof f === "string" ? { name: f, path: "", where: "", how: "" } : f })) : ""
    }
    for (var i = thread.count - 1; i >= 0; i--) {
      var r = thread.get(i)
      if (r.kind === row.kind && r.eid === row.eid && row.eid !== "") { thread.set(i, row); return }
    }
    thread.append(row)
    // The service keeps the rest. Dropped a block at a time, so it doesn't happen on every message.
    if (thread.count > maxRows + 100) thread.remove(0, thread.count - maxRows)
  }

  function dropAsk(id) {
    asks = asks.filter(function(a) { return a.ask_id !== id })
  }

  function handle(line) {
    var m
    try { m = JSON.parse(line) } catch (err) { return }
    if (!m || typeof m !== "object") return
    switch (m.type) {
    case "snapshot":
      connected = true
      error = ""
      diskFull = m.disk_full === true
      agent = m.agent || null
      agentState = m.state || "none"
      reason = m.reason || ""
      detail = m.detail || ""
      background = m.background || 0
      asks = m.ask || []
      unread = m.unread || 0
      stream = ""
      link = m.link || null
      outbox = m.outbox || []
      write({ type: "held" })
      thread.clear()
      lastN = 0
      for (var i = 0; i < (m.entries || []).length; i++) put(m.entries[i])
      break
    case "setup":
      setup = m
      break
    case "scan":
      scanResult = m
      break
    case "machines":
      // Read every 15 s. Only a real change redraws the list, or the keyboard would lose its place in it.
      if (JSON.stringify(m) !== JSON.stringify(machines)) machines = m
      break
    case "send_state":
      var rest = sends.filter(function(x) { return x.sid !== m.sid })
      sends = rest.concat([{ sid: m.sid, device: String(m.device || ""), name: String(m.name || ""),
                             state: String(m.state), reason: String(m.reason || "") }]).slice(-20)
      if (m.state === "sent" || m.state === "failed") refreshMachines()
      break
    case "agent":
      agent = m.kind ? m : null
      if (!m.kind) { agentState = "none"; asks = []; background = 0; link = null; outbox = [] }
      if (m.kind) looking = false
      break
    case "link":
      link = m
      break
    case "outbox":
      outbox = m.items || []
      break
    case "held":
      held = { total: m.total || 0, cap: m.cap || 0, items: m.items || [] }
      break
    case "copy_state":
      var c = {}
      for (var k in copies) c[k] = copies[k]
      c[m.mid + ":" + m.idx] = { state: String(m.state), name: String(m.name || ""), reason: String(m.reason || "") }
      copies = c
      break
    case "agents_there":
      there = m
      looking = false
      break
    case "background":
      background = m.count || 0
      break
    case "state":
      agentState = m.state
      reason = m.reason || ""
      detail = m.detail || ""
      if (m.state === "ready" || m.state === "offline") stream = ""
      break
    case "delta":
      stream = (stream + (m.text || "")).slice(-20000)
      break
    case "message":
      if (m.from === "agent") stream = ""
      put(m)
      break
    case "step":
    case "note":
      put(m)
      break
    case "ask":
      asks = asks.filter(function(a) { return a.ask_id !== m.ask_id }).concat([m])
      break
    case "ask_closed":
      dropAsk(m.ask_id)
      break
    case "disk":
      diskFull = m.full === true
      break
    case "unread":
      unread = m.count || 0
      break
    case "command":
      parsed = m
      formError = null
      break
    case "added":
      addedId = String(m.id || "")
      checking = false
      break
    case "error":
      if (m.code === "check_failed" || checking || ["shell","quote","control","empty","too_long","too_many","relative","not_found","cant_run","tested_agent","bad_name","duplicate_name","attached","no_such_agent","added_ignored","save_failed"].indexOf(m.code) >= 0) {
        formError = { code: m.code || "", text: m.text || m.code || "", reason: m.reason || "" }
        checking = false
        parsed = null
      }
      looking = false
      error = m.text || m.code || ""
      errorCode = m.code || ""
      break
    }
  }

  Process {
    id: proc
    command: ["python3", root.helper, "connect"]
    running: root.active
    stdinEnabled: true
    stdout: SplitParser {
      splitMarker: "\n"
      onRead: function(data) { root.handle(data) }
    }
    onStarted: { root.write({ type: "hello", proto: 1 }); root.write({ type: "check" }) }
    onExited: {
      root.connected = false
      if (root.active) retry.start()
    }
  }

  Timer {
    id: retry
    interval: 2000
    onTriggered: if (root.active && !proc.running) proc.running = true
  }
}
