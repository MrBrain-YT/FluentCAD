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

    def _value(self):
        return self._parse_scalar(self.scalar)

    def _parse_scalar(self, widget):
        raw = widget.text().strip()
        try:
            float(raw.replace(',', '.'))
            raw = raw.replace(',', '.')
        except ValueError:
            pass
        return raw if self.angular else length_expression(raw, self.unit)

    def accept(self):
        try:
            self.candidate = self.build_candidate(self._value())
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()


class _ReviewedSurfaceDistance(_SurfaceScalarDialog):
    """Review the exact staged face without installing the draft history."""

    def __init__(self, candidate, unit, source_name, initial=0, parent=None, *, preview=None, current=None, translate=None):
        super().__init__(candidate, unit, source_name, initial, parent, translate=translate)
        self.preview = preview
        self.current = current or (lambda: True)
        self.preview_button = None
        self._key = None
        self._shown = False
        if preview is not None:
            self.preview_button = QtWidgets.QPushButton(self.translate('Preview'), self.buttons)
            self.buttons.addButton(self.preview_button, QtWidgets.QDialogButtonBox.ActionRole)
            self.preview_button.setCheckable(True)
            self.preview_button.toggled.connect(self._toggle_review)
            self.scalar.textChanged.connect(self._invalidate)
            self.finished.connect(self._review_finished)

    def clear_review(self):
        if self._shown:
            self._shown = False
            self.preview(None)

    @QtCore.Slot(int)
    def _review_finished(self, _result):
        self.clear_review()

    @QtCore.Slot(str)
    def _invalidate(self, _text):
        self._key = self.candidate = None
        self.message.clear()
        if self.preview_button is not None:
            self.preview_button.setChecked(False)
        self.clear_review()

    def _update_candidate(self):
        try:
            if not self.current():
                raise ValueError('The model changed while editing the surface.')
            value = self._value()
            if self.candidate is None or value != self._key:
                self.candidate = self.build_candidate(value)
                self._key = value
        except (ValueError, RuntimeError) as exc:
            self._key = self.candidate = None
            self.message.setText(self.translate(str(exc)))
            return False
        self.message.clear()
        return True

    @QtCore.Slot(bool)
    def _toggle_review(self, enabled):
        if not enabled:
            self.clear_review()
            return
        if self._update_candidate():
            try:
                self._shown = True
                self.preview(self.candidate)
                return
            except (ValueError, RuntimeError) as exc:
                self.message.setText(self.translate(str(exc)))
        self.preview_button.setChecked(False)

    def accept(self):
        if self._update_candidate():
            QtWidgets.QDialog.accept(self)
        elif self.preview_button is not None:
            self.preview_button.setChecked(False)


class OffsetSurfaceDialog(_ReviewedSurfaceDistance):
    title = 'Offset Surface'
    description = 'Positive offsets follow the face normal. Use zero to extract the same trimmed surface.'


class FreeformOffsetDialog(_ReviewedSurfaceDistance):
    title = 'Offset Spline Surface'
    description = ('Positive offsets follow the selected face normal. The native rectangular trim is retained. '
                   'The allowable distance is bounded to prevent folds and self-intersection.')

    def __init__(self, candidate, unit, source_name, initial, parent, *, certificate, **kwargs):
        super().__init__(candidate, unit, source_name, initial, parent, **kwargs)
        limit = certificate.max_distance / LENGTH_UNITS[unit]
        note = QtWidgets.QLabel(self.translate('Certified distance limit: ±{limit} {unit}').format(
            limit=f'{limit:.6g}', unit=unit))
        note.setWordWrap(True)
        note.setObjectName('splineOffsetLimit')
        self.layout().insertRow(2, note)


class PolygonalSplineOffsetDialog(FreeformOffsetDialog):
    title = 'Offset Polygonal Spline Surface'
    description = ('Positive offsets follow the selected face normal. The native polygonal trim is retained. '
                   'The allowable distance is bounded to prevent folds and self-intersection.')


class ExtrudeSurfaceDialog(_ReviewedSurfaceDistance):
    title = 'Extrude Surface'
    description = ('Positive distance follows the sketch normal; use a negative distance for the opposite side. '
                   'An open curve or connected chain creates a surface, not a solid.')

    def __init__(self, candidate, unit, source_name, initial, parent, *, extent=None, targets=(), pick_solid=False, **kwargs):
        super().__init__(candidate, unit, source_name, initial, parent, **kwargs)
        extent = extent or {}
        self.extent_mode = QtWidgets.QComboBox()
        self.extent_mode.setObjectName('extrudeSurfaceSides')
        for label, mode in (('One Side', 'one_side'), ('Symmetric', 'symmetric'), ('Two Sides', 'two_sides'),
                            ('Offset Start', 'offset_start')):
            self.extent_mode.addItem(self.translate(label), mode)
        if targets or pick_solid or extent.get('mode') == 'to_object':
            self.extent_mode.addItem(self.translate('To Object'), 'to_object')
        self.extent_mode.setCurrentIndex(self.extent_mode.findData(extent.get('mode', 'one_side')))
        self.target = QtWidgets.QComboBox()
        self.target.setObjectName('extrudeSurfaceTarget')
        self.target.addItem(self.translate('Select a target…'), None)
        for label, record in targets:
            self.target.addItem(label, record)
            if record == extent.get('target'):
                self.target.setCurrentIndex(self.target.count() - 1)
        self.pick_solid_face = QtWidgets.QPushButton(self.translate('Pick Solid Face'))
        self.pick_solid_face.setCheckable(True)
        self.pick_solid_face.setObjectName('extrudeSurfacePickFace')
        self._pick_solid_enabled = bool(pick_solid)
        self.opposite_distance = QtWidgets.QLineEdit()
        self.opposite_distance.setObjectName('extrudeSurfaceOppositeDistance')
        opposite = extent.get('opposite', 10.)
        try:
            opposite = f'{float(opposite) / LENGTH_UNITS[unit]:.12g}'
        except (ValueError, TypeError):
            opposite = str(opposite)
        self.opposite_distance.setText(opposite)
        self.start_offset = QtWidgets.QLineEdit()
        self.start_offset.setObjectName('extrudeSurfaceStartOffset')
        offset = extent.get('offset', 0.)
        try:
            offset = f'{float(offset) / LENGTH_UNITS[unit]:.12g}'
        except (ValueError, TypeError):
            offset = str(offset)
        self.start_offset.setText(offset)
        form = self.layout()
        form.insertRow(1, self.translate('Sides'), self.extent_mode)
        form.insertRow(3, f'{self.translate("Opposite distance")} ({unit})', self.opposite_distance)
        form.insertRow(4, self.translate('Target'), self.target)
        form.insertRow(5, self.pick_solid_face)
        form.insertRow(6, f'{self.translate("Start offset")} ({unit})', self.start_offset)
        self.target.currentIndexChanged.connect(self._target_changed)
        self.extent_mode.currentIndexChanged.connect(self._extent_changed)
        self.opposite_distance.textChanged.connect(self._invalidate)
        self.start_offset.textChanged.connect(self._invalidate)
        self._extent_changed(self.extent_mode.currentIndex())

    @QtCore.Slot(int)
    def _extent_changed(self, _index):
        mode = self.extent_mode.currentData()
        labels = {'one_side': 'Distance', 'symmetric': 'Total width', 'two_sides': 'Forward distance',
                  'offset_start': 'Distance'}
        form = self.layout()
        if mode in labels:
            form.labelForField(self.distance).setText(f'{self.translate(labels[mode])} ({self.unit})')
        form.setRowVisible(self.distance, mode in labels)
        form.setRowVisible(self.opposite_distance, mode == 'two_sides')
        form.setRowVisible(self.start_offset, mode == 'offset_start')
        form.setRowVisible(self.target, mode == 'to_object')
        form.setRowVisible(self.pick_solid_face, mode == 'to_object' and self._pick_solid_enabled)
        if mode != 'to_object':
            self.pick_solid_face.setChecked(False)
        self._invalidate('')

    @QtCore.Slot(int)
    def _target_changed(self, _index):
        self.pick_solid_face.setChecked(False)
        self._invalidate('')

    def replace_picked_solid(self, label, record):
        from UI.model.surface_extrude_target import EXTRUDE_SOLID_KINDS

        for index in range(self.target.count() - 1, 0, -1):
            if (self.target.itemData(index) or {}).get('kind') in EXTRUDE_SOLID_KINDS:
                self.target.removeItem(index)
        self.target.addItem(label, record)
        self.target.setCurrentIndex(self.target.count() - 1)

    def _value(self):
        mode = self.extent_mode.currentData()
        if mode == 'to_object':
            if self.pick_solid_face.isChecked():
                raise ValueError('Finish choosing the target face in the viewport.')
            target = self.target.currentData()
            if target is None:
                raise ValueError('Choose a saved target plane or one finite planar surface.')
            return None, {'mode': mode, 'target': target}
        distance = super()._value()
        extent = None if mode == 'one_side' else {'mode': mode}
        if mode == 'two_sides':
            extent['opposite'] = self._parse_scalar(self.opposite_distance)
        elif mode == 'offset_start':
            extent['offset'] = self._parse_scalar(self.start_offset)
        return distance, extent


class RevolveSurfaceDialog(_SurfaceScalarDialog):
    title = 'Revolve Surface'
    description = ('Rotate a coplanar open line, arc or spline around a construction axis. '
                   'Use Full for 360° or enter a signed partial angle.')
    angular = True

    def __init__(self, build_candidate, unit, source_name, initial, parent, *, preview=None, full=False, translate=None):
        super().__init__(build_candidate, unit, source_name, initial, parent, translate=translate)
        self.preview = preview or (lambda visual: None)
        self.last = None
        self.mode = QtWidgets.QComboBox()
        self.mode.setObjectName('revolveSurfaceExtent')
        for label, key in (('Partial', 'partial'), ('Full (360°)', 'full')):
            self.mode.addItem(self.translate(label), key)
        self.mode.setCurrentIndex(int(full))
        self.layout().insertRow(1, self.translate('Extent'), self.mode)
        self.layout().setRowVisible(self.angle, not full)
        self.preview_button = self.buttons.addButton(self.translate('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.clicked.connect(lambda _checked=False: self.update_preview())
        self.mode.currentIndexChanged.connect(lambda *_: self.invalidate())
        self.angle.textChanged.connect(lambda *_: self.invalidate())

    def invalidate(self, *_):
        self.layout().setRowVisible(self.angle, self.mode.currentData() == 'partial')
        self.last = self.candidate = None
        self.message.clear()
        self.preview(None)

    def update_preview(self):
        full = self.mode.currentData() == 'full'
        raw = self.angle.text().strip()
        if full:
            raw = 360.
        else:
            try:
                float(raw.replace(',', '.'))
                raw = raw.replace(',', '.')
            except ValueError:
                pass
        key = raw, full
        if key == self.last and self.candidate is not None:
            return True
        try:
            self.candidate, visual = self.build_candidate(raw, full)
        except (ValueError, RuntimeError) as error:
            self.candidate = None
            self.message.setText(self.translate(str(error)))
            self.preview(None)
            return False
        self.last = key
        self.message.clear()
        self.preview(visual)
        return True

    def accept(self):
        if self.update_preview():
            QtWidgets.QDialog.accept(self)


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
        try:
            distance = length_expression(raw, self.unit)
            if self.last_distance == distance and self.candidate is not None:
                return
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


class ExtendSurfaceDialog(CylindricalOffsetDialog):
    title = 'Extend Rectangular Surface'
    description = ('Extends the highlighted outer edge outward in the surface plane. '
                   'The result is a separate rectangular surface; hide the original to see it alone.')

    def __init__(self, candidate, unit, source_name, choices, selected, highlight, initial, parent, *,
                 preview, translate=None):
        self.build_extend = candidate
        super().__init__(self._candidate_for_distance, unit, source_name, initial, parent,
                         preview=preview, translate=translate)
        self.edge = QtWidgets.QComboBox()
        self.edge.addItem(self.translate('Select an outer edge'), None)
        for label, reference in choices:
            self.edge.addItem(label, reference)
        self.layout().insertRow(1, self.translate('Outer edge'), self.edge)

        def choose(index):
            self.invalidate_preview()
            highlight(index - 1)

        self.edge.currentIndexChanged.connect(choose)
        self.edge.setCurrentIndex(selected + 1 if selected is not None else 0)

    def _candidate_for_distance(self, distance):
        selection = self.edge.currentData()
        if selection is None:
            raise ValueError('Select an outer edge.')
        return self.build_extend(selection, distance)


class ExtendHingedSurfaceDialog(ExtendSurfaceDialog):
    title = 'Extend Hinged Surface'
    description = ('Extend one outer edge or both ends along the hinge. '
                   'Both planar supports are kept and the original sheet is retained.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setProperty('anchorUnderCube', True)


class ConicalOffsetDialog(CylindricalOffsetDialog):
    title = 'Offset Conical Surface'
    description = ('Offset the conical side along its normal. The two circular rims and any straight generator '
                   'boundaries stay exact. The source surface or solid is kept.')


class SphericalOffsetDialog(CylindricalOffsetDialog):
    title = 'Offset Spherical Surface'
    description = ('Follow the selected face normal and retain the exact spherical boundaries. '
                   'Zero creates a separate copy of the complete trimmed face.')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setProperty('anchorUnderCube', True)


class ToroidalOffsetDialog(SphericalOffsetDialog):
    title = 'Offset Toroidal Surface'
    description = ('Offset along the face normal by changing the tube radius. '
                   'The ring radius and exact angular bounds stay fixed.')


class CylindricalThickenDialog(CylindricalOffsetDialog):
    allow_symmetric_cut = False
    title = 'Thicken Cylindrical Surface'
    distance_label = 'Thickness'
    description = ('One Side follows the normal with a signed thickness. Symmetric uses half the positive '
                   'total thickness on each side. Cut uses One Side on one selected solid and previews what remains.')

    def __init__(self, candidate, unit, source_name, initial, parent, *, preview, translate=None, symmetric=False,
                 targets=(), cut=False, target=None):
        self.build_thicken = candidate
        super().__init__(self._build_thicken_candidate, unit, source_name, initial, parent,
                         preview=preview, translate=translate)
        self.direction = QtWidgets.QComboBox()
        self.direction.addItem(self.translate('One Side (signed)'), False)
        self.direction.addItem(self.translate('Symmetric (total thickness)'), True)
        self.direction.setCurrentIndex(int(symmetric))
        self.layout().insertRow(1, self.translate('Direction'), self.direction)
        self.operation = QtWidgets.QComboBox()
        self.operation.addItem(self.translate('New Body'), 'new_body')
        if targets:
            self.operation.addItem(self.translate('Cut'), 'cut')
        self.operation.setCurrentIndex(int(cut and bool(targets)))
        self.layout().insertRow(2, self.translate('Operation'), self.operation)
        self.target = QtWidgets.QComboBox()
        self.target.addItem(self.translate('Select one solid'), None)
        for identity, label in targets:
            self.target.addItem(label, identity)
        self.target.setCurrentIndex(max(0, self.target.findData(target)))
        if targets:
            self.layout().insertRow(3, self.translate('Target Body'), self.target)
        else:
            self.target.hide()
        self.direction.currentIndexChanged.connect(lambda _index: self.invalidate_preview())
        self.target.currentIndexChanged.connect(lambda _index: self.invalidate_preview())
        self.operation.currentIndexChanged.connect(lambda _index: self._update_cut_mode())
        self._update_cut_mode()

    def _update_cut_mode(self):
        cutting = self.operation.currentData() == 'cut'
        if cutting and not self.allow_symmetric_cut:
            self.direction.setCurrentIndex(0)
        self.direction.setEnabled(not cutting or self.allow_symmetric_cut)
        self.target.setEnabled(cutting)
        self.invalidate_preview()

    def _build_thicken_candidate(self, thickness):
        cut = self.operation.currentData() == 'cut'
        target = self.target.currentData() if cut else None
        if cut and target is None:
            raise ValueError('Choose one solid target for Thicken Cut.')
        return self.build_thicken(thickness, self.direction.currentData(), target)

class RoundThickenDialog(CylindricalThickenDialog):
    title = 'Thicken Round Surface'
    description = ('Create a solid of exact normal thickness from a supported conical or spherical surface. '
                   'Cut previews only the selected target and keeps the original surface.')
    allow_symmetric_cut = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setProperty('anchorUnderCube', True)


class ToroidalThickenDialog(RoundThickenDialog):
    title = 'Thicken Toroidal Surface'
    description = ('Create an exact wall between two concentric toroidal skins. '
                   'Positive thickness follows the source normal. Cut keeps the source and other bodies.')


class FreeformThickenDialog(CylindricalThickenDialog):
    title = 'Thicken Spline Surface'
    description = ('Create a separate wall using the certified normal thickness. '
                   'One Side is signed; Symmetric uses half the total on each side.')

    def __init__(self, candidate, unit, source_name, initial, parent, *, certificate, **kwargs):
        super().__init__(candidate, unit, source_name, initial, parent, **kwargs)
        self.setProperty('anchorUnderCube', True)
        self.certificate = certificate
        self.limit_note = QtWidgets.QLabel()
        self.limit_note.setWordWrap(True)
        self.limit_note.setObjectName('splineThickenLimit')
        self.layout().insertRow(3, self.limit_note)
        self.direction.currentIndexChanged.connect(self._sync_limit)
        self._sync_limit()

    def _sync_limit(self, *_):
        limit = self.certificate.tube_distance/LENGTH_UNITS[self.unit]
        symmetric = self.direction.currentData()
        self.limit_note.setText(self.translate('Certified total thickness limit: {limit} {unit}' if symmetric
                                               else 'Certified distance limit: ±{limit} {unit}').format(
            limit=f'{limit*(2. if symmetric else 1.):.6g}', unit=self.unit))


    def update_preview(self):
        try:
            super().update_preview()
        except (ValueError, RuntimeError) as error:
            self.last_distance = self.candidate = None
            self.preview(None)
            self.message.setText(self.translate(str(error)))



class PolygonalSplineThickenDialog(FreeformThickenDialog):
    title = 'Thicken Polygonal Spline Surface'
    description = ('Create a separate solid wall following the original polygonal spline trim. '
                   'One Side is signed; Symmetric uses half the total on each side.')


class CylindricalExtendDialog(CylindricalOffsetDialog):
    edge_placeholder = 'Select a circular rim'
    edge_label = 'Circular rim'
    edge_error = 'Choose one of the two actual circular rims.'
    title = 'Extend Cylindrical Surface'
    description = ('Choose a circular rim and extend it outward along the cylinder axis. '
                   'The radius and opposite rim stay fixed. The original surface stays unchanged.')

    def __init__(self, candidate, unit, source_name, initial, parent, *, choices, selected, highlight, preview,
                 translate=None):
        self.build_extension = candidate
        super().__init__(self._build_cylindrical_candidate, unit, source_name, initial, parent,
                         preview=preview, translate=translate)
        self.rim = QtWidgets.QComboBox()
        self.rim.addItem(self.translate(self.edge_placeholder), None)
        for label, value in choices:
            self.rim.addItem(label, value)
        self.rim.setCurrentIndex(max(0, self.rim.findData(selected)))
        self.layout().insertRow(1, self.translate(self.edge_label), self.rim)

        def choose(_index):
            self.invalidate_preview()
            highlight(self.rim.currentData())

        self.rim.currentIndexChanged.connect(choose)
        choose(self.rim.currentIndex())

    def _build_cylindrical_candidate(self, distance):
        rim = self.rim.currentData()
        if rim is None:
            raise ValueError(self.edge_error)
        return self.build_extension(rim, distance)


class ConicalExtendDialog(CylindricalExtendDialog):
    title = 'Extend Conical Surface'
    description = ('Choose a circular rim and extend along the cone generator. '
                   'The opposite rim and the original surface stay unchanged.')


class SphericalExtendDialog(CylindricalExtendDialog):
    title = 'Extend Spherical Surface'
    edge_placeholder = 'Select an open edge'
    edge_label = 'Open edge'
    edge_error = 'Choose an actual open edge of the spherical patch.'
    description = ('Extend a meridian or latitude by the arc length measured at its midpoint. '
                   'The sphere radius and opposite edge stay fixed.')
