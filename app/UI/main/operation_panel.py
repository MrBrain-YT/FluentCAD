"""A compact, right-anchored overlay that does not resize the viewport."""
from PySide6 import QtCore, QtWidgets


PANEL_MARGIN = 12


def viewport_panel_geometry(parent, navigation_size, preferred_width, desired_height,
                            minimum_width, chrome_height, useful_height):
    """Anchor a panel under the ViewCube, or alongside it on short canvases."""
    margin = PANEL_MARGIN
    nav_width, nav_height = (max(0, int(value)) for value in navigation_size)
    below_top = margin + nav_height
    below_height = parent.height() - below_top - margin
    side_height = parent.height() - 2 * margin
    side_width = parent.width() - 3 * margin - nav_width
    width = min(preferred_width, max(1, parent.width() - 2 * margin))
    beside = (below_height < useful_height and side_height > below_height
              and side_width >= min(width, minimum_width))
    if below_height < chrome_height and side_height >= chrome_height and side_width >= min(200, width):
        beside = True
    top = margin if beside else below_top
    right = parent.width() - margin - (nav_width + margin if beside else 0)
    width = min(width, max(1, side_width)) if beside else width
    height = min(max(1, side_height if beside else below_height), desired_height)
    return QtCore.QRect(max(0, right - width), top, width, max(1, height))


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
        from UI.main.panel_tab_navigation import PanelTabNavigation
        self.tab_navigation=PanelTabNavigation(self)
        self.navigation_size = lambda: (0, 0)
        self._layout_timer = QtCore.QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self.reposition)
        parent.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QtCore.QEvent.Resize, QtCore.QEvent.Show):
            self.reposition()
        elif watched is self.content and event.type() == QtCore.QEvent.LayoutRequest and not self.isHidden():
            self.queue_reposition()
        return super().eventFilter(watched, event)

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit()

    def _active_width_preference(self):
        layout = self.content.layout()
        if layout is not None:
            for index in range(layout.count() - 1, -1, -1):
                widget = layout.itemAt(index).widget()
                if widget is not None and not widget.isHidden():
                    return getattr(widget, 'operation_panel_preferred_width', None)
        return None

    def reposition(self):
        if not self.title or not self.content or not self.scroll:
            return
        margins = self.layout().contentsMargins()
        expanded = self.title.isChecked()
        header = max(24, self.title.sizeHint().height())
        content_height = self.content.sizeHint().height() if expanded else 0
        footer_height = self.footer.sizeHint().height() if self.footer is not None and not self.footer.isHidden() else 0
        chrome = header + footer_height + margins.top() + margins.bottom()
        desired = chrome + content_height + (22 if expanded else 0)
        row_height = max(24, self.content.fontMetrics().height() + 8)
        content_minimum = self.content.minimumSizeHint().width()
        width_preference = self._active_width_preference()
        if width_preference is None:
            width = self.preferred_width
            scrollbar = QtCore.Qt.ScrollBarAlwaysOff
        else:
            width = max(width_preference, content_minimum + margins.left() + margins.right()
                        + self.scroll.verticalScrollBar().sizeHint().width())
            scrollbar = QtCore.Qt.ScrollBarAsNeeded
        if self.scroll.horizontalScrollBarPolicy() != scrollbar:
            self.scroll.setHorizontalScrollBarPolicy(scrollbar)
        geometry = viewport_panel_geometry(
            self.parentWidget(), self.navigation_size(), width, desired,
            max(240, content_minimum), chrome, min(desired, chrome + 3 * row_height))
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        self.raise_()

    def host_buttons(self, widget):
        self.tab_navigation.start(widget,self.footer,self.scroll)
        layout = widget.layout()
        if self.footer is None or not isinstance(layout, (QtWidgets.QBoxLayout, QtWidgets.QFormLayout)):
            return
        if self.hosted_buttons is not None:
            self.return_buttons(self.hosted_buttons[0])
            self.tab_navigation.start(widget,self.footer,self.scroll)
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
            self.footer.layout().addWidget(buttons)
            buttons.show()
            self.footer.show()
            return

    def return_buttons(self, widget):
        if self.tab_navigation.dialog is widget:
            self.tab_navigation.stop()
        if self.hosted_buttons is None or self.hosted_buttons[0] is not widget:
            return
        _, index, buttons = self.hosted_buttons
        self.hosted_buttons = None
        self.footer.layout().removeWidget(buttons)
        buttons.setParent(widget)
        if isinstance(layout := widget.layout(), QtWidgets.QFormLayout):
            layout.insertRow(index, buttons)
        else:
            layout.insertWidget(index, buttons)
        self.footer.hide()

    def queue_reposition(self):
        self.reposition()
        if not self._layout_timer.isActive():
            self._layout_timer.start(0)
