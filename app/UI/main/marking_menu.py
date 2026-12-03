"""Contextual viewport shortcuts, available by clicking or dragging with RMB."""
import math

from PySide6 import QtCore, QtGui, QtWidgets


_DIRECTIONS = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (-1, -1), (1, -1))
_CLOCKWISE = (0, 4, 1, 5, 2, 6, 3, 7)


def directional_action(actions, delta):
    if not actions or delta.manhattanLength() < QtWidgets.QApplication.startDragDistance():
        return None
    angle = math.atan2(delta.y(), delta.x())
    sector = int(round(angle * 4 / math.pi)) % len(_DIRECTIONS)
    return actions[_CLOCKWISE[sector]]


class MarkingPopup(QtWidgets.QFrame):
    def __init__(self, parent, menu, actions):
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint)
        self.menu = menu
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setObjectName('markingMenu')
        self.setAccessibleName('Scene commands')
        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)
        for action, (x, y) in zip(actions, _DIRECTIONS):
            if action is None:
                continue
            button = QtWidgets.QToolButton(self)
            button.setText(action.text())
            button.setIcon(action.icon())
            button.setEnabled(action.isEnabled())
            button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            button.setFocusPolicy(QtCore.Qt.StrongFocus)
            button.setProperty('chrome', True)
            button.clicked.connect(lambda _checked=False, action=action: self.activate(action))
            layout.addWidget(button, 1 + y, 1 + x)
        more = QtWidgets.QToolButton(self)
        more.setText('All commands')
        more.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        more.setMenu(self.menu)
        more.setProperty('chrome', True)
        more.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.menu.setParent(more, QtCore.Qt.Popup)
        self.menu.triggered.connect(lambda _: self.close())
        layout.addWidget(more, 1, 1)
        self.more = more

    def activate(self, action):
        self.close()
        action.trigger()

    def open_at(self, position):
        self.adjustSize()
        screen = QtGui.QGuiApplication.screenAt(position) or self.screen()
        bounds = screen.availableGeometry()
        center = self.more.geometry().center()
        top_left = position - center
        self.move(max(bounds.left(), min(top_left.x(), bounds.right() - self.width() + 1)),
                  max(bounds.top(), min(top_left.y(), bounds.bottom() - self.height() + 1)))
        self.show()
        self.more.setFocus()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)


class MarkingGesture(QtCore.QObject):
    def __init__(self, viewport, build, *, enabled):
        super().__init__(viewport)
        self.viewport = viewport
        self.build = build
        self.enabled = enabled
        self.start = None
        self.popup = None
        viewport.installEventFilter(self)

    def cancel(self):
        active = self.start is not None or self.popup is not None and self.popup.isVisible()
        self.start = None
        if self.popup is not None:
            self.popup.close()
        return active

    def _closed(self):
        self.popup = None

    def open_menu(self, local, delta=None):
        menu, actions = self.build(local)
        if menu.isEmpty():
            menu.deleteLater()
            return
        if delta is not None and (action := directional_action(actions, delta)) is not None and action.isEnabled():
            action.trigger()
            menu.deleteLater()
            return
        if self.popup is not None:
            self.popup.close()
        popup = MarkingPopup(self.viewport, menu, actions)
        self.popup = popup
        popup.destroyed.connect(lambda: self._closed() if self.popup is popup else None)
        popup.open_at(self.viewport.mapToGlobal(local))

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type in (QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate, QtCore.QEvent.UngrabMouse):
            self.start = None
        if event_type == QtCore.QEvent.ContextMenu:
            if event.reason() != QtGui.QContextMenuEvent.Mouse and self.enabled():
                self.open_menu(event.pos())
            return True
        if event_type == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.RightButton and self.enabled():
            self.start = event.position().toPoint()
            return True
        if self.start is None:
            return False
        if event_type == QtCore.QEvent.MouseMove and event.buttons() & QtCore.Qt.RightButton:
            return True
        if event_type == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.RightButton:
            origin, self.start = self.start, None
            self.open_menu(origin, event.position().toPoint() - origin)
            return True
        return False
