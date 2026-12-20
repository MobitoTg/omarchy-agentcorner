import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons
import ".."

// A permission request. The labels are the panel's; the agent only supplies
// the title and the text of what it wants to do. That text scrolls in full,
// and Allow stays off until its end has been on screen.
Rectangle {
  id: root

  required property var ask
  property string agentName: ""
  property string folder: ""
  property bool untested: false
  property string fontFamily: Style.font.family
  signal decided(string choice)

  readonly property color fg: Commons.Color.popups.text
  readonly property bool seenEnd: !flick.scrollable || flick.atYEnd || ended
  property bool ended: false
  readonly property bool canAnswer: ask.answerable !== false
  // Offered only when one click can't reach further than the button says (helper/lib/chatscope.py).
  readonly property string chatScope: {
    var o = (ask.options || []).find(function(x) { return x.id === "allow_chat" })
    return o && ["commands", "edits", "tool"].indexOf(o.scope) >= 0 ? o.scope : ""
  }
  readonly property bool canChat: chatScope !== ""

  implicitHeight: column.implicitHeight + Style.space(24)
  color: Qt.alpha(fg, 0.05)
  border.width: 1
  border.color: Qt.alpha(Commons.Color.urgent, 0.7)

  Tone { id: tone }
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("../i18n") }

  // Where the keyboard starts. For an agent that isn't tested it is the refusing choice, so a stray
  // Enter can't approve; otherwise the text of the request, so it gets read first.
  function focusDetail() { if (untested && canAnswer) deny.forceActiveFocus(); else flick.forceActiveFocus() }

  Column {
    id: column
    x: Style.space(12)
    y: Style.space(12)
    width: parent.width - Style.space(24)
    spacing: Style.space(8)

    Text {
      width: parent.width
      textFormat: Text.PlainText
      wrapMode: Text.WrapAnywhere
      text: strings.t("perm.heading").arg(root.agentName !== "" ? root.agentName : "?") + ": " + root.ask.title
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.body)
      font.bold: true
    }

    Rectangle {
      width: parent.width
      height: Math.min(Style.space(150), Math.max(Style.space(44), detail.implicitHeight + Style.space(16)))
      color: Qt.alpha(Commons.Color.background, 0.6)
      border.width: 1
      border.color: Qt.alpha(root.fg, 0.2)
      clip: true

      Flickable {
        id: flick
        objectName: "detailFlick"
        anchors.fill: parent
        anchors.margins: Style.space(8)
        anchors.rightMargin: Style.space(4)
        contentWidth: width
        contentHeight: detail.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        clip: true
        activeFocusOnTab: true
        readonly property bool scrollable: contentHeight > height + 1
        ScrollBar.vertical: ScrollBar { policy: flick.scrollable ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff; width: Style.space(10) }
        // Counts as read once the last line has been in view, however it got there.
        onContentYChanged: if (atYEnd) root.ended = true
        Keys.onPressed: function(event) {
          var page = height * 0.9
          if (event.key === Qt.Key_PageDown || event.key === Qt.Key_Space) contentY = Math.min(contentHeight - height, contentY + page)
          else if (event.key === Qt.Key_PageUp) contentY = Math.max(0, contentY - page)
          else if (event.key === Qt.Key_Down) contentY = Math.min(contentHeight - height, contentY + 24)
          else if (event.key === Qt.Key_Up) contentY = Math.max(0, contentY - 24)
          else if (event.key === Qt.Key_End) contentY = Math.max(0, contentHeight - height)
          else if (event.key === Qt.Key_Home) contentY = 0
          else return
          event.accepted = true
        }

        Text {
          id: detail
          // The text stops short of the scrollbar: nothing may cover the command.
          width: flick.width - Style.space(16)
          textFormat: Text.PlainText
          wrapMode: Text.WrapAnywhere
          text: root.ask.detail
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.body)
        }
      }
    }

    Text {
      width: parent.width
      visible: root.folder !== ""
      textFormat: Text.PlainText
      elide: Text.ElideMiddle
      text: strings.t("perm.folder").arg(root.folder)
      color: tone.dim
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.caption)
    }

    Text {
      objectName: "untestedCardLine"
      width: parent.width
      visible: root.untested
      wrapMode: Text.Wrap
      textFormat: Text.PlainText
      text: strings.t("perm.untested")
      color: tone.warn
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.bodySmall)
      font.bold: true
    }

    Text {
      width: parent.width
      wrapMode: Text.Wrap
      textFormat: Text.PlainText
      text: !root.canAnswer ? strings.t("perm.cannotAnswer")
          : root.seenEnd ? strings.t("perm.scrolled") : strings.t("perm.scrollFirst")
      color: root.canAnswer && root.seenEnd ? tone.dim : tone.warn
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.caption)
    }

    Flow {
      width: parent.width
      spacing: Style.space(8)
      visible: root.canAnswer

      Rectangle {
        id: allow
        objectName: "allowButton"
        property bool enabledNow: root.seenEnd
        activeFocusOnTab: enabledNow
        Keys.onPressed: function(event) {
          if (enabledNow && (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space)) {
            root.decided("allow"); event.accepted = true
          }
        }
        width: allowText.implicitWidth + Style.space(28)
        height: Style.space(30)
        // The pre-selected choice is filled: Allow for a tested agent, Deny for one that isn't.
        color: enabledNow && !root.untested ? Qt.alpha(Commons.Color.accent, allowArea.containsMouse ? 0.35 : 0.2)
             : Qt.alpha(root.fg, allowArea.containsMouse && enabledNow ? 0.12 : 0)
        border.width: activeFocus ? 2 : 1
        border.color: activeFocus ? Commons.Color.accent : enabledNow ? (root.untested ? Qt.alpha(root.fg, 0.4) : Commons.Color.accent) : Qt.alpha(root.fg, 0.2)
        opacity: enabledNow ? 1 : 0.5
        Text {
          id: allowText
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: strings.t("perm.allow")
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.body)
        }
        MouseArea {
          id: allowArea
          anchors.fill: parent
          hoverEnabled: true
          enabled: allow.enabledNow
          onClicked: root.decided("allow")
        }
      }

      Rectangle {
        id: allowChat
        objectName: "allowChatButton"
        visible: root.canChat
        property bool enabledNow: root.seenEnd
        activeFocusOnTab: enabledNow
        Keys.onPressed: function(event) {
          if (enabledNow && (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space)) {
            root.decided("allow_chat"); event.accepted = true
          }
        }
        width: allowChatText.implicitWidth + Style.space(28)
        height: Style.space(30)
        color: Qt.alpha(root.fg, allowChatArea.containsMouse && enabledNow ? 0.12 : 0)
        border.width: activeFocus ? 2 : 1
        border.color: activeFocus ? Commons.Color.accent : Qt.alpha(root.fg, enabledNow ? 0.4 : 0.2)
        opacity: enabledNow ? 1 : 0.5
        Text {
          id: allowChatText
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: root.canChat ? strings.t("perm.allowChat." + root.chatScope) : ""
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.body)
        }
        MouseArea {
          id: allowChatArea
          anchors.fill: parent
          hoverEnabled: true
          enabled: allowChat.enabledNow
          onClicked: root.decided("allow_chat")
        }
      }

      Rectangle {
        id: deny
        objectName: "denyButton"
        width: denyText.implicitWidth + Style.space(28)
        height: Style.space(30)
        activeFocusOnTab: true
        Keys.onPressed: function(event) {
          if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
            root.decided("deny"); event.accepted = true
          }
        }
        color: root.untested ? Qt.alpha(Commons.Color.accent, denyArea.containsMouse ? 0.35 : 0.2) : Qt.alpha(root.fg, denyArea.containsMouse ? 0.12 : 0)
        border.width: activeFocus ? 2 : 1
        border.color: activeFocus ? Commons.Color.accent : root.untested ? Commons.Color.accent : Qt.alpha(root.fg, 0.4)
        Text {
          id: denyText
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: strings.t("perm.deny")
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.body)
        }
        MouseArea {
          id: denyArea
          anchors.fill: parent
          hoverEnabled: true
          onClicked: root.decided("deny")
        }
      }
    }
  }
}
