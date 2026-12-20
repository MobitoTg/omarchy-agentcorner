import QtQuick
import qs.Commons
import qs.Commons as Commons
import "sections"

// The panel's contents: header, the current section, and a tab row.
// The frame owns the header, tabs, keys and size. A section is one QML file
// with title, icon, badge, available, focusFirst() and handleKey(event); to
// add one (Machines is next), declare it below and add its id to `sections`.
// The tab row shows by itself once two sections are available, so a panel with
// one section has no tab that goes nowhere. Tabs show before an agent is attached too.
FocusScope {
  id: root

  required property var store
  property string fontFamily: Style.font.family
  signal closeRequested()

  implicitWidth: Style.space(440)
  implicitHeight: Style.space(620)

  readonly property color fg: Commons.Color.popups.text
  readonly property bool attached: store.agent !== null
  // Until an agent is attached, setup takes the chat's place. The other sections work without one.
  readonly property bool settingUp: !attached && current === chat
  readonly property bool choosing: setup.choosing || chat.choosing || machines.choosing || files.choosing

  Tone { id: tone }
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  // ---- sections. Order is tab order.
  Chat { id: chat; store: root.store; fontFamily: root.fontFamily; visible: false }
  Files { id: files; store: root.store; fontFamily: root.fontFamily; visible: false }
  Machines { id: machines; onLeave: root.closeRequested(); store: root.store; fontFamily: root.fontFamily; visible: false }
  readonly property var sections: [chat, files, machines]
  Connections {
    target: root.store
    function onWantMachines() { root.select(root.shown.indexOf(machines)) }
  }
  readonly property var shown: sections.filter(function(s) { return s.available })
  property int currentIndex: 0
  readonly property var current: shown.length > 0 ? shown[Math.min(currentIndex, shown.length - 1)] : null

  component Notice: Rectangle {
    id: notice
    property string text: ""
    property bool closable: false
    signal closed()
    width: parent.width
    height: visible ? Math.max(noticeText.implicitHeight, closable ? Style.space(20) : 0) + Style.space(12) : 0
    color: Qt.alpha(Commons.Color.warning, 0.14)
    border.width: 1
    border.color: Qt.alpha(Commons.Color.warning, 0.7)
    Accessible.role: Accessible.AlertMessage
    Accessible.name: text
    Text {
      id: noticeText
      x: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      width: parent.width - Style.space(20) - (notice.closable ? Style.space(28) : 0)
      wrapMode: Text.Wrap
      textFormat: Text.PlainText
      text: notice.text
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.bodySmall)
    }
    Rectangle {
      objectName: notice.objectName + "Close"
      visible: notice.closable
      anchors.right: parent.right
      anchors.rightMargin: Style.space(4)
      anchors.verticalCenter: parent.verticalCenter
      width: Style.space(24)
      height: Style.space(24)
      color: Qt.alpha(root.fg, noticeArea.containsMouse ? 0.12 : 0)
      Text {
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: "\u{F0156}"
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.body)
      }
      Tap { id: noticeArea; label: strings.t("notice.close"); onGo: notice.closed() }
    }
  }

  function select(i) {
    if (i < 0 || i >= shown.length) return
    currentIndex = i
    focusFirst()
  }
  function step(delta) {
    if (shown.length > 1) select((currentIndex + delta + shown.length) % shown.length)
  }
  function focusFirst() {
    if (settingUp) setup.focusStep()
    else if (current === chat) chat.focusFirst()
    else root.forceActiveFocus()        // Tab goes on from the top of the panel
  }

  // Tabs and Escape live here; whatever a section does not take comes up from it.
  Keys.onPressed: function(event) {
    if (!settingUp && current && current.handleKey(event)) { event.accepted = true; return }
    var ctrl = event.modifiers & Qt.ControlModifier
    var alt = event.modifiers & Qt.AltModifier
    if (event.key === Qt.Key_Escape) {
      if (menuOpen) { menuOpen = false; root.forceActiveFocus() } else closeRequested()
      event.accepted = true
    }
    else if (ctrl && event.key === Qt.Key_D && attached) { menuOpen = true; Qt.callLater(function() { detachItem.forceActiveFocus() }); event.accepted = true }
    else if (ctrl && event.key === Qt.Key_Tab) { step(1); event.accepted = true }
    else if (ctrl && event.key === Qt.Key_Backtab) { step(-1); event.accepted = true }
    else if (alt && event.key >= Qt.Key_1 && event.key <= Qt.Key_9) { select(event.key - Qt.Key_1); event.accepted = true }
  }

  property bool menuOpen: false
  onAttachedChanged: menuOpen = false
  readonly property string stateText: strings.t("state." + (store.agentState === "" ? "none" : store.agentState))
  readonly property string folderName: attached && store.agent.folder ? String(store.agent.folder).split("/").filter(function(p) { return p !== "" }).pop() || "/" : ""

  Column {
    anchors.fill: parent
    spacing: Style.space(12)

    Item {
      id: header
      width: parent.width
      height: Math.max(headline.implicitHeight + sub.implicitHeight, Style.font.iconLarge) + Style.space(8)

      Text {
        id: glyph
        textFormat: Text.PlainText
        anchors.verticalCenter: parent.verticalCenter
        text: root.store.needsYou ? "\u{F0028}" : "\u{F0E59}"
        color: root.store.needsYou ? Commons.Color.urgent : root.fg
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.display)
      }
      Column {
        anchors.left: glyph.right
        anchors.leftMargin: Style.space(14)
        anchors.right: status.left
        anchors.rightMargin: Style.space(8)
        anchors.verticalCenter: parent.verticalCenter
        Text {
          id: headline
          width: parent.width
          elide: Text.ElideRight
          textFormat: Text.PlainText
          text: root.attached ? root.store.agentName : root.settingUp ? strings.t("setup.title") : root.current.title
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.title)
          font.bold: true
        }
        Text {
          id: sub
          width: parent.width
          elide: Text.ElideMiddle
          textFormat: Text.PlainText
          text: !root.attached ? "" : root.store.remote ? strings.t("subtitle.remote").arg(root.store.machineName)
              : strings.t("subtitle").arg(root.folderName)
          color: tone.dim
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.bodySmall)
        }
      }
      Text {
        id: status
        anchors.right: menuBtn.visible ? menuBtn.left : closeBtn.left
        anchors.rightMargin: Style.space(6)
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: root.attached ? root.stateText : (root.store.connected ? "" : strings.t("connect.waiting"))
        color: root.store.needsYou ? tone.urgent : tone.dim
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.body)
      }

      // The agent menu. Detach is here because without it nobody can switch, edit or remove an agent.
      Rectangle {
        id: menuBtn
        objectName: "menuButton"
        visible: root.attached
        anchors.right: closeBtn.left
        anchors.verticalCenter: parent.verticalCenter
        width: Style.space(32)
        height: Style.space(32)
        color: Qt.alpha(root.fg, menuArea.containsMouse || root.menuOpen ? 0.12 : 0)
        border.width: activeFocus ? 2 : 0
        border.color: Commons.Color.accent
        activeFocusOnTab: true
        Accessible.name: strings.t("menu.agent")
        Text {
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: "\u{F01D8}"
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.subtitle)
        }
        MouseArea { id: menuArea; anchors.fill: parent; hoverEnabled: true; onClicked: root.menuOpen = !root.menuOpen }
        Keys.onPressed: function(event) {
          if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
            root.menuOpen = !root.menuOpen
            if (root.menuOpen) Qt.callLater(function() { detachItem.forceActiveFocus() })
            event.accepted = true
          }
        }
      }

      Rectangle {
        id: closeBtn
        objectName: "closeButton"
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: Style.space(32)
        height: Style.space(32)
        color: Qt.alpha(root.fg, closeArea.containsMouse ? 0.12 : 0)
        Text {
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: "\u{F0156}"
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.subtitle)
        }
        Tap { id: closeArea; label: strings.t("menu.close"); onGo: root.closeRequested() }
      }
    }

    Rectangle { width: parent.width; height: 1; color: Qt.alpha(root.fg, 0.15) }

    // Always on screen for an agent that isn't a builtin, on every tab. Drawn from the service's level alone.
    // Warning colors for an agent not known to ask first; a plain dim line once a check saw it ask.
    Rectangle {
      id: untestedBar
      objectName: "untestedLabel"
      readonly property string level: root.store.level
      readonly property bool calm: level === "asked" || level === "checking"
      readonly property bool canRetry: !root.store.remote && (level === "unknown" || level === "added")
      visible: root.attached && root.store.labelShown
      width: parent.width
      height: visible ? untestedText.implicitHeight + Style.space(12) + (canRetry ? retryCheck.height + Style.space(6) : 0) : 0
      color: calm ? "transparent" : Qt.alpha(Commons.Color.warning, 0.14)
      border.width: calm ? 0 : 1
      border.color: Qt.alpha(Commons.Color.warning, 0.7)
      Text {
        id: untestedText
        objectName: "untestedText"
        x: Style.space(10)
        y: Style.space(6)
        width: parent.width - Style.space(20)
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        text: {
          var r = root.store.agent && root.store.agent.check_reason ? root.store.agent.check_reason : ""
          switch (untestedBar.level) {
          case "asked": return strings.t("label.asked")
          case "acts": return strings.t("label.acts")
          case "checking": return strings.t("label.checking")
          case "unknown": return r !== "" ? strings.t("label.unknown").arg(r) : strings.t("label.unknownBare")
          default: return strings.t("label.untested")
          }
        }
        color: untestedBar.calm ? Qt.alpha(root.fg, 0.7) : root.fg
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.bodySmall)
        font.bold: !untestedBar.calm
      }
      Rectangle {
        id: retryCheck
        objectName: "retryCheck"
        visible: untestedBar.canRetry
        x: Style.space(10)
        y: untestedText.y + untestedText.implicitHeight + Style.space(6)
        width: rcText.implicitWidth + Style.space(24)
        height: Style.space(26)
        color: Qt.alpha(root.fg, rcArea.containsMouse ? 0.14 : 0)
        border.width: activeFocus ? 2 : 1
        border.color: activeFocus ? Commons.Color.accent : Qt.alpha(root.fg, 0.45)
        activeFocusOnTab: true
        function go() { if (root.store.agent) root.store.checkAgent(root.store.agent.kind) }
        Text {
          id: rcText
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: strings.t("label.retry")
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.bodySmall)
        }
        MouseArea { id: rcArea; anchors.fill: parent; hoverEnabled: true; onClicked: retryCheck.go() }
        Keys.onPressed: function(event) {
          if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) { retryCheck.go(); event.accepted = true }
        }
      }
    }

    // Why the agent needs setup: sign-in, a changed command, a failed start. The service's own words.
    Item {
      id: setupBar
      objectName: "setupBar"
      visible: root.attached && root.store.agentState === "setup"
      width: parent.width
      height: visible ? setupNote.height + (checkAgain.visible ? checkAgain.height + Style.space(8) : 0) : 0

      Text {
        id: setupNote
        objectName: "setupNote"
        visible: root.store.detail !== ""
        width: parent.width
        height: visible ? contentHeight : 0
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        text: root.store.detail
        color: tone.warn
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.body)
      }

      // Tries the same agent again, in the same folder (a sign-in done in its own program is picked up).
      Rectangle {
        id: checkAgain
        objectName: "checkAgain"
        visible: !!root.store.agent
        y: setupNote.height + (setupNote.visible ? Style.space(8) : 0)
        width: caText.implicitWidth + Style.space(24)
        height: Style.space(28)
        color: Qt.alpha(root.fg, caArea.containsMouse ? 0.14 : 0)
        border.width: activeFocus ? 2 : 1
        border.color: activeFocus ? Commons.Color.accent : Qt.alpha(root.fg, 0.45)
        activeFocusOnTab: true
        function go() { root.store.recheck() }
        Text {
          id: caText
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: strings.t("setup.checkAgain")
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.bodySmall)
        }
        MouseArea { id: caArea; anchors.fill: parent; hoverEnabled: true; onClicked: checkAgain.go() }
        Keys.onPressed: function(event) {
          if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) { checkAgain.go(); event.accepted = true }
        }
      }
    }

    // The service can't save: said on every tab until there is room again.
    Notice { id: diskBar; objectName: "diskBar"; visible: root.store.diskFull && root.attached; text: strings.t("disk.full") }

    // Why the last thing asked for did not happen. Setup shows these itself.
    Notice {
      id: errorBar
      objectName: "errorBar"
      visible: root.attached && root.store.error !== ""
      text: root.store.error
      closable: true
      onClosed: { root.store.error = ""; root.store.errorCode = "" }
    }

    Item {
      id: stage
      width: parent.width
      height: parent.height - header.height - tabs.height - untestedBar.height - setupBar.height - diskBar.height - errorBar.height
        - parent.spacing * (2 + (tabs.visible ? 1 : 0) + (untestedBar.visible ? 1 : 0) + (setupBar.visible ? 1 : 0)
          + (diskBar.visible ? 1 : 0) + (errorBar.visible ? 1 : 0)) - 1

      Setup { id: setup; onLeave: root.closeRequested(); objectName: "setup"; anchors.fill: parent; visible: root.settingUp; store: root.store; fontFamily: root.fontFamily }

      // The current section sits here; the others stay hidden.
      Item {
        id: host
        anchors.fill: parent
        visible: !root.settingUp
      }
    }

    Row {
      id: tabs
      objectName: "tabs"
      width: parent.width
      height: visible ? Style.space(34) : 0
      visible: root.shown.length > 1
      spacing: Style.space(4)

      Repeater {
        model: root.shown
        Rectangle {
          required property var modelData
          required property int index
          width: (tabs.width - tabs.spacing * (root.shown.length - 1)) / root.shown.length
          height: tabs.height
          color: index === root.currentIndex ? Qt.alpha(root.fg, 0.12) : Qt.alpha(root.fg, tabArea.containsMouse ? 0.06 : 0)
          Text {
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: modelData.title + (modelData.badge > 0 ? "  " + modelData.badge : "")
            color: root.fg
            font.family: root.fontFamily
            font.pixelSize: tone.px(Style.font.body)
            font.bold: index === root.currentIndex
          }
          Tap { id: tabArea; objectName: "tab" + (index + 1); label: modelData.title; onGo: root.select(index) }
        }
      }
    }
  }

  Rectangle {
    id: menuPopup
    objectName: "menuPopup"
    visible: root.menuOpen && root.attached
    z: 10
    anchors.right: parent.right
    y: header.height + Style.space(4)
    width: Math.max(Style.space(160), detachText.implicitWidth + Style.space(32))
    height: Style.space(36)
    color: Commons.Color.popups.background
    border.width: 1
    border.color: Qt.alpha(root.fg, 0.4)
    Rectangle {
      id: detachItem
      objectName: "detachItem"
      anchors.fill: parent
      anchors.margins: 1
      color: Qt.alpha(root.fg, detachArea.containsMouse || activeFocus ? 0.14 : 0)
      border.width: activeFocus ? 2 : 0
      border.color: Commons.Color.accent
      activeFocusOnTab: true
      function go() { root.menuOpen = false; if (root.store.remote) root.store.leave(); else root.store.detach() }
      Text {
        id: detachText
        x: Style.space(16)
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: !root.store.remote ? strings.t("menu.detach")
          : root.store.outbox.length > 0 ? strings.t("menu.leaveUnsent").arg(root.store.outbox.length) : strings.t("menu.leave")
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.body)
      }
      MouseArea { id: detachArea; anchors.fill: parent; hoverEnabled: true; onClicked: detachItem.go() }
      Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) { detachItem.go(); event.accepted = true }
      }
    }
  }

  // Put the current section in the stage, and take the others out.
  function place() {
    for (var i = 0; i < sections.length; i++) {
      var s = sections[i]
      var mine = s === current
      s.parent = mine ? host : root
      s.visible = mine
      if (mine) { s.anchors.fill = host }
    }
  }
  onCurrentChanged: place()
  Component.onCompleted: place()
}
