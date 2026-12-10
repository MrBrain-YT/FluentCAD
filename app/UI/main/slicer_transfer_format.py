"""Saved transfer policy and a one-time format picker for the slicer."""
from PySide6 import QtWidgets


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


class TransferFormatDialog(QtWidgets.QDialog):
    def __init__(self, parent, text):
        super().__init__(parent)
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
        for mode, title, details in TRANSFER_FORMATS:
            button = QtWidgets.QRadioButton(text(title), self)
            button.setProperty('transferFormat', mode)
            button.setToolTip(text(details))
            button.setAccessibleDescription(text(details))
            self.formats.addButton(button)
            self.format_buttons[mode] = button
            layout.addWidget(button)
        self.format_buttons['step'].setChecked(True)

        hint = QtWidgets.QLabel(text('Change the default in Preferences → 3D Printing.'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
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
