"""Review separate native surface copies from selected face occurrences."""
from PySide6 import QtCore, QtWidgets


class UnstitchSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, candidate, shell_name, faces, highlight, parent, *, solid=False, initial=(), translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.candidate = None
        self.identities = tuple(identity for _label, identity in faces)
        self.solid = solid
        self.setWindowTitle(text('Extract Solid Faces as Surfaces' if solid else 'Unstitch Faces as Copies'))
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(shell_name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(text('Solid model' if solid else 'Open shell'), source)
        self.faces = []
        for index, (label, _) in enumerate(faces):
            checkbox = QtWidgets.QCheckBox(label)
            checkbox.toggled.connect(lambda checked, i=index: self._highlight(highlight, i, checked))
            self.faces.append(checkbox)
            layout.addRow(checkbox)
        message = ('Each selected face becomes an independent surface. The original solid is kept.' if solid else
                   'Choose one or both faces. Each selected face becomes a separate exact '
                   'surface. The sewn shell and its originals are kept.')
        note = QtWidgets.QLabel(text(message))
        note.setWordWrap(True)
        layout.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.resize(430, self.sizeHint().height())
        selected = frozenset(initial)
        for identity, checkbox in zip(self.identities, self.faces, strict=True):
            if solid or identity in selected:
                checkbox.setChecked(True)

    def _highlight(self, highlight, index, enabled):
        self.message.clear()
        try:
            highlight(index, enabled)
        except (ValueError, RuntimeError) as error:
            self.message.setText(self.translate(str(error)))

    def accept(self):
        identities = [identity for identity, checkbox in zip(self.identities, self.faces) if checkbox.isChecked()]
        if not identities:
            self.message.setText(self.translate('Select a solid face to extract.' if self.solid else 'Select at least one sewn face.'))
            return
        try:
            self.candidate = self.build_candidate(identities)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()
