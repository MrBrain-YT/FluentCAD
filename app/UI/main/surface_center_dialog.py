"""Native center preview and transactional selection without requiring a solid."""
from dataclasses import replace

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.surface_center_point import SURFACE_CENTER_PROMPT, build_surface_center, surface_center_selection


class SurfaceCenterDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.manager, self.plotter = manager, manager.plotter
        self.graph = manager.parametric_graph
        self.translate = translate or str
        self.feature = editing or Feature.create('Point At Center', 'datum_point', {})
        self.editing = editing
        if self.graph is None:
            raise ValueError(self.translate(SURFACE_CENTER_PROMPT))
        features = self.graph.features
        stop = next((i for i, step in enumerate(features) if step.id == self.feature.id), len(features))
        self.eligible = {step.id for step in features[:stop]}
        self.parameters = editing.parameters if editing else None
        self.display = None
        self.actors = []
        self.candidate = self.result_point = None
        self.selection_error = None
        self.setWindowTitle(self.translate('Edit Point At Center' if editing else 'Point At Center'))
        self.setProperty('anchorUnderCube', True)
        layout = QtWidgets.QFormLayout(self)
        self.source = QtWidgets.QLabel()
        self.coordinates = QtWidgets.QLabel()
        self.message = QtWidgets.QLabel()
        for index, widget in enumerate((self.source, self.coordinates, self.message)):
            widget.setWordWrap(True)
            widget.setTextFormat(QtCore.Qt.PlainText)
            if index < 2:
                layout.addRow(self.translate(('Selected support', 'Center coordinates')[index]), widget)
            else:
                layout.addRow(widget)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        if editing is None:
            try:
                surfaces = manager.project_selection.selected_native_surfaces()
                if len(surfaces) == 1:
                    self.use_display(surfaces[0])
                elif len(surfaces) > 1:
                    raise ValueError('Choose just one independent surface for its exact center.')
            except ValueError as exc:
                self.selection_error = str(exc)

    def use_display(self, display):
        if display.identity not in self.eligible:
            raise ValueError('The selected reference cannot be used at this timeline position.')
        self.parameters = surface_center_selection(display)
        self.display = display

    def validate(self):
        if self.manager.parametric_graph is not self.graph or self.manager.plotter is not self.plotter:
            raise ValueError('The model changed. Reopen this tool.')
        if self.parameters is None:
            raise ValueError(SURFACE_CENTER_PROMPT)
        source = self.parameters['references'][0]['reference']['feature_id']
        if source not in self.eligible:
            raise ValueError('The selected reference cannot be used at this timeline position.')
        if self.display is not None and not any(self.display.corresponds(item)
                for item in self.manager.visible_independent_surface_sources()):
            raise ValueError('The selected support surface changed or is hidden. Select it again.')
        return source, build_surface_center('datum_point', self.parameters, self.graph.results)

    def update_preview(self, error=None):
        self.clear()
        self.confirm.setEnabled(False)
        self.source.clear()
        self.coordinates.clear()
        self.result_point = None
        try:
            if error is not None or self.selection_error is not None:
                raise ValueError(error or self.selection_error)
            source, point = self.validate()
            self.result_point = point
            self.source.setText(self.graph.feature_step(source).name)
            factor = LENGTH_UNITS[self.manager.document_units]
            fields = zip('XYZ', point, strict=True)
            self.coordinates.setText('  '.join(f'{axis}: {self.locale().toString(value / factor, "g", 8)}'
                                               for axis, value in fields))
            if self.display is not None:
                self.actors.append(self.plotter.add_mesh(self.display.mesh.copy(deep=True), color='#56bad8', opacity=.45,
                                                         pickable=False, reset_camera=False, render=False))
            self.actors.append(self.plotter.add_points(np.array([tuple(point)]), color='#ffc85a', point_size=14,
                                                       render_points_as_spheres=True, pickable=False,
                                                       reset_camera=False, render=False))
            self.message.clear()
            self.confirm.setEnabled(True)
        except (ValueError, RuntimeError, KeyError) as exc:
            self.message.setText(self.translate(str(exc)))
        self.plotter.render()

    def scene_click(self):
        self.parameters = self.display = self.selection_error = None
        try:
            hit, _ = self.manager.pick_plane_support_geometry(require_unique_surface=True)
            if hit is None or hit[0] != 'surface_plane':
                raise ValueError(SURFACE_CENTER_PROMPT)
            source = next((item for item in self.manager.visible_independent_surface_sources()
                           if item.identity == hit[1]), None)
            if source is None:
                raise ValueError(SURFACE_CENTER_PROMPT)
            self.use_display(source)
        except (ValueError, RuntimeError) as exc:
            self.update_preview(str(exc))
        else:
            self.update_preview()
        return True

    def scene_move(self):
        return False

    scene_release = scene_move

    def accept(self):
        try:
            _, point = self.validate()
            self.feature = replace(self.feature, parameters=self.parameters)
            candidate = (self.graph.replacing(self.feature) if self.editing else
                         self.graph.inserting(len(self.graph.features), [self.feature]))
            if (candidate.blocked.keys() - self.graph.blocked.keys()
                    or (candidate.results[self.feature.id] - point).length > 1.e-7):
                raise ValueError('The reviewed construction no longer produces the same exact point.')
            self.candidate = candidate
        except (ValueError, RuntimeError, KeyError) as exc:
            self.update_preview(str(exc))
            return
        super().accept()

    def clear(self):
        for actor in self.actors:
            self.plotter.remove_actor(actor, render=False)
        self.actors.clear()
