"""Two-level viewport marking menu with both pointer and RMB stroke input."""
from dataclasses import dataclass
import math

from PySide6 import QtCore, QtGui, QtWidgets


EAST, SOUTH, WEST, NORTH, SOUTH_EAST, SOUTH_WEST, NORTH_WEST, NORTH_EAST = range(8)
_DIRECTIONS = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (-1, -1), (1, -1))
_CLOCKWISE = (EAST, SOUTH_EAST, SOUTH, SOUTH_WEST, WEST, NORTH_WEST, NORTH, NORTH_EAST)
_SKETCH_ENTRY = SOUTH


def direction(delta, minimum):
    if delta.x() ** 2 + delta.y() ** 2 < minimum ** 2:
        return None
    sector = round(math.atan2(delta.y(), delta.x()) * 4 / math.pi) % 8
    return _CLOCKWISE[sector]


@dataclass
class MarkingCommands:
    context: QtWidgets.QMenu
    primary: list
    sketch: list | None = None

    def actions_for(self, second):
        return self.sketch if second and self.sketch is not None else self.primary


class MarkingStroke:
    """Latch the sketch level at the first south crossing, not on release.

    Events can be coalesced, so split the first segment at the entry radius.
    This gives a straight-down stroke the same meaning with or without moves.
    """

    def __init__(self, origin, threshold):
        self.origin = origin
        self.threshold = threshold
        self.branch = None
        self.first = None

    def update(self, point, *, allow_sketch):
        delta = point - self.origin
        if self.first is None:
            self.first = direction(delta, self.threshold)
            if allow_sketch and self.first == _SKETCH_ENTRY:
                length = math.hypot(delta.x(), delta.y())
                self.branch = self.origin + delta * (self.threshold / length)
        if self.branch is not None:
            return True, direction(point - self.branch, self.threshold)
        return False, direction(delta, self.threshold)


class RadialPage(QtWidgets.QWidget):
    """Draw the hovered sector behind the individual command buttons."""

    chosen = QtCore.Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.highlight = None
        self.hub = None
        self.buttons = {}

    def set_highlight(self, slot):
        if slot == self.highlight:
            return
        old, self.highlight = self.highlight, slot
        for index in {old, slot}:
            if button := self.buttons.get(index):
                button.setProperty('pointerSector', index == slot)
                button.style().unpolish(button)
                button.style().polish(button)
        self.update()

    def sector_at(self, point):
        slot = direction(point - QtCore.QPointF(self.hub.geometry().center()), 14)
        button = self.buttons.get(slot)
        return slot if button is not None and button.isEnabled() else None

    def mouseMoveEvent(self, event):
        self.set_highlight(self.sector_at(event.position()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        slot = self.sector_at(event.position())
        if event.button() == QtCore.Qt.LeftButton and slot is not None:
            self.chosen.emit(slot)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        self.set_highlight(None)
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.highlight is None or self.hub is None:
            return
        origin = QtCore.QPointF(self.hub.geometry().center())
        x, y = _DIRECTIONS[self.highlight]
        angle = -math.degrees(math.atan2(y, x))
        # An elliptical wedge fits rectangular menus without reaching into
        # the independent context list below the toolbar.
        rx, ry = max(1, self.width() * .49), max(1, self.height() * .49)
        ellipse = QtCore.QRectF(origin.x() - rx, origin.y() - ry, 2 * rx, 2 * ry)
        path = QtGui.QPainterPath(origin)
        path.arcTo(ellipse, angle - 23, 46)
        path.closeSubpath()
        color = self.palette().color(QtGui.QPalette.Highlight)
        color.setAlpha(82)
        with QtGui.QPainter(self) as painter:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.fillPath(path, color)


class MarkingPopup(QtWidgets.QFrame):
    def __init__(self, parent, commands):
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint | QtCore.Qt.NoDropShadowWindowHint)
        self.commands = commands
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setObjectName('markingMenu')
        self.setAccessibleName('Viewport marking menu')
        self.anchor = None
        self.second = False
        self.radial_buttons = {}
        self.commands.context.setParent(self, QtCore.Qt.Popup)
        self.commands.context.triggered.connect(self._context_triggered)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(7, 7, 7, 7)
        layout.setSpacing(4)
        self.pages = QtWidgets.QStackedWidget(self)
        self.primary, self.primary_hub = self._radial_page(False)
        self.pages.addWidget(self.primary)
        if commands.sketch is not None:
            self.sketch, self.sketch_hub = self._radial_page(True)
            self.pages.addWidget(self.sketch)
        layout.addWidget(self.pages)

        context = QtWidgets.QScrollArea(self)
        context.setObjectName('markingContext')
        context.setWidgetResizable(True)
        context.setFrameShape(QtWidgets.QFrame.NoFrame)
        context.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        rows = QtWidgets.QWidget(context)
        rows.setObjectName('markingContextRows')
        listing = QtWidgets.QVBoxLayout(rows)
        listing.setContentsMargins(0, 1, 0, 0)
        listing.setSpacing(0)
        for action in commands.context.actions():
            if not action.isVisible():
                continue
            if action.isSeparator():
                if listing.count() and not isinstance(listing.itemAt(listing.count() - 1).widget(), QtWidgets.QFrame):
                    self._divider(listing)
                continue
            button = self._button(action, rows, 'markingContextItem')
            if action.menu() is not None:
                button.setMenu(action.menu())
                button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
                button.setText(action.text() + '   ›')
            else:
                button.clicked.connect(lambda checked=False, a=action: self.activate(a))
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            listing.addWidget(button)
        if listing.count() and isinstance(listing.itemAt(listing.count() - 1).widget(), QtWidgets.QFrame):
            sep = listing.takeAt(listing.count() - 1).widget()
            sep.deleteLater()
        context.setWidget(rows)
        context.setAccessibleName('Additional viewport commands')
        layout.addWidget(context, 0, QtCore.Qt.AlignHCenter)
        self.context_rows = rows
        self.context_list = context
        if not listing.count():
            context.hide()

    def _divider(self, layout):
        divider = QtWidgets.QFrame(self)
        divider.setFrameShape(QtWidgets.QFrame.HLine)
        divider.setObjectName('markingDivider')
        layout.addWidget(divider)

    def _button(self, action, parent, style):
        button = QtWidgets.QToolButton(parent)
        button.setObjectName(style)
        button.setText(action.text())
        button.setIcon(action.icon())
        button.setEnabled(action.isEnabled())
        button.setAccessibleName(action.text())
        button.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        button.setFocusPolicy(QtCore.Qt.StrongFocus)
        return button

    def _radial_page(self, second):
        page = RadialPage(self)
        grid = QtWidgets.QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(4)
        hub = QtWidgets.QToolButton(page)
        hub.setText('×')
        hub.setAccessibleName('Dismiss marking menu')
        hub.setToolTip('Dismiss (Esc)')
        hub.setObjectName('markingHub')
        hub.setFocusPolicy(QtCore.Qt.StrongFocus)
        if second:
            hub.setText('‹')
            hub.setAccessibleName('Back to primary commands')
            hub.setToolTip('Back to primary commands (Esc closes)')
            hub.clicked.connect(lambda: self.show_level(False, focus=True))
        else:
            hub.clicked.connect(self.close)
        grid.addWidget(hub, 1, 1, QtCore.Qt.AlignCenter)
        page.hub = hub
        hub.installEventFilter(self)
        for index, (action, (x, y)) in enumerate(zip(self.commands.actions_for(second), _DIRECTIONS)):
            is_branch = not second and index == SOUTH and self.commands.sketch is not None
            if action is None and not is_branch:
                continue
            if is_branch:
                button = QtWidgets.QToolButton(page)
                button.setObjectName('markingCommand')
                label = 'Sketch  ›'
                button.setText(label)
                button.setAccessibleName('Sketch commands')
                button.setFocusPolicy(QtCore.Qt.StrongFocus)
                button.setProperty('markingLevel', True)
                button.clicked.connect(lambda: self.show_level(True, focus=True))
            else:
                button = self._button(action, page, 'markingCommand')
                button.clicked.connect(lambda checked=False, a=action: self.activate(a))
            button.setProperty('sectorIndex', index)
            button.installEventFilter(self)
            page.buttons[index] = button
            self.radial_buttons[second, index] = button
            grid.addWidget(button, 1 + y, 1 + x, QtCore.Qt.AlignCenter)
        page.chosen.connect(lambda slot: page.buttons[slot].click())
        return page, hub

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Enter and isinstance(watched.parentWidget(), RadialPage):
            index = watched.property('sectorIndex') if watched.isEnabled() else None
            watched.parentWidget().set_highlight(index)
            if watched.property('markingLevel'):
                QtCore.QTimer.singleShot(0, self, lambda: self.show_level(True))
        return super().eventFilter(watched, event)

    def show_level(self, second, *, focus=False):
        if second == self.second or self.commands.sketch is None or not self.isVisible():
            return
        self.pages.currentWidget().set_highlight(None)
        self.second = second
        self.pages.setCurrentIndex(int(second))
        # Moving the hub to the branch itself would synthesize a spurious
        # Back hover. Keep the radial center fixed across levels instead.
        self._place()
        if focus:
            self.hub.setFocus()

    @property
    def hub(self):
        return self.sketch_hub if self.second else self.primary_hub

    def _context_triggered(self, action):
        if action.menu() is None and not action.isSeparator():
            self.close()

    def activate(self, action):
        if action.isEnabled():
            self.close()
            action.trigger()

    def _place(self):
        self.layout().activate()
        center = self.hub.mapTo(self, self.hub.rect().center())
        position = self.anchor - center
        bounds = self.bounds
        self.move(max(bounds.left(), min(position.x(), bounds.right() - self.width() + 1)),
                  max(bounds.top(), min(position.y(), bounds.bottom() - self.height() + 1)))

    def open_at(self, position):
        self.anchor = position
        screen = QtGui.QGuiApplication.screenAt(position) or self.screen()
        self.bounds = screen.availableGeometry()
        self.pages.setMaximumWidth(max(1, self.bounds.width() - 14))
        available_rows_height = self.bounds.height() - self.pages.sizeHint().height() - 26
        if not self.context_list.isHidden():
            ideal = self.context_rows.sizeHint()
            scroll_width = self.style().pixelMetric(QtWidgets.QStyle.PM_ScrollBarExtent)
            self.context_list.setFixedWidth(min(max(156, ideal.width() + scroll_width), self.bounds.width() - 14))
            self.context_list.setFixedHeight(max(25, min(220, available_rows_height, ideal.height())))
        self.adjustSize()
        self._place()
        self.show()
        self._place()
        self.hub.setFocus()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape:
            self.close()
            event.accept()
        else:
            super().keyPressEvent(event)


class MarkingGesture(QtCore.QObject):
    def __init__(self, viewport, build, *, enabled, has_sketch_level=lambda: False,
                 navigation_press=lambda _event: False):
        super().__init__(viewport)
        self.viewport = viewport
        self.build = build
        self.enabled = enabled
        self.has_sketch_level = has_sketch_level
        self.navigation_press = navigation_press
        self.stroke = None
        self.popup = None
        viewport.installEventFilter(self)

    def cancel(self):
        active = self.stroke is not None or self.popup is not None and self.popup.isVisible()
        self.stroke = None
        if self.popup is not None:
            self.popup.close()
        return active

    def _closed(self):
        self.popup = None

    def open_menu(self, local, stroke=None, endpoint=None):
        commands = self.build(local)
        if stroke is not None:
            second, index = stroke.update(endpoint, allow_sketch=commands.sketch is not None)
            actions = commands.actions_for(second)
            action = actions[index] if index is not None else None
            if action is not None and action.isEnabled():
                action.trigger()
                commands.context.deleteLater()
                return
        else:
            second = False
        if not any(commands.primary) and commands.sketch is None and commands.context.isEmpty():
            commands.context.deleteLater()
            return
        if self.popup is not None:
            self.popup.close()
        popup = MarkingPopup(self.viewport, commands)
        self.popup = popup
        popup.destroyed.connect(lambda: self._closed() if self.popup is popup else None)
        popup.open_at(self.viewport.mapToGlobal(local))
        if second:
            popup.show_level(True, focus=True)

    def eventFilter(self, watched, event):
        event_type = event.type()
        if event_type in (QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate, QtCore.QEvent.UngrabMouse):
            self.stroke = None
        if event_type == QtCore.QEvent.ContextMenu:
            if event.reason() != QtGui.QContextMenuEvent.Mouse and self.enabled():
                self.open_menu(event.pos())
            return True
        if event_type == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.RightButton and self.enabled():
            if self.navigation_press(event):
                self.stroke = None
                return False
            self.stroke = MarkingStroke(event.position(), max(16, QtWidgets.QApplication.startDragDistance()))
            return True
        if self.stroke is None:
            return False
        if event_type == QtCore.QEvent.MouseMove and event.buttons() & QtCore.Qt.RightButton:
            self.stroke.update(event.position(), allow_sketch=self.has_sketch_level())
            return True
        if event_type == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.RightButton:
            stroke, self.stroke = self.stroke, None
            if self.enabled():
                self.open_menu(stroke.origin.toPoint(), stroke, event.position())
            return True
        return False
