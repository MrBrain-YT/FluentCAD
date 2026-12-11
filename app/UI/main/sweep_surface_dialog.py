"""Review two saved sketch references for Sweep or Loft; optionally replace the second."""
from PySide6 import QtCore, QtWidgets


class _TwoSketchSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, candidate, profile, paths, parent, *, editing=False, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.candidate = None
        self.setWindowTitle(text(self.title))
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(profile)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(text(self.source_label), source)
        self.path = QtWidgets.QComboBox()
        for label, selection in paths:
            self.path.addItem(label, selection)
        layout.addRow(text(self.target_label), self.path)
        note_text = text(self.description)
        if editing:
            note_text += '\n' + text(self.edit_hint)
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
                raise ValueError(self.need_target)
            self.candidate = self.build_candidate(selection)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()


class SweepSurfaceDialog(_TwoSketchSurfaceDialog):
    title = 'Sweep Surface'
    source_label = 'Profile'
    target_label = 'Path'
    description = ('The surface follows the straight path starting at the shared endpoint, '
                   'without rotating or shifting the profile.')
    edit_hint = 'To replace the path, preselect a different straight segment before opening Edit.'
    need_target = 'Select a straight path.'


class LoftSurfaceDialog(_TwoSketchSurfaceDialog):
    title = 'Loft Surface'
    source_label = 'First section'
    target_label = 'Second section'
    description = ('Create one ruled surface between two straight sections on distinct parallel sketch planes. '
                   'The endpoints are matched without twisting.')
    edit_hint = 'To replace the second section, preselect another straight segment before opening Edit.'
    need_target = 'Select the second straight section.'
