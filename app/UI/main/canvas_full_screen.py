"""Full-screen workspace with restoration of the previous window mode."""
from PySide6 import QtCore, QtGui

from UI.main.icons import tool_icon


class CanvasFullScreen(QtCore.QObject):
    def __init__(self, window, translate=None):
        super().__init__(window)
        self.translate = translate or (lambda value: value)
        self.previous_state = QtCore.Qt.WindowNoState
        self.previous_geometry = QtCore.QByteArray()
        self.previous_rect = QtCore.QRect()
        self.previous_screen = None
        self.command = QtGui.QAction(self)
        self.command.setIcon(tool_icon('fit'))
        self.command.setProperty('commandId', 'full_screen')
        self.command.triggered.connect(self.toggle)
        self.sync()

    def active(self):
        return bool(self.parent().windowState() & QtCore.Qt.WindowFullScreen)

    def sync(self):
        # Also connected to QMenu.aboutToShow: native state changes such as
        # window-manager transitions must not leave the menu caption stale.
        label = 'Exit Full Screen' if self.active() else 'Enter Full Screen'
        self.command.setText(self.translate(label))
        self.command.setToolTip(self.translate(label))
        self.command.setProperty('shellOriginal', label)
        self.command.setProperty('shellDisplay', self.command.text())

    def toggle(self):
        return self.exit() if self.active() else self.enter()

    def enter(self):
        if self.active():
            return False
        window = self.parent()
        self.previous_state = window.windowState() & QtCore.Qt.WindowMaximized
        self.previous_geometry = window.saveGeometry()
        self.previous_rect = QtCore.QRect(window.geometry())
        self.previous_screen = window.screen()
        window.showFullScreen()
        self.sync()
        return True

    def exit(self):
        if not self.active():
            return False
        window = self.parent()
        screen = window.screen()
        restore_exact = (screen is not None and screen is self.previous_screen
                         and self.previous_rect.isValid()
                         and screen.availableGeometry().intersects(self.previous_rect))
        if restore_exact:
            # Serialized Qt geometry can round/clamp positions at fractional
            # DPI. The logical rect on an unchanged screen is authoritative.
            window.showNormal()
            window.setGeometry(self.previous_rect)
        else:
            window.showNormal()
            if not self.previous_geometry.isEmpty():
                window.restoreGeometry(self.previous_geometry)
        if self.previous_state & QtCore.Qt.WindowMaximized:
            window.showMaximized()
        self.previous_geometry = QtCore.QByteArray()
        self.previous_rect = QtCore.QRect()
        self.previous_screen = None
        self.previous_state = QtCore.Qt.WindowNoState
        self.sync()
        return True
