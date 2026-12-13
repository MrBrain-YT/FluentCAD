"""One confirmation for DXF placement, input units, and sketch layers."""
from ezdxf import units as dxf_units
from PySide6 import QtCore, QtWidgets

from UI.main.sketch_import_preview import VectorPlacementFields
from UI.model.sketch_import_placement import SELECTED_FACE, WORLD_SKETCH_PLANES
from UI.model.document_units import LENGTH_UNITS
from UI.model.sketch_dxf import dxf_layer_names


class SketchDXFImportDialog(QtWidgets.QDialog):
    def __init__(self, drawing, default_units, planes, parent=None, *, translate=None, face=None):
        super().__init__(parent)
        text = translate or (lambda value: value)
        self.setWindowTitle(text('Import Sketch DXF'))
        self.resize(400, 530)
        form = QtWidgets.QFormLayout(self)
        self.plane = QtWidgets.QComboBox()
        self.face = face
        self.plane.addItem(text('XY at origin'), None)
        for name in ('XZ', 'YZ'):
            self.plane.addItem(text(f'{name} at origin'), name)
        for index, feature in enumerate(planes, 1):
            self.plane.addItem(f'{index}. {feature.name}', feature.id)
        if face is not None:
            self.plane.addItem(text('Selected planar face'), SELECTED_FACE)
        form.addRow(text('Placement plane'), self.plane)
        self.units = QtWidgets.QComboBox()
        if drawing.units:
            try:
                dxf_units.conversion_factor(drawing.units, dxf_units.MM)
                source = dxf_units.unit_name(drawing.units)
            except (TypeError, ValueError, IndexError, KeyError):
                source = None
            if source:
                self.units.addItem(text('From DXF ({unit})').format(unit=source), None)
        explicit_default = self.units.count() == 0
        for unit in LENGTH_UNITS:
            self.units.addItem(unit, unit)
        if explicit_default:
            self.units.setCurrentIndex(max(0, self.units.findData(default_units)))
        form.addRow(text('DXF source units'), self.units)
        self.layers = QtWidgets.QListWidget()
        self.layers.setAccessibleName(text('DXF layers to import'))
        for layer in dxf_layer_names(drawing):
            item = QtWidgets.QListWidgetItem(layer, self.layers)
            item.setCheckState(QtCore.Qt.CheckState.Checked)
        form.addRow(text('DXF layers to import'), self.layers)
        self.separate = QtWidgets.QCheckBox(text('One Sketch per Layer'))
        self.separate.setToolTip(text('Keep the selected layers in independent sketches on the same support.'))
        form.addRow(self.separate)
        self.placement = VectorPlacementFields(form, default_units, translate)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layers.itemChanged.connect(self._update_ok)
        form.addRow(self.buttons)
        self._update_ok()

    def selected_layers(self):
        return tuple(self.layers.item(i).text() for i in range(self.layers.count())
                     if self.layers.item(i).checkState() == QtCore.Qt.CheckState.Checked)

    def _update_ok(self):
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(bool(self.selected_layers()))

    def options(self):
        return self.plane.currentData(), self.units.currentData(), self.selected_layers()

    def selection(self):
        value = self.plane.currentData()
        if value == SELECTED_FACE:
            return False, self.face
        if value is None or value in WORLD_SKETCH_PLANES:
            return False, value or 'XY'
        return True, value
