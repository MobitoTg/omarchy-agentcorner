import QtQuick
import qs.Commons
import qs.Commons as Commons

// Secondary text colour and text size, shared by every file of the panel.
// The colour is the theme's own text colour blended toward its background,
// lightened until it reaches 4.5:1 against that background. Sizes follow the
// shell's text size setting (Style.font) with one panel-wide step up, since
// the panel is dense.
QtObject {
  id: root
  property real textScale: 1.15
  function px(v) { return Math.round(v * textScale) }

  readonly property color bg: Commons.Color.popups.background
  readonly property color fg: Commons.Color.popups.text

  function chan(v) { return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4) }
  function lum(c) { return 0.2126 * chan(c.r) + 0.7152 * chan(c.g) + 0.0722 * chan(c.b) }
  function ratio(a, b) {
    var x = lum(a), y = lum(b)
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
  }
  function mix(w) {
    return Qt.rgba(bg.r + (fg.r - bg.r) * w, bg.g + (fg.g - bg.g) * w, bg.b + (fg.b - bg.b) * w, 1)
  }
  readonly property real weight: {
    for (var w = 0.72; w < 1.0; w += 0.04)
      if (ratio(mix(w), bg) >= 4.5) return w
    return 1.0
  }
  readonly property color dim: mix(weight)
  readonly property real dimContrast: ratio(dim, bg)
  readonly property real textContrast: ratio(fg, bg)

  // A theme's warning or urgent colour is often too faint as text on its own background. Keep its hue and
  // move it toward the text colour until it reaches 4.5:1 against the darkest card tint it sits on.
  readonly property color surface: mix(0.08)
  function readable(c) {
    for (var w = 0; w <= 1.0001; w += 0.05) {
      var m = Qt.rgba(c.r + (fg.r - c.r) * w, c.g + (fg.g - c.g) * w, c.b + (fg.b - c.b) * w, 1)
      if (ratio(m, surface) >= 4.5 && ratio(m, bg) >= 4.5) return m
    }
    return fg
  }
  readonly property color warn: readable(Commons.Color.warning)
  readonly property color urgent: readable(Commons.Color.urgent)
  readonly property real warnContrast: ratio(warn, surface)
}
