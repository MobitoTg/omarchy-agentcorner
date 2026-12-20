import QtQuick
import Quickshell.Io

// The system's file chooser. Any number of files can be picked; they arrive together, in one picked().
Process {
  id: root
  property string title
  signal picked(var paths)
  command: ["omarchy-file-select", "--multiple", "--title", title]
  stdout: StdioCollector {
    onStreamFinished: {
      var paths = text.split("\n").filter(function(p) { return p !== "" })
      if (paths.length > 0) root.picked(paths)
    }
  }
}
