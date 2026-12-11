"""Signed surface distance input with transactional graph validation."""

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS, length_expression


class _SurfaceScalarDialog(QtWidgets.QDialog):
    angular = False
    distance_label = 'Distance'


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
        self.scalar = QtWidgets.QLineEdit()
        try:
            value = f'{float(initial) / (1. if self.angular else LENGTH_UNITS[unit]):.12g}'
        except (TypeError, ValueError):
            value = str(initial)
        self.scalar.setText(value)
        self.scalar.selectAll()
        if self.angular:
            self.angle = self.scalar
            layout.addRow(f"{text('Angle')} (°)", self.angle)
        else:
            self.distance = self.scalar
            layout.addRow(f"{text(self.distance_label)} ({unit})", self.distance)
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
        self.unit, self.translate = unit, text

    def accept(self):
        raw = self.scalar.text().strip()
        try:
            float(raw.replace(',', '.'))
            raw = raw.replace(',', '.')
        except ValueError:
            pass
        try:
            self.candidate = self.build_candidate(raw if self.angular else length_expression(raw, self.unit))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()


class OffsetSurfaceDialog(_SurfaceScalarDialog):
    title = 'Offset Surface'
    description = 'Positive offsets follow the face normal. Use zero to extract the same trimmed surface.'


class ExtrudeSurfaceDialog(_SurfaceScalarDialog):
    title = 'Extrude Surface'
    description = ('Positive distance follows the sketch normal; use a negative distance for the opposite side. '
                   'This creates a surface from one line segment or circular arc, not a solid.')


class RevolveSurfaceDialog(_SurfaceScalarDialog):
    title = 'Revolve Surface'
    description = ('Enter a signed angle in degrees, not zero or a full turn. '
                   'The segment and axis must be coplanar without touching.')
    angular = True


class ExtendSurfaceDialog(_SurfaceScalarDialog):
    title = 'Extend Rectangular Surface'
    description = ('Extends the highlighted outer edge outward in the surface plane. '
                   'The result is a separate rectangular surface; hide the original to see it alone.')

    def __init__(self, candidate, unit, source_name, choices, selected, highlight, initial, parent, *, translate=None):
        self.build_extend = candidate
        super().__init__(self._candidate_for_distance, unit, source_name, initial, parent, translate=translate)
        self.edge = QtWidgets.QComboBox()
        self.edge.addItem(self.translate('Select an outer edge'), None)
        for label, reference in choices:
            self.edge.addItem(label, reference)
        self.layout().insertRow(1, self.translate('Outer edge'), self.edge)
        # Highlight the real boundary, not the order of tessellated segments.
        self.edge.currentIndexChanged.connect(lambda index: highlight(index - 1))
        self.edge.setCurrentIndex(selected + 1 if selected is not None else 0)

    def _candidate_for_distance(self, distance):
        selection = self.edge.currentData()
        if selection is None:
            raise ValueError('Select an outer edge.')
        return self.build_extend(selection, distance)


class CylindricalOffsetDialog(_SurfaceScalarDialog):
    title = 'Offset Cylindrical Surface'
    description = ('A positive distance follows the selected face normal, even on an inward-facing side. '
                   'The exact angular and axial trims are retained; zero extracts an independent copy.')

    def __init__(self, candidate, unit, source_name, initial, parent, *, preview, translate=None):
        super().__init__(candidate, unit, source_name, initial, parent, translate=translate)
        self.preview = preview
        self.last_distance = None
        self.preview_button = self.buttons.addButton(self.translate('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.clicked.connect(self.update_preview)
        self.distance.textChanged.connect(lambda _text: self.invalidate_preview())

    def invalidate_preview(self):
        if self.candidate is not None:
            self.preview(None)
        self.last_distance, self.candidate = None, None
        self.message.clear()

    def update_preview(self):
        raw = self.distance.text().strip()
        try:
            float(raw.replace(',', '.'))
            raw = raw.replace(',', '.')
        except ValueError:
            pass
        distance = length_expression(raw, self.unit)
        if self.last_distance == distance and self.candidate is not None:
            return
        try:
            self.candidate, visual = self.build_candidate(distance)
        except (ValueError, RuntimeError) as exc:
            self.candidate = None
            self.preview(None)
            message = str(exc)
            _feature, separator, reason = message.partition(': ')
            localized = self.translate(reason) if separator else reason
            self.message.setText(localized if separator and localized != reason else self.translate(message))
            return
        self.last_distance = distance
        self.message.clear()
        self.preview(visual)

    def accept(self):
        self.update_preview()
        if self.candidate is not None:
            QtWidgets.QDialog.accept(self)


class CylindricalThickenDialog(CylindricalOffsetDialog):
    title = 'Thicken Cylindrical Surface'
    distance_label = 'Thickness'
    description = ('Creates a separate tubular solid from the complete cylindrical side. '
                   'One Side follows the face normal with a signed thickness. '
                   'Symmetric offsets half the positive total thickness to each side.')

    def __init__(self, candidate, unit, source_name, initial, parent, *, preview, translate=None, symmetric=False):
        super().__init__(lambda thickness: candidate(thickness, self.direction.currentData()), unit,
                         source_name, initial, parent, preview=preview, translate=translate)
        self.direction = QtWidgets.QComboBox()
        self.direction.addItem(self.translate('One Side (signed)'), False)
        self.direction.addItem(self.translate('Symmetric (total thickness)'), True)
        self.layout().insertRow(1, self.translate('Direction'), self.direction)
        self.direction.setCurrentIndex(int(symmetric))
        self.direction.currentIndexChanged.connect(lambda _index: self.invalidate_preview())
