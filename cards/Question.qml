import QtQuick
import qs.Commons
import qs.Commons as Commons
import ".."

// A question from the agent: its title, then one row per option. Keys 1 to 9
// pick an option (the composer below handles them); typed text is the answer.
Item {
  id: root

  required property var ask
  property string fontFamily: Style.font.family
  signal chosen(string choiceId)
  Tone { id: tone }

  readonly property color fg: Commons.Color.popups.text
  implicitHeight: column.implicitHeight

  Column {
    id: column
    width: parent.width
    spacing: Style.space(8)

    Text {
      width: parent.width
      wrapMode: Text.Wrap
      textFormat: Text.PlainText
      text: root.ask ? root.ask.title : ""
      color: root.fg
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.subtitle)
      font.bold: true
    }

    Text {
      width: parent.width
      visible: text !== ""
      wrapMode: Text.Wrap
      textFormat: Text.PlainText
      text: root.ask ? root.ask.detail || "" : ""
      color: tone.dim
      font.family: root.fontFamily
      font.pixelSize: tone.px(Style.font.body)
    }

    Repeater {
      model: root.ask ? root.ask.options || [] : []

      Rectangle {
        required property var modelData
        required property int index
        objectName: "option" + (index + 1)
        width: column.width
        height: Style.space(34)
        color: Qt.alpha(root.fg, area.containsMouse ? 0.1 : 0.03)
        border.width: 1
        border.color: Qt.alpha(root.fg, 0.3)

        Text {
          anchors.left: parent.left
          anchors.leftMargin: Style.space(12)
          anchors.right: num.left
          anchors.rightMargin: Style.space(8)
          anchors.verticalCenter: parent.verticalCenter
          elide: Text.ElideRight
          textFormat: Text.PlainText
          text: modelData.label
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.body)
        }
        Text {
          id: num
          anchors.right: parent.right
          anchors.rightMargin: Style.space(12)
          anchors.verticalCenter: parent.verticalCenter
          textFormat: Text.PlainText
          text: String(index + 1)
          color: tone.dim
          font.family: root.fontFamily
          font.pixelSize: tone.px(Style.font.body)
        }
        Tap {
          id: area
          label: modelData.label
          onGo: root.chosen(modelData.id)
        }
      }
    }
  }
}
