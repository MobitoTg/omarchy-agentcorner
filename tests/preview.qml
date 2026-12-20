import QtQuick
import Quickshell
import QtTest
import qs.Commons
import qs.Commons as Commons

// Draws the panel's Frame on its own, with the fake driver behind it, in a
// shell of its own (see preview.sh). It never touches the running shell.
// LP_SCRIPT is a list of steps, separated by ";": attach, send:<text>,
// wait:<ms>, scrollend, answer:<choice>, shot:<file>, log:<what>, quit.
// Screens: rows:<list|own|long|empty|problem> (fixed rows), step:<name>, form:<name>|<command>, click:<objectName>,
// key:<tab|backtab|enter|escape|ctrl-d>, fakeagent:<name>|<level>|<state>|<detail>|<check reason>, note:<text>, thread:<fixture>,
// background:<count>, raw:<json> (as if the service sent it), ask:<title>|<detail>, remote:<machine>|<online|offline|hostkey>, outbox:<text>|<text>,
// filerows, demofiles, outboxjson:<json items>, held:<json>, copystate:<json>, pollcheck (log whether the panel is polling), shown:<objectName> (log whether it is visible), choosing (log whether a file chooser is up), chosenas (log which set-up is picked and the name it attaches as), manyfiles:<n>, inview:<objectName> (log whether it shows without scrolling), said (log the conversation), textof:<objectName> (log its text), devices (a few Tailscale devices), there:<json> (the Join screen's answer). "@ROOT@" in an argument is the plugin folder.
ShellRoot {
  id: app
  property var steps: String(Quickshell.env("LP_SCRIPT")).split(";")
  property int at: 0
  property var frame: null
  readonly property string root: Quickshell.env("LP_ROOT")
  readonly property string folder: Quickshell.env("LP_FOLDER")

  FloatingWindow {
    id: win
    implicitWidth: parseInt(String(Quickshell.env("LP_SIZE") || "520x760").split("x")[0])
    implicitHeight: parseInt(String(Quickshell.env("LP_SIZE") || "520x760").split("x")[1])
    color: Commons.Color.background

    Rectangle {
      id: shot
      anchors.fill: parent
      color: Commons.Color.popups.background
      border.width: 2
      border.color: Commons.Color.popups.border

      TestCase { id: sender; name: "keys"; when: false; visible: false }

      Loader {
        id: holder
        anchors.fill: parent
        anchors.margins: 16
        onLoaded: app.frame = item
      }
    }
  }

  // The panel's own store; a request for a file is also logged, so a test can see what a click asked for.
  property var store: null
  Component.onCompleted: {
    store = Qt.createQmlObject('import QtQuick\nimport "file://' + root + '"\nStore { function getCopy(mid, idx) { '
      + 'console.log("PREVIEW_COPY " + mid + ":" + idx); write({ type: "get_copy", mid: mid, idx: idx }) } '
      + 'function answer(askId, choice, text) { console.log("PREVIEW_ANSWER " + askId + " " + choice); write({ type: "answer", ask_id: askId, choice: choice }) } '
      + 'function checkAgent(id) { console.log("PREVIEW_RETRY " + id); write({ type: "check_agent", id: id }) } }', app, "PreviewStore")
    holder.setSource("file://" + root + "/Frame.qml", { store: store })
  }

  function find(item, name) {
    if (!item || item.visible === false) return null
    if (item.objectName === name) return item
    var kids = item.children
    for (var i = 0; i < kids.length; i++) {
      var f = find(kids[i], name)
      if (f) return f
    }
    return null
  }

  function press(name) {
    var keys = { tab: Qt.Key_Tab, backtab: Qt.Key_Backtab, enter: Qt.Key_Return, escape: Qt.Key_Escape, space: Qt.Key_Space }
    var item = holder.Window.window ? holder.Window.window.activeFocusItem : null
    console.log("PREVIEW_KEY " + name + " focus=" + (item ? (item.objectName || (item.parent && item.parent.objectName) || item) : "none"))
    // Key events are sent to the window the way the compositor would.
    var k = name === "ctrl-d" ? Qt.Key_D : keys[name]
    var m = name === "ctrl-d" ? Qt.ControlModifier : (name === "backtab" ? Qt.ShiftModifier : 0)
    sender.keyClick(k, m)
  }

  function fixtures(name) {
    var tool = { kind: "claude", label: "Claude Code", installed: true, signed_in: true, version: "2.1.0", supported: true, note: "", level: "tested", source: "builtin", command: null }
    var oc = { kind: "opencode", label: "OpenCode", installed: true, signed_in: true, version: "2.5.1", supported: true, note: "", level: "tested", source: "builtin", command: null }
    var pi = { kind: "pi", label: "Pi", installed: true, signed_in: false, version: "0.9", supported: true, note: "", level: "tested", source: "builtin", command: null, sign_in: ["pi"] }
    var cop = { kind: "acp-1f0c9a2b", label: "Copilot", installed: true, source: "acp", level: "added", command: ["/usr/bin/copilot", "--acp", "--stdio"], program: "/usr/bin/copilot", supported: true, note: "" }
    var gone = { kind: "acp-aaaa0001", label: "Kimi", installed: false, source: "acp", level: "added", command: ["kimi", "acp"], program: "/home/me/.local/bin/kimi", supported: true, note: "" }
    var script = { kind: "my-agent.py", label: "my-agent.py", installed: true, source: "script", level: "added", command: null, supported: true, note: "" }
    var sug = { kind: "gemini", label: "Gemini CLI", installed: true, source: "suggested", level: "added", command: ["gemini", "--acp"], unbuilt: true, supported: true, note: "Not tested" }
    var sug2 = { kind: "qwen", label: "Qwen Code", installed: true, source: "suggested", level: "added", command: ["qwen", "--acp"], unbuilt: true, supported: true, note: "Not tested" }
    var aider = { kind: "aider", label: "Aider", installed: true, source: "suggested", level: "added", command: null, unbuilt: true, supported: false, note: "Aider needs a small script to work here.", how: "own-agent" }
    var codex = { kind: "codex", label: "Codex", installed: true, source: "suggested", level: "added", command: null, unbuilt: true, supported: false, note: "This version can't use it yet." }
    var own = Object.assign({}, tool, { profiles: [{ id: "claude", plain: true, usual: false }, { id: "ada", plain: false, usual: false }, { id: "a-reviewer-with-quite-a-long-name-for-a-narrow-panel", plain: false, usual: false }, { id: "zed", plain: false, usual: true }] })
    var longName = { kind: "acp-bbbb0002", label: "A very long agent name of exactly forty", installed: true, source: "acp", level: "added", supported: true, note: "",
      command: ["env", "ANTHROPIC_BASE_URL=http://localhost:11434/v1", "/home/someone/.local/share/mise/installs/node/22.11.0/bin/some-agent", "--acp", "--model", "a-local-model:latest", "--system", "You are careful and always say what you do"], program: "/usr/bin/env" }
    var ts = { tailscale: {} }
    if (name === "list") return { agents: [tool, oc, pi, cop, gone, script, sug, sug2, aider, codex], tailscale: {} }
    if (name === "own") return { agents: [own, oc], tailscale: {} }
    if (name === "long") return { agents: [oc, longName, cop], tailscale: {} }
    if (name === "empty") return { agents: [Object.assign({}, tool, { installed: false }), Object.assign({}, oc, { installed: false }), Object.assign({}, pi, { installed: false })], tailscale: {} }
    if (name === "onlysug") return { agents: [sug, aider], tailscale: {} }
    if (name === "problem") return { agents: [oc], tailscale: {}, added_problem: { code: "writable", text: "Someone else can change the list of added agents, so the panel ignored it." } }
    return ts
  }

  function run() {
    if (at >= steps.length) return
    var s = steps[at++]
    var arg = s.indexOf(":") >= 0 ? s.slice(s.indexOf(":") + 1) : ""
    var cmd = s.indexOf(":") >= 0 ? s.slice(0, s.indexOf(":")) : s
    var delay = 300
    if (cmd === "rows" && !store.setup) { at--; pace.interval = 300; pace.restart(); return }
    if (cmd === "attach") store.attach("fake", "Demo agent", folder)
    else if (cmd === "send") store.send(arg)
    else if (cmd === "nosetup") store.setup = { agents: [{ kind: "a", label: "Claude Code", installed: false }, { kind: "b", label: "OpenCode", installed: false }, { kind: "c", label: "Pi", installed: false }], tailscale: {} }
    else if (cmd === "rows") store.setup = fixtures(arg)
    else if (cmd === "step") { var su = find(frame, "setup"); su.go(arg, su.chosen) }
    else if (cmd === "form") {
      var fs = find(frame, "setup"), parts = arg.replace(/@ROOT@/g, root).split("|")
      fs.formName = parts[0]; fs.formCommand = parts.slice(1).join("|")
      fs.go("form")
    }
    else if (cmd === "click") { var ck = find(frame, arg); if (ck) { if (typeof ck.clicked === "function") ck.clicked(); else sender.mouseClick(ck) } else console.log("PREVIEW_MISSING " + arg) }
    else if (cmd === "key") press(arg)
    else if (cmd === "type") { var tx = arg.replace(/@ROOT@/g, root); for (var ci = 0; ci < tx.length; ci++) sender.keyClick(tx[ci]) }
    else if (cmd === "focus") {
      var w = holder.Window.window, fi = w ? w.activeFocusItem : null
      console.log("PREVIEW_FOCUS " + (fi ? (fi.objectName || (fi.parent && fi.parent.objectName) || String(fi).split("(")[0]) : "none"))
    }
    else if (cmd === "addrow") { var ar = store.setup.agents.filter(function(a) { return a.source === "acp" })[0]; find(frame, "setup").choose(ar.kind) }
    else if (cmd === "fakeagent") {
      var fa = arg.split("|")
      store.agent = { kind: "x", name: fa[0], folder: Quickshell.env("LP_SHOWN_FOLDER") || folder, level: fa[1] || "added", check_reason: fa[4] || "", model: null }
      store.agentState = fa[2] || "ready"; store.detail = fa[3] || ""
      frame.forceActiveFocus()
    }
    else if (cmd === "remote") {       // remote:<machine>|<online|offline|hostkey>
      var ra = arg.split("|"), up = (ra[1] || "online") === "online"
      store.agent = { kind: "x", name: "Demo agent", folder: "", level: "tested", model: null, remote: { host: "desk", machine: ra[0] } }
      store.agentState = up ? "ready" : "offline"
      store.link = up ? { state: "online", code: "online", text: "Connected to " + ra[0], retry: 0 }
        : ra[1] === "hostkey" ? { state: "offline", code: "hostkey", text: "This computer doesn't know " + ra[0] + " yet. Connect once in a terminal, then try again.", retry: 0 }
        : { state: "offline", code: "unreachable", text: "Can't reach " + ra[0] + ". Trying again.", retry: 5 }
      frame.forceActiveFocus()
    }
    else if (cmd === "outbox") store.handle(JSON.stringify({ type: "outbox", items: arg.split("|").map(function(t, i) { return { id: "o" + i, text: t, state: i === 0 && arg.indexOf("|") < 0 ? "sending" : "waiting" } }) }))
    else if (cmd === "devices") store.machines = { state: "running", tailscale: { state: "running" }, devices: [
      { id: "100.64.0.2", name: "desk", online: true }, { id: "100.64.0.3", name: "laptop-two", online: true }, { id: "100.64.0.4", name: "old-box", online: false }] }
    else if (cmd === "outboxjson") store.handle(JSON.stringify({ type: "outbox", items: JSON.parse(arg) }))
    else if (cmd === "filerows") {    // files in the conversation, from this computer and from the other one
      var now = Date.now() / 1000
      store.put({ type: "message", id: "f1", from: "user", at: now - 86400 * 1 - 3600, text: "Here is the sheet", files: [{ name: "march-orders.csv", path: "/home/me/march-orders.csv", where: "me", how: "open", idx: 0 }] })
      store.put({ type: "message", id: "f2", from: "agent", at: now - 86400 - 600, text: "Made the picture", files: [{ name: "export-before-after.png", path: "", where: "", how: "copy", idx: 0, size: 482000 }] })
      store.put({ type: "message", id: "f3", from: "agent", at: now - 3000, text: "Notes", files: [{ name: "export-notes.md", path: "/home/me/notes/export-notes.md", where: "notes", how: "open", idx: 0 }, { name: "a-very-long-report-name-for-the-quarter-final-v7.pdf", path: "", where: "", how: "copy", idx: 1, size: 1900000 }] })
    }
    else if (cmd === "demofiles") {   // ordinary files, for the README pictures
      var dn = Date.now() / 1000
      store.put({ type: "message", id: "d1", from: "user", at: dn - 86400, text: "Here are the orders", files: [{ name: "march-orders.csv", path: "/home/me/march-orders.csv", where: "me", how: "open", idx: 0 }] })
      store.put({ type: "message", id: "d2", from: "agent", at: dn - 1500, text: "The chart", files: [{ name: "orders-chart.png", path: "/home/me/orders-chart.png", where: "me", how: "open", idx: 0 }] })
      store.put({ type: "message", id: "d3", from: "agent", at: dn - 600, text: "The summary", files: [{ name: "orders-summary.pdf", path: "/home/me/orders-summary.pdf", where: "me", how: "open", idx: 0 }] })
    }
    else if (cmd === "manyfiles") {   // a conversation with this many files
      for (var mf = 0; mf < Number(arg); mf++) store.put({ type: "message", id: "mf" + mf, from: "user", at: Date.now() / 1000 - mf * 60, text: "x", files: [{ name: "file-" + mf + ".txt", path: "/home/me/file-" + mf + ".txt", where: "me", how: "open", idx: 0 }] })
    }
    else if (cmd === "inview") {      // log whether it can be seen without scrolling
      var iv = find(frame, arg), top = iv ? iv.mapToItem(frame, 0, 0).y : -1
      console.log("PREVIEW_INVIEW " + arg + " " + (iv !== null && iv.visible && top >= 0 && top + iv.height <= frame.height))
    }
    else if (cmd === "held") store.handle(JSON.stringify(Object.assign({ type: "held" }, JSON.parse(arg))))
    else if (cmd === "copystate") store.handle(JSON.stringify(Object.assign({ type: "copy_state" }, JSON.parse(arg))))
    else if (cmd === "shown") { var sh = find(frame, arg); console.log("PREVIEW_SHOWN " + arg + " " + (sh !== null && sh.visible)) }
    else if (cmd === "textof") { var to = find(frame, arg); console.log("PREVIEW_TEXT " + arg + " " + (to ? to.text : "-")) }
    else if (cmd === "chosenas") { var ca = find(frame, "setup"); console.log("PREVIEW_AS " + ca.profile + " " + ca.attachName) }
    else if (cmd === "choosing") console.log("PREVIEW_CHOOSING " + frame.choosing)
    else if (cmd === "said") { for (var si = 0; si < store.thread.count; si++) console.log("PREVIEW_SAID " + store.thread.get(si).who + " " + store.thread.get(si).text) }
    else if (cmd === "pollcheck") console.log("PREVIEW_POLL running=" + store.polling + " ms=" + store.pollMs + " machinesOpen=" + store.machinesOpen + " filesOpen=" + store.filesOpen)
    else if (cmd === "there") store.there = JSON.parse(arg)
    else if (cmd === "raw") store.handle(arg)
    else if (cmd === "unread") console.log("PREVIEW_UNREAD " + store.unread)
    else if (cmd === "background") store.handle(JSON.stringify({ type: "background", count: parseInt(arg) }))
    else if (cmd === "note") store.put({ type: "note", id: "n" + at, text: arg, detail: "" })
    else if (cmd === "thread") {
      store.put({ type: "message", id: "m1", from: "user", text: "Rename the helper and fix the tests." })
      store.put({ type: "step", id: "s1", text: "Read src/helper.py", state: "done" })
      store.put({ type: "message", id: "m2", from: "agent", text: "Done. I renamed it in three files." })
    }
    else if (cmd === "ask") {
      var aa = arg.split("|")
      store.asks = [{ ask_id: "a1", kind: "permission", title: aa[0], detail: aa.slice(1).join("|").split("\\n").join("\n"), answerable: aa[0].indexOf("away") !== 0, away: aa[0].indexOf("away") === 0 }]
      store.agentState = "needs_you"      // the service does this when it sends an ask
    }
    else if (cmd === "choose") find(frame, "setup").choose(arg)
    else if (cmd === "folder") find(frame, "setup").folderChosen(arg !== "" ? arg : folder)
    else if (cmd === "tab") frame.select(parseInt(arg))
    else if (cmd === "refresh") store.refreshMachines()
    else if (cmd === "sendfirst") store.sendFile(arg, store.machines.devices[0].id, "machines")
    else if (cmd === "contrast") {
      var cc = Qt.createComponent("file://" + root + "/Tone.qml")
      if (cc.status === Component.Ready) {
        var pt = cc.createObject(app)
        console.log("PREVIEW_CONTRAST text " + pt.ratio(pt.fg, pt.bg).toFixed(2) + " dim " + pt.ratio(pt.dim, pt.bg).toFixed(2)
          + " warn raw " + pt.ratio(Commons.Color.warning, pt.surface).toFixed(2) + " now " + pt.ratio(pt.warn, pt.surface).toFixed(2) + "/" + pt.ratio(pt.warn, pt.bg).toFixed(2)
          + " urgent raw " + pt.ratio(Commons.Color.urgent, pt.surface).toFixed(2) + " now " + pt.ratio(pt.urgent, pt.surface).toFixed(2) + "/" + pt.ratio(pt.urgent, pt.bg).toFixed(2))
        pt.destroy()
      } else console.log("PREVIEW_CONTRAST error " + cc.errorString())
    }
    else if (cmd === "wait") delay = parseInt(arg)
    else if (cmd === "answer") store.answer(store.asks[0].ask_id, arg, "")
    else if (cmd === "scrollend") {
      var f = find(frame, "detailFlick") || find(frame, "setupFlick")
      if (f) f.contentY = f.contentHeight - f.height
    } else if (cmd === "log") {
      var flick = find(frame, "detailFlick")
      var allow = find(frame, "allowButton")
      var tabs = find(frame, "tabs")
      console.log("PREVIEW_LOG allowEnabled=" + (allow ? allow.enabledNow : "none")
        + " scrollable=" + (flick ? flick.scrollable : "none") + " atEnd=" + (flick ? flick.atYEnd : "none")
        + " tabsVisible=" + (tabs ? tabs.visible : "none") + " asks=" + store.asks.length + " state=" + store.agentState
        + " rows=" + store.thread.count)
      var tc = Qt.createComponent("file://" + root + "/Tone.qml")
      if (tc.status === Component.Ready) {
        var t = tc.createObject(app)
        console.log("PREVIEW_TONE dimContrast=" + t.dimContrast.toFixed(2) + " textContrast=" + t.textContrast.toFixed(2)
          + " weight=" + t.weight.toFixed(2) + " dim=" + t.dim + " bg=" + t.bg + " fg=" + t.fg)
        t.destroy()
      } else console.log("PREVIEW_TONE error " + tc.errorString())
    } else if (cmd === "shot") {
      delay = 700
      shot.grabToImage(function(r) { r.saveToFile(arg); console.log("PREVIEW_SAVED " + arg) })
    } else if (cmd === "quit") { Qt.quit(); return }
    pace.interval = delay
    pace.restart()
  }

  Timer {
    id: pace
    interval: 1500
    running: true
    onTriggered: if (app.store && app.store.connected) app.run(); else pace.restart()
  }
}
