"""One named datum point with a live verified OCC filling preview."""
from PySide6 import QtCore, QtWidgets


class PointPatchDialog(QtWidgets.QDialog):
    def __init__(self, candidate, boundary, points, selected, preview, parent, *, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.preview = preview
        self.candidate = None
        self.setWindowTitle(text('Patch Rectangle to Interior Point'))
        form = QtWidgets.QFormLayout(self)
        name = QtWidgets.QLabel(boundary)
        name.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('Boundary surface'), name)
        self.point = QtWidgets.QComboBox()
        self.point.addItem(text('Select an interior construction point'), None)
        for label, identity in points:
            self.point.addItem(label, identity)
        form.addRow(text('Construction point'), self.point)
        note = QtWidgets.QLabel(text('Fits a separate B-spline face to the four straight edges and one '
                                    'off-plane point. The boundary stays unchanged. The verified fitting '
                                    'tolerance is 0.0001 mm; other boundaries and rails are not supported.'))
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
        self.resize(460, self.sizeHint().height())
        self.point.currentIndexChanged.connect(lambda _index: self.refresh_preview())
        idx = self.point.findData(selected) if selected is not None else -1
        if idx > 0:
            self.point.setCurrentIndex(idx)
        else:
            self.refresh_preview()

    def refresh_preview(self):
        identity = self.point.currentData()
        self.message.clear()
        self.candidate = None
        preview = None
        if identity is not None:
            try:
                self.candidate, preview = self.build_candidate(identity)
            except (ValueError, RuntimeError) as exc:
                message = str(exc)
                _feature, separator, reason = message.partition(': ')
                translated = self.translate(reason) if separator else reason
                self.message.setText(translated if separator and translated != reason else self.translate(message))
        self.preview(preview, identity)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        if self.candidate is not None:
            super().accept()
