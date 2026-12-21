"""Choose the intent of a new, independent document."""

from PySide6 import QtCore, QtWidgets

from UI.model.design_intent import DESIGN_LABELS, DESIGN_TYPES, validate_design_intent


_DESCRIPTIONS = {
    'part': 'Model one part with sketches, solid bodies, and surfaces.',
    'assembly': 'Insert saved designs as linked components and assemble them.',
    'hybrid': 'Model parts and use internal and external components together.',
}


class DesignTypeDialog(QtWidgets.QDialog):
    def __init__(self, owner, initial):
        super().__init__(owner.window)
        initial = validate_design_intent(initial)
        tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        self.setObjectName('newDesignType')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('New Design'))
        layout = QtWidgets.QVBoxLayout(self)
        self.choices = QtWidgets.QButtonGroup(self)
        self.buttons = {}
        for index, key in enumerate(DESIGN_TYPES):
            radio = QtWidgets.QRadioButton(tr(DESIGN_LABELS[key]), self)
            radio.setObjectName('designType_' + key)
            radio.setProperty('designType', key)
            desc = tr(_DESCRIPTIONS[key])
            radio.setAccessibleDescription(desc)
            radio.setChecked(key == initial)
            self.choices.addButton(radio, index)
            self.buttons[key] = radio
            layout.addWidget(radio)
            note = QtWidgets.QLabel(desc, self)
            note.setTextFormat(QtCore.Qt.PlainText)
            note.setWordWrap(True)
            layout.addWidget(note)
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
        controls.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Create New'))
        controls.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr('Cancel'))
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        self.buttons[initial].setFocus()

    def design_intent(self):
        return DESIGN_TYPES[self.choices.checkedId()]
