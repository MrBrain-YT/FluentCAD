"""Two-level viewport marking menu with both pointer and RMB stroke input."""
from collections.abc import Callable
from dataclasses import dataclass
import math

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.icons import tool_icon
from UI.main.palette_ui_text import menu_translator
from UI.main.palette_ui_widgets import bounded_position, shortcut_text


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
    translate: Callable[[str], str] = str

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
    """Anchor all eight directions to the hub, independently of label widths."""

    chosen = QtCore.Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.highlight = None
        self.hub = None
        self.buttons = {}
        self.step = max(37, self.fontMetrics().height() + 19)

    def preferred_size(self, max_width):
        tall = any(_DIRECTIONS[slot][1] for slot in self.buttons)
        width = 0
        for slot, button in self.buttons.items():
            x, y = _DIRECTIONS[slot]
            offset = self._offset(x, y)
            ideal = button.sizeHint().width()
            width = max(width, 2 * (ideal + offset) if x else ideal)
        return QtCore.QSize(min(max_width, max(width, 240)), self.step * (6 if tall else 1) + 6)

    def _offset(self, x, y):
        if not x:
            return 0
        return round(self.step * (1.28 if y else 2.03))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        center = self.rect().center()
        self.hub.move(center - self.hub.rect().center())
        for slot, button in self.buttons.items():
            x, y = _DIRECTIONS[slot]
            offset = min(self.width() // 4, self._offset(x, y))
            width = min(button.sizeHint().width(), self.width() // 2 - offset if x else self.width())
            height = self.step - 4
            dx = x * (offset + width / 2)
            dy = y * self.step * (1.4 if x else 2.5)
            rect = QtCore.QRect(0, 0, width, height)
            rect.moveCenter(center + QtCore.QPoint(round(dx), round(dy)))
            button.setGeometry(rect)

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
        point = QtCore.QPointF(point)
        for slot, button in self.buttons.items():
            if button.geometry().contains(point.toPoint()):
                return slot if button.isEnabled() else None
        delta = point - QtCore.QPointF(self.hub.geometry().center())
        # A click in a distant transparent corner must not invoke a command.
        if math.hypot(delta.x(), delta.y()) > self.step * 2.2:
            return None
        slot = direction(delta, self.hub.width() / 2)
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
        center = self.hub.geometry().center()
        palette = self.palette()
        with QtGui.QPainter(self) as painter:
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            for slot, button in self.buttons.items():
                x, y = _DIRECTIONS[slot]
                # Meet the inner edge of each label, even with translated text
                # or a narrow viewport. Leave the model visible between arms.
                rect = button.geometry()
                target = rect.center()
                if x:
                    target.setX(rect.left() if x > 0 else rect.right())
                elif y:
                    target.setY(rect.top() if y > 0 else rect.bottom())
                active = slot == self.highlight
                color = palette.link().color() if active else palette.mid().color()
                painter.setPen(QtGui.QPen(color, 2 if active else 1))
                painter.drawLine(center, target)


class MenuButton(QtWidgets.QToolButton):
    """Preserve native button focus/hover while aligning menu icons and labels."""

    def __init__(self, parent, *, radial=False):
        super().__init__(parent)
        self.radial = radial
        self.shortcut_label = ''
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        side = 19 if self.radial else 16
        self.setIconSize(QtCore.QSize(side, side))

    def sizeHint(self):
        metrics = self.fontMetrics()
        extra = 0 if self.radial and self.icon().isNull() else self.iconSize().width() + 7
        if self.shortcut_label:
            extra += metrics.horizontalAdvance(self.shortcut_label) + 18
        if self.menu():
            extra += 18
        height = max(30, metrics.height() + 12) if self.radial else max(20, metrics.height() + 4)
        return QtCore.QSize(metrics.horizontalAdvance(self.text()) + extra + (22 if self.radial else 12), height)

    def minimumSizeHint(self):
        return QtCore.QSize(0, self.sizeHint().height())

    def paintEvent(self, event):
        option = QtWidgets.QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ''
        option.icon = QtGui.QIcon()
        option.features = QtWidgets.QStyleOptionToolButton.None_
        with QtWidgets.QStylePainter(self) as painter:
            painter.drawComplexControl(QtWidgets.QStyle.CC_ToolButton, option)
            margin = 9 if self.radial else 5
            rect = self.rect().adjusted(margin, 0, -margin, 0)
            if not self.icon().isNull():
                icon_rect = QtCore.QRect(QtCore.QPoint(rect.x(), (rect.height() - self.iconSize().height()) // 2),
                                         self.iconSize())
                self.icon().paint(painter, icon_rect,
                                  QtCore.Qt.AlignCenter,
                                  QtGui.QIcon.Normal if self.isEnabled() else QtGui.QIcon.Disabled)
            if not self.icon().isNull() or not self.radial:
                rect.adjust(self.iconSize().width() + 7, 0, 0, 0)
            metrics = self.fontMetrics()
            if self.menu():
                arrow = QtWidgets.QStyleOption()
                arrow.initFrom(self)
                arrow.rect = QtCore.QRect(rect.right() - 11, rect.center().y() - 5, 11, 11)
                painter.drawPrimitive(QtWidgets.QStyle.PE_IndicatorArrowRight, arrow)
                rect.adjust(0, 0, -18, 0)
            if self.shortcut_label:
                painter.setPen(self.palette().placeholderText().color())
                painter.drawText(rect, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter, self.shortcut_label)
                rect.adjust(0, 0, -metrics.horizontalAdvance(self.shortcut_label) - 12, 0)
            painter.setPen(self.palette().buttonText().color())
            painter.drawText(rect, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                             metrics.elidedText(self.text(), QtCore.Qt.ElideRight, max(0, rect.width())))


class ContextList(QtWidgets.QScrollArea):
    """Keep the visible rows and the pointer target in sync inside the translucent popup."""

    def __init__(self, parent):
        super().__init__(parent)
        self._hover_point = None
        self._hovered = None
        self.setAttribute(QtCore.Qt.WA_Hover)

    def _set_hover(self, point):
        self._hover_point = point
        button = self.viewport().childAt(point) if point is not None else None
        if not isinstance(button, MenuButton):
            button = None
        if button is self._hovered:
            return
        # Moving the rows under a stationary mouse produces no enter/leave pair.
        if self._hovered is not None:
            self._hovered.setAttribute(QtCore.Qt.WA_UnderMouse, False)
            self._hovered.update()
        self._hovered = button
        if button is not None:
            button.setAttribute(QtCore.Qt.WA_UnderMouse, True)
            button.update()

    def event(self, event):
        if event.type() in (QtCore.QEvent.HoverEnter, QtCore.QEvent.HoverMove):
            self._set_hover(self.viewport().mapFrom(self, event.position().toPoint()))
        elif event.type() == QtCore.QEvent.HoverLeave:
            self._set_hover(None)
        return super().event(event)

    def wheelEvent(self, event):
        # A trackpad can send a wheel event without a preceding mouse move.
        self._set_hover(event.position().toPoint())
        if dy := event.pixelDelta().y():
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - dy)
        else:
            super().wheelEvent(event)
        event.accept()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self._set_hover(self._hover_point)
        # Updating the viewport alone skips its opaque child. In a translucent
        # popup that can leave old pixels everywhere except the exposed strip.
        if self.widget() is not None:
            self.widget().update()


class MarkingPopup(QtWidgets.QFrame):
    def __init__(self, parent, commands):
        super().__init__(parent, QtCore.Qt.Popup | QtCore.Qt.FramelessWindowHint | QtCore.Qt.NoDropShadowWindowHint)
        self.commands = commands
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        self.setObjectName('markingMenu')
        self.translate = menu_translator(commands.translate)
        self.setAccessibleName(self.translate('Viewport marking menu'))
        self.setStyleSheet("""
            QToolButton#markingHub { border: 1px solid palette(mid); background: palette(base);
                border-radius: 14px; padding: 0; font-size: 17px; }
            QToolButton#markingHub:focus { border-color: palette(link); }
            QToolButton#markingHub:hover { background: palette(alternate-base); }
            QToolButton#markingCommand { border-radius: 2px; background: palette(base); }
            QToolButton#markingCommand[pointerSector="true"], QToolButton#markingCommand:focus,
            QToolButton#markingContextItem:focus { border: 1px solid palette(highlight);
                background: palette(alternate-base); }
            QToolButton#markingCommand:disabled { background: palette(base); }
            QFrame#markingDivider { border: 0; background: palette(mid); }
        """)
        self.anchor = None
        self._opening = True
        self.second = False
        self.radial_buttons = {}
        # The 3D view gives its QMenu a native window. Reparenting that menu
        # here forces native siblings inside this translucent popup. Windows
        # then moves the scrollbar but keeps showing the old command pixels.
        # Keep the action owner outside the popup and tie only its lifetime to it.
        self.destroyed.connect(commands.context.deleteLater)
        self.commands.context.triggered.connect(self._context_triggered)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(7, 7, 7, 7)
        layout.setSpacing(4)
        layout.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)
        self.pages = QtWidgets.QStackedWidget(self)
        self.primary, self.primary_hub = self._radial_page(False)
        self.pages.addWidget(self.primary)
        if commands.sketch is not None:
            self.sketch, self.sketch_hub = self._radial_page(True)
            self.pages.addWidget(self.sketch)
        layout.addWidget(self.pages, 0, QtCore.Qt.AlignHCenter)

        context = ContextList(self)
        context.setObjectName('markingContext')
        context.setWidgetResizable(True)
        context.setFrameShape(QtWidgets.QFrame.NoFrame)
        context.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        rows = QtWidgets.QWidget(context)
        rows.setObjectName('markingContextRows')
        listing = QtWidgets.QVBoxLayout(rows)
        listing.setContentsMargins(2, 2, 2, 2)
        listing.setSpacing(0)
        self.context_buttons = []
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
                # Keyboard popup() can bypass the parent QMenu's trigger chain.
                action.menu().triggered.connect(self._context_triggered)
            else:
                button.clicked.connect(lambda checked=False, a=action: self.activate(a))
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self.context_buttons.append(button)
            button.installEventFilter(self)
            listing.addWidget(button)
        if listing.count() and isinstance(listing.itemAt(listing.count() - 1).widget(), QtWidgets.QFrame):
            sep = listing.takeAt(listing.count() - 1).widget()
            sep.deleteLater()
        context.setWidget(rows)
        context.setAccessibleName(self.translate('Additional viewport commands'))
        context.setFocusPolicy(QtCore.Qt.NoFocus)
        layout.addWidget(context, 0, QtCore.Qt.AlignHCenter)
        self.context_rows = rows
        self.context_list = context
        if not listing.count():
            context.hide()

    def _divider(self, layout):
        divider = QtWidgets.QFrame(self)
        divider.setFrameShape(QtWidgets.QFrame.HLine)
        divider.setObjectName('markingDivider')
        divider.setFixedHeight(1)
        layout.addWidget(divider)

    def _button(self, action, parent, style):
        radial = isinstance(parent, RadialPage)
        button = MenuButton(parent, radial=radial)
        button.setObjectName(style)
        title = self.translate(action.text().replace('&', ''))
        button.setText(title)
        button.setIcon(action.icon())
        button.setEnabled(action.isEnabled())
        button.setAccessibleName(title)
        shortcut = shortcut_text(action)
        button.setProperty('shortcutLabel', shortcut)
        if not radial:
            button.shortcut_label = shortcut
        reason = action.property('contextDisabledReason')
        hint = title + (f'  ({shortcut})' if shortcut else '')
        button.setToolTip(f'{hint}\n{reason}' if reason else hint)
        button.setAccessibleDescription(reason or shortcut)
        return button

    def _radial_page(self, second):
        page = RadialPage(self)
        hub = QtWidgets.QToolButton(page)
        hub.setFixedSize(28, 28)
        hub.setText('×')
        hub.setAccessibleName(self.translate('Dismiss marking menu'))
        hub.setToolTip(hub.accessibleName() + ' (Esc)')
        hub.setObjectName('markingHub')
        hub.setFocusPolicy(QtCore.Qt.StrongFocus)
        if second:
            hub.setText('‹')
            hub.setAccessibleName(self.translate('Back to primary commands'))
            hub.setToolTip(hub.accessibleName() + ' (Backspace)')
            hub.clicked.connect(lambda: self.show_level(False, focus=True))
        else:
            hub.clicked.connect(self.close)
        page.hub = hub
        hub.installEventFilter(self)
        for index, action in enumerate(self.commands.actions_for(second)):
            is_branch = not second and index == SOUTH and self.commands.sketch is not None
            if not is_branch and (action is None or not action.isVisible()):
                continue
            if is_branch:
                button = MenuButton(page, radial=True)
                button.setObjectName('markingCommand')
                button.setIcon(tool_icon('sketch'))
                button.setText(self.translate('Sketch') + '  ›')
                button.setAccessibleName(self.translate('Sketch commands'))
                button.setToolTip(button.accessibleName())
                button.setProperty('markingLevel', True)
                button.clicked.connect(lambda: self.show_level(True, focus=True))
            else:
                button = self._button(action, page, 'markingCommand')
                button.clicked.connect(lambda checked=False, a=action: self.activate(a))
            button.setProperty('sectorIndex', index)
            button.installEventFilter(self)
            page.buttons[index] = button
            self.radial_buttons[second, index] = button
        page.chosen.connect(lambda slot: page.buttons[slot].click())
        return page, hub

    def eventFilter(self, watched, event):
        page = watched.parentWidget()
        if event.type() == QtCore.QEvent.Enter and isinstance(page, RadialPage):
            index = watched.property('sectorIndex') if watched.isEnabled() else None
            page.set_highlight(index)
            if watched.property('markingLevel') and not self._opening:
                QtCore.QTimer.singleShot(0, self, lambda: self.show_level(True))
        elif event.type() == QtCore.QEvent.FocusIn:
            if isinstance(page, RadialPage):
                page.set_highlight(watched.property('sectorIndex'))
            else:
                self.pages.currentWidget().set_highlight(None)
                # Keep a partially visible command fixed between press and release.
                if event.reason() != QtCore.Qt.MouseFocusReason:
                    self.context_list.ensureWidgetVisible(watched, 0, 3)
        elif event.type() == QtCore.QEvent.ShortcutOverride:
            # A viewport WidgetWithChildrenShortcut can otherwise fire behind
            # the popup, leaving the marking menu open over the next command.
            if event.key() in (QtCore.Qt.Key_Escape, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter,
                               QtCore.Qt.Key_Space) or self._bound_button(event) is not None:
                event.accept()
                return True
        elif event.type() == QtCore.QEvent.KeyPress and self._navigate(watched, event):
            return True
        return super().eventFilter(watched, event)

    def _bound_button(self, event):
        sequence = QtGui.QKeySequence(event.keyCombination()).toString(QtGui.QKeySequence.NativeText)
        if sequence:
            for button in (*self.pages.currentWidget().buttons.values(), *self.context_buttons):
                if button.property('shortcutLabel') == sequence:
                    return button
        return None

    def _navigate(self, watched, event):
        key = event.key()
        if key == QtCore.Qt.Key_Escape:
            self.close()
            return True
        if key == QtCore.Qt.Key_Backspace:
            if self.second:
                self.show_level(False, focus=True)
            else:
                self.hub.setFocus()
            return True
        page = self.pages.currentWidget()
        rows = [button for button in self.context_buttons if button.isEnabled()]
        sectors = [page.buttons[i] for i in _CLOCKWISE if i in page.buttons and page.buttons[i].isEnabled()]
        if key in (QtCore.Qt.Key_Tab, QtCore.Qt.Key_Backtab):
            cycle = [self.hub, *rows, *sectors]
            step = -1 if key == QtCore.Qt.Key_Backtab or event.modifiers() & QtCore.Qt.ShiftModifier else 1
            cycle[(cycle.index(watched) + step) % len(cycle)].setFocus()
            return True
        if key in (QtCore.Qt.Key_Enter, QtCore.Qt.Key_Return, QtCore.Qt.Key_Space) or (
                key == QtCore.Qt.Key_Right and watched.menu()):
            if menu := watched.menu():
                menu.popup(watched.mapToGlobal(QtCore.QPoint(watched.width(), 0)))
                first = next((a for a in menu.actions() if a.isEnabled() and a.isVisible() and not a.isSeparator()), None)
                if first is not None:
                    menu.setActiveAction(first)
            elif not event.isAutoRepeat():
                watched.click()
            return True
        if rows and key in (QtCore.Qt.Key_Home, QtCore.Qt.Key_End, QtCore.Qt.Key_PageDown, QtCore.Qt.Key_PageUp):
            if key in (QtCore.Qt.Key_Home, QtCore.Qt.Key_End):
                index = 0 if key == QtCore.Qt.Key_Home else len(rows) - 1
            elif watched in rows:
                step = max(1, self.context_list.viewport().height() // watched.height() - 1)
                index = rows.index(watched) + (step if key == QtCore.Qt.Key_PageDown else -step)
            else:
                index = 0 if key == QtCore.Qt.Key_PageDown else len(rows) - 1
            rows[max(0, min(len(rows) - 1, index))].setFocus()
            return True
        arrows = {QtCore.Qt.Key_Left: WEST, QtCore.Qt.Key_Right: EAST,
                  QtCore.Qt.Key_Up: NORTH, QtCore.Qt.Key_Down: SOUTH}
        if key not in arrows:
            if button := self._bound_button(event):
                if not event.isAutoRepeat():
                    button.click()
                return True
            return False
        direction_key = arrows[key]
        if watched in rows:
            step = {NORTH: -1, SOUTH: 1}.get(direction_key, 0)
            index = rows.index(watched) + step
            (rows[index] if step and 0 <= index < len(rows) else self.hub).setFocus()
            return True

        # Walk a compass grid. Right then Up selects north-east. From the
        # lower edge Down moves into the scrollable list, skipping disabled rows.
        slot = watched.property('sectorIndex')
        x, y = _DIRECTIONS[slot] if slot is not None else (0, 0)
        dx, dy = _DIRECTIONS[direction_key]
        target = (x + dx, y + dy)
        if target == (0, 0):
            self.hub.setFocus()
        elif target in _DIRECTIONS and (button := page.buttons.get(_DIRECTIONS.index(target))) in sectors:
            button.setFocus()
        elif rows and direction_key == SOUTH:
            rows[0].setFocus()
        elif rows and direction_key == NORTH and self.layout().direction() == QtWidgets.QBoxLayout.BottomToTop:
            rows[-1].setFocus()
        return True

    def show_level(self, second, *, focus=False):
        if second == self.second or self.commands.sketch is None or not self.isVisible():
            return
        self.pages.currentWidget().set_highlight(None)
        self.second = second
        self.pages.setCurrentIndex(int(second))
        if focus:
            self.hub.setFocus()

    @property
    def hub(self):
        return self.sketch_hub if self.second else self.primary_hub

    def _context_triggered(self, action):
        if self.isVisible() and action.menu() is None and not action.isSeparator():
            self.close()

    def activate(self, action):
        if action.isEnabled() and action.isVisible():
            self.close()
            action.trigger()

    def _place(self):
        self.layout().activate()
        position = self.anchor - self.pages.geometry().center()
        self.move(bounded_position(position, self.size(), self.bounds))

    def open_at(self, position):
        self.anchor = QtCore.QPoint(position)
        screen = QtGui.QGuiApplication.screenAt(position) or self.screen()
        self.bounds = screen.availableGeometry()
        self.ensurePolished()
        max_width = max(1, self.bounds.width() - 14)
        # Both levels use the same dimensions, so opening Sketch never moves
        # the hub, including when a long translated label is present.
        size = self.primary.preferred_size(max_width)
        if self.commands.sketch is not None:
            size = size.expandedTo(self.sketch.preferred_size(max_width))
        self.pages.setFixedSize(size)
        if self.context_buttons:
            ideal = self.context_rows.sizeHint()
            self.context_rows.setMinimumHeight(ideal.height())
            border = 2 * self.context_list.frameWidth()
            maximum = min(300, max(1, self.bounds.height() - size.height() - 18))
            height = min(ideal.height() + border, maximum)
            if height < ideal.height() + border:
                # End the initial viewport between rows, even with separators.
                listing = self.context_rows.layout()
                margins = listing.contentsMargins()
                used = margins.top() + margins.bottom() + border - listing.spacing()
                for i in range(listing.count()):
                    used += listing.itemAt(i).sizeHint().height() + listing.spacing()
                    if used > maximum:
                        break
                    height = used
                self.context_list.verticalScrollBar().setSingleStep(
                    self.context_buttons[0].sizeHint().height() + listing.spacing())
            scroll = self.style().pixelMetric(QtWidgets.QStyle.PM_ScrollBarExtent) if height < ideal.height() + border else 0
            self.context_list.setFixedSize(min(max_width, max(212, ideal.width() + scroll + border)), height)
            # If possible keep the hub at the cursor by unfolding upward.
            above = position.y() - self.bounds.top()
            below = self.bounds.bottom() - position.y()
            up = below < size.height() // 2 + height + 11 and above > below
            self.layout().setDirection(QtWidgets.QBoxLayout.BottomToTop if up else QtWidgets.QBoxLayout.TopToBottom)
        self.resize(self.layout().sizeHint().boundedTo(self.bounds.size()))
        self._place()
        self.show()
        self._place()
        self.hub.setFocus()
        QtCore.QTimer.singleShot(0, self, self._ready)

    def _ready(self):
        self._opening = False

    def keyPressEvent(self, event):
        if self._navigate(self.focusWidget() or self.hub, event):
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
            if action is not None and action.isVisible() and action.isEnabled():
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
                point = event.pos()
                if point == QtCore.QPoint(-1, -1):
                    point = self.viewport.rect().center()
                self.open_menu(point)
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
