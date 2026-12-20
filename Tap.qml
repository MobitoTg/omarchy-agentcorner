import QtQuick
import qs.Commons as Commons

// Makes its parent a button, for the mouse and the keyboard alike: click it, or reach it with Tab and press
// Enter or Space. Shows a ring while it has the keyboard focus. When it can't be used right now set `live`
// to false: it then ignores presses but keeps the focus, so nobody loses their place.
MouseArea {
  id: root
  property bool live: true
  property string label
  signal go()

  anchors.fill: parent
  hoverEnabled: true
  activeFocusOnTab: true
  onClicked: if (live) go()
  Accessible.role: Accessible.Button
  Accessible.name: label
  Accessible.onPressAction: if (live) go()

  Keys.onPressed: function(event) {
    if (event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter && event.key !== Qt.Key_Space) return
    event.accepted = true
    if (live && !event.isAutoRepeat) go()        // a key held down presses once
  }

  // In a scrolling list, bring the focused button into view.
  onActiveFocusChanged: {
    if (!activeFocus) return
    for (var p = parent; p; p = p.parent) {
      if (!(p instanceof Flickable)) continue
      var top = root.mapToItem(p.contentItem, 0, 0).y, low = p.originY, high = Math.max(low, p.originY + p.contentHeight - p.height)
      if (top - 8 < p.contentY) p.contentY = Math.max(low, top - 8)
      else if (top + height + 8 > p.contentY + p.height) p.contentY = Math.min(high, top + height + 8 - p.height)
      return
    }
  }

  Rectangle {
    anchors.fill: parent
    visible: root.activeFocus
    color: "transparent"
    border.width: 2
    border.color: Commons.Color.accent
  }
}
