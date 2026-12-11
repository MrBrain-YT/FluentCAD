"""Signed surface distance input with transactional graph validation."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS, length_expression


class _SurfaceDistanceDialog(QtWidgets.QDialog):

    def __init__(self, build_candidate, unit, source_name, initial=0, parent=None, *, translate=None):
        super().__init__(parent)
        self.build_candidate = build_candidate
        self.candidate = None
        text = translate or (lambda value: value)
        self.setWindowTitle(text(self.title))
        layout = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(source_name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(text('Source'), source)
        self.distance = QtWidgets.QLineEdit()
        try:
            value = f'{float(initial) / LENGTH_UNITS[unit]:.12g}'
        except (TypeError, ValueError):
            value = str(initial)
        self.distance.setText(value)
        self.distance.selectAll()
        layout.addRow(f"{text('Distance')} ({unit})", self.distance)
        note = QtWidgets.QLabel(text(self.description))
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
        self.resize(410, self.sizeHint().height())
        self.unit = unit

    def accept(self):
        raw = self.distance.text().strip()
        try:
            float(raw.replace(',', '.'))
            raw = raw.replace(',', '.')
        except ValueError:
            pass
        try:
            self.candidate = self.build_candidate(length_expression(raw, self.unit))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        super().accept()


class OffsetSurfaceDialog(_SurfaceDistanceDialog):
    title = 'Offset Surface'
    description = 'Positive offsets follow the face normal. Use zero to extract the same trimmed surface.'


class ExtrudeSurfaceDialog(_SurfaceDistanceDialog):
    title = 'Extrude Surface'
    description = ('Positive distance follows the sketch normal; use a negative distance for the opposite side. '
                   'This creates a surface from one line segment or circular arc, not a solid.')
