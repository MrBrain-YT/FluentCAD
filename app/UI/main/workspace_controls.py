"""Quick actions and responsive viewport controls for the modeling workspace."""
from dataclasses import dataclass

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.icons import chrome_icon, tool_icon


def set_chrome_glyph(button, glyph, palette=None):
    if glyph:
        button.setProperty('chromeGlyph', glyph)
        palette = palette if palette is not None else QtWidgets.QApplication.palette()
        icon = chrome_icon(glyph, palette)
        button.setIcon(icon)
        if (action := button.defaultAction()) is not None:
            action.setIcon(icon)
        if (menu := button.menu()) is not None and menu.property('navigationChrome'):
            menu.setIcon(icon)


def chrome_button(icon, title, callback=None, *, neutral=False):
    button = QtWidgets.QToolButton()
    button.setProperty('chrome', True)
    if neutral:
        set_chrome_glyph(button, icon)
    else:
        button.setIcon(tool_icon(icon))
    button.setIconSize(QtCore.QSize(20, 20))
    button.setToolTip(title)
    button.setAccessibleName(title)
    if callback is not None:
        button.clicked.connect(callback)
    return button


class AboveCanvasMenuButton(QtWidgets.QToolButton):
    """Keep the display menu above the bottom bar, inside the same screen."""

    def _popup_position(self, size):
        origin = self.mapToGlobal(QtCore.QPoint())
        if (screen := self.screen()) is not None:
            available = screen.availableGeometry()
            x = max(available.left(), min(origin.x(), available.right() - size.width() + 1))
            y = max(available.top(), min(origin.y() - size.height(), available.bottom() - size.height() + 1))
            return QtCore.QPoint(x, y)
        return origin - QtCore.QPoint(0, size.height())

    def open_menu(self):
        menu = self.menu()
        if menu is None or menu.isVisible():
            return
        menu.ensurePolished()
        self.setDown(True)
        menu.popup(self._popup_position(menu.sizeHint()))
        # A style can resize the menu during aboutToShow. Pin its final
        # rectangle instead of leaving part of it across the toolbar.
        self.pin_menu()

    def pin_menu(self):
        if self.isDown() and (menu := self.menu()) is not None and menu.isVisible():
            menu.move(self._popup_position(menu.size()))

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            event.accept()
            self.open_menu()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton:
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Space, QtCore.Qt.Key_Down, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            event.accept()
            self.open_menu()
            return
        super().keyPressEvent(event)


@dataclass
class NavigationControl:
    button: QtWidgets.QToolButton
    action: QtGui.QAction | None
    menu: QtWidgets.QMenu | None
    separator: QtWidgets.QFrame | None

    @property
    def overflow_actions(self):
        actions = [self.action] if self.action is not None else []
        if self.menu is not None:
            actions.append(self.menu.menuAction())
        return actions


class ViewportNavigation(QtWidgets.QFrame):
    """Keep the viewport tools centered, folding trailing tools into a menu."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('viewportNavigation')
        self.setAccessibleName('Viewport navigation')
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(3, 2, 3, 2)
        layout.setSpacing(2)
        self.controls = {}
        self.overflow = chrome_button('nav_more', 'More navigation tools', neutral=True)
        self.overflow.setFixedSize(26, 26)
        self.overflow.setIconSize(QtCore.QSize(16, 16))
        self.overflow.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.overflow_menu = QtWidgets.QMenu(self.overflow)
        self.overflow.setMenu(self.overflow_menu)
        self.overflow.hide()
        self._collapsed = None
        parent.installEventFilter(self)

    def add_control(self, identity, icon, title, *, callback=None, checkable=False,
                    menu=None, tooltip=None, section=False, above=False):
        if above and menu is not None and callback is None:
            button = AboveCanvasMenuButton()
            button.setProperty('chrome', True)
            button.setToolTip(tooltip or title)
            menu.aboutToHide.connect(lambda: button.setDown(False))
            button.clicked.connect(button.open_menu)
        else:
            button = chrome_button(icon, tooltip or title, neutral=True)
        action = None
        if menu is None or callback is not None:
            action = QtGui.QAction(title, self)
            action.setCheckable(checkable)
            action.setToolTip(tooltip or title)
            if callback is not None:
                action.triggered.connect(callback)
            button.setDefaultAction(action)
        button.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
        button.setAccessibleName(title)
        button.setIconSize(QtCore.QSize(17, 17))
        button.setFixedSize(34 if menu is not None else 27, 26)
        if menu is not None:
            menu.setTitle(title if action is None else menu.title())
            menu.setProperty('navigationChrome', True)
            button.setMenu(menu)
            button.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup if action is not None
                                else QtWidgets.QToolButton.InstantPopup)
        set_chrome_glyph(button, icon)
        separator = None
        if section:
            separator = QtWidgets.QFrame(self)
            separator.setProperty('role', 'navigationSeparator')
            separator.setFixedSize(1, 18)
            self.layout().addWidget(separator)
        self.layout().addWidget(button)
        self.controls[identity] = NavigationControl(button, action, menu, separator)
        self._collapsed = None
        return button

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.reposition()
        return super().eventFilter(watched, event)

    def sync_overflow_indicator(self):
        hidden = [control for control in self.controls.values() if control.button.isHidden()]
        active = next((control for control in hidden if control.action is not None and
                       (control.action.isChecked() or control.button.property('navigationActive'))), None)
        name = 'More navigation tools'
        if active is not None:
            name += f' · {active.action.text()}'
        self.overflow.setToolTip(name)
        self.overflow.setAccessibleName(name)
        if self.overflow.property('navigationActive') != (active is not None):
            self.overflow.setProperty('navigationActive', active is not None)
            self.overflow.style().unpolish(self.overflow)
            self.overflow.style().polish(self.overflow)

    def set_sketch_mode(self, editing):
        if editing != getattr(self, '_sketch_mode', False):
            self._sketch_mode = editing
            self._collapsed = None
            self.reposition()

    def reposition(self):
        viewport = self.parentWidget()
        layout = self.layout()
        controls = []
        for key, control in self.controls.items():
            if key == 'grid' and getattr(self, '_sketch_mode', False):
                control.button.hide()
            else:
                controls.append(control)
        spacing = layout.spacing()
        margin = 4
        padding = layout.contentsMargins().left() + layout.contentsMargins().right()
        available = max(0, viewport.width() - 2 * margin - padding)
        widths = [item.button.width() + spacing +
                  (item.separator.width() + spacing if item.separator is not None else 0)
                  for item in controls]
        count = len(controls)
        if sum(widths) - spacing > available:
            room = available - self.overflow.width()
            count = 0
            for width in widths:
                if width > room:
                    break
                room -= width
                count += 1
        if self._collapsed != count:
            self._collapsed = count
            self.overflow_menu.clear()
            for index, item in enumerate(controls):
                shown = index < count
                item.button.setVisible(shown)
                if item.separator is not None:
                    item.separator.setVisible(shown)
                if not shown:
                    if item.separator is not None and self.overflow_menu.actions():
                        self.overflow_menu.addSeparator()
                    for action in item.overflow_actions:
                        self.overflow_menu.addAction(action)
            layout.removeWidget(self.overflow)
            layout.addWidget(self.overflow)
            self.overflow.setVisible(count < len(controls))
        self.sync_overflow_indicator()
        self.adjustSize()
        self.move(max(0, (viewport.width() - self.width()) // 2),
                  max(0, viewport.height() - self.height() - 7))
        for control in controls:
            if isinstance(control.button, AboveCanvasMenuButton):
                control.button.pin_menu()
        self.raise_()
