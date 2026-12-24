"""Mesh refinement controls under the ViewCube."""
import numpy as np
from PySide6 import QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.document_mesh_remesh import MAX_REMESH_TRIANGLES, MAX_SUBDIVISION_LEVEL
from UI.model.mesh_export_quality import MAX_PLANAR_DIAGONAL_TRIANGLES


class RemeshMeshCopyDialog(QtWidgets.QDialog):
    def __init__(self, source, unit, parent=None, *, translate=lambda text: text):
        super().__init__(parent)
        self.setWindowTitle(translate('Adaptive Remesh as Copy…'))
        self.scale = LENGTH_UNITS[unit]
        layout = QtWidgets.QFormLayout(self)
        self.scope = QtWidgets.QComboBox(self)
        self.scope.setObjectName('meshRemeshScope')
        self.scope.addItem(translate('Whole mesh'), False)
        if source.face_groups:
            self.scope.addItem(translate('One face group'), True)
        layout.addRow(translate('Remesh scope'), self.scope)
        self.group = QtWidgets.QSpinBox(self)
        self.group.setObjectName('meshRemeshFaceGroup')
        self.group.setRange(1, max(1, source.group_count))
        self.group.setEnabled(False)
        self.scope.currentIndexChanged.connect(lambda _index: self.group.setEnabled(bool(self.scope.currentData())))
        layout.addRow(translate('Face group number'), self.group)
        self.limit = QtWidgets.QDoubleSpinBox(self)
        self.limit.setObjectName('meshRemeshEdgeLength')
        self.limit.setDecimals(9)
        self.limit.setRange(1.e-6 / self.scale, 1.e9 / self.scale)
        self.limit.setSuffix(' ' + unit)
        self.limit.setKeyboardTracking(False)
        first = source.geometry.points
        self.limit.setValue(float(np.linalg.norm(np.ptp(first, axis=0))) / (4. * self.scale))
        layout.addRow(translate('Maximum edge length'), self.limit)
        self.planar_quality=QtWidgets.QCheckBox(translate('Improve planar triangles'))
        self.planar_quality.setObjectName('meshRemeshPlanarQuality')
        self.planar_quality.setEnabled(source.geometry.triangle_count<=MAX_PLANAR_DIAGONAL_TRIANGLES)
        layout.addRow(self.planar_quality)
        budget=translate('The planar pass runs only if the result has at most 30,000 triangles.')
        self.planar_quality.setToolTip(budget)
        quality_note=QtWidgets.QLabel(translate('Replaces diagonals on flat areas without moving vertices or crossing face-group seams.')+' '+budget)
        quality_note.setWordWrap(True)
        quality_note.hide()
        self.planar_quality.toggled.connect(quality_note.setVisible)
        layout.addRow(quality_note)
        note = QtWidgets.QLabel(translate('Splits long edges without smoothing. Shared edges stay joined, and the original mesh is kept.'))
        note.setWordWrap(True)
        layout.addRow(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def options(self):
        limit = min(1.e9, max(1.e-6, self.limit.value() * self.scale))
        return limit, (self.group.value() - 1 if self.scope.currentData() else None)



class SubdivideMeshCopyDialog(QtWidgets.QDialog):
    def __init__(self, source, parent=None, *, translate=lambda text: text):
        super().__init__(parent)
        self.setObjectName('meshSubdivideDialog')
        self.setWindowTitle(translate('Subdivide Mesh as Copy…'))
        layout = QtWidgets.QFormLayout(self)
        self.levels = QtWidgets.QSpinBox(self)
        self.levels.setObjectName('meshSubdivisionLevels')
        count = source.geometry.triangle_count
        supported = max((i for i in range(1, MAX_SUBDIVISION_LEVEL + 1)
                         if count * 4**i <= MAX_REMESH_TRIANGLES), default=0)
        self.levels.setRange(1, max(1, supported))
        self.levels.setEnabled(bool(supported))
        layout.addRow(translate('Subdivision levels'), self.levels)
        planned = QtWidgets.QLabel()
        planned.setWordWrap(True)
        layout.addRow(planned)
        note = QtWidgets.QLabel(translate('Splits each triangle into four without moving existing vertices. Face groups and the source mesh are kept.'))
        note.setWordWrap(True)
        layout.addRow(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(bool(supported))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        def refresh():
            planned.setText(translate('Triangle count: {before} → {after}').format(
                before=count, after=count * 4**self.levels.value()))

        self.levels.valueChanged.connect(refresh)
        refresh()
