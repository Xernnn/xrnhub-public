import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Search everything, over the desktop: opened by its key or the Omarchy menu's Search row
// (`omarchy-shell shell toggle @USER@.xrnsearch`). It takes the menu's colours, as Emojis does.
Item {
  id: root

  property var shell: null
  property var manifest: null
  property bool opened: false

  function open(payloadJson) {
    root.opened = true
    body.open()
  }

  function close() {
    root.opened = false
    body.close()
  }

  function dismiss() {
    if (root.shell && typeof root.shell.hide === "function" && root.manifest && root.shell.hide(root.manifest.id)) return
    root.close()
  }

  OverlayWindow {
    id: panel
    shown: root.opened
    // The Omarchy menu's own name for it, so Hyprland's rule that such panels open at once holds here
    // too, with nothing added to anyone's configuration.
    WlrLayershell.namespace: "omarchy-menu"

    Rectangle {
      anchors.fill: parent
      color: Commons.Color.menu.scrim
    }

    MouseArea {
      anchors.fill: parent
      onClicked: root.dismiss()
    }

    BorderSurface {
      id: card
      width: Math.min(Style.space(620), panel.width - Style.gapsOut * 2)
      height: body.implicitHeight + contentTopInset + contentBottomInset
      anchors.horizontalCenter: parent.horizontalCenter
      // By its top, so the box stays where it is as the rows come and go.
      y: Math.max(Style.gapsOut, Math.min(Math.round(panel.height * 0.18), panel.height - height - Style.gapsOut))
      radius: Style.cornerRadius
      color: Commons.Color.menu.background
      borderSpec: Border.surfaceSpec("menu", "border", Commons.Color.menu.border, Math.max(1, Style.space(2)))
      padding: Style.spacing.panelPadding

      MouseArea { anchors.fill: parent; onClicked: {} }

      SearchBody {
        id: body
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.topMargin: card.contentTopInset
        anchors.leftMargin: card.contentLeftInset
        anchors.rightMargin: card.contentRightInset
        command: [Quickshell.env("HOME") + "/.local/bin/xrn-search", "--serve"]
        onDismissed: root.dismiss()
      }
    }
  }
}
