import QtQuick
import Quickshell.Io
import Quickshell.Widgets
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "SearchModel.js" as SearchModel

// The box and its rows, and the helper they're asked of. It knows nothing of the window it's in
// (Search.qml), so it can be drawn without one.
//
// The helper runs while this is open. What's typed goes to it on its input, never in an argument, and
// what it finds is a stranger's words: every Text here is PlainText.
Item {
  id: root

  property var command: []
  readonly property string query: SearchModel.question(input.text + input.preeditText)

  property bool active: false
  property int asked: 0
  property string askedFor: ""
  property var mail: null
  property var hub: null
  property bool drawn: false
  property bool offline: false
  property var shown: []
  property int index: -1

  signal dismissed()

  implicitHeight: column.implicitHeight

  function open() {
    root.active = true
    clear()
    input.text = ""
    root.offline = false
    if (!helper.running) helper.start()
    Qt.callLater(function() { input.forceActiveFocus() })
  }

  function close() {
    root.active = false
    asking.stop()
    settling.stop()
    clear()
    input.text = ""
    // The end of its input ends it, once it has opened what it was asked to.
    helper.stdinEnabled = false
  }

  function clear() {
    root.askedFor = ""
    root.mail = null
    root.hub = null
    root.drawn = false
    root.shown = []
    root.index = -1
  }

  function ask() {
    if (!root.active || root.query === root.askedFor) return
    if (!root.query) {
      settling.stop()
      clear()
      return
    }
    // The rows there are stay until there are others.
    root.askedFor = root.query
    root.asked += 1
    root.mail = null
    root.hub = null
    root.drawn = false
    if (!helper.running) {
      root.offline = true
      return
    }
    helper.say({ id: root.asked, q: root.query, limit: SearchModel.EACH })
    settling.restart()
  }

  function take(line) {
    var said = SearchModel.read(line)
    if (!root.active || !said || said.id !== root.asked || !root.askedFor) return
    if (said.from === "mail") root.mail = said
    else {
      root.hub = said
      root.offline = said.offline
    }
    if (root.drawn || (root.mail && root.hub)) draw()
  }

  // The first rows for what was typed wait a moment for both answers; what comes after that is put
  // round the row that's selected.
  function draw() {
    settling.stop()
    if (!root.mail && !root.hub) {
      settling.restart()
      return
    }
    pointerGate.reset()
    var fresh = SearchModel.rows(root.mail, root.hub)
    var placed = root.drawn ? SearchModel.settle(fresh, root.shown, root.index) : { rows: fresh, index: SearchModel.first(fresh) }
    root.drawn = true
    root.shown = placed.rows
    root.index = placed.index
  }

  function move(step) {
    pointerGate.reset()
    root.index = SearchModel.next(root.shown, root.index < 0 && step < 0 ? 0 : root.index, step)
  }

  function openRow(at) {
    var row = root.shown[at]
    if (!row || !row.open) return
    helper.say({ open: row.open })
    root.dismissed()
  }

  onQueryChanged: asking.restart()

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  PointerMoveGate {
    id: pointerGate
    referenceItem: root
  }

  Timer { id: asking; interval: 40; onTriggered: root.ask() }
  Timer { id: settling; interval: 150; onTriggered: root.draw() }

  Process {
    id: helper

    property bool wanted: false

    function start() {
      stdinEnabled = true
      running = true
    }

    function say(message) {
      if (running) write(JSON.stringify(message) + "\n")
    }

    command: root.command
    stdinEnabled: true
    stdout: SplitParser { onRead: function(line) { root.take(line) } }
    onRunningChanged: {
      if (running || !root.active) return
      // Opened again while the last one was still ending; or it isn't installed, or it fell over, and
      // then it isn't started over and over.
      if (!stdinEnabled) Qt.callLater(start)
      else root.offline = true
    }
  }

  Column {
    id: column
    width: parent.width
    spacing: Style.spacing.md

    Item {
      width: parent.width
      height: Math.max(Style.space(34), Style.font.title + Style.spacing.controlPaddingY * 2)

      FilterInput {
        id: input
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: Style.spacing.rowPaddingX
        anchors.rightMargin: Style.spacing.rowPaddingX
        anchors.verticalCenter: parent.verticalCenter
        maximumLength: SearchModel.LONGEST
        color: Commons.Color.menu.text
        font.family: Style.font.menuFamily
        font.pixelSize: Style.font.heading
        keyHandler: keys
        Accessible.role: Accessible.EditableText
        Accessible.name: strings.t("placeholder")
      }

      Text {
        textFormat: Text.PlainText
        anchors.fill: input
        verticalAlignment: Text.AlignVCenter
        visible: !input.text && !input.preeditText
        text: strings.t("placeholder")
        color: Commons.Color.menu.text
        opacity: 0.58
        font.family: Style.font.menuFamily
        font.pixelSize: Style.font.heading
        elide: Text.ElideRight
      }

      Item {
        id: keys
        Keys.onPressed: function(event) {
          if (event.key === Qt.Key_Escape) root.dismissed()
          else if (event.key === Qt.Key_Up || event.key === Qt.Key_Backtab) root.move(-1)
          else if (event.key === Qt.Key_Down || event.key === Qt.Key_Tab) root.move(1)
          else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) root.openRow(root.index)
          else return
          event.accepted = true
        }
      }
    }

    Column {
      width: parent.width
      visible: root.shown.length > 0

      Repeater {
        model: root.shown

        Rectangle {
          id: row

          required property int index
          required property var modelData
          readonly property bool selected: index === root.index

          width: parent.width
          height: Math.max(Style.space(40), words.implicitHeight + Style.spacing.md * 2)
          radius: Style.cornerRadius
          color: selected ? Commons.Color.menu.selectedBackground : "transparent"
          opacity: modelData.open ? 1 : 0.45
          Accessible.role: Accessible.ListItem
          Accessible.name: modelData.jump ? words.jumpText : modelData.pieces.map(function(p) { return p.text }).join("")

          // Qt's SVG leaves out the clip that rounds a tile's corners (rx 24 of 100), so it's done here.
          ClippingRectangle {
            id: tile
            anchors.left: parent.left
            anchors.leftMargin: Style.spacing.rowPaddingX
            anchors.verticalCenter: parent.verticalCenter
            width: Style.space(22)
            height: width
            radius: width * 0.24
            color: "transparent"

            Image {
              anchors.fill: parent
              sourceSize: Qt.size(width * 2, height * 2)
              source: Qt.resolvedUrl("apps/" + row.modelData.tile + ".svg")
            }
          }

          Column {
            id: words

            readonly property string jumpText: strings.t("in." + row.modelData.tile).replace("%1", function() { return row.modelData.jump })

            anchors.left: tile.right
            anchors.leftMargin: Style.spacing.rowPaddingX
            anchors.right: figure.visible ? figure.left : parent.right
            anchors.rightMargin: Style.spacing.rowPaddingX
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.spacing.xxs

            Row {
              id: title
              width: parent.width

              Repeater {
                model: row.modelData.jump ? [{ text: words.jumpText, hit: false }] : row.modelData.pieces

                Text {
                  required property var modelData
                  textFormat: Text.PlainText
                  text: modelData.text
                  width: Math.max(0, Math.min(implicitWidth, title.width - x))
                  color: row.selected ? Commons.Color.menu.selectedText : Commons.Color.menu.text
                  font.family: Style.font.menuFamily
                  font.pixelSize: Style.font.title
                  font.bold: modelData.hit
                  elide: Text.ElideRight
                }
              }
            }

            Text {
              textFormat: Text.PlainText
              width: parent.width
              visible: text !== ""
              text: row.modelData.sub
              color: Commons.Color.menu.text
              opacity: 0.6
              font.family: Style.font.menuFamily
              font.pixelSize: Style.font.bodySmall
              elide: Text.ElideRight
            }
          }

          Text {
            id: figure
            textFormat: Text.PlainText
            anchors.right: parent.right
            anchors.rightMargin: Style.spacing.rowPaddingX
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(implicitWidth, parent.width / 3)
            visible: text !== ""
            text: row.modelData.figure
            color: Commons.Color.menu.text
            font.family: Style.font.menuFamily
            font.pixelSize: Style.font.title
            elide: Text.ElideRight
          }

          MouseArea {
            id: pointer
            anchors.fill: parent
            hoverEnabled: true
            enabled: Boolean(row.modelData.open)
            cursorShape: Qt.PointingHandCursor
            onPositionChanged: function(mouse) {
              if (pointerGate.moved(pointer, mouse)) root.index = row.index
            }
            onClicked: root.openRow(row.index)
          }
        }
      }
    }

    Text {
      textFormat: Text.PlainText
      anchors.left: parent.left
      anchors.leftMargin: Style.spacing.rowPaddingX
      visible: text !== ""
      text: root.offline ? strings.t("offline") : root.drawn && !root.shown.some(function(row) { return !row.jump }) ? strings.t("none") : ""
      color: Commons.Color.menu.text
      opacity: 0.6
      bottomPadding: Style.spacing.sm
      font.family: Style.font.menuFamily
      font.pixelSize: Style.font.bodySmall
    }
  }
}
