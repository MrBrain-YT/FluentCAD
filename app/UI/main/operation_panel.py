"""A compact, right-anchored overlay that does not resize the viewport."""
from PySide6 import QtCore, QtWidgets


class OperationPanel(QtWidgets.QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('operationPanel')
        self.title = None
        self.content = None
        self.scroll = None
        self.footer = None
        self.hosted_buttons = None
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

    def reposition(self):
        if not self.title or not self.content or not self.scroll:
            return
        parent = self.parentWidget()
        margin = 12
        nav_width, nav_height = self.navigation_size()
        top = margin + max(0, int(nav_height))
        left_of_navigation = top + 48 > parent.height() - margin
        available_width = max(1, parent.width() - 2 * margin - (int(nav_width) + margin if left_of_navigation else 0))
        if left_of_navigation:
            top = margin
        available_height = max(1, parent.height() - top - margin)
        width = min(320, available_width)
        header = max(24, self.title.sizeHint().height())
        content_height = self.content.sizeHint().height() if self.title.isChecked() else 0
        footer_height = self.footer.sizeHint().height() if self.footer is not None and not self.footer.isHidden() else 0
        height = min(available_height, header + content_height + footer_height + (24 if self.title.isChecked() else 2))
        if self.property('verticallyCentered'):
            top = max(top, (parent.height() - height) // 2)
        right = parent.width() - margin - (int(nav_width) + margin if left_of_navigation else 0)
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
