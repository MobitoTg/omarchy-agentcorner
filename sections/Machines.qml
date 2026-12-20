import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import ".."

// This PC and the user's own devices, and sending a file to one of them with
// Taildrop. Chat never depends on this. Device and file names come from other
// machines and agents: they are only ever shown as plain text, and a send is
// only ever started by a click or key press here.
Item {
  id: root
  required property var store
  property string fontFamily: Style.font.family

  // ---- section interface
  readonly property string title: strings.t("mach.title")
  readonly property string icon: "\u{F0A89}"
  readonly property int badge: 0
  readonly property bool available: true
  function focusFirst() {}
  function handleKey(event) { return false }

  Tone { id: tone }
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("../i18n") }
  readonly property color fg: Commons.Color.popups.text

  readonly property var m: store.machines
  readonly property string tsState: m ? m.state : ""
  readonly property bool listing: tsState === "running" || tsState === "stopped" || tsState === "signed_out"

  // Poll only while this section is showing.
  readonly property bool showing: visible && !!store && store.panelOpen
  function sync() { if (!store) return; store.machinesOpen = showing; if (showing) store.refreshMachines() }
  onShowingChanged: sync()
  Component.onCompleted: sync()

  signal leave()   // a terminal is opening that needs the keyboard
  readonly property alias choosing: picker.running   // the file chooser is up
  property string target: ""   // device id waiting for a file from the chooser
  Picker {
    id: picker
    title: strings.t("files.pickTitle")
    onPicked: function(paths) { if (root.target !== "") paths.forEach(function(p) { root.store.sendFile(p, root.target, "machines") }) }
  }
  Process { id: installer; command: ["omarchy-launch-tui", "omarchy-install-service-tailscale"] }
  Process { id: opener; command: ["omarchy-shell", "-q", "shell", "summon", "omarchy.tailscale"] }

  function since(iso) {
    // Tailscale rounds LastSeen, sometimes to a time still ahead of now: only show a time that is clearly past.
    var d = new Date(iso)
    if (isNaN(d.getTime()) || d.getTime() > Date.now() - 15 * 60 * 1000) return ""
    return d.toLocaleString(Qt.locale(), Locale.ShortFormat)
  }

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

      // this machine
      Rectangle {
        width: parent.width
        height: thisCol.height + Style.space(20)
        color: Qt.alpha(root.fg, 0.05)
        border.width: 1
        border.color: Qt.alpha(root.fg, 0.2)
        Column {
          id: thisCol
          x: Style.space(10); y: Style.space(10)
          width: parent.width - Style.space(20)
          T { text: strings.t("mach.this"); font.bold: true }
          T { visible: !!root.m && !!root.m.self; text: root.m && root.m.self ? root.m.self.name : ""; color: tone.dim }
        }
      }

      // a file from a chat row, waiting for a device
      Rectangle {
        visible: root.store.sendPath !== ""
        width: parent.width
        height: offerRow.height + Style.space(20)
        color: Qt.alpha(root.fg, 0.1)
        border.width: 1
        border.color: Qt.alpha(root.fg, 0.4)
        Column {
          id: offerRow
          x: Style.space(10); y: Style.space(10)
          width: parent.width - Style.space(20)
          spacing: Style.space(8)
          T { text: strings.t("mach.offer").arg(root.store.sendName); font.bold: true }
          Btn { label: strings.t("mach.cancel"); onClicked: root.store.clearOffer() }
        }
      }

      // not installed
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.tsState === "not_installed"
        T { text: strings.t("mach.none.body"); color: tone.dim }
        T { text: strings.t("mach.none.hint") }
        Btn { label: strings.t("mach.install"); onClicked: { installer.running = true; root.leave() } }
      }
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.tsState === "unknown"
        T { text: strings.t("mach.unknown"); color: tone.dim }
        Btn { label: strings.t("mach.again"); onClicked: root.store.refreshMachines() }
      }
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.tsState === "stopped" || root.tsState === "signed_out"
        T { text: strings.t(root.tsState === "stopped" ? "mach.stopped" : "mach.signedout"); font.bold: true }
        Btn { label: strings.t(root.tsState === "stopped" ? "mach.open" : "mach.signedout"); onClicked: opener.running = true }
      }

      // no other devices
      Column {
        width: parent.width
        spacing: Style.space(10)
        visible: root.tsState === "running" && root.m.devices.length === 0
        T { text: strings.t("mach.empty"); color: tone.dim }
        Btn { label: strings.t("mach.again"); onClicked: root.store.refreshMachines() }
      }

      Repeater {
        model: root.listing && root.m ? root.m.devices : []
        delegate: Rectangle {
          id: dv
          required property var modelData
          objectName: "device"
          width: col.width
          height: dc.height + Style.space(20)
          color: Qt.alpha(root.fg, 0.05)
          border.width: 1
          border.color: Qt.alpha(root.fg, 0.2)
          Column {
            id: dc
            x: Style.space(10); y: Style.space(10)
            width: parent.width - Style.space(20)
            spacing: Style.space(4)
            T { text: dv.modelData.name; font.bold: true; elide: Text.ElideRight; wrapMode: Text.WrapAnywhere }
            T {
              color: tone.dim
              text: root.tsState !== "running" ? strings.t("mach.unreachable")
                  : dv.modelData.online ? strings.t("mach.online")
                  : (root.since(dv.modelData.since || "") ? strings.t("mach.offline.since").arg(root.since(dv.modelData.since)) : strings.t("mach.offline"))
            }
            T {
              visible: root.tsState === "running" && dv.modelData.online && !dv.modelData.can_send
              text: dv.modelData.reason || ""
              color: tone.dim
            }
            Row {
              spacing: Style.space(8)
              Btn {
                objectName: "sendButton"
                visible: root.tsState === "running"
                enabled2: dv.modelData.can_send
                label: strings.t(root.store.sendPath !== "" ? "mach.sendHere" : "mach.send")
                onClicked: {
                  if (root.store.sendPath !== "") {
                    root.store.sendFile(root.store.sendPath, dv.modelData.id, "chat")
                    root.store.clearOffer()
                  } else {
                    root.target = dv.modelData.id
                    picker.running = true
                  }
                }
              }
              Btn {
                visible: root.tsState === "running"
                label: strings.t("mach.copy")
                onClicked: copy.running = true
                Process { id: copy; command: ["wl-copy", "--", dv.modelData.id] }
              }
            }
          }
        }
      }

      // sends this session: "Sent" only appears after the command said it worked
      Repeater {
        model: root.store.sends
        delegate: Column {
          id: sd
          required property var modelData
          objectName: "sendRow"
          width: col.width
          spacing: Style.space(2)
          T {
            text: strings.t("mach.st." + sd.modelData.state).arg(sd.modelData.name).arg(sd.modelData.device)
            font.bold: sd.modelData.state !== "waiting"
            color: sd.modelData.state === "failed" ? tone.warn : root.fg
          }
          // Taildrop files on an iPhone or iPad land in the Files app, which is not where people look first.
          readonly property bool toApple: {
            var ds = (root.store.machines && root.store.machines.devices) || []
            for (var i = 0; i < ds.length; i++)
              if (ds[i].name === sd.modelData.device) return ["ios", "ipados"].indexOf(String(ds[i].os).toLowerCase()) >= 0
            return false
          }
          T { objectName: "iosNote"; visible: sd.modelData.state === "sent" && sd.toApple
              text: strings.t("mach.st.sent.ios"); color: tone.dim }
          T { visible: sd.modelData.state === "failed" && sd.modelData.reason !== ""
              text: strings.t("mach.st.failed.why").arg(sd.modelData.reason); color: tone.dim }
        }
      }

      T { text: strings.t("mach.footer"); color: tone.dim; font.pixelSize: tone.px(Style.font.bodySmall) }
    }
  }
}
