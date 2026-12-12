"""Solid Pattern on Path dialog for named open sketch chains."""
from dataclasses import replace

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.extrude_dialog import ExtrudeDialog
from UI.model.body_visibility import resolve_body_targets, solid_body_reference
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature
from UI.model.path_pattern import PATH_DIRECTION_PATTERN_KIND, eligible_sketch_paths


class PathPatternDialog(ExtrudeDialog):
    kind = 'path_pattern'

    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.translate = translate or (lambda value: value)
        self.editing = editing
        self.feature = editing or Feature.create(self.translate('Pattern on Path'), self.kind, {}, self.graph.latest_solid_id)
        self.saved = self.feature.parameters
        position = (next(i for i, item in enumerate(self.graph.features) if item.id == editing.id)
                    if editing is not None else len(self.graph.features))
        self.result_shape = self.candidate = self.handle = self.path_actor = self.start_actor = None
        self.shown_path = None
        self.setWindowTitle(self.translate('Edit Pattern on Path' if editing else 'Pattern on Path'))
        self.setMinimumWidth(315)
        self.body_picker = QtWidgets.QListWidget()
        self.body_picker.setMaximumHeight(136)
        self.body_picker.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.source = self.graph.results[self.feature.input_id]
        self.bodies = list(self.source.solids())
        self.body_names = self.graph.body_names[self.feature.input_id]
        if editing is not None:
            selected = set(resolve_body_targets(self.saved['body_targets'], self.bodies, self.body_names))
        else:
            faces = {manager.selected_face_id, *manager.selected_face_ids}
            topology = manager._cached_solid_topology()
            selected = ({int(topology[1][index]) for index in faces if 0 <= index < len(topology[1])}
                        if topology is not None else set())
            selected.update(index for kind, index in manager.project_selection.keys() if kind == 'body')
        for index in range(len(self.bodies)):
            item = QtWidgets.QListWidgetItem(self.translate('Body {body}').format(body=index + 1))
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if index in selected else QtCore.Qt.Unchecked)
            self.body_picker.addItem(item)
        self.path_picker = QtWidgets.QComboBox()
        self.paths = tuple(eligible_sketch_paths(self.graph.features[:position], self.graph.results))
        self.path_picker.addItem(self.translate('Choose a sketch path'), None)
        for index, (label, refs, _wire) in enumerate(self.paths):
            self.path_picker.addItem(label, index)
            if refs == self.saved.get('path'):
                self.path_picker.setCurrentIndex(index + 1)
        self.path_length = QtWidgets.QLabel()
        self.direction = QtWidgets.QCheckBox(self.translate('Reverse path'))
        self.direction.setChecked(self.saved.get('reverse', False))
        self.orientation = QtWidgets.QComboBox()
        self.orientation.addItem(self.translate('Identical'), self.kind)
        self.orientation.addItem(self.translate('Path Direction'), PATH_DIRECTION_PATTERN_KIND)
        self.orientation.setCurrentIndex(max(0, self.orientation.findData(self.feature.kind)))
        self.quantity = QtWidgets.QSpinBox()
        self.quantity.setRange(2, 100)
        variables = self.graph.values_for(self.feature.id if editing is not None else None)
        self.original_quantity = self.saved.get('count', 3)
        self.quantity.setValue(int(evaluate_expression(str(self.original_quantity), variables)))
        self.original_quantity_value = self.quantity.value()
        self.distribution = QtWidgets.QComboBox()
        for name, key in (('Full path', 'full_path'), ('Extent', 'extent'), ('Spacing', 'spacing')):
            self.distribution.addItem(self.translate(name), key)
        self.distribution.setCurrentIndex(max(0, self.distribution.findData(self.saved.get('path_distribution', 'full_path'))))
        # Legacy files may omit distance or store zero when Full path ignores it.
        self.distance = self.number(10., 1.e-7, 1.e8)
        self.distance.setDecimals(9)
        self.distance.set_length_unit(manager.document_units)
        self.distance.variables = variables
        distance = self.saved.get('distance', 10.)
        if evaluate_expression(str(distance), variables) >= self.distance.minimum():
            self.distance.load_parameter(distance, variables)
        self.form = QtWidgets.QFormLayout()
        self.form.addRow(self.translate('Bodies'), self.body_picker)
        self.form.addRow(self.translate('Sketch path'), self.path_picker)
        self.form.addRow(self.translate('Path length'), self.path_length)
        self.form.addRow(self.direction)
        self.form.addRow(self.translate('Orientation'), self.orientation)
        self.form.addRow(self.translate('Total count'), self.quantity)
        self.form.addRow(self.translate('Distribution'), self.distribution)
        self.form.addRow(self.translate('Distance'), self.distance)
        guide = QtWidgets.QLabel(self.translate(
            'Identical keeps the original pose. Path Direction follows the tangent of one straight segment or circular arc.'))
        guide.setWordWrap(True)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(guide)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        for signal in (self.body_picker.itemChanged, self.path_picker.currentIndexChanged, self.direction.toggled,
                       self.quantity.valueChanged, self.distribution.currentIndexChanged, self.distance.valueChanged,
                       self.orientation.currentIndexChanged):
            signal.connect(self.request_preview)
        self.finished.connect(self.clear_path)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def _show_path(self, index):
        reverse = self.direction.isChecked()
        key = index, reverse
        if key == self.shown_path:
            return
        self.clear_path()
        self.shown_path = key
        if index is None:
            return
        wire = self.paths[index][2]
        points = np.asarray([list(wire.position_at(t)) for t in np.linspace(0., 1., 96)])
        self.path_actor = self.manager._highlight_geometry(
            pv.lines_from_points(points), self.manager.selection_color, width=4)
        parameter = 1. if reverse else 0.
        tangent = wire.tangent_at(parameter) * (-1. if reverse else 1.)
        indicator = pv.Arrow(start=tuple(wire.position_at(parameter)), direction=tuple(tangent),
                             scale=wire.length * .09)
        self.start_actor = self.manager._highlight_geometry(indicator, self.manager.selection_color)

    def clear_path(self, *args):
        for field in ('path_actor', 'start_actor'):
            actor = getattr(self, field)
            if actor is not None:
                self.manager.highlight_renderer.RemoveActor(actor)
                setattr(self, field, None)

    def update_preview(self, *args):
        index = self.path_picker.currentData()
        self._show_path(index)
        self.path_length.setText('—' if index is None else
                                 f'{self.paths[index][2].length / self.distance.length_scale:.8g}'
                                 f'{self.distance.suffix()}')
        uses_distance = self.distribution.currentData() != 'full_path'
        self.form.setRowVisible(self.distance, uses_distance)
        self.distance.setEnabled(uses_distance)
        self._update_common_preview()
        if self.result_shape is None:
            self.manager.plotter.remove_actor('extrude_preview', render=False)
            if (body := self.preview_body()) is not None:
                body.SetVisibility(self._body_original_visibility)
        self._finish_preview()

    def build_shape(self):
        self.candidate = None
        index = self.path_picker.currentData()
        if index is None:
            raise ValueError(self.translate('Choose a named sketch containing one continuous open path.'))
        indices = [index for index in range(len(self.bodies))
                   if self.body_picker.item(index).checkState() == QtCore.Qt.Checked]
        if not indices:
            raise ValueError(self.translate('Choose one or more bodies to pattern.'))
        distribution = self.distribution.currentData()
        quantity = self.quantity.value()
        count = self.original_quantity if quantity == self.original_quantity_value else quantity
        distance = (self.saved.get('distance', 10.) if distribution == 'full_path' else
                    self.distance.stored_expression() or self.distance.value())
        params = {'body_targets': [solid_body_reference(self.bodies, self.body_names, index) for index in indices],
                  'path': self.paths[index][1], 'count': count, 'reverse': self.direction.isChecked(),
                  'path_distribution': distribution, 'distance': distance}
        feature = replace(self.feature, kind=self.orientation.currentData(), parameters=params)
        if self.editing is None:
            self.candidate = self.graph.inserting(len(self.graph.features), [feature])
        else:
            self.candidate = self.graph if feature == self.feature else self.graph.replacing(feature)
        return self.candidate.latest_solid
