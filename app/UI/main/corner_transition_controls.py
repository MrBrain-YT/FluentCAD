"""Shared corner style and expression-backed local setback distance."""

from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.trihedral_corner import CHAMFER_BLEND, CORNER_SPAN, SETBACK_FILLET


class CornerTransitionControls(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, owner, form, *, bevel=False, saved=None, variables=None, unit='mm'):
        super().__init__(owner)
        self.form = form
        self.mode = QtWidgets.QComboBox(owner)
        self.patched = CHAMFER_BLEND if bevel else SETBACK_FILLET
        self.mode.addItem('Chamfer' if bevel else 'Rolling Ball', 'default')
        if bevel:
            self.mode.addItem('Miter', 'miter')
        self.mode.addItem('Blend' if bevel else 'Setback Corner', self.patched)
        self.mode.setAccessibleName('Corner Type')
        self.form.addRow('Corner Type', self.mode)
        self.custom = QtWidgets.QCheckBox('Set corner setback distance', owner)
        self.form.addRow(self.custom)
        self.distance = ExpressionSpinBox(owner)
        self.distance.setKeyboardTracking(False)
        self.distance.setRange(.0001, 1000000.)
        self.distance.setDecimals(4)
        self.distance.set_length_unit(unit)
        self.distance.setAccessibleName('Corner Setback Distance')
        self.form.addRow('Corner Setback Distance', self.distance)
        self.notice = QtWidgets.QLabel(
            'Select three edges per corner, at one vertex or two opposite vertices.'
            if bevel else 'Select three edges per rectangular corner. Use constant radius sets.', owner)
        self.notice.setWordWrap(True)
        self.notice.setProperty('role', 'muted')
        self.form.addRow(self.notice)
        saved = saved or {}
        self.mode.setCurrentIndex(max(0, self.mode.findData(saved.get('corner_type', 'default'))))
        self.custom.setChecked(CORNER_SPAN in saved)
        self.distance.load_parameter(saved.get(CORNER_SPAN, 2.5), variables or {})
        self._available = True
        self.sync()
        self.mode.currentIndexChanged.connect(self._modified)
        self.custom.toggled.connect(self._modified)
        self.distance.valueChanged.connect(self._modified)

    @property
    def kind(self):
        return self.mode.currentData() if self._available else 'default'

    @property
    def active(self):
        return self.kind == self.patched

    def _modified(self, *_):
        self.sync()
        self.changed.emit()

    def sync(self, *, available=None):
        if available is not None:
            self._available = available
        self.form.setRowVisible(self.mode, self._available)
        self.form.setRowVisible(self.custom, self.active)
        self.form.setRowVisible(self.notice, self.active)
        self.form.setRowVisible(self.distance, self.active and self.custom.isChecked())

    def set_document_units(self, unit):
        self.distance.set_length_unit(unit)

    def setback(self, *, authored=False):
        if not self.active or not self.custom.isChecked():
            return None
        expression = self.distance.stored_expression() if authored else None
        return self.distance.value() if expression is None else expression

    def parameters(self):
        kind = self.kind
        if kind == 'default':
            return {}
        result = {'corner_type': kind}
        if (span := self.setback(authored=True)) is not None:
            result[CORNER_SPAN] = span
        return result
