"""A compact, right-anchored overlay that does not resize the viewport."""
from PySide6 import QtCore, QtWidgets


class OperationPanel(QtWidgets.QFrame):
    visibility_changed = QtCore.Signal()
    preferred_width = 320
    edge_margin = 12

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('operationPanel')
        self.title = None
        self.content = None
        self.scroll = None
        self.footer = None
        self.hosted_buttons = None
        self.navigation_size = lambda: (0, 0)
        self.right_reserve = lambda: 0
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

    def share_with_sketch_palette(self, palette):
        self.right_reserve = lambda: 0 if palette.isHidden() else palette.width() + self.edge_margin
        self.visibility_changed.connect(palette.reposition)

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit()

    def reposition(self):
        if not self.title or not self.content or not self.scroll:
            return
        parent = self.parentWidget()
        margin = self.edge_margin
        nav_width, nav_height = (max(0, int(value)) for value in self.navigation_size())
        margins = self.layout().contentsMargins()
        below_top = margin + nav_height
        below_height = parent.height() - below_top - margin
        side_height = parent.height() - 2 * margin
        side_width = parent.width() - 3 * margin - nav_width
        full_width = parent.width() - 2 * margin

        expanded = self.title.isChecked()
        header = max(24, self.title.sizeHint().height())
        content_height = self.content.sizeHint().height() if expanded else 0
        footer_height = self.footer.sizeHint().height() if self.footer is not None and not self.footer.isHidden() else 0
        chrome = header + footer_height + margins.top() + margins.bottom()
        desired = chrome + (content_height + 22 if expanded else 0)
        preferred_width = min(self.preferred_width, max(1, full_width))
        comfortable_width = min(preferred_width, max(240, self.content.minimumSizeHint().width()))
        # Prefer the usual right edge. A short canvas can have more useful
        # room next to the ViewCube than below it. Fit the actual header and
        # footer before giving the scrolling form the remaining height.
        row_height = max(24, self.content.fontMetrics().height() + 8)
        useful_height = min(desired, chrome + 3 * row_height)
        beside = (below_height < useful_height and side_height > below_height
                  and side_width >= comfortable_width)
        if below_height < chrome and side_height >= chrome and side_width >= min(200, preferred_width):
            beside = True
        top = margin if beside else below_top
        available_height = max(1, side_height if beside else below_height)
        width = min(preferred_width, max(1, side_width)) if beside else preferred_width
        height = min(available_height, desired)
        if self.property('verticallyCentered'):
            top = max(top, (parent.height() - height) // 2)
        right = parent.width() - margin - (nav_width + margin if beside else 0)
        if (reserve := self.right_reserve()) > 0:
            # The palette is already at the right edge. Reserve its footprint
            # plus the gutter; keep clear of the cube even in a short view.
            right = parent.width() - margin - max(reserve, nav_width + margin)
            width = min(preferred_width, max(1, right - margin))
            height = min(max(1, side_height), desired)
            top = max(margin, (parent.height() - height) // 2) if self.property('verticallyCentered') else margin
        geometry = QtCore.QRect(max(0, right - width), top, width, max(1, height))
        if self.geometry() != geometry:
            self.setGeometry(geometry)
        self.raise_()

    def host_buttons(self, dialog):
        layout = dialog.layout()
        if self.footer is None or not isinstance(layout, QtWidgets.QBoxLayout):
            return
        buttons = next((layout.itemAt(i).widget() for i in range(layout.count())
                        if isinstance(layout.itemAt(i).widget(), QtWidgets.QDialogButtonBox)), None)
        if buttons is None:
            return
        self.hosted_buttons = dialog, layout.indexOf(buttons), buttons
        layout.removeWidget(buttons)
        self.footer.layout().addWidget(buttons)
        self.footer.show()

    def return_buttons(self, dialog):
        if self.hosted_buttons is None or self.hosted_buttons[0] is not dialog:
            return
        _, index, buttons = self.hosted_buttons
        self.hosted_buttons = None
        self.footer.layout().removeWidget(buttons)
        dialog.layout().insertWidget(index, buttons)
        self.footer.hide()

    def queue_reposition(self):
        self.reposition()
        if not self._layout_timer.isActive():
            self._layout_timer.start(0)
