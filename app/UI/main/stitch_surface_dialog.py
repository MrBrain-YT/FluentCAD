"""Explicit two-face planar Stitch as Copy."""
from PySide6 import QtCore, QtWidgets


class StitchSurfaceDialog(QtWidgets.QDialog):
    title = 'Stitch Planar Surfaces as Copy'
    description = ('Both faces must be coplanar and share one complete straight outer edge. '
                   'The result is one planar face, not a shell or solid. Both originals are kept.')

    def __init__(self, candidate, primary, surfaces, selected, parent, *, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.candidate = None
        self.setWindowTitle(text(self.title))
        form = QtWidgets.QFormLayout(self)
        name = QtWidgets.QLabel(primary)
        name.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('First surface'), name)
        self.second = QtWidgets.QComboBox()
        self.second.addItem(text('Select the second planar surface'), None)
        for label, identity in surfaces:
            self.second.addItem(label, identity)
        self.second.setCurrentIndex(self.second.findData(selected) if selected is not None else 0)
        form.addRow(text('Second surface'), self.second)
        note = QtWidgets.QLabel(text(self.description))
        note.setWordWrap(True)
        form.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(440, self.sizeHint().height())

    def accept(self):
        identity = self.second.currentData()
        if identity is None:
            self.message.setText(self.translate('Select the second planar surface.'))
            return
        try:
            self.candidate = self.build_candidate(identity)
        except (ValueError, RuntimeError) as exc:
            message = str(exc)
            _feature, separator, reason = message.partition(': ')
            translated = self.translate(reason) if separator else reason
            self.message.setText(translated if separator and translated != reason else self.translate(message))
            return
        super().accept()


class OpenShellStitchDialog(StitchSurfaceDialog):
    title = 'Stitch Two Faces into an Open Shell'
    description = ('The two planar faces must be nonparallel and meet at one complete straight outer edge. '
                   'This creates an open shell without filling gaps. Both originals are kept.')
