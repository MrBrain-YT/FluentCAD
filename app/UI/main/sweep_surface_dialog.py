"""Review an exact straight path or replace it with a preselected guide."""
from PySide6 import QtCore, QtWidgets


class SweepSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, candidate, profile, paths, parent, *, editing=False, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.candidate = None
        self.setWindowTitle(text('Sweep Surface'))
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(profile)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(text('Profile'), source)
        self.path = QtWidgets.QComboBox()
        for label, selection in paths:
            self.path.addItem(label, selection)
        layout.addRow(text('Path'), self.path)
        note_text = text('The surface follows the straight path starting at the shared endpoint, '
                         'without rotating or shifting the profile.')
        if editing:
            note_text += '\n' + text('To replace the path, preselect a different straight segment before opening Edit.')
        note = QtWidgets.QLabel(note_text)
        note.setWordWrap(True)
        layout.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.resize(430, self.sizeHint().height())

    def accept(self):
        try:
            selection = self.path.currentData()
            if selection is None:
                raise ValueError('Select a straight path.')
            self.candidate = self.build_candidate(selection)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()
