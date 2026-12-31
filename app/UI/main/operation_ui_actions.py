"""Fit the original dialog actions in the fixed area below the form."""

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from UI.main.button_labels import wrapped_text as _wrapped_text
from UI.main.icons import chrome_icon


class OperationActions(QtWidgets.QScrollArea):
    """Pin the button box. Very tall multi-action groups can scroll independently."""

    def __init__(self, panel):
        super().__init__(panel)
        self.setObjectName('operationActions')
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setWidgetResizable(True)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.hide()
        footer = panel.footer
        layout = panel.layout()
        index = layout.indexOf(footer)
        layout.removeWidget(footer)
        self.setWidget(footer)
        layout.insertWidget(index, self)
        footer.layout().setContentsMargins(10, 6, 10, 6)
        footer.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.box = None
        self.captions = {}
        self.originals = {}

    def host(self, box):
        self.box = box
        self.orientation = box.orientation()
        self.policy = box.sizePolicy()
        palette = self.palette()
        palette.setColor(QtGui.QPalette.WindowText, palette.highlightedText().color())
        self.check = chrome_icon('finish', palette)
        palette.setColor(QtGui.QPalette.WindowText, palette.color(QtGui.QPalette.Disabled, QtGui.QPalette.Text))
        disabled = chrome_icon('finish', palette)
        for size in disabled.availableSizes():
            self.check.addPixmap(disabled.pixmap(size), QtGui.QIcon.Disabled)
        roles = QtWidgets.QDialogButtonBox
        for button in box.buttons():
            primary = box.buttonRole(button) in (roles.AcceptRole, roles.ApplyRole, roles.YesRole)
            add_icon = primary and button.icon().isNull()
            self.originals[button] = button.minimumHeight(), button.property('operationPrimary'), add_icon
            if primary:
                button.setProperty('operationPrimary', True)
                if add_icon:
                    button.setIcon(self.check)
        self.widget().layout().addWidget(box)
        box.show()
        self.widget().show()
        self.show()
        self.verticalScrollBar().setValue(0)

    def release(self):
        self.hide()
        self.widget().hide()
        self.widget().layout().removeWidget(self.box)
        for button, (height, primary, added_icon) in self.originals.items():
            if isValid(button):
                button.removeEventFilter(self)
                button.setMinimumHeight(height)
                button.setProperty('operationPrimary', primary)
                if added_icon and button.icon().cacheKey() == self.check.cacheKey():
                    button.setIcon(QtGui.QIcon())
        self.originals.clear()
        self.captions.clear()
        if self.box.orientation() != self.orientation:
            self.box.setOrientation(self.orientation)
        self.box.setSizePolicy(self.policy)
        self.box = None

    def fit(self, width, limit):
        box = self.box
        margins = self.widget().layout().contentsMargins() + self.widget().contentsMargins()
        available = max(1, width - margins.left() - margins.right())
        buttons = [button for button in box.buttons() if not button.isHidden()]
        row = sum(button.sizeHint().width() for button in buttons)
        row += max(0, len(buttons) - 1) * box.layout().spacing()
        direction = QtCore.Qt.Vertical if row > available else self.orientation
        if box.orientation() != direction:
            box.setOrientation(direction)
            box.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        # A vertical stack can gain a scrollbar as a caption wraps. Reserve
        # its width before measuring so the layout converges in a single pass.
        if direction == QtCore.Qt.Vertical:
            available -= self.verticalScrollBar().sizeHint().width()
        for button in buttons:
            if not isinstance(button, QtWidgets.QPushButton) or button not in self.originals:
                continue
            height = self.originals[button][0]
            if button.sizeHint().width() > available:
                caption = _wrapped_text(button, available)
                if button not in self.captions:
                    button.installEventFilter(self)
                self.captions[button] = caption
                height = max(height, button.sizeHint().height() +
                             caption.count('\n') * button.fontMetrics().lineSpacing())
            elif button in self.captions:
                button.removeEventFilter(self)
                del self.captions[button]
            if button.minimumHeight() != height:
                button.setMinimumHeight(height)
        height = min(self.widget().sizeHint().height(), limit)
        if self.height() != height or self.minimumHeight() != height:
            self.setFixedHeight(height)
        return height

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Paint and watched in self.captions:
            option = QtWidgets.QStyleOptionButton()
            watched.initStyleOption(option)
            option.text = self.captions[watched]
            painter = QtWidgets.QStylePainter(watched)
            try:
                painter.drawControl(QtWidgets.QStyle.CE_PushButton, option)
            finally:
                painter.end()
            return True
        return super().eventFilter(watched, event)
