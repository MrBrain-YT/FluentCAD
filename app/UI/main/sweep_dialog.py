"""Scene selection and a transactional preview for a sketch sweep."""
from dataclasses import replace

from PySide6 import QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_index
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.geometry_references import make_reference
from UI.model.parametric_sketch import ParametricSketch
from UI.model.sketch_sweep import sweep_curves


class SweepDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, feature=None):
        super().__init__(parent)
        self.setWindowTitle('Edit Sweep' if feature is not None else 'Sweep')
        self.manager = manager
        self.graph = manager.parametric_graph
        self.feature = feature
        self.source = self.graph.before(feature.id) if feature is not None else self.graph
        settings = feature.parameters if feature is not None else {}
        self.base_id = settings.get('base_id') if feature is not None else self.source.latest_solid_id
        self.profile = None
        self.path = []
        self.guide = []
        self.guide_surface = settings.get('guide_surface')
        self.choosing_surface = False
        self.choosing_guide = False
        self.choosing_profile = True
        self.actors = {}
        self.hidden = []
        self.preview = None
        self.candidate = None
        self.edited_feature = None
        self.result_shape = None
        self.curves = dict(sweep_curves(self.source.results))
        self.sections = [(feature_id, index, face)
                         for feature_id, sketch in self.source.results.items() if isinstance(sketch, ParametricSketch)
                         for index, face in enumerate(sketch.profiles)]
        if not self.sections or not self.curves:
            raise ValueError('Create a closed sketch profile and sketch curves for the sweep path.')
        profiles, curves = manager.selected_sketch_operation_inputs()
        sections = {(feature_id, index) for feature_id, index, _ in self.sections}
        profiles = [profile for profile in profiles if profile in sections]
        self.path = [curve for curve in curves if curve in self.curves]
        if feature is not None:
            profiles = [(feature.input_id, sketch_profile_index(self.source.results[feature.input_id], settings))]
            self.path = list(map(tuple, settings.get('path', ())))
            self.guide = list(map(tuple, settings.get('guide') or ()))
        layout = QtWidgets.QVBoxLayout(self)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        choose_profile = QtWidgets.QPushButton('Select Profile', self)
        choose_profile.clicked.connect(self.select_profile)
        layout.addWidget(choose_profile)
        self.guide_button = QtWidgets.QPushButton('Select Guide Rail', self)
        self.guide_button.clicked.connect(self.toggle_guide)
        layout.addWidget(self.guide_button)
        self.surface_button = QtWidgets.QPushButton('Select Guide Surface', self)
        self.surface_button.clicked.connect(self.toggle_surface)
        layout.addWidget(self.surface_button)
        self.clear_surface = QtWidgets.QPushButton('Clear Guide Surface', self)
        self.clear_surface.clicked.connect(self.remove_surface)
        layout.addWidget(self.clear_surface)
        form = QtWidgets.QFormLayout()
        self.orientation = QtWidgets.QComboBox()
        for label, key in [('Follow path', 'follow'), ('Parallel to profile', 'parallel'), ('Frenet', 'frenet')]:
            self.orientation.addItem(label, key)
        self.orientation.setCurrentIndex(self.orientation.findData(settings.get('orientation', 'follow')))
        self.orientation.currentIndexChanged.connect(self._settings_changed)
        form.addRow('Orientation', self.orientation)
        self.twist = ExpressionSpinBox()
        self.twist.setRange(-3600., 3600.)
        self.twist.setSuffix('°')
        self.twist.load_parameter(settings.get('twist', 0.), self.source.values_for())
        self.twist.valueChanged.connect(self._settings_changed)
        form.addRow('Twist', self.twist)
        self.operation = QtWidgets.QComboBox()
        self.operation.addItem('New body', 'new_body')
        if self.base_id is not None:
            for label, key in [('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')]:
                self.operation.addItem(label, key)
        self.operation.setCurrentIndex(self.operation.findData(settings.get('operation', 'new_body')))
        self.operation.currentIndexChanged.connect(self._settings_changed)
        form.addRow('Operation', self.operation)
        layout.addLayout(form)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel, self)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(self._cleanup)
        self.history_view = None
        if feature is not None:
            from UI.main.timeline_preview import TimelinePreview
            self.history_view = TimelinePreview(manager)
            self.history_view.show_solid(self.base_id, pickable=True)
        plotter = self.manager.plotter
        for actor in [*(plotter.actors.get(profile['name']) for profile in manager.profiles),
                      *manager.sketch_spatial_actors]:
            if actor is not None and actor.GetVisibility():
                actor.SetVisibility(False)
                self.hidden.append(actor)
        if len(profiles) == 1:
            self.profile = profiles[0]
            self._show_path()
            self._refresh_preview()
        else:
            self.select_profile()

    def _clear_actors(self):
        for actor in self.actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.actors.clear()

    def _clear_preview(self):
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
        self.candidate = self.result_shape = None
        self.edited_feature = None
        self.ok.setEnabled(False)

    def _cleanup(self, result):
        self._clear_actors()
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
        for actor in self.hidden:
            actor.SetVisibility(True)
        self.hidden.clear()
        if self.history_view is not None:
            self.history_view.close()
        self.manager.plotter.render()

    def select_profile(self):
        self._clear_actors()
        self._clear_preview()
        self.choosing_profile = True
        self.choosing_guide = False
        self.choosing_surface = False
        self.profile = None
        self.guide_button.setEnabled(False)
        self.surface_button.setEnabled(False)
        for feature_id, index, face in self.sections:
            actor = self.manager.plotter.add_mesh(b123d_to_pro_mesh(face), color='#3498db', opacity=.48,
                                                   reset_camera=False, render=False)
            self.actors[actor] = feature_id, index
        self.message.setText('Click a closed sketch profile in the scene.')
        self.manager.plotter.reset_camera_clipping_range()
        self.manager.plotter.render()

    def _show_path(self):
        self.choosing_profile = False
        self.guide_button.setEnabled(True)
        self.surface_button.setEnabled(self.base_id is not None)
        self._clear_actors()
        feature_id, index = self.profile
        actor = self.manager.plotter.add_mesh(
            b123d_to_pro_mesh(self.source.results[feature_id].profiles[index]), color='#3498db',
            opacity=.25, pickable=False, reset_camera=False, render=False)
        self.actors[actor] = None
        for ref, edge in self.curves.items():
            color = '#ffb03b' if ref in self.path else '#b482e0' if ref in self.guide else '#258399'
            actor = self.manager.draw_sketch_edge(edge, color, 3)
            self.actors[actor] = ref
        self.manager.plotter.reset_camera_clipping_range()

    def scene_click(self):
        if self.choosing_surface:
            actor = self.history_view.actor if self.history_view is not None else None
            index, _ = self.manager._get_face_under_mouse(actor)
            if index >= 0:
                body = self.source.results[self.base_id]
                names = self.source.body_names.get(self.base_id)
                self.guide_surface = {'kind': 'face', 'reference': make_reference(self.base_id, body, 'face', index, names)}
                self.guide.clear()
                self.choosing_surface = False
                self._show_path()
                self._refresh_preview()
            return
        picker = self.manager._pick_actor(self.actors, tolerance=.006)
        if picker is None:
            return
        actor = picker.GetActor()
        selection = self.actors.get(actor)
        if selection is None:
            return
        if self.choosing_profile:
            self.profile = selection
            self._show_path()
        else:
            targets = self.guide if self.choosing_guide else self.path
            other = self.path if self.choosing_guide else self.guide
            if selection in other:
                self.message.setText('Choose separate segments for the path and guide rail.')
                return
            if selection in targets:
                targets.remove(selection)
                actor.GetProperty().SetColor(.15, .51, .60)
            else:
                targets.append(selection)
                actor.GetProperty().SetColor(*((.70, .51, .88) if self.choosing_guide else (1., .69, .23)))
        self._refresh_preview()

    def toggle_guide(self):
        self.choosing_guide = not self.choosing_guide
        self.choosing_surface = False
        if self.choosing_guide:
            self.guide_surface = None
        self._refresh_preview()

    def toggle_surface(self):
        self.choosing_surface = not self.choosing_surface
        self.choosing_guide = False
        self._refresh_preview()

    def cancel_geometry_pick(self):
        if not self.choosing_surface and not self.choosing_guide:
            return False
        self.choosing_surface = self.choosing_guide = False
        self._refresh_preview()
        return True

    def remove_surface(self):
        self.guide_surface = None
        self.choosing_surface = False
        self._refresh_preview()

    def _settings_changed(self):
        if not self.choosing_profile:
            self._refresh_preview()

    def _refresh_preview(self):
        self._clear_preview()
        self.guide_button.setText('Done picking rail' if self.choosing_guide else
                                 f'Guide Rail · {len(self.guide)}' if self.guide else 'Select Guide Rail')
        self.surface_button.setText('Cancel surface selection' if self.choosing_surface else
                                    'Guide Surface · Change' if self.guide_surface else 'Select Guide Surface')
        self.clear_surface.setVisible(self.guide_surface is not None)
        if self.choosing_surface:
            self.message.setText('Click the face that contains the sweep path.')
        elif not self.path:
            self.message.setText('Click the segments of a connected path. Click again to remove a segment.')
        else:
            try:
                source_id, index = self.profile
                selection = self.manager.profile_selection_parameters(self.source.results[source_id], index)
                selection['path'] = [list(ref) for ref in self.path]
                selection['orientation'] = self.orientation.currentData()
                selection['twist'] = self.twist.stored_expression() or self.twist.value()
                selection['operation'] = self.operation.currentData()
                if self.guide:
                    selection['guide'] = [list(ref) for ref in self.guide]
                if self.guide_surface:
                    selection['guide_surface'] = self.guide_surface
                if self.base_id:
                    selection['base_id'] = self.base_id
                if self.feature is not None:
                    feature = replace(self.feature, input_id=source_id, parameters=selection)
                else:
                    feature = Feature.create('Sweep', 'sweep', selection, source_id)
                candidate = FeatureGraph([*self.source.features, feature], self.source.parameters, previous=self.source)
                shape = candidate.results[feature.id]
                preview = shape.solids()[-1] if selection['operation'] == 'new_body' else shape
                self.preview = self.manager.plotter.add_mesh(b123d_to_pro_mesh(preview), color='#1ca989', opacity=.42,
                                                              pickable=False, reset_camera=False, render=False)
                self.candidate, self.result_shape = candidate, shape
                self.edited_feature = feature
                self.ok.setEnabled(True)
                self.message.setText('Click segments for the guide rail.' if self.choosing_guide else
                                     f'{len(self.path)} path segments selected. Click OK to apply the sweep.')
            except (ValueError, RuntimeError) as exc:
                self.message.setText(str(exc))
        self.manager.plotter.render()
