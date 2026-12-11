"""Explicit planar Trim as Copy: Remove a selected region or Keep its overlap."""
from PySide6 import QtCore, QtWidgets


class TrimSurfaceDialog(QtWidgets.QDialog):
    def __init__(self, candidate, name, profiles, operation, parent, *, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.candidate = None
        self.setWindowTitle(text('Trim Planar Surface as Copy'))
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(text('Surface'), source)
        self.profile = QtWidgets.QComboBox()
        for label, ref in profiles:
            self.profile.addItem(label, ref)
        layout.addRow(text('Trim profile'), self.profile)
        self.operation = QtWidgets.QComboBox()
        self.operation.addItem(text('Remove selected region'), 'remove')
        self.operation.addItem(text('Keep only the overlap'), 'keep')
        self.operation.setCurrentIndex(self.operation.findData(operation))
        layout.addRow(text('Operation'), self.operation)
        note = QtWidgets.QLabel(text('Creates one separate planar face. Hide the original surface in the Browser '
                                    'to see the result without it.'))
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
        self.resize(440, self.sizeHint().height())

    def accept(self):
        try:
            ref = self.profile.currentData()
            mode = self.operation.currentData()
            if ref is None or mode is None:
                raise ValueError('Choose a trim profile and an operation.')
            self.candidate = self.build_candidate(ref, mode)
        except (ValueError, RuntimeError) as exc:
            message = str(exc)
            _feature, separator, reason = message.partition(': ')
            translated = self.translate(reason) if separator else reason
            self.message.setText(translated if separator and translated != reason else self.translate(message))
            return
        super().accept()
