"""Native confirmation for an exact, checked sketch redefinition."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane


class SketchRedefinePlaneDialog(QtWidgets.QDialog):
    def __init__(self, graph, sketch_id, parent=None, *, units='mm', preview=None):
        super().__init__(parent)
        self.setWindowTitle('Redefine Sketch Plane')
        self.setMinimumWidth(440)
        self.graph, self.sketch_id = graph, sketch_id
        self.plan = None
        self.units = units
        self.preview = preview
        self.choices = compatible_redefine_planes(graph, sketch_id, allow_reorient=True)
        if not self.choices:
            raise ValueError('No earlier datum plane with a different origin or orientation is available.')
        features = {step.id: step for step in graph.features}
        current = features.get(features[sketch_id].input_id)
        form = QtWidgets.QFormLayout(self)
        form.addRow('Current support', QtWidgets.QLabel(current.name if current else 'Sketch datum plane'))
        self.allow_reorient = QtWidgets.QCheckBox('Allow rotated or tilted planes')
        self.allow_reorient.setVisible(any(choice.rotation for choice in self.choices))
        self.allow_reorient.setToolTip('Keep the same local sketch coordinates and move the geometry into the new frame.')
        form.addRow(self.allow_reorient)
        self.plane = QtWidgets.QComboBox()
        self.plane.setAccessibleName('New sketch plane')
        form.addRow('New support', self.plane)
        self.result = QtWidgets.QLabel()
        self.result.setTextFormat(QtCore.Qt.PlainText)
        self.result.setWordWrap(True)
        form.addRow(self.result)
        self.preview_enabled = QtWidgets.QCheckBox('Preview in Canvas')
        self.preview_enabled.setToolTip('Gold shows the current sketch; teal shows its proposed position.')
        self.preview_enabled.setChecked(True)
        self.preview_enabled.setVisible(preview is not None)
        self.preview_enabled.toggled.connect(self.update_preview)
        form.addRow(self.preview_enabled)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setText('Redefine')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.plane.currentIndexChanged.connect(self.review)
        self.allow_reorient.toggled.connect(self.populate_planes)
        self.populate_planes()

    def populate_planes(self):
        previous = self.plane.currentData()
        with QtCore.QSignalBlocker(self.plane):
            self.plane.clear()
            self.plane.addItem('Choose an earlier datum plane…', None)
            for choice in self.choices:
                if self.allow_reorient.isChecked() or not choice.rotation:
                    self.plane.addItem(f'{choice.position}. {choice.name}', choice.identifier)
            self.plane.setCurrentIndex(max(0, self.plane.findData(previous)))
        self.review()

    def review(self):
        self.plan = None
        if plane := self.plane.currentData():
            try:
                self.plan = redefine_sketch_plane(self.graph, self.sketch_id, plane,
                                                  allow_reorient=self.allow_reorient.isChecked())
                shift = ', '.join(f'{value / LENGTH_UNITS[self.units]:+.6g}' for value in self.plan.shift)
                dependencies = ('Rebuilds: ' + ', '.join(self.plan.extrusions) if self.plan.extrusions
                                else 'No dependent extrusions.')
                rotation = (f' Frame rotation: {self.plan.rotation:.6g}°; plane tilt: {self.plan.tilt:.6g}°.'
                            if self.plan.rotation else '')
                stationary = ('\nDetached 3D curves stay at their current world positions.'
                              if self.plan.fixed_curves else '')
                self.result.setText(f'Origin shift X, Y, Z: {shift} {self.units}.{rotation}'
                                    f'\nLocal geometry and constraints are retained. {dependencies}{stationary}')
            except (ValueError, RuntimeError) as exc:
                self.result.setText(str(exc))
        else:
            self.result.setText('Choose an earlier datum plane. Nothing moves until Redefine.'
                                if self.plane.count() > 1 else 'Allow rotated or tilted planes to see eligible supports.')
        self.confirm.setEnabled(self.plan is not None)
        self.update_preview()

    def update_preview(self):
        if self.preview is not None:
            self.preview(self.plan if self.preview_enabled.isChecked() else None)
