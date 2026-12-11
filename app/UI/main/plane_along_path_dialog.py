"""Construct and edit a point or perpendicular plane on a single open B-rep edge."""
from dataclasses import replace

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.feature_graph import Feature
from UI.model.expressions import evaluate_expression
from UI.model.plane_along_path import resolve_path_frame


class PlaneAlongPathDialog(QtWidgets.QDialog):
    kind = 'plane_along_path'
    result_kind = 'datum_plane'
    title = 'Plane Along Path'
    edit_title = 'Edit Plane Along Path'

    def __init__(self, manager, parent=None, *, references=(), editing=None, translate=None):
        super().__init__(parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.editing = editing
        self.feature = editing or Feature.create(self.title, self.result_kind, {
            'method': self.kind, 'references': list(references), 'relative': .5,
        })
        self.translate = translate or (lambda value: value)
        self.setWindowTitle(self.translate(self.edit_title if editing else self.title))
        self.preview = self.result_shape = self.candidate = None
        self.form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem(self.translate('Relative position'), 'relative')
        self.mode.addItem(self.translate('Distance along path'), 'distance')
        params = self.feature.parameters
        self.mode.setCurrentIndex(1 if 'distance' in params else 0)
        self.current_mode = self.mode.currentData()
        self.relative = ExpressionSpinBox()
        self.relative.setDecimals(4)
        self.relative.setRange(0., 1.)
        self.relative.setSingleStep(.05)
        self.relative.setKeyboardTracking(False)
        self.distance = ExpressionSpinBox()
        self.distance.setDecimals(6)
        self.distance.setRange(0., 1.e9)
        self.distance.setKeyboardTracking(False)
        self.distance.set_length_unit(manager.document_units)
        self.length_field = QtWidgets.QLabel('—')
        self.form.addRow(self.translate('Path length'), self.length_field)
        self.form.addRow(self.translate('Distance type'), self.mode)
        self.form.addRow(self.translate('Relative position'), self.relative)
        self.form.addRow(self.translate('Distance along path'), self.distance)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)
        edge, _, _ = resolve_path_frame(params['references'], self.graph.results, self.graph.body_names)
        self.length = edge.length
        self.length_field.setText(f"{self.distance.textFromValue(self.length)} {manager.document_units}")
        field = self.active_field()
        value = params[self.current_mode]
        variables = self.graph.values_for(editing.id) if editing else self.graph.values_for()
        self.relative.variables = self.distance.variables = variables
        field.setValue(evaluate_expression(value, variables) if isinstance(value, str) else value)
        self.initial = (self.current_mode, field.value(), value)
        self.relative.valueChanged.connect(self.update_preview)
        self.distance.valueChanged.connect(self.update_preview)
        self.mode.currentIndexChanged.connect(self.change_mode)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def active_field(self):
        return self.relative if self.current_mode == 'relative' else self.distance

    def change_mode(self):
        previous = self.active_field().value()
        self.current_mode = self.mode.currentData()
        active = self.active_field()
        with QtCore.QSignalBlocker(active):
            active.setValue(previous / self.length if self.current_mode == 'relative' else previous * self.length)
        self.update_preview()

    def update_preview(self, *args):
        self.form.setRowVisible(self.relative, self.current_mode == 'relative')
        self.form.setRowVisible(self.distance, self.current_mode == 'distance')
        self.clear_preview(render=False)
        self.result_shape = self.candidate = None
        try:
            params = {key: value for key, value in self.feature.parameters.items() if key not in ('relative', 'distance')}
            field = self.active_field()
            value = field.value()
            params[self.current_mode] = (field.stored_expression() or
                                         (self.initial[2] if self.initial[:2] == (self.current_mode, value) else value))
            feature = replace(self.feature, parameters=params)
            candidate = (self.graph.replacing(feature) if self.editing else
                         self.graph.inserting(len(self.graph.features), [feature]))
            result = candidate.results[feature.id]
            self.preview = self.preview_geometry(result)
            self.message.clear()
            self.result_shape, self.candidate = result, candidate
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)
        self.manager.plotter.render()

    def preview_geometry(self, plane):
        mesh = self.manager._datum_mesh(tuple(plane.origin), tuple(plane.z_dir))
        return self.manager._highlight_geometry(mesh, '#51b4de', opacity=.34)

    def accept(self):
        active = self.active_field()
        if not active.hasAcceptableInput():
            active.setFocus()
            return
        active.interpretText()
        self.update_preview()
        if self.candidate is not None:
            super().accept()

    def clear_preview(self, *args, render=True):
        if self.preview is not None:
            self.manager.highlight_renderer.RemoveActor(self.preview)
            self.preview = None
        if render:
            self.manager.plotter.render()

class PointAlongPathDialog(PlaneAlongPathDialog):
    kind = 'point_along_path'
    result_kind = 'datum_point'
    title = 'Point Along Path'
    edit_title = 'Edit Point Along Path'

    def preview_geometry(self, point):
        return self.manager._highlight_geometry(pv.PolyData(np.asarray([tuple(point)])), '#51b4de', size=13)
