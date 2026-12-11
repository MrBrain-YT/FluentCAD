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


class TransferDropPanel(QtWidgets.QWidget):
    """Two direct drop targets outside the native slicer viewport."""

    paths_dropped = QtCore.Signal(object, str, bool)
    choose_requested = QtCore.Signal(str, bool)

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setObjectName('transferDropPanel')
        self.setAccessibleName(text('Transfer format'))
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(2, 0, 2, 0)
        layout.setSpacing(1)
        cards = QtWidgets.QHBoxLayout()
        cards.setSpacing(5)
        layout.addLayout(cards)
        self.remember = QtWidgets.QCheckBox(text('Do not show this window again'), self)
        self.remember.setToolTip(text('Remember the next format you choose.'))
        layout.addWidget(self.remember, 0, QtCore.Qt.AlignRight)
        self.targets = {}
        for mode, title, details in TRANSFER_FORMATS:
            button = FormatDropButton(text(title), self)
            button.setToolTip(text(details))
            button.setAccessibleDescription(text('Drop a .fcad file here or click to choose one.'))
            self.targets[mode] = button
            cards.addWidget(button, 1)
            button.files_dropped.connect(
                lambda paths, mode=mode: self.paths_dropped.emit(paths, mode, self.remember.isChecked()))
            button.clicked.connect(
                lambda _checked=False, mode=mode: self.choose_requested.emit(mode, self.remember.isChecked()))

    def format_at(self, global_position):
        if self.isVisible():
            for mode, target in self.targets.items():
                if target.isVisible() and target.rect().contains(target.mapFromGlobal(global_position)):
                    return mode
        return None


class TransferFormatDialog(QtWidgets.QDialog):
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

        self.remember = QtWidgets.QCheckBox(text('Do not show this window again'), self)
        self.remember.setToolTip(text('Remember the next format you choose.'))
        layout.addWidget(self.remember, 0, QtCore.Qt.AlignRight)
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
