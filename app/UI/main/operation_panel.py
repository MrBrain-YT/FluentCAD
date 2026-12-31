"""Right-anchored command card with a stationary header and action row."""
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from UI.main.operation_ui_actions import OperationActions
from UI.main.operation_ui_fields import choice_event, prepare_fields, translate_choices, translate_feedback
from UI.main.operation_ui_header import OperationHeader
from UI.main.panel_tab_navigation import PanelTabNavigation


PANEL_MARGIN = 12


def viewport_panel_geometry(parent, navigation_size, preferred_width, desired_height,
                            minimum_width, chrome_height, useful_height, *,
                            browser=None, navigation=None):
    """Anchor a panel under the ViewCube, or alongside it on short canvases."""
    margin = min(PANEL_MARGIN, parent.width() // 4, parent.height() // 4)
    nav_width, nav_height = (max(0, int(value)) for value in navigation_size)
    right = parent.width() - margin
    bottom = parent.height() - margin
    gap = 8

    def candidate(x_end, y):
        x = max(margin, x_end - preferred_width)
        end = bottom
        if navigation and x < navigation.right() + gap and x_end > navigation.left() - gap:
            end = min(end, navigation.top() - gap)
        if browser and x < browser.right() + gap and y < browser.bottom() + gap:
            # Keep the command to the right of the tree, or below its last
            # visible row on a portrait viewport with very little width.
            room = x_end - browser.right() - 1 - gap
            if room >= min(preferred_width, minimum_width):
                x = browser.right() + 1 + gap
            elif end - browser.bottom() - gap >= useful_height:
                y = browser.bottom() + 1 + gap
            elif room >= 180:
                x = browser.right() + 1 + gap
        return QtCore.QRect(x, y, max(1, x_end - x), max(1, min(desired_height, end - y)))

    rect = candidate(right, margin + nav_height)
    if nav_height and rect.height() < useful_height:
        side = candidate(right - nav_width - margin, margin)
        minimum = min(rect.width(), minimum_width)
        if rect.height() < chrome_height:
            minimum = min(minimum, 200)
        if side.height() > rect.height() and side.width() >= minimum:
            rect = side
        elif rect.height() < chrome_height:
            # Even a scrollable strip alongside the cube is preferable to a
            # title and actions off-screen when the canvas is unusually small.
            if side.width() >= 120 and side.height() >= chrome_height:
                rect = side
            else:
                rect = candidate(right, margin)
    return rect


class OperationPanel(QtWidgets.QFrame):
    visibility_changed = QtCore.Signal()
    preferred_width = 320

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('operationPanel')
        self.title = None
        self.content = None
        self.scroll = None
        self.footer = None
        self.hosted_buttons = None
        self.tab_navigation = PanelTabNavigation(self)
        self.header = None
        self.action_area = None
        self._locale = None
        self._siblings = {}
        self.navigation_size = lambda: (0, 0)
        self._layout_timer = QtCore.QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self.reposition)
        parent.installEventFilter(self)

    def eventFilter(self, watched, event):
        kind = event.type()
        if isinstance(watched, QtWidgets.QComboBox):
            return choice_event(watched, event)
        if watched is self.parentWidget() and kind in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.queue_reposition()
        elif not self.isHidden() and (
                (watched in (self.content, self.footer) and kind == QtCore.QEvent.LayoutRequest)
                or (watched in self._siblings.values() and kind in (
                    QtCore.QEvent.Move, QtCore.QEvent.Resize, QtCore.QEvent.Show, QtCore.QEvent.Hide))):
            # Layout requests can arrive in the middle of a form or toolbar
            # change. Measure the settled layout once on the next event pass.
            self._layout_timer.start(0)
        return super().eventFilter(watched, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange, QtCore.QEvent.PaletteChange,
                            QtCore.QEvent.DevicePixelRatioChange) and hasattr(self, '_layout_timer'):
            self._layout_timer.start(0)

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit()

    def _obstacle(self, name):
        sibling = self._siblings.get(name)
        if sibling is None or not isValid(sibling):
            sibling = self.parentWidget().findChild(QtWidgets.QWidget, name, QtCore.Qt.FindDirectChildrenOnly)
            if sibling is None:
                return None
            self._siblings[name] = sibling
            sibling.installEventFilter(self)
        return None if sibling.isHidden() else sibling.geometry()

    def _active_width_preference(self):
        layout = self.content.layout()
        if layout is not None:
            for index in range(layout.count() - 1, -1, -1):
                widget = layout.itemAt(index).widget()
                if widget is not None and not widget.isHidden():
                    return getattr(widget, 'operation_panel_preferred_width', None)
        return None

    def _prepare_chrome(self):
        if self.header is None:
            self.header = OperationHeader(self.title)
            self.scroll.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
            if self.footer is not None:
                self.footer.installEventFilter(self)
        if self.title.objectName() == 'operationTitle':
            self.title.setMinimumHeight(max(32, self.title.fontMetrics().height() + 14))
        self.header.refresh()
        language = self.header.language
        dialog = self.tab_navigation.dialog
        if language is not None and dialog is not None and isValid(dialog):
            if self._locale != language.locale:
                self._locale = language.locale
                translate_choices(dialog, language)
            translate_feedback(dialog, language)

    def reposition(self):
        if not self.title or not self.content or not self.scroll:
            return
        self._prepare_chrome()
        margins = self.layout().contentsMargins()
        expanded = self.title.isChecked()
        inset = margins.left() + margins.right() + 2 * self.frameWidth()
        header = max(24, self.title.minimumHeight(), self.title.sizeHint().height())
        header += margins.top() + margins.bottom() + 2 * self.frameWidth()
        row_height = max(24, self.content.fontMetrics().height() + 8)
        content_minimum = max(self.content.minimumWidth(), self.content.minimumSizeHint().width())
        vbar = self.scroll.verticalScrollBar().sizeHint().width()
        hbar = self.scroll.horizontalScrollBar().sizeHint().height()
        frame = self.scroll.frameWidth() * 2
        width_preference = self._active_width_preference()
        width = max(width_preference or self.preferred_width, content_minimum + inset + frame + vbar)
        if width_preference is None:
            title_width = self.title.sizeHint().width() + inset
            if not self.header.close.isHidden():
                title_width += self.header.close.width() + 8
            width = max(width, min(420, title_width))
            # A very wide table must not consume the entire modeling canvas.
            width = min(width, max(420, self.fontMetrics().averageCharWidth() * 56))
        # Pick an available column once. The form and action captions must
        # both be measured at that column's width, including when collapsed.
        footer = self.hosted_buttons is not None
        header += max(0, self.layout().spacing()) * (int(expanded) + int(footer))
        chrome = header + (row_height + 12 if footer else 0)
        hint = max(0, self.content.sizeHint().height()) if expanded else 0
        geometry = viewport_panel_geometry(
            self.parentWidget(), self.navigation_size(), width, self.parentWidget().height(), 240, chrome,
            chrome + min(hint, 3 * row_height), browser=self._obstacle('modelBrowserPanel'),
            navigation=self._obstacle('viewportNavigation'))
        inner = geometry.width() - inset
        chrome = header
        if footer:
            limit = geometry.height() - header
            if expanded:
                limit = min(limit, max(row_height + 12, limit - min(hint, 2 * row_height)))
            chrome += self.action_area.fit(inner, max(1, limit))
        available = max(1, inner - frame)
        horizontal = content_minimum > available - vbar
        policy = QtCore.Qt.ScrollBarAsNeeded if horizontal or width_preference else QtCore.Qt.ScrollBarAlwaysOff
        if self.scroll.horizontalScrollBarPolicy() != policy:
            self.scroll.setHorizontalScrollBarPolicy(policy)
        body = 0
        if expanded:
            # QScrollArea can initially retain its vertical bar when the
            # previous form was taller. Leave room for a possible extra line.
            wrapped = self.content.heightForWidth(max(available - vbar, content_minimum))
            height = wrapped if wrapped >= 0 else self.content.sizeHint().height()
            body = max(self.content.minimumSizeHint().height(), height) + frame
            if content_minimum > available:
                body += hbar
        geometry.setHeight(min(geometry.height(), chrome + body))
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        self.raise_()

    def host_buttons(self, widget):
        if self.hosted_buttons is not None:
            self.return_buttons(self.hosted_buttons[0])
        self.tab_navigation.start(widget, self.footer, self.scroll)
        self._locale = None
        self._prepare_chrome()
        prepare_fields(widget, self)
        layout = widget.layout()
        if self.footer is None or not isinstance(layout, (QtWidgets.QBoxLayout, QtWidgets.QFormLayout)):
            return
        for i in range(layout.count()):
            buttons = layout.itemAt(i).widget()
            if not isinstance(buttons, QtWidgets.QDialogButtonBox):
                continue
            if isinstance(layout, QtWidgets.QFormLayout):
                row, role = layout.getWidgetPosition(buttons)
                if role != QtWidgets.QFormLayout.SpanningRole:
                    continue
                layout.takeRow(row)
            else:
                row = i
                layout.removeWidget(buttons)
            self.hosted_buttons = widget, row, buttons
            if self.action_area is None:
                self.action_area = OperationActions(self)
            self.action_area.host(buttons)
            self.header.set_cancel(next((b for b in buttons.buttons()
                                         if buttons.buttonRole(b) == QtWidgets.QDialogButtonBox.RejectRole), None))
            self.queue_reposition()
            return

    def return_buttons(self, widget):
        if self.tab_navigation.dialog is widget:
            for field in widget.findChildren(QtWidgets.QComboBox):
                field.removeEventFilter(self)
            self.tab_navigation.stop()
        if self.hosted_buttons is None or self.hosted_buttons[0] is not widget:
            return
        _, index, buttons = self.hosted_buttons
        self.hosted_buttons = None
        self.header.set_cancel(None)
        self.action_area.release()
        buttons.setParent(widget)
        if isinstance(layout := widget.layout(), QtWidgets.QFormLayout):
            layout.insertRow(index, buttons)
        else:
            layout.insertWidget(index, buttons)

    def queue_reposition(self):
        self.reposition()
        if not self._layout_timer.isActive():
            self._layout_timer.start(0)
