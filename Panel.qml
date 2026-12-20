import QtQuick
import qs.Commons
import qs.Ui

// Agent Corner's popup, grown out of the bar icon. Everything inside it is
// Frame.qml, which is also what tests/preview.qml draws on its own.
Panel {
  id: root
  moduleName: "mbito.agentcorner"
  ipcTarget: "mbito.agentcorner"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  property var store: null
  readonly property var barIdentity: hostWidget || root

  function open() { root.controller.show() }
  function close() { root.controller.hide() }
  function toggle() { if (root.opened) root.close(); else root.open() }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    owner: root.barIdentity
    bar: root.bar
    open: root.opened
    centerOnBar: false
    contentWidth: Style.space(440)
    contentHeight: Style.space(620)
    onOpenChanged: {
      if (root.store) root.store.panelOpen = open
      if (open) Qt.callLater(function() { if (panel.loadedContent) panel.loadedContent.focusFirst() })
    }

    content: Frame {
      store: root.store
      fontFamily: root.bar ? root.bar.fontFamily : Style.font.family
      anchors.fill: parent
      onCloseRequested: root.close()
      // A click in the file chooser is a click outside the popup, which closes it. So it steps aside
      // while the chooser is up, and comes back where it was, whether or not something was picked.
      onChoosingChanged: if (choosing) root.close(); else root.open()
    }
  }
}
