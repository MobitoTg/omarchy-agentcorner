import QtQuick
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import ".."
import "../cards"

// The conversation: what was said, what the agent did, any request waiting
// for an answer, and the composer. Follows the section interface the frame
// expects: title, icon, badge, available, focusFirst(), handleKey(event).
Item {
  id: root

  required property var store
  property string fontFamily: Style.font.family

  // ---- section interface
  readonly property string title: strings.t("chat.title")
  readonly property string icon: "\u{F0365}"
  readonly property int badge: store.unread
  readonly property bool showing: visible && !!store && store.panelOpen
  onShowingChanged: if (store) store.chatOpen = showing
  Component.onCompleted: if (store) store.chatOpen = showing
  readonly property bool available: true
  function focusFirst() { focusComposer() }
  function handleKey(event) { return false }

  readonly property color fg: Commons.Color.popups.text
  // A request this computer can't answer right now (the link is down, or it can't be shown in full) is
  // not offered as a card: a line says so instead, and nothing here can approve it.
  readonly property var answerableAsks: store.asks.filter(function(a) { return a.answerable !== false })
  readonly property var ask: answerableAsks.length > 0 ? answerableAsks[0] : null
  readonly property var awayAsk: ask === null && store.asks.length > 0 ? store.asks[0] : null
  property string editingId: ""
  readonly property bool isPermission: ask !== null && ask.kind === "permission"
  readonly property bool isQuestion: ask !== null && ask.kind === "question"
  readonly property bool working: store.agentState === "working"

  Tone { id: tone }
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("../i18n") }

  function focusComposer() { composer.forceActiveFocus() }

  readonly property alias choosing: chooser.running   // the file chooser is up
  property var picked: []             // files that go with the next message; each trip to the chooser adds to them
  property bool tooMany: false        // the last trip brought more than one message can carry
  readonly property int maxFiles: 8   // the helper's limit (openfile.MAX_FILES)
  Picker {
    id: chooser
    title: strings.t("files.pickTitle")
    onPicked: function(paths) {
      var all = root.picked.concat(paths.filter(function(p, i) { return root.picked.indexOf(p) < 0 && paths.indexOf(p) === i }))
      root.tooMany = all.length > root.maxFiles
      root.picked = all.slice(0, root.maxFiles)
    }
  }
  function unpick(path) {
    picked = picked.filter(function(p) { return p !== path })
    tooMany = false
    focusComposer()
  }

  function submit() {
    var t = composer.text.trim()
    if (t === "") {
      // Files can go without a message. An open request or an edit still needs words.
      if (picked.length === 0 || ask !== null || editingId !== "") return
      t = strings.t(picked.length > 1 ? "files.notes" : "files.note").arg(picked.map(function(p) { return p.split("/").pop() }).join(", "))
    }
    if (ask !== null) {
      store.answer(ask.ask_id, null, t)
      composer.text = ""
    } else if (editingId !== "") {
      store.editOutbox(editingId, t)
      editingId = ""
      composer.text = ""
    } else if (store.send(t, picked)) {
      composer.text = ""
      picked = []
      tooMany = false
    }
  }

  Column {
    anchors.fill: parent
    spacing: Style.space(10)

    // A short conversation sits just above the input, as in the mock; a long
    // one fills the area and scrolls.
    Item {
      id: area
      width: parent.width
      height: parent.height - bottom.height - parent.spacing

    ListView {
      id: list
      objectName: "thread"
      anchors.bottom: parent.bottom
      width: parent.width
      height: Math.min(contentHeight, area.height)
      model: root.store.thread
      clip: true
      spacing: Style.space(8)
      boundsBehavior: Flickable.StopAtBounds
      // Stay on the newest line unless the reader has scrolled up.
      property bool pinned: true
      onMovementEnded: pinned = atYEnd
      onContentHeightChanged: if (pinned) Qt.callLater(positionViewAtEnd)
      onHeightChanged: if (pinned) Qt.callLater(positionViewAtEnd)

      delegate: Item {
        id: row
        required property string eid
        required property string kind
        required property string who
        required property string text
        required property string detail
        required property string st
        required property string filesJson
        width: ListView.view.width
        implicitHeight: body.height

        Loader {
          id: body
          width: parent.width
          sourceComponent: row.kind === "step" ? stepRow
            : row.kind === "note" ? noteRow
            : row.who === "user" ? userMessage : agentMessage
        }

        Component {
          id: userMessage
          Item {
            width: body.width
            height: bubble.height
            Rectangle {
              id: bubble
              anchors.right: parent.right
              width: Math.min(parent.width * 0.82, mt.implicitWidth + Style.space(32))
              height: mt.implicitHeight + Style.space(20)
              color: Qt.alpha(root.fg, 0.08)
              Text {
                id: mt
                x: Style.space(16)
                y: Style.space(10)
                width: bubble.width - Style.space(32)
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                text: row.text
                color: root.fg
                font.family: root.fontFamily
                font.pixelSize: tone.px(Style.font.body)
              }
            }
          }
        }

        Component {
          id: agentMessage
          Column {
            id: agentCol
            width: body.width
            spacing: Style.space(4)
            Text {
              width: parent.width
              wrapMode: Text.Wrap
              textFormat: Text.PlainText
              text: row.text
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: tone.px(Style.font.body)
            }
            Repeater {
              model: row.filesJson !== "" ? JSON.parse(row.filesJson) : []
              delegate: Rectangle {
                id: fr
                required property var modelData
                width: agentCol.width
                height: Style.space(48)
                color: Qt.alpha(root.fg, 0.06)
                border.width: 1
                border.color: Qt.alpha(root.fg, 0.2)
                Text {
                  id: glyph
                  x: Style.space(12)
                  anchors.verticalCenter: parent.verticalCenter
                  textFormat: Text.PlainText
                  text: "\u{F0214}"
                  color: root.fg
                  font.family: root.fontFamily
                  font.pixelSize: tone.px(Style.font.subtitle)
                }
                Column {
                  anchors.left: glyph.right
                  anchors.leftMargin: Style.space(10)
                  anchors.right: copyBtn.visible ? copyBtn.left : sendBtn.left
                  anchors.rightMargin: Style.space(8)
                  anchors.verticalCenter: parent.verticalCenter
                  Text {
                    width: parent.width
                    elide: Text.ElideMiddle
                    textFormat: Text.PlainText
                    text: fr.modelData.name
                    color: root.fg
                    font.family: root.fontFamily
                    font.pixelSize: tone.px(Style.font.body)
                  }
                  Text {
                    width: parent.width
                    elide: Text.ElideRight
                    objectName: "fileNote"
                    readonly property bool failed: !!copyBtn.st && copyBtn.st.state === "failed"
                    visible: failed || !!fr.modelData.where
                    textFormat: Text.PlainText
                    text: failed ? strings.t("files.copyFailed").arg(copyBtn.st.reason)
                        : strings.t("chat.savedIn").arg(fr.modelData.where || "")
                    color: failed ? tone.warn : tone.dim
                    font.family: root.fontFamily
                    font.pixelSize: tone.px(Style.font.bodySmall)
                  }
                }
                // A file the agent made on the other computer: fetched on request, never on its own.
                Rectangle {
                  id: copyBtn
                  objectName: "copyButton"
                  readonly property var st: root.store.copyOf(row.eid, fr.modelData.idx)
                  readonly property bool busy: !!st && st.state === "getting"
                  visible: fr.modelData.how === "copy"
                  anchors.right: parent.right
                  anchors.rightMargin: Style.space(10)
                  anchors.verticalCenter: parent.verticalCenter
                  width: copyText.implicitWidth + Style.space(20)
                  height: Style.space(26)
                  color: Qt.alpha(root.fg, copyArea.containsMouse && !busy ? 0.14 : 0)
                  border.width: 1
                  border.color: Qt.alpha(root.fg, 0.4)
                  Text {
                    id: copyText
                    objectName: "copyLabel"
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: copyBtn.busy ? strings.t("files.getting")
                        : copyBtn.st && copyBtn.st.state === "done" ? strings.t("files.saved")
                        : strings.t("files.getCopy")
                    color: root.fg
                    font.family: root.fontFamily
                    font.pixelSize: tone.px(Style.font.bodySmall)
                  }
                  Tap { id: copyArea; label: copyText.text; live: !copyBtn.busy
                    onGo: root.store.getCopy(row.eid, fr.modelData.idx) }
                }
                Rectangle {
                  id: sendBtn
                  objectName: "sendToDeviceButton"
                  visible: !!fr.modelData.path && root.store.tailscaleOk
                  anchors.right: openBtn.left
                  anchors.rightMargin: Style.space(6)
                  anchors.verticalCenter: parent.verticalCenter
                  width: sendText.implicitWidth + Style.space(20)
                  height: Style.space(26)
                  color: Qt.alpha(root.fg, sendArea.containsMouse ? 0.14 : 0)
                  border.width: 1
                  border.color: Qt.alpha(root.fg, 0.4)
                  Text {
                    id: sendText
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: strings.t("chat.sendDevice")
                    color: root.fg
                    font.family: root.fontFamily
                    font.pixelSize: tone.px(Style.font.bodySmall)
                  }
                  Tap { id: sendArea; label: sendText.text
                    onGo: root.store.offerFile(fr.modelData.path, fr.modelData.name) }
                }
                Rectangle {
                  id: openBtn
                  objectName: "openButton"
                  visible: !!fr.modelData.path
                  anchors.right: parent.right
                  anchors.rightMargin: Style.space(10)
                  anchors.verticalCenter: parent.verticalCenter
                  width: openText.implicitWidth + Style.space(20)
                  height: Style.space(26)
                  color: Qt.alpha(root.fg, openArea.containsMouse ? 0.14 : 0)
                  border.width: 1
                  border.color: Qt.alpha(root.fg, 0.4)
                  Text {
                    id: openText
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: strings.t(fr.modelData.how === "show" ? "chat.show" : "chat.open")
                    color: root.fg
                    font.family: root.fontFamily
                    font.pixelSize: tone.px(Style.font.bodySmall)
                  }
                  Tap { id: openArea; label: openText.text
                    onGo: root.store.openFile(fr.modelData.path) }
                }
              }
            }
          }
        }

        Component {
          id: stepRow
          Row {
            width: body.width
            spacing: Style.space(10)
            Text {
              width: Style.space(18)
              textFormat: Text.PlainText
              horizontalAlignment: Text.AlignHCenter
              text: row.st === "done" ? "\u{F012C}" : row.st === "running" ? "\u{F0772}" : "\u{F0156}"
              color: row.st === "failed" || row.st === "denied" ? tone.urgent : tone.dim
              font.family: root.fontFamily
              font.pixelSize: tone.px(Style.font.body)
            }
            Text {
              width: parent.width - Style.space(28)
              wrapMode: Text.WrapAnywhere
              textFormat: Text.PlainText
              text: row.st === "denied" ? row.text + " - " + strings.t("chat.notAllowed")
                : row.st === "failed" ? row.text + " - " + strings.t("chat.failed") : row.text
              color: tone.dim
              font.family: root.fontFamily
              font.pixelSize: tone.px(Style.font.body)
            }
          }
        }

        Component {
          id: noteRow
          Column {
            width: body.width
            Text {
              width: parent.width
              wrapMode: Text.Wrap
              textFormat: Text.PlainText
              text: row.text
              color: tone.warn
              font.family: root.fontFamily
              font.pixelSize: tone.px(Style.font.body)
            }
            Text {
              width: parent.width
              visible: row.detail !== ""
              wrapMode: Text.Wrap
              textFormat: Text.PlainText
              text: row.detail
              color: tone.dim
              font.family: root.fontFamily
              font.pixelSize: tone.px(Style.font.bodySmall)
            }
          }
        }
      }

      footer: Column {
        width: list.width
        topPadding: root.store.stream !== "" || root.store.outbox.length > 0 ? Style.space(8) : 0
        spacing: Style.space(8)
        Text {
          id: live
          width: parent.width
          visible: root.store.stream !== ""
          wrapMode: Text.Wrap
          textFormat: Text.PlainText
          text: root.store.stream
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.body)
        }
        // Messages typed here that the other computer hasn't taken yet.
        Repeater {
          model: root.store.outbox
          delegate: Column {
            id: ob
            required property var modelData
            objectName: "outboxRow"
            width: list.width
            spacing: Style.space(4)
            Rectangle {
              anchors.right: parent.right
              anchors.rightMargin: 1
              width: Math.min(parent.width * 0.82, ot.implicitWidth + Style.space(32))
              height: ot.implicitHeight + Style.space(20)
              color: "transparent"
              border.width: 1
              border.color: Qt.alpha(root.fg, 0.3)
              Text {
                id: ot
                x: Style.space(16)
                y: Style.space(10)
                width: parent.width - Style.space(32)
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                text: ob.modelData.text
                color: tone.dim
                font.family: root.fontFamily
                font.pixelSize: tone.px(Style.font.body)
              }
            }
            Text {
              visible: ob.modelData.state === "failed"
              anchors.right: parent.right
              width: Math.min(parent.width * 0.82, implicitWidth)
              horizontalAlignment: Text.AlignRight
              wrapMode: Text.Wrap
              textFormat: Text.PlainText
              text: ob.modelData.reason
              color: tone.warn
              font.family: root.fontFamily
              font.pixelSize: tone.px(Style.font.bodySmall)
            }
            Row {
              anchors.right: parent.right
              spacing: Style.space(14)
              Text {
                textFormat: Text.PlainText
                text: ob.modelData.state === "sending" ? strings.t("chat.sending")
                    : ob.modelData.state === "failed" ? strings.t("chat.notSent") : strings.t("chat.waiting")
                color: tone.dim
                font.family: root.fontFamily
                font.pixelSize: tone.px(Style.font.bodySmall)
              }
              Text {
                visible: ob.modelData.state !== "sending"
                textFormat: Text.PlainText
                text: strings.t("chat.edit")
                color: editArea.containsMouse ? root.fg : tone.dim
                font.family: root.fontFamily
                font.pixelSize: tone.px(Style.font.bodySmall)
                font.underline: true
                Tap { id: editArea; label: strings.t("chat.edit")
                  onGo: { root.editingId = ob.modelData.id; composer.text = ob.modelData.text; composer.forceActiveFocus() } }
              }
              Text {
                visible: ob.modelData.state !== "sending"
                textFormat: Text.PlainText
                text: strings.t("chat.unsend")
                color: unsendArea.containsMouse ? root.fg : tone.dim
                font.family: root.fontFamily
                font.pixelSize: tone.px(Style.font.bodySmall)
                font.underline: true
                Tap { id: unsendArea; label: strings.t("chat.unsend")
                  onGo: { if (root.editingId === ob.modelData.id) { root.editingId = ""; composer.text = "" }
                    root.focusComposer(); root.store.cancelOutbox(ob.modelData.id) } }
              }
            }
          }
        }
      }

    }
      Text {
        anchors.centerIn: parent
        visible: root.store.thread.count === 0 && root.store.stream === ""
        textFormat: Text.PlainText
        text: root.store.agentState === "setup" ? strings.t("chat.cant").arg(root.store.agentName) : strings.t("chat.empty")
        color: tone.dim
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.body)
      }
    }

    Column {
      id: bottom
      width: parent.width
      spacing: Style.space(10)

      Loader {
        id: card
        width: parent.width
        active: root.ask !== null
        sourceComponent: root.isPermission ? permissionCard : questionCard
      }

      Component {
        id: permissionCard
        Permission {
          ask: root.ask
          agentName: root.store.agentName
          untested: root.store.untested
          folder: root.store.agent ? root.store.agent.folder : ""
          fontFamily: root.fontFamily
          onDecided: function(choice) { root.store.answer(root.ask.ask_id, choice, "") }
          Component.onCompleted: Qt.callLater(focusDetail)
        }
      }
      Component {
        id: questionCard
        Question {
          ask: root.ask
          fontFamily: root.fontFamily
          onChosen: function(id) { root.focusComposer(); root.store.answer(root.ask.ask_id, id, "") }
        }
      }

      Text {
        objectName: "awayNote"
        width: parent.width
        visible: root.awayAsk !== null
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        text: root.awayAsk === null ? "" : (root.awayAsk.away === true ? strings.t("ask.away").arg(root.store.machineName)
                                            : strings.t("link.notHere").arg(root.store.machineName))
        color: tone.dim
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.bodySmall)
      }

      // The link to the other computer: only said when it isn't up.
      Row {
        objectName: "linkNote"
        width: parent.width
        spacing: Style.space(12)
        visible: root.store.remote && root.store.link !== null && root.store.link.state !== "online"
        Text {
          width: parent.width - (retryText.visible ? retryText.implicitWidth + Style.space(12) : 0)
          wrapMode: Text.Wrap
          textFormat: Text.PlainText
          text: root.store.link ? root.store.link.text : ""
          color: tone.dim
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.bodySmall)
        }
        Text {
          id: retryText
          visible: root.store.link !== null && root.store.link.state !== "online"
          textFormat: Text.PlainText
          text: strings.t("link.retry")
          color: retryArea.containsMouse ? root.fg : tone.dim
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.bodySmall)
          font.underline: true
          Tap { id: retryArea; anchors.margins: -Style.space(4); label: retryText.text
            onGo: root.store.retryLink() }
        }
      }

      Rectangle {
        objectName: "stopButton"
        visible: (root.working || root.store.background > 0) && root.ask === null
        width: stopText.implicitWidth + Style.space(24)
        height: Style.space(26)
        color: Qt.alpha(root.fg, stopArea.containsMouse ? 0.12 : 0)
        border.width: 1
        border.color: Qt.alpha(root.fg, 0.4)
        Text {
          id: stopText
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: "\u{F04DB}  " + strings.t("chat.stop")
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.bodySmall)
        }
        Tap { id: stopArea; label: strings.t("chat.stop"); onGo: { root.focusComposer(); root.store.stop() } }
      }

      Flow {
        width: parent.width
        visible: root.picked.length > 0
        spacing: Style.space(6)
        Repeater {
          model: root.picked
          delegate: Rectangle {
            id: chip
            required property string modelData
            readonly property string name: modelData.split("/").pop()
            width: chipName.width + chipX.width + Style.space(26)
            height: Style.space(28)
            color: Qt.alpha(root.fg, 0.05)
            border.width: 1
            border.color: Qt.alpha(root.fg, 0.25)
            Text {
              id: chipName
              x: Style.space(10)
              anchors.verticalCenter: parent.verticalCenter
              width: Math.min(implicitWidth, Style.space(190))
              elide: Text.ElideMiddle
              textFormat: Text.PlainText
              text: chip.name
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: tone.px(Style.font.bodySmall)
            }
            Text {
              id: chipX
              objectName: "unpickButton"
              anchors.right: parent.right
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              textFormat: Text.PlainText
              text: "\u{F0156}"
              color: chipArea.containsMouse ? root.fg : tone.dim
              font.family: root.fontFamily
              font.pixelSize: tone.px(Style.font.bodySmall)
              Tap { id: chipArea; anchors.margins: -Style.space(6); label: strings.t("files.unpick").arg(chip.name); onGo: root.unpick(chip.modelData) }
            }
          }
        }
      }
      Text {
        objectName: "tooMany"
        width: parent.width
        visible: root.tooMany
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        text: strings.t("files.tooMany").arg(root.maxFiles)
        color: tone.warn
        font.family: root.fontFamily
        font.pixelSize: tone.px(Style.font.bodySmall)
      }

      Rectangle {
        width: parent.width
        height: Style.space(40)
        color: "transparent"
        border.width: 1
        border.color: Qt.alpha(root.fg, composer.activeFocus ? 0.6 : 0.3)

        TextInput {
          id: composer
          objectName: "composer"
          anchors.fill: parent
          anchors.leftMargin: Style.space(12)
          anchors.rightMargin: Style.space(44)
          verticalAlignment: TextInput.AlignVCenter
          clip: true
          color: root.fg
          selectionColor: Commons.Color.accent
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.body)
          onAccepted: root.submit()
          // With an empty box, a digit picks that option of a question.
          Keys.priority: Keys.BeforeItem
          Keys.onPressed: function(event) {
            if (!root.isQuestion || composer.text !== "") return
            var n = event.key - Qt.Key_1
            var options = root.ask.options || []
            if (n >= 0 && n < options.length && n < 9) {
              root.store.answer(root.ask.ask_id, options[n].id, "")
              event.accepted = true
            }
          }

          Text {
            anchors.fill: parent
            verticalAlignment: Text.AlignVCenter
            visible: composer.text === "" && !composer.preeditText
            textFormat: Text.PlainText
            elide: Text.ElideRight
            text: root.isPermission ? strings.t("chat.deny")
              : root.isQuestion ? strings.t("chat.answer")
              : root.picked.length > 0 ? strings.t("chat.enterSends")
              : strings.t("chat.message").arg(root.store.agentName)
            color: tone.dim
            font: composer.font
          }
        }
        Text {
          objectName: "attachButton"
          visible: root.ask === null && !chooser.running
          anchors.right: parent.right
          anchors.rightMargin: Style.space(12)
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: "\u{F03E2}"
          color: clipArea.containsMouse ? root.fg : tone.dim
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.subtitle)
          Tap { id: clipArea; anchors.margins: -Style.space(6); label: strings.t("chat.attach")
            onGo: { root.focusComposer(); chooser.running = true } }
        }
      }
    }
  }
}
