import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import ".."

// Files in this conversation, files waiting to go out, and a way to send a new
// one. File and device names come from other machines and agents: they are only
// shown as plain text. A send, an open or a fetch starts from a click or key press here, never
// from anything an agent says.
Item {
  id: root
  required property var store
  property string fontFamily: Style.font.family

  // ---- section interface
  readonly property string title: strings.t("files.title")
  readonly property string icon: "\u{F0214}"
  readonly property int badge: waitingCount
  readonly property bool available: true
  function focusFirst() {}
  function handleKey(event) { return false }

  Tone { id: tone }
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("../i18n") }
  readonly property color fg: Commons.Color.popups.text

  readonly property var m: store.machines
  readonly property string tsState: m ? m.state : ""
  readonly property var devices: tsState === "running" && m ? m.devices : []
  readonly property bool attached: store.agent !== null

  // Devices are read (every 15 s) only while this section shows. Nothing runs while it is hidden.
  readonly property bool showing: visible && !!store && store.panelOpen
  function sync() { if (!store) return; store.filesOpen = showing; if (showing) store.refreshMachines() }
  onShowingChanged: sync()
  Component.onCompleted: { sync(); rebuild() }

  // ---- files in this conversation, newest first, grouped by day
  property var rows: []
  function rebuild() {
    var out = []
    var t = store.thread
    for (var i = 0; i < t.count; i++) {
      var r = t.get(i)
      if (r.filesJson === "") continue
      var fl = JSON.parse(r.filesJson)
      for (var j = 0; j < fl.length; j++)
        out.push({ mid: r.eid, f: fl[j], who: r.who, at: r.at, order: i * 100 + j })
    }
    out.sort(function(a, b) { return b.order - a.order })
    var last = "", res = []
    for (var k = 0; k < out.length; k++) {
      var d = out[k].at > 0 ? dayLabel(out[k].at) : ""
      if (d !== last) { res.push({ head: d }); last = d }
      res.push(out[k])
    }
    rows = res
  }
  function dayLabel(sec) {
    var d = new Date(sec * 1000), n = new Date()
    var a = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
    var b = new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime()
    var days = Math.round((b - a) / 86400000)
    if (days === 0) return strings.t("files.today")
    if (days === 1) return strings.t("files.yesterday")
    return d.toLocaleDateString(Qt.locale(), Locale.ShortFormat)
  }
  function clock(sec) { return sec > 0 ? new Date(sec * 1000).toLocaleTimeString(Qt.locale(), Locale.ShortFormat) : "" }
  Connections {
    target: root.store.thread
    function onCountChanged() { root.rebuild() }
    function onDataChanged() { root.rebuild() }
    function onModelReset() { root.rebuild() }
  }

  // ---- waiting: messages with files held for the other computer, and sends held for a device
  readonly property var held: store.held.items
  readonly property var queued: store.outbox.filter(function(o) { return o.files && o.files.length > 0 })
  readonly property int waitingCount: held.filter(function(h) { return h.state !== "not_sent" }).length + queued.filter(function(o) { return o.state !== "failed" }).length

  function size(n) {
    if (n >= 1073741824) return (n / 1073741824).toFixed(1) + " GB"
    if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB"
    if (n >= 1024) return Math.round(n / 1024) + " KB"
    return n + " B"
  }
  function who(r) {
    if (r.who === "user") return strings.t("files.fromYou")
    return strings.t("files.fromAgent").arg(store.agentName || strings.t("files.theAgent"))
  }

  // ---- picking a file to send
  readonly property alias choosing: picker.running
  property string target: ""      // "agent" or a device id
  Picker {
    id: picker
    title: strings.t("files.pickTitle")
    onPicked: function(paths) {
      if (root.target === "") return
      if (root.target !== "agent") {
        paths.forEach(function(p) { root.store.sendFile(p, root.target, "files") })
        return
      }
      for (var i = 0; i < paths.length; i += 8) {      // one message carries at most 8 (openfile.MAX_FILES)
        var some = paths.slice(i, i + 8)
        root.store.send(strings.t(some.length > 1 ? "files.notes" : "files.note").arg(some.map(function(p) { return p.split("/").pop() }).join(", ")), some)
      }
    }
  }
  function pick(t) { target = t; picker.running = true }
  Process { id: opener; command: ["omarchy-shell", "-q", "shell", "summon", "omarchy.tailscale"] }

  component T: Text {
    width: parent ? parent.width : implicitWidth
    wrapMode: Text.Wrap
    textFormat: Text.PlainText
    color: root.fg
    font.family: root.fontFamily
    font.pixelSize: tone.px(Style.font.body)
  }
  component Btn: Rectangle {
    id: btn
    property string label
    property bool enabled2: true
    signal clicked()
    width: lt.implicitWidth + Style.space(24)
    height: Style.space(28)
    opacity: enabled2 ? 1 : 0.4
    color: Qt.alpha(root.fg, enabled2 && ba.containsMouse ? 0.14 : 0)
    border.width: 1
    border.color: Qt.alpha(root.fg, 0.45)
    Text {
      id: lt
      anchors.centerIn: parent
      textFormat: Text.PlainText
      text: btn.label
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.bodySmall)
    }
    Tap { id: ba; label: btn.label; live: btn.enabled2; onGo: btn.clicked() }
  }

  Flickable {
    anchors.fill: parent
    contentHeight: col.height
    clip: true
    boundsBehavior: Flickable.StopAtBounds

    Column {
      id: col
      width: parent.width
      spacing: Style.space(10)

      // ---- send new files. First, so a long list of files never pushes it out of sight.
      T { text: strings.t("files.sendNew"); font.bold: true }
      Flow {
        width: parent.width
        spacing: Style.space(8)
        readonly property real cell: Math.floor((width - spacing) / 2) - 1
        Rectangle {
          objectName: "sendToAgent"
          visible: root.attached
          width: parent.cell; height: Style.space(56)
          color: Qt.alpha(root.fg, agentArea.containsMouse ? 0.12 : 0.05)
          border.width: 1
          border.color: Qt.alpha(root.fg, 0.35)
          Column {
            anchors.centerIn: parent
            width: parent.width - Style.space(12)
            T { text: root.store.agentName; font.bold: true; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; wrapMode: Text.NoWrap }
            T {
              horizontalAlignment: Text.AlignHCenter
              color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall)
              text: strings.t(root.store.linkUp ? "files.readsNow" : "files.willWait")
            }
          }
          Tap { id: agentArea; label: root.store.agentName; onGo: root.pick("agent") }
        }
        Repeater {
          model: root.devices
          delegate: Rectangle {
            id: dv
            required property var modelData
            objectName: "sendToDevice"
            width: parent.cell; height: Style.space(56)
            opacity: modelData.can_send || !modelData.online ? 1 : 0.5
            color: Qt.alpha(root.fg, dvArea.containsMouse ? 0.12 : 0.05)
            border.width: 1
            border.color: Qt.alpha(root.fg, 0.35)
            Column {
              anchors.centerIn: parent
              width: parent.width - Style.space(12)
              T { text: dv.modelData.name; font.bold: true; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; wrapMode: Text.NoWrap }
              T {
                horizontalAlignment: Text.AlignHCenter
                color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall)
                elide: Text.ElideRight; wrapMode: Text.NoWrap
                text: dv.modelData.online ? (dv.modelData.can_send ? strings.t("mach.online") : strings.t("files.notAllowed"))
                    : strings.t("files.offlineWait")
              }
            }
            Tap { id: dvArea; label: dv.modelData.name; live: dv.modelData.can_send || !dv.modelData.online
              onGo: root.pick(dv.modelData.id) }
          }
        }
      }
      // Tailscale is the only way to reach a device. The agent's own computer needs none of it.
      T { visible: root.tsState === "not_installed"; text: strings.t("files.tsMissing"); color: tone.dim }
      T { visible: root.tsState === "unknown"; text: strings.t("mach.unknown"); color: tone.dim }
      Column {
        width: parent.width
        spacing: Style.space(8)
        visible: root.tsState === "stopped" || root.tsState === "signed_out"
        T { visible: root.tsState === "stopped"; text: strings.t("mach.stopped"); color: tone.dim }      // signed out: the button says it
        Btn { label: strings.t(root.tsState === "stopped" ? "mach.open" : "mach.signedout"); onClicked: opener.running = true }
      }
      T {
        visible: root.tsState === "running" && root.devices.length === 0
        text: strings.t("mach.empty"); color: tone.dim
      }
      T { text: strings.t("mach.footer"); color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall) }

      // ---- waiting to go out
      T { visible: root.waitingCount > 0 || root.held.length > 0; text: strings.t("files.waiting"); font.bold: true }
      T {
        visible: root.store.held.total > 0
        text: strings.t("files.heldTotal").arg(root.size(root.store.held.total)).arg(root.size(root.store.held.cap))
        color: tone.dim
        font.pixelSize: tone.px(Style.font.bodySmall)
      }
      Repeater {
        model: root.queued
        delegate: Rectangle {
          id: qr
          required property var modelData
          objectName: "queuedRow"
          width: col.width
          height: qc.height + Style.space(20)
          color: Qt.alpha(root.fg, 0.05)
          border.width: 1
          border.color: Qt.alpha(root.fg, 0.2)
          Column {
            id: qc
            x: Style.space(10); y: Style.space(10)
            width: parent.width - Style.space(20) - qb.width - Style.space(8)
            spacing: Style.space(2)
            Repeater {
              model: qr.modelData.files
              delegate: T { required property var modelData; text: modelData.name + "  " + root.size(modelData.size); elide: Text.ElideMiddle; wrapMode: Text.WrapAnywhere; font.bold: true }
            }
            T {
              font.pixelSize: tone.px(Style.font.bodySmall)
              color: qr.modelData.state === "failed" ? tone.warn : tone.dim
              text: qr.modelData.state === "failed" ? qr.modelData.reason
                  : qr.modelData.note === "old" ? strings.t("xfer.old").arg(root.store.machineName)
                  : qr.modelData.uploading ? strings.t("files.sending")
                  : strings.t("files.toAgent").arg(root.store.agentName)
            }
          }
          Btn {
            id: qb
            objectName: "cancelQueued"
            anchors.right: parent.right; anchors.rightMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            visible: qr.modelData.state !== "sending" || qr.modelData.uploading
            label: strings.t(qr.modelData.state === "failed" ? "files.remove" : "files.cancel")
            onClicked: root.store.cancelOutbox(qr.modelData.id)
          }
        }
      }
      Repeater {
        model: root.held
        delegate: Rectangle {
          id: hr
          required property var modelData
          objectName: "heldRow"
          width: col.width
          height: hc.height + Style.space(20)
          color: Qt.alpha(root.fg, 0.05)
          border.width: 1
          border.color: Qt.alpha(root.fg, 0.2)
          Column {
            id: hc
            x: Style.space(10); y: Style.space(10)
            width: parent.width - Style.space(20) - hb.width - Style.space(8)
            spacing: Style.space(2)
            T { text: hr.modelData.name + "  " + root.size(hr.modelData.size); elide: Text.ElideMiddle; wrapMode: Text.WrapAnywhere; font.bold: true }
            T {
              color: hr.modelData.state === "not_sent" ? tone.warn : tone.dim
              font.pixelSize: tone.px(Style.font.bodySmall)
              text: hr.modelData.state === "sending" ? strings.t("files.sending")
                  : hr.modelData.state === "not_sent" ? strings.t("files.notSent").arg(hr.modelData.device)
                  : strings.t("files.heldFor").arg(hr.modelData.device)
            }
          }
          Btn {
            id: hb
            objectName: "cancelHeld"
            anchors.right: parent.right; anchors.rightMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            visible: hr.modelData.state !== "sending"
            label: strings.t(hr.modelData.state === "not_sent" ? "files.remove" : "files.cancel")
            onClicked: root.store.heldCancel(hr.modelData.id)
          }
        }
      }

      // ---- files in this conversation
      T {
        objectName: "filesEmpty"
        visible: root.rows.length === 0
        text: strings.t(root.attached ? "files.empty" : "files.noAgent")
        color: tone.dim
      }
      T {
        objectName: "filesEmptyJoin"
        visible: root.rows.length === 0
        text: strings.t("files.emptyJoin")
        color: tone.dim
      }
      Repeater {
        model: root.rows
        delegate: Item {
          id: fr
          required property var modelData
          readonly property bool isHead: modelData.head !== undefined
          readonly property var f: isHead ? ({}) : modelData.f
          readonly property var cp: isHead ? null : root.store.copyOf(modelData.mid, f.idx)
          objectName: isHead ? "dayHead" : "fileRow"
          width: col.width
          height: isHead ? headT.implicitHeight + Style.space(6) : Math.max(nameCol.height, Style.space(28)) + Style.space(14)
          T { id: headT; visible: fr.isHead; text: fr.isHead ? fr.modelData.head : ""; font.bold: true; y: Style.space(6) }
          Column {
            id: nameCol
            visible: !fr.isHead
            anchors.verticalCenter: parent.verticalCenter
            width: parent.width - btns.width - Style.space(10)
            T { text: fr.f.name || ""; elide: Text.ElideMiddle; wrapMode: Text.WrapAnywhere; font.bold: true }
            T {
              color: fr.cp && fr.cp.state === "failed" ? tone.warn : tone.dim
              font.pixelSize: tone.px(Style.font.bodySmall)
              text: fr.cp && fr.cp.state === "failed" ? strings.t("files.copyFailed").arg(fr.cp.reason)
                  : (fr.isHead ? "" : root.who(fr.modelData) + (root.clock(fr.modelData.at) !== "" ? "  " + root.clock(fr.modelData.at) : ""))
            }
          }
          Row {
            id: btns
            visible: !fr.isHead
            anchors.right: parent.right
            anchors.rightMargin: 2
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(6)
            Btn {
              objectName: "openFile"
              visible: !!fr.f.path
              label: strings.t(fr.f.how === "show" ? "chat.show" : "chat.open")
              onClicked: root.store.openFile(fr.f.path)
            }
            Btn {
              objectName: "sendFileTo"
              visible: !!fr.f.path && root.store.tailscaleOk
              label: strings.t("files.sendTo")
              onClicked: root.store.offerFile(fr.f.path, fr.f.name)
            }
            Btn {
              objectName: "getCopy"
              visible: fr.f.how === "copy"
              enabled2: !fr.cp || fr.cp.state !== "getting"
              label: fr.cp && fr.cp.state === "getting" ? strings.t("files.getting")
                   : fr.cp && fr.cp.state === "done" ? strings.t("files.saved") : strings.t("files.getCopy")
              onClicked: root.store.getCopy(fr.modelData.mid, fr.f.idx)
            }
          }
        }
      }
    }
  }
}
