import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// The icon on the bar. It turns urgent with an alert glyph while the agent
// needs an answer. A click opens the panel.
BarWidget {
  id: root
  moduleName: "mbito.agentcorner"

  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false
  readonly property bool popoutSwitchClosing: panelLoader.item ? panelLoader.item.popoutSwitchClosing === true : false
  function open() { if (panelLoader.item) panelLoader.item.open() }
  function close() { if (panelLoader.item) panelLoader.item.close() }
  function togglePanel() { if (panelLoader.item) panelLoader.item.toggle() }
  function closeForPopoutSwitch() { if (panelLoader.item) panelLoader.item.closeForPopoutSwitch() }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  Store { id: store }

  function injectPanel() {
    var p = panelLoader.item
    if (!p) return
    if ("bar" in p) p.bar = root.bar
    if ("anchorItem" in p) p.anchorItem = button
    if ("hostWidget" in p) p.hostWidget = root
    if ("store" in p) p.store = store
  }
  onBarChanged: injectPanel()

  Loader {
    id: panelLoader
    source: Qt.resolvedUrl("Panel.qml")
    visible: false
    onLoaded: root.injectPanel()
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: store.needsYou ? "\u{F0028}" : "\u{F0E59}"
    active: store.needsYou
    tooltipText: store.needsYou ? strings.t("tooltip.needs").arg(store.agentName) : (store.agentName !== "" ? store.agentName : strings.t("tooltip"))
    onPressed: function(mouseButton) { root.togglePanel() }
  }
}
