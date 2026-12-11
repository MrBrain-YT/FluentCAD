"""Saved transfer policy and a one-time format picker for the slicer."""
from PySide6 import QtCore, QtWidgets


TRANSFER_FORMATS = (
    ('step', 'Without colors (STEP)', 'Export geometry only without color conversion.'),
    ('color', 'With colors (3MF)', 'Preserve appearance colors when the slicer supports them.'),
)
TRANSFER_POLICIES = (('ask', 'Ask each time'), *((mode, title) for mode, title, _ in TRANSFER_FORMATS))
TRANSFER_SETTING = 'printing/transfer_mode'


def transfer_policy(settings):
    # Existing users keep their explicit STEP/3MF choice; new installs ask.
    value = settings.value(TRANSFER_SETTING, 'ask', str)
    return value if value in dict(TRANSFER_POLICIES) else 'ask'


def project_urls(event):
    return tuple(url.toLocalFile() for url in event.mimeData().urls()
                 if url.isLocalFile() and url.path().casefold().endswith('.fcad'))


class FormatDropButton(QtWidgets.QPushButton):
    files_dropped = QtCore.Signal(object)

    def __init__(self, label, parent=None):
        super().__init__(label, parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(25)

    def dragEnterEvent(self, event):
        if project_urls(event):
            self.setDown(True)
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()

    def dragLeaveEvent(self, event):
        self.setDown(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.setDown(False)
        if paths := project_urls(event):
            event.setDropAction(QtCore.Qt.CopyAction)
            event.accept()
            self.files_dropped.emit(paths)


class TransferDropPanel(QtWidgets.QFrame):
    """Frameless drop choices centred over, but not part of, the foreign HWND."""

    paths_dropped = QtCore.Signal(object, str)
    settings_requested = QtCore.Signal()

    def __init__(self, text, parent=None):
        super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.FramelessWindowHint
                         | QtCore.Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(QtCore.Qt.WA_ShowWithoutActivating)
        self.setObjectName('transferDropPanel')
        self.setAccessibleName(text('Transfer format'))
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.setAutoFillBackground(True)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 8)
        layout.setSpacing(6)
        cards = QtWidgets.QHBoxLayout()
        cards.setSpacing(8)
        layout.addLayout(cards)
        self.settings = FormatDropButton(text('Do not show this window again'), self)
        self.settings.setFlat(True)
        self.settings.setToolTip(text('Open the transfer format setting.'))
        self.settings.clicked.connect(self.settings_requested)
        self.settings.files_dropped.connect(lambda _: self.settings_requested.emit())
        layout.addWidget(self.settings, 0, QtCore.Qt.AlignRight)
        self.targets = {}
        for mode, title, details in TRANSFER_FORMATS:
            button = FormatDropButton(text(title), self)
            button.setToolTip(text(details))
            button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
            button.setFocusPolicy(QtCore.Qt.NoFocus)
            self.targets[mode] = button
            cards.addWidget(button, 1)
            button.files_dropped.connect(lambda paths, mode=mode: self.paths_dropped.emit(paths, mode))

    def show_over(self, viewport):
        width = min(viewport.width(), 640, max(320, round(viewport.width() * .46)))
        height = min(viewport.height(), 330, max(135, round(viewport.height() * .44)))
        center = viewport.mapToGlobal(viewport.rect().center())
        bounds = QtCore.QRect(center.x() - width // 2, center.y() - height // 2, width, height)
        if self.geometry() != bounds:
            self.setGeometry(bounds)
        if self.isHidden():
            self.show()

    def target_at(self, global_position):
        if self.isVisible():
            for mode, target in self.targets.items():
                if target.rect().contains(target.mapFromGlobal(global_position)):
                    return mode
            if self.settings.rect().contains(self.settings.mapFromGlobal(global_position)):
                return 'settings'
        return None

    def highlight(self, target):
        for mode, button in self.targets.items():
            button.setDown(mode == target)
        self.settings.setDown(target == 'settings')

    def hideEvent(self, event):
        self.highlight(None)
        super().hideEvent(event)


class TransferFormatDialog(QtWidgets.QDialog):
    settings_requested = QtCore.Signal()

    def __init__(self, parent, text):
        super().__init__(parent, QtCore.Qt.Tool | QtCore.Qt.WindowCloseButtonHint)
        self.setObjectName('transferFormatDialog')
        self.setWindowTitle(text('Transfer format'))

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        label = QtWidgets.QLabel(text('How should FluentCAD send the model to the slicer?'))
        label.setWordWrap(True)
        layout.addWidget(label)
        self.formats = QtWidgets.QButtonGroup(self)
        self.format_buttons = {}
        cards = QtWidgets.QHBoxLayout()
        layout.addLayout(cards)
        for mode, title, details in TRANSFER_FORMATS:
            button = QtWidgets.QRadioButton(text(title), self)
            button.setProperty('transferFormat', mode)
            button.setToolTip(text(details))
            button.setAccessibleDescription(text(details))
            self.formats.addButton(button)
            self.format_buttons[mode] = button
            cards.addWidget(button, 1)
        self.format_buttons['step'].setChecked(True)

        settings = QtWidgets.QPushButton(text('Do not show this window again'), self)
        settings.setFlat(True)
        settings.setAutoDefault(False)
        settings.clicked.connect(self.settings_requested)
        layout.addWidget(settings, 0, QtCore.Qt.AlignRight)
        buttons = QtWidgets.QDialogButtonBox()
        self.send = buttons.addButton(text('Send model'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.cancel = buttons.addButton(text('Cancel'), QtWidgets.QDialogButtonBox.RejectRole)
        self.send.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.format_buttons['step'].setFocus()

    def selected_format(self):
        return self.formats.checkedButton().property('transferFormat')
