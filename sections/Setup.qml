import QtQuick
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import ".."

// What shows while no agent is attached: pick an agent, read what it can and
// can't do, pick a folder, say whether to trust it. Also where agents are
// added, edited and removed. Everything shown here that came from an agent,
// a folder or a saved command is plain text.
Item {
  id: root
  required property var store
  property string fontFamily: Style.font.family
  // list, note (tested), who (which of the user's own set-ups), warn (not tested), folder, trust, form, review, remove
  property string step: "list"
  property var chosen: null           // the agent row being attached, edited or removed
  property string folder: ""
  property string profile: ""         // the set-up picked on the who step; "" when there was no choice
  property string editId: ""          // set while editing an added agent
  property string formName: ""
  property string formCommand: ""
  property string formNote: ""        // a local complaint about the form (the service's come in store.formError)
  property bool waitingParse: false
  property string joinHost: ""        // the computer being looked at on the Join step
  property string joinMachine: ""     // what to call it: the device's name, or the host as typed
  signal leave()   // a terminal is opening that needs the keyboard
  readonly property alias choosing: picker.running   // the folder chooser is up

  Tone { id: tone }
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("../i18n") }

  readonly property color fg: Commons.Color.popups.text
  // An agent this version has a driver for that is not on this PC. Listed, with a way to install it.
  function missing(a) { return a.installed === false && a.source !== "acp" }
  function rank(a) {
    return a.source === "acp" ? 1 : a.source === "script" ? 2 : a.unbuilt ? (a.command ? 3 : 4) : missing(a) ? 5 : 0
  }
  // Tested first, then added, then scripts, then agents we only recognise. Alphabetical inside a group:
  // no agent is put first for being anybody's favourite.
  readonly property var agents: store.setup ? store.setup.agents.slice()
    .sort(function(a, b) { return rank(a) - rank(b) || String(a.label).localeCompare(String(b.label)) }) : []
  readonly property var usable: agents.filter(function(a) { return !a.unbuilt && !missing(a) })
  readonly property var scanned: store.scanResult
  readonly property bool untestedChosen: !!chosen && chosen.level !== "tested"
  // Every agent this version has a driver for, installed or not: "A, B and C".
  readonly property string supportedText: {
    var n = store.setup ? store.setup.agents.filter(function(a) { return a.level === "tested" && !a.unbuilt }).map(function(a) { return String(a.label) }).sort() : []
    return n.length > 1 ? n.slice(0, -1).join(", ") + " " + strings.t("setup.and") + " " + n[n.length - 1] : n.join("")
  }

  readonly property var sure: scanned ? scanned.findings.filter(function(f) { return f.sure }) : []
  readonly property var unsure: scanned ? scanned.findings.filter(function(f) { return !f.sure }) : []

  // Quote one part so that a shell would split the line back into the same parts.
  function quote(p) {
    return /^[A-Za-z0-9_@%+=:,.\/~-]+$/.test(p) ? p : "'" + p.replace(/'/g, "'\\''") + "'"
  }
  function joinCommand(parts) { return (parts || []).map(quote).join(" ") }

  // Only someone who made agents of their own for this program has a choice to make.
  readonly property var profiles: chosen && chosen.profiles ? chosen.profiles : []
  function profileLabel(p) { return !p.plain ? p.id : chosen.kind === "claude" ? strings.t("who.plain.claude") : strings.t("who.plain").arg(chosen.label) }
  function pickUsual() {
    var u = profiles.filter(function(p) { return p.usual })
    profile = u.length > 0 ? u[0].id : ""
  }
  // The name the chat shows: which of the user's own agents it is, unless it's the plain program.
  readonly property string attachName: {
    if (!chosen) return ""
    var p = profiles.filter(function(p) { return p.id === profile })
    return p.length > 0 && !p[0].plain ? strings.t("who.name").arg(chosen.label).arg(p[0].id) : String(chosen.label)
  }

  // Used by the preview and the buttons alike.
  function choose(kind) {
    for (var i = 0; i < agents.length; i++) if (agents[i].kind === kind) { go(agents[i].level === "tested" ? "note" : "warn", agents[i]); return }
  }
  function folderChosen(path) {
    folder = path
    store.scan(path, chosen ? chosen.kind : "")
    go("trust")
  }
  function openForm(row) {
    store.clearForm()
    formNote = ""
    editId = row && row.source === "acp" ? row.kind : ""
    formName = row ? row.label : ""
    formCommand = row ? joinCommand(row.command) : ""
    go("form", row)
  }
  function openJoin() {
    store.clearThere()
    joinHost = ""; joinMachine = ""
    store.refreshMachines()
    go("join")
  }
  // What ssh gets to see: a device's name if it is a plain host name, else its address.
  function deviceHost(d) { return /^[A-Za-z0-9][A-Za-z0-9.-]{0,60}$/.test(String(d.name)) ? String(d.name) : String(d.id) }
  function lookAt(host, machine) {
    var h = String(host).trim()
    if (h === "") return
    joinHost = h; joinMachine = machine || h
    store.lookThere(h, joinMachine)
  }
  function askRemove(row) { store.clearForm(); go("remove", row) }
  function next() {
    formNote = ""
    if (formName.trim() === "") { formNote = strings.t("add.nameEmpty"); return }
    waitingParse = true
    store.parseCommand(formCommand)
  }
  function go(to, row) {
    if (row !== undefined) { chosen = row; pickUsual() }
    store.error = ""
    step = to
    Qt.callLater(focusStep)
  }
  function back() {
    var to = step === "join" ? "list" : step === "trust" ? "folder" : step === "folder" ? (untestedChosen ? "warn" : profiles.length > 0 ? "who" : "note")
      : step === "who" ? "note"
      : step === "review" ? "form" : "list"
    if (to === "list") { store.clearForm(); store.clearThere(); editId = "" }
    go(to)
  }
  function focusStep() {
    var f = step === "warn" ? warnBack : step === "note" ? continueBtn : step === "who" ? whoBtn : step === "folder" ? folderBtn
      : step === "trust" ? (trustBtn.visible ? trustBtn : trustBack) : step === "form" ? nameIn.input
      : step === "review" ? reviewGo : step === "remove" ? removeBack : step === "join" ? hostIn.input : null
    if (f) f.forceActiveFocus(); else root.forceActiveFocus()
  }
  Keys.onEscapePressed: function(event) {
    if (step === "list") { event.accepted = false; return }
    back()
    event.accepted = true
  }

  Connections {
    target: root.store
    function onParsedChanged() { if (root.store.parsed && root.waitingParse) { root.waitingParse = false; root.go("review") } }
    function onAgentChanged() { if (root.store.agent !== null && root.step === "join") { root.store.clearThere(); root.step = "list" } }
    function onFormErrorChanged() { if (root.store.formError) root.waitingParse = false }
    function onAddedIdChanged() { if (root.store.addedId !== "") { root.store.clearForm(); root.editId = ""; root.go("list") } }
    function onSetupChanged() {
      if (root.step !== "remove" || !root.chosen) return
      for (var i = 0; i < root.agents.length; i++) if (root.agents[i].kind === root.chosen.kind) return
      root.go("list")
    }
  }

  Process { id: menu; command: ["omarchy-menu", "summon", "install.ai.cli"] }
  // The command is picked here by kind, never taken from a driver's answer.
  readonly property var installers: ({
    claude: "omarchy-install-ai-cli claude",
    opencode: "omarchy-install-ai-cli opencode",
    pi: "omarchy-pkg-add-curated pi-coding-agent"
  })
  readonly property var signIns: ({
    claude: ["claude", "auth", "login"],
    opencode: ["opencode", "auth", "login"],
    pi: ["pi"]
  })
  Process { id: installer }
  function install(kind) {
    if (installers[kind]) {
      installer.command = ["omarchy-launch-floating-terminal-with-presentation", installers[kind]]
      installer.running = true
    } else menu.running = true
    leave()
  }
  Process { id: howto; command: ["xdg-open", Qt.resolvedUrl("../docs/own-agent.md").toString().replace("file://", "")] }
  Process { id: signin; command: root.chosen ? ["omarchy-launch-tui"].concat(root.signIns[root.chosen.kind] || ["true"]) : ["true"] }
  Process {
    id: picker
    command: ["omarchy-file-select", "--directory", "--title", strings.t("folder.title")]
    stdout: SplitParser {
      splitMarker: "\n"
      onRead: function(line) { if (line !== "") root.folderChosen(line) }
    }
  }

  component T: Text {
    width: parent ? parent.width : implicitWidth
    wrapMode: Text.Wrap
    textFormat: Text.PlainText
    color: root.fg
    font.family: root.fontFamily
    font.pixelSize: tone.px(Style.font.body)
  }
  // A button that Tab reaches and Enter or Space presses.
  component Btn: Rectangle {
    id: btn
    property string label
    property bool live: true
    signal clicked()
    width: lt.implicitWidth + Style.space(24)
    height: Style.space(28)
    opacity: live ? 1 : 0.5
    color: Qt.alpha(root.fg, live && ba.containsMouse ? 0.14 : 0)
    border.width: activeFocus ? 2 : 1
    border.color: activeFocus ? Commons.Color.accent : Qt.alpha(root.fg, 0.45)
    activeFocusOnTab: live
    Text {
      id: lt
      anchors.centerIn: parent
      textFormat: Text.PlainText
      text: btn.label
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.bodySmall)
    }
    MouseArea { id: ba; anchors.fill: parent; hoverEnabled: true; enabled: btn.live; onClicked: btn.clicked() }
    Keys.onPressed: function(event) {
      if (!btn.live) return
      if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
        btn.clicked(); event.accepted = true
      }
    }
    onActiveFocusChanged: if (activeFocus) root.reveal(btn)
  }
  // A text box for one line (name) or a wrapped command.
  component Field: Rectangle {
    id: fld
    property alias text: input.text
    property bool wrap: false
    property alias input: input
    signal accepted()
    width: parent ? parent.width : implicitWidth
    height: input.contentHeight + Style.space(20)
    color: "transparent"
    border.width: input.activeFocus ? 2 : 1
    border.color: input.activeFocus ? Commons.Color.accent : Qt.alpha(root.fg, 0.4)
    TextEdit {
      id: input
      x: Style.space(10)
      y: Style.space(10)
      width: parent.width - Style.space(20)
      wrapMode: fld.wrap ? TextEdit.WrapAnywhere : TextEdit.NoWrap
      clip: !fld.wrap
      color: root.fg
      selectionColor: Commons.Color.accent
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.body)
      activeFocusOnTab: true
      textFormat: TextEdit.PlainText
      Keys.priority: Keys.BeforeItem
      Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) { fld.accepted(); event.accepted = true }
        else if (event.key === Qt.Key_Tab) { input.nextItemInFocusChain(true).forceActiveFocus(Qt.TabFocusReason); event.accepted = true }
        else if (event.key === Qt.Key_Backtab) { input.nextItemInFocusChain(false).forceActiveFocus(Qt.BacktabFocusReason); event.accepted = true }
      }
      onActiveFocusChanged: if (activeFocus) root.reveal(fld)
    }
  }

  function reveal(item) {
    var y = item.mapToItem(col, 0, 0).y
    if (y < flick.contentY) flick.contentY = Math.max(0, y - Style.space(8))
    else if (y + item.height > flick.contentY + flick.height) flick.contentY = Math.min(Math.max(0, flick.contentHeight - flick.height), y + item.height - flick.height + Style.space(8))
  }

  // What a row says under its name.
  function rowNote(a) {
    if (a.source === "script") return strings.t("setup.script")
    if (a.source === "acp") return a.installed === false ? strings.t("any.missing").arg(a.label).arg(a.program || (a.command ? a.command[0] : "")) : (["asked", "acts", "unknown", "checking"].indexOf(a.level) >= 0 ? strings.t("setup.note." + a.level) : strings.t("setup.notTested"))
    if (a.kind === "codex" && a.unbuilt) return strings.t("setup.codex")
    if (a.source === "suggested" && a.command) return strings.t("setup.notTested")
    if (missing(a)) return strings.t("setup.missing")
    if (a.unbuilt) return a.note || strings.t("setup.unsupported.row")
    if (a.supported === false) return a.note || ""
    if (a.signed_in === false) return strings.t("setup.notsigned").arg(a.label) + (a.kind === "pi" ? " " + strings.t("setup.signin.pi") : "")
    return a.version ? a.version : ""
  }

  Flickable {
    id: flick
    objectName: "setupFlick"
    anchors.fill: parent
    contentHeight: col.height
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    Column {
      id: col
      width: parent.width
      spacing: Style.space(12)

      // ---- the list
      T {
        visible: root.step === "list" && !root.store.setup
        text: strings.t("setup.checking")
        color: tone.dim
      }
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "list" && !!root.store.setup

        T {
          visible: !!root.store.setup && !!root.store.setup.added_problem
          text: root.store.setup && root.store.setup.added_problem ? root.store.setup.added_problem.text : ""
          color: tone.warn
        }
        T {
          visible: root.usable.length === 0
          text: strings.t("setup.none.title"); font.bold: true; font.pixelSize: tone.px(Style.font.subtitle)
        }
        T {
          visible: root.usable.length === 0
          text: strings.t("setup.none.body").arg(root.supportedText); color: tone.dim
        }
        T {
          visible: root.usable.length > 0
          text: strings.t("setup.pick"); font.bold: true; font.pixelSize: tone.px(Style.font.subtitle)
        }
        Repeater {
          model: root.agents
          delegate: Rectangle {
            id: ar
            required property var modelData
            readonly property bool added: modelData.source === "acp"
            readonly property bool script: modelData.source === "script"
            readonly property bool suggested: modelData.source === "suggested"
            readonly property bool signedOut: modelData.signed_in === false
            readonly property bool absent: root.missing(modelData)
            readonly property bool plain: !added && !script && !suggested
            readonly property string note: root.rowNote(modelData)
            width: col.width
            height: info.height + Style.space(20)
            color: Qt.alpha(root.fg, 0.06)
            border.width: 1
            border.color: Qt.alpha(root.fg, 0.2)
            Column {
              id: info
              x: Style.space(12)
              y: Style.space(10)
              width: parent.width - Style.space(24)
              spacing: Style.space(6)
              T { text: ar.modelData.label; font.bold: true; wrapMode: Text.WrapAnywhere }
              T {
                visible: text !== ""
                color: tone.dim
                font.pixelSize: tone.px(Style.font.bodySmall)
                text: ar.note
              }
              T {
                visible: ar.script
                color: tone.dim
                font.pixelSize: tone.px(Style.font.bodySmall)
                wrapMode: Text.WrapAnywhere
                text: strings.t("setup.scriptWhere").arg(ar.modelData.kind)
              }
              T {
                visible: (ar.added || ar.suggested) && !!ar.modelData.command
                color: tone.dim
                font.pixelSize: tone.px(Style.font.bodySmall)
                elide: Text.ElideMiddle
                wrapMode: Text.NoWrap
                text: root.joinCommand(ar.modelData.command)
              }
              Flow {
                width: parent.width
                spacing: Style.space(8)
                Btn {
                  objectName: "attachRow"
                  visible: ar.plain ? (!ar.modelData.unbuilt && !ar.absent && ar.modelData.supported !== false && !ar.signedOut)
                    : (ar.added && ar.modelData.installed !== false) || ar.script
                  label: strings.t("setup.attach")
                  onClicked: root.choose(ar.modelData.kind)
                }
                Btn {
                  objectName: "installRow"
                  visible: ar.absent
                  label: strings.t("setup.install")
                  onClicked: root.install(ar.modelData.kind)
                }
                Btn {
                  objectName: "addRow"
                  visible: ar.suggested && !!ar.modelData.command
                  label: strings.t("setup.add")
                  onClicked: root.openForm(ar.modelData)
                }
                Btn {
                  visible: ar.suggested && ar.modelData.how === "own-agent"
                  label: strings.t("setup.how")
                  onClicked: howto.running = true
                }
                Btn {
                  objectName: "editRow"
                  visible: ar.added
                  label: strings.t("setup.edit")
                  onClicked: root.openForm(ar.modelData)
                }
                Btn {
                  objectName: "retryRow"
                  visible: ar.added && (ar.modelData.level === "unknown" || ar.modelData.level === "added")
                  label: strings.t("label.retry")
                  onClicked: root.store.checkAgent(ar.modelData.kind)
                }
                Btn {
                  objectName: "removeRow"
                  visible: ar.added
                  label: strings.t("setup.remove")
                  onClicked: root.askRemove(ar.modelData)
                }
                Btn {
                  visible: ar.plain && !ar.modelData.unbuilt && !ar.absent && ar.signedOut && !!ar.modelData.sign_in && !!root.signIns[ar.modelData.kind]
                  label: strings.t("setup.signin")
                  onClicked: { root.chosen = ar.modelData; signin.running = true; root.leave() }
                }
                Btn {
                  visible: ar.plain && !ar.modelData.unbuilt && !ar.absent && (ar.signedOut || ar.modelData.supported === false)
                  label: strings.t("setup.recheck")
                  onClicked: root.store.check()
                }
              }
            }
          }
        }
        T {
          visible: root.store.error !== "" && root.step === "list"
          text: root.store.error
          color: tone.warn
        }
        Flow {
          width: parent.width
          spacing: Style.space(8)
          Btn { objectName: "addAnother"; label: strings.t("setup.addOne"); onClicked: root.openForm(null) }
          Btn { visible: root.usable.length === 0; label: strings.t("setup.choose"); onClicked: menu.running = true }
          Btn { objectName: "recheckList"; label: strings.t("setup.recheck"); onClicked: root.store.check() }
          Btn { objectName: "joinOpen"; label: strings.t("join.open"); onClicked: root.openJoin() }
        }
        Item {
          width: parent.width
          height: more.implicitHeight + Style.space(8)
          T {
            id: more
            y: Style.space(8)
            text: strings.t("setup.more")
            color: tone.dim
            font.pixelSize: tone.px(Style.font.bodySmall)
            MouseArea { anchors.fill: parent; onClicked: menu.running = true }
          }
        }
      }

      // ---- before attaching a tested agent
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "note"
        T { text: root.chosen ? strings.t("note.title").arg(root.chosen.label) : ""; font.bold: true; font.pixelSize: tone.px(Style.font.subtitle) }
        T { text: strings.t("note.base") }
        T { text: root.chosen && root.chosen.asks_note ? root.chosen.asks_note : ""; visible: text !== ""; color: tone.dim }
        T { text: root.chosen && root.chosen.kind in { claude: 1, opencode: 1, pi: 1, codex: 1 } ? strings.t("note.kind." + root.chosen.kind) : "" ; visible: text !== "" }
        T { text: strings.t("note.hooks") }
        Row {
          spacing: Style.space(8)
          Btn { id: continueBtn; objectName: "continueButton"; label: strings.t("note.continue"); onClicked: root.go(root.profiles.length > 0 ? "who" : "folder") }
          Btn { label: strings.t("setup.back"); onClicked: root.back() }
        }
      }

      // ---- which of the user's own set-ups of this agent
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "who"
        T { text: root.chosen && root.chosen.kind === "claude" ? strings.t("who.title.claude") : root.chosen ? strings.t("who.title").arg(root.chosen.label) : ""; font.bold: true; font.pixelSize: tone.px(Style.font.subtitle) }
        T { text: strings.t("who.body"); color: tone.dim }
        // Many agents scroll inside the list, so Continue stays in sight; the half row says there is more.
        Rectangle {
          width: parent.width
          height: whoList.height
          color: "transparent"
          Flickable {
            id: whoList
            objectName: "whoList"
            width: parent.width
            height: Math.min(whoCol.height, Math.max(Style.space(100), flick.height - Style.space(150)))
            contentHeight: whoCol.height
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            function reveal(item) {
              if (item.y < contentY) contentY = item.y
              else if (item.y + item.height > contentY + height) contentY = item.y + item.height - height
              root.reveal(whoList)
            }
            Column {
              id: whoCol
              width: parent.width
              spacing: Style.space(4)
              Repeater {
                model: root.step === "who" ? root.profiles : []
                delegate: Rectangle {
                  id: pf
                  required property var modelData
                  readonly property bool on: root.profile === modelData.id
                  objectName: "profile-" + modelData.id
                  signal clicked()
                  onClicked: root.profile = modelData.id
                  width: parent.width
                  height: pfName.implicitHeight + Style.space(14)
                  color: Qt.alpha(root.fg, on ? 0.14 : pfa.containsMouse ? 0.08 : 0)
                  border.width: activeFocus ? 2 : 1
                  border.color: activeFocus ? Commons.Color.accent : Qt.alpha(root.fg, on ? 0.6 : 0.2)
                  activeFocusOnTab: true
                  onActiveFocusChanged: if (activeFocus) whoList.reveal(pf)
                  Accessible.role: Accessible.RadioButton
                  Accessible.name: pfName.text + (pfUsual.visible ? ", " + pfUsual.text : "")
                  Accessible.checked: on
                  Rectangle {
                    id: dot
                    x: Style.space(10)
                    anchors.verticalCenter: parent.verticalCenter
                    width: Style.space(12); height: width; radius: width / 2
                    color: "transparent"
                    border.width: 1
                    border.color: Qt.alpha(root.fg, 0.7)
                    Rectangle { anchors.centerIn: parent; width: parent.width - Style.space(6); height: width; radius: width / 2; color: root.fg; visible: pf.on }
                  }
                  T {
                    id: pfName
                    x: Style.space(32)
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - x - Style.space(10) - (pfUsual.visible ? pfUsual.implicitWidth + Style.space(10) : 0)
                    text: root.profileLabel(pf.modelData)
                    wrapMode: Text.NoWrap
                    elide: Text.ElideRight
                  }
                  T {
                    id: pfUsual
                    visible: pf.modelData.usual
                    width: implicitWidth
                    anchors.right: parent.right
                    anchors.rightMargin: Style.space(10)
                    anchors.verticalCenter: parent.verticalCenter
                    text: strings.t("who.usual")
                    wrapMode: Text.NoWrap
                    color: tone.dim
                    font.pixelSize: tone.px(Style.font.bodySmall)
                  }
                  MouseArea { id: pfa; anchors.fill: parent; hoverEnabled: true; onClicked: pf.clicked() }
                  Keys.onPressed: function(event) {
                    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) { pf.clicked(); event.accepted = true }
                  }
                }
              }
            }
          }
          Rectangle {       // where you are in a list that scrolls
            visible: whoList.contentHeight > whoList.height
            anchors.right: parent.right
            width: Style.space(3)
            height: whoList.height * whoList.height / Math.max(1, whoList.contentHeight)
            y: whoList.contentY * whoList.height / Math.max(1, whoList.contentHeight)
            color: Qt.alpha(root.fg, 0.5)
          }
        }
        Row {
          spacing: Style.space(8)
          Btn { id: whoBtn; objectName: "whoContinue"; label: strings.t("note.continue"); onClicked: root.go("folder") }
          Btn { label: strings.t("setup.back"); onClicked: root.back() }
        }
      }

      // ---- before attaching an agent that isn't tested
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "warn"
        T { text: root.chosen ? strings.t("warn.title").arg(root.chosen.label) : ""; font.bold: true; font.pixelSize: tone.px(Style.font.subtitle); wrapMode: Text.WrapAnywhere }
        T { text: strings.t("warn.may") }
        T { text: strings.t("warn.ask") }
        T { text: strings.t("warn.you") }
        Row {
          spacing: Style.space(8)
          // Back is last on every screen. Here it has the focus, so Enter goes back and agreeing takes a Tab and a deliberate press.
          Btn { id: warnGo; objectName: "warnContinue"; label: strings.t("warn.continue"); onClicked: root.go("folder") }
          Btn { id: warnBack; objectName: "warnBack"; label: strings.t("setup.back"); onClicked: root.back() }
        }
      }

      // ---- folder
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "folder"
        T { text: strings.t("folder.title"); font.bold: true; font.pixelSize: tone.px(Style.font.subtitle) }
        T { text: root.chosen ? strings.t("folder.body").arg(root.chosen.label) : ""; color: tone.dim; wrapMode: Text.WrapAnywhere }
        Row {
          spacing: Style.space(8)
          Btn { id: folderBtn; label: strings.t("folder.choose"); onClicked: picker.running = true }
          Btn { label: strings.t("setup.back"); onClicked: root.back() }
        }
      }

      // ---- trust
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "trust"
        T { text: strings.t("trust.title"); font.bold: true; font.pixelSize: tone.px(Style.font.subtitle) }
        T { text: root.folder; wrapMode: Text.WrapAnywhere; color: tone.dim }
        T {
          visible: !!root.scanned && root.scanned.broad
          text: root.untestedChosen ? strings.t("trust.broad.added") : strings.t("trust.broad")
          color: tone.warn
        }
        T { visible: !root.scanned; text: strings.t("setup.checking"); color: tone.dim }
        // A tested agent: we know what it loads. Another: we don't, so never "nothing was found".
        T { visible: root.untestedChosen; text: root.chosen ? strings.t("trust.unknown").arg(root.chosen.label) : "" }
        T { visible: root.untestedChosen && !!root.scanned && root.scanned.findings.length > 0; text: strings.t("trust.inFolder") }
        T { visible: !root.untestedChosen && !!root.scanned && root.scanned.findings.length === 0; text: strings.t("trust.none").arg(root.chosen ? root.chosen.label : ""); color: tone.dim }
        T { visible: !!root.scanned && !!root.scanned.runs; text: strings.t("trust.runs"); color: tone.warn; font.bold: true }
        T { visible: !!root.scanned && !root.scanned.runs && !!root.scanned.may_run; text: strings.t("trust.mayRun"); color: tone.warn }
        T { visible: !root.untestedChosen && root.sure.length > 0; text: strings.t("trust.found").arg(root.chosen ? root.chosen.label : "") }
        Repeater {
          model: root.sure
          delegate: T {
            required property var modelData
            wrapMode: Text.WrapAnywhere
            text: strings.t("find." + modelData.what) + ": " + modelData.where
            color: tone.dim
          }
        }
        T { visible: !root.untestedChosen && root.unsure.length > 0; text: strings.t("trust.maybe").arg(root.chosen ? root.chosen.label : "") }
        Repeater {
          model: root.unsure
          delegate: T {
            required property var modelData
            wrapMode: Text.WrapAnywhere
            text: strings.t("find." + modelData.what) + ": " + modelData.where
            color: tone.dim
          }
        }
        T { visible: root.store.error !== ""; text: root.store.error; color: tone.warn }
        Row {
          spacing: Style.space(8)
          Btn {
            id: trustBtn
            objectName: "trustButton"
            visible: !!root.scanned
            label: strings.t("trust.go")
            onClicked: root.store.attach(root.chosen.kind, root.attachName, root.folder, root.untestedChosen, root.profile)
          }
          Btn { id: trustBack; label: strings.t("setup.back"); onClicked: root.back() }
        }
      }

      // ---- add or edit: name and command
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "form"
        T {
          text: root.editId !== "" ? strings.t("form.edit").arg(root.chosen ? root.chosen.label : "") : strings.t("form.add")
          font.bold: true; font.pixelSize: tone.px(Style.font.subtitle); wrapMode: Text.WrapAnywhere
        }
        T { text: strings.t("form.name"); color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall) }
        Field {
          id: nameIn
          text: root.formName
          input.onTextChanged: root.formName = input.text
          onAccepted: cmdIn.input.forceActiveFocus()
        }
        T { text: strings.t("form.command"); color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall) }
        Field {
          id: cmdIn
          wrap: true
          text: root.formCommand
          input.onTextChanged: root.formCommand = input.text
          onAccepted: root.next()
        }
        T { text: strings.t("form.hint"); color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall) }
        T { visible: root.formNote !== ""; text: root.formNote; color: tone.warn }
        T { visible: !!root.store.formError; text: root.store.formError ? root.store.formError.text : ""; color: tone.warn }
        Row {
          spacing: Style.space(8)
          Btn { objectName: "formNext"; label: strings.t("form.next"); onClicked: root.next() }
          Btn { label: strings.t("setup.back"); onClicked: root.back() }
        }
      }

      // ---- what will run
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "review"
        T { text: strings.t("review.title"); font.bold: true; font.pixelSize: tone.px(Style.font.subtitle) }
        T { text: root.formName; font.bold: true; wrapMode: Text.WrapAnywhere }
        Repeater {
          model: root.store.parsed ? root.store.parsed.parts : []
          delegate: Rectangle {
            id: pr
            required property var modelData
            required property int index
            width: col.width
            height: pcol.height + Style.space(14)
            color: Qt.alpha(root.fg, 0.06)
            border.width: 1
            border.color: Qt.alpha(root.fg, 0.2)
            Column {
              id: pcol
              x: Style.space(10)
              y: Style.space(7)
              width: parent.width - Style.space(20)
              T {
                text: pr.index === 0 ? strings.t("review.program") : strings.t("review.arg").arg(pr.index)
                color: tone.dim; font.pixelSize: tone.px(Style.font.caption)
              }
              T { text: pr.index === 0 && root.store.parsed ? root.store.parsed.program : pr.modelData; wrapMode: Text.WrapAnywhere }
            }
          }
        }
        T {
          visible: !!root.store.parsed && root.store.parsed.parts.some(function(p) { return p.indexOf("$") >= 0 || p.indexOf("*") >= 0 })
          text: strings.t("review.literal"); color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall)
        }
        T { text: root.store.checking ? strings.t("review.checking") : strings.t("review.once"); color: root.store.checking ? root.fg : tone.dim }
        T {
          visible: !!root.store.formError
          text: root.store.formError ? root.store.formError.text : ""
          color: tone.warn
        }
        Row {
          spacing: Style.space(8)
          Btn {
            id: reviewGo
            objectName: "reviewGo"
            live: !root.store.checking
            label: strings.t("review.go")
            onClicked: root.store.addAgent(root.editId, root.formName, root.formCommand)
          }
          Btn { live: !root.store.checking; label: strings.t("setup.back"); onClicked: root.back() }
        }
      }

      // ---- another computer: pick it, see the agents attached there, join one
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "join"
        T { text: strings.t("join.title"); font.bold: true; font.pixelSize: tone.px(Style.font.subtitle) }
        T { text: strings.t("join.body"); color: tone.dim }
        T { text: strings.t("join.pick"); font.bold: true }
        T {
          visible: !root.store.machines || root.store.machines.devices.length === 0
          text: strings.t("join.noList"); color: tone.dim
        }
        Flow {
          width: parent.width
          spacing: Style.space(8)
          Repeater {
            model: root.store.machines ? root.store.machines.devices.filter(function(d) { return d.online }) : []
            delegate: Btn {
              required property var modelData
              objectName: "joinDevice"
              label: modelData.name
              onClicked: root.lookAt(root.deviceHost(modelData), modelData.name)
            }
          }
        }
        T { text: strings.t("join.type") }
        Field { id: hostIn; objectName: "hostField"; onAccepted: root.lookAt(text, "") }
        T { visible: root.store.looking; text: strings.t("join.looking").arg(root.joinMachine); color: tone.dim }
        T {
          objectName: "joinNote"
          visible: !!root.store.there && root.store.there.text !== ""
          text: root.store.there ? root.store.there.text : ""
          color: tone.warn
        }
        T { visible: root.store.error !== "" && !root.store.looking; text: root.store.error; color: tone.warn }
        T {
          visible: !!root.store.there && root.store.there.agents.length > 0
          text: root.store.there ? strings.t("join.agents").arg(root.store.there.machine) : ""
          font.bold: true
        }
        Repeater {
          model: root.store.there ? root.store.there.agents : []
          delegate: Rectangle {
            id: jr
            required property var modelData
            objectName: "joinRow"
            width: col.width
            height: jc.height + Style.space(20)
            color: Qt.alpha(root.fg, 0.06)
            border.width: 1
            border.color: Qt.alpha(root.fg, 0.2)
            Column {
              id: jc
              x: Style.space(12); y: Style.space(10)
              width: parent.width - Style.space(24)
              spacing: Style.space(6)
              T { text: jr.modelData.name; font.bold: true; wrapMode: Text.WrapAnywhere }
              T {
                color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall)
                text: jr.modelData.level === "tested" ? strings.t("join.says").arg(root.store.there.machine) : strings.t("setup.notTested") + " " + strings.t("join.on").arg(root.store.there.machine)
              }
              Btn {
                objectName: "joinGo"
                label: strings.t("join.join")
                onClicked: root.store.join(root.joinHost, root.joinMachine, jr.modelData.kind)
              }
            }
          }
        }
        Row {
          spacing: Style.space(8)
          Btn { objectName: "joinLook"; label: strings.t("join.look"); live: !root.store.looking; onClicked: root.lookAt(hostIn.text, "") }
          Btn { label: strings.t("join.back"); onClicked: root.back() }
        }
      }

      // ---- remove: asks once
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.step === "remove"
        T { text: root.chosen ? strings.t("remove.title").arg(root.chosen.label) : ""; font.bold: true; font.pixelSize: tone.px(Style.font.subtitle); wrapMode: Text.WrapAnywhere }
        T { text: strings.t("remove.body") }
        T { visible: !!root.store.formError; text: root.store.formError ? root.store.formError.text : ""; color: tone.warn }
        Row {
          spacing: Style.space(8)
          Btn { objectName: "removeGo"; label: strings.t("remove.go"); onClicked: root.store.removeAgent(root.chosen.kind) }
          Btn { id: removeBack; label: strings.t("setup.back"); onClicked: root.back() }
        }
      }
    }
  }
}
