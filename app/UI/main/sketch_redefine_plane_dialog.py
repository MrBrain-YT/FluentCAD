"""Native confirmation for an exact, checked sketch redefinition."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane


class SketchRedefinePlaneDialog(QtWidgets.QDialog):
    def __init__(self, graph, sketch_id, parent=None, *, units='mm'):
        super().__init__(parent)
        self.setWindowTitle('Redefine Sketch Plane')
        self.setMinimumWidth(440)
        self.graph, self.sketch_id = graph, sketch_id
        self.plan = None
        self.units = units
        planes = compatible_redefine_planes(graph, sketch_id)
        if not planes:
            raise ValueError('No earlier, different parallel datum plane with the same local axes is available.')
        features = {step.id: step for step in graph.features}
        current = features.get(features[sketch_id].input_id)
        form = QtWidgets.QFormLayout(self)
        form.addRow('Current support', QtWidgets.QLabel(current.name if current else 'Sketch datum plane'))
        self.plane = QtWidgets.QComboBox()
        self.plane.setAccessibleName('New sketch plane')
        self.plane.addItem('Choose an earlier datum plane…', None)
        for choice in planes:
            self.plane.addItem(f'{choice.position}. {choice.name}', choice.identifier)
        form.addRow('New support', self.plane)
        self.result = QtWidgets.QLabel('Local geometry and constraints will stay unchanged. Nothing moves until Redefine.')
        self.result.setTextFormat(QtCore.Qt.PlainText)
        self.result.setWordWrap(True)
        form.addRow(self.result)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setText('Redefine')
        self.confirm.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.plane.currentIndexChanged.connect(self.review)

    def review(self):
        self.plan = None
        if plane := self.plane.currentData():
            try:
                self.plan = redefine_sketch_plane(self.graph, self.sketch_id, plane)
                shift = ', '.join(f'{value / LENGTH_UNITS[self.units]:+.6g}' for value in self.plan.shift)
                dependencies = ('Rebuilds: ' + ', '.join(self.plan.extrusions) if self.plan.extrusions
                                else 'No dependent extrusions.')
                self.result.setText(f'World shift X, Y, Z: {shift} {self.units}.\nLocal geometry remains exact. {dependencies}')
            except (ValueError, RuntimeError) as exc:
                self.result.setText(str(exc))
        else:
            self.result.setText('Choose a different retained datum plane.')
        self.confirm.setEnabled(self.plan is not None)
