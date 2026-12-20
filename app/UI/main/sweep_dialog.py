"""Scene selection and a transactional preview for a sketch sweep."""
from dataclasses import replace

import build123d as cad
from PySide6 import QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.sweep_preview_inspection import SweepInspection
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_index
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.plane_along_path import NATIVE_PATH_TYPES, path_plane_references, solid_chain_references
from UI.model.thin_tangent_chain import resolve_tangent_plan
from UI.model.parametric_sketch import ParametricSketch
from UI.model.sketch_sweep import MAX_MODEL_SWEEP_EDGES, RAIL_PREFIX, SOLID_PATH_CHAIN, sweep_curves, sweep_model_path
from UI.model.sweep_scope import BOOL_OPERATIONS, SCOPE, available_sweep_targets


class SweepDialog(QtWidgets.QDialog):
    kind = 'sweep'
    def __init__(self, manager, parent=None, *, feature=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.translate = translate or (lambda text: text)
        self.setWindowTitle(self.translate('Edit Sweep' if feature is not None else 'Sweep'))
        self.manager = manager
        self.inspection = SweepInspection(manager)
        self.graph = manager.parametric_graph
        self.feature = feature
        self.source = self.graph.before(feature.id) if feature is not None else self.graph
        settings = feature.parameters if feature is not None else {}
        self.base_id = settings.get('base_id') if feature is not None else self.source.latest_solid_id
        self.profile = None
        self.path = []
        self.guide = []
        self.guide_surface = settings.get('guide_surface')
        self.face_profile = settings.get('face_profile')
        self.solid_path = settings.get('solid_path')
        self.solid_chain = settings.get(SOLID_PATH_CHAIN) is True
        self.choosing_chain = False
        self.chain_pending = set()
        self.choosing_face = False
        self.hidden_body_ids = frozenset(hidden_body_ids or ())
        self.saved_scope = settings.get(SCOPE)
        self.preview_base_visibility = None
        self.choosing_edge = False
        self.stock = self.source.results.get(self.base_id)
        self.stock_edges = self._eligible_stock_edges()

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
        if not self.sections and self.stock is None:
            raise ValueError('Create a closed sketch profile or a planar solid face for Sweep.')
        if not self.curves and not self.stock_edges and not self.solid_path:
            raise ValueError('Create sketch curves or choose a finite solid edge for the sweep path.')

        profiles, curves = manager.selected_sketch_operation_inputs()
        sections = {(feature_id, index) for feature_id, index, _ in self.sections}
        profiles = [profile for profile in profiles if profile in sections]
        self.path = [curve for curve in curves if curve in self.curves]
        if feature is not None:
            profiles = [(feature.input_id, sketch_profile_index(self.source.results[feature.input_id], settings))] if not self.face_profile else []
            self.path = list(map(tuple, settings.get('path', ())))
            self.guide = list(map(tuple, settings.get('guide') or ()))
        layout = QtWidgets.QVBoxLayout(self)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        choose_profile = QtWidgets.QPushButton('Select Profile', self)
        choose_profile.clicked.connect(self.select_profile)
        layout.addWidget(choose_profile)
        self.face_button = QtWidgets.QPushButton(self.translate('Select Planar Face'), self)
        self.face_button.clicked.connect(self.toggle_face)
        self.face_button.setVisible(self.stock is not None)
        layout.addWidget(self.face_button)
        self.edge_button = QtWidgets.QPushButton(self.translate('Select Solid Edge'), self)
        self.edge_button.clicked.connect(self.toggle_edge)
        self.edge_button.setVisible(bool(self.stock_edges))
        layout.addWidget(self.edge_button)
        chain_controls = QtWidgets.QHBoxLayout()
        self.chain_button = QtWidgets.QPushButton(self.translate('Select Model Edge Chain'), self)
        self.chain_button.setObjectName('sweep-model-edge-chain')
        self.chain_button.clicked.connect(self.toggle_chain)
        chain_controls.addWidget(self.chain_button, 1)
        self.finish_chain_button = QtWidgets.QPushButton(self.translate('Use Edge Chain'), self)
        self.finish_chain_button.setObjectName('sweep-apply-model-chain')
        self.finish_chain_button.clicked.connect(self.finish_chain)
        self.finish_chain_button.hide()
        chain_controls.addWidget(self.finish_chain_button)
        layout.addLayout(chain_controls)
        self.tangent_button = QtWidgets.QPushButton(self.translate('Extend Path Tangents'), self)
        self.tangent_button.clicked.connect(self.extend_path)
        layout.addWidget(self.tangent_button)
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
        self.fraction = ExpressionSpinBox(self)
        self.fraction.setObjectName('sweep-distance-fraction')
        self.fraction.setDecimals(5)
        self.fraction.setRange(.00001, 1.)
        self.fraction.setSingleStep(.05)
        self.fraction.load_parameter(settings.get('fraction', 1.), self.source.values_for())
        self.fraction.valueChanged.connect(self._settings_changed)
        self.fraction.editingFinished.connect(self._settings_changed)
        form.addRow(self.translate('Distance'), self.fraction)
        self.twist = ExpressionSpinBox()
        self.twist.setRange(-3600., 3600.)
        self.twist.setSuffix('°')
        self.twist.load_parameter(settings.get('twist', 0.), self.source.values_for())
        self.twist.valueChanged.connect(self._settings_changed)
        form.addRow('Twist', self.twist)
        self.taper = ExpressionSpinBox(self)
        self.taper.setObjectName('sweep-taper-angle')
        self.taper.setRange(-88.999, 88.999)
        self.taper.setSuffix('°')
        self.taper.load_parameter(settings.get('sweep_taper', 0.), self.source.values_for())
        self.taper.valueChanged.connect(self._settings_changed)
        self.taper.editingFinished.connect(self._settings_changed)
        form.addRow(self.translate('Taper Angle'), self.taper)
        self.scaling = QtWidgets.QComboBox(self)
        self.scaling.setObjectName('sweep-profile-scaling')
        for label, key in [('None', 'none'), ('Scale', 'scale'), ('Stretch', 'stretch')]:
            self.scaling.addItem(label, key)
        self.scaling.setCurrentIndex(max(0, self.scaling.findData(settings.get('rail_scaling', 'none'))))
        self.scaling.currentIndexChanged.connect(self._settings_changed)
        form.addRow(self.translate('Profile Scaling'), self.scaling)
        self.form = form
        self.operation = QtWidgets.QComboBox()
        self.operation.addItem('New body', 'new_body')
        if self.base_id is not None:
            for label, key in [('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')]:
                self.operation.addItem(label, key)
        self.operation.setCurrentIndex(self.operation.findData(settings.get('operation', 'new_body')))
        self.operation.currentIndexChanged.connect(self._settings_changed)
        form.addRow('Operation', self.operation)
        self.scope_mode = QtWidgets.QComboBox(self)
        self.scope_mode.setObjectName('sweep-objects-to-cut')
        if feature is not None and self.saved_scope is None and settings.get('operation') in BOOL_OPERATIONS:
            self.scope_mode.addItem(self.translate('All bodies (legacy)'), 'legacy')
        self.scope_mode.addItem(self.translate('Auto-select visible bodies'), 'auto')
        if self.saved_scope is not None:
            self.scope_mode.addItem(self.translate('Keep previously selected bodies'), 'keep')
            self.scope_mode.setCurrentIndex(self.scope_mode.findData('keep'))
        self.scope_mode.currentIndexChanged.connect(self._settings_changed)
        form.addRow(self.translate('Objects To Cut'), self.scope_mode)
        layout.addLayout(form)
        analysis = QtWidgets.QGroupBox(self.translate('Preview Analysis'), self)
        checks = QtWidgets.QFormLayout(analysis)
        self.analysis_mode = QtWidgets.QComboBox(self)
        self.analysis_mode.setObjectName('sweep-analysis-mode')
        for label, key in [('None', 'none'), ('Zebra', 'zebra'),
                           ('Curvature Map', 'curvature'), ('Isocurves', 'isocurves')]:
            self.analysis_mode.addItem(self.translate(label), key)
        checks.addRow(self.translate('Analysis'), self.analysis_mode)
        self.analysis_detail = QtWidgets.QSpinBox(self)
        self.analysis_detail.setRange(1, 16)
        self.analysis_detail.setValue(4)
        checks.addRow(self.translate('Count'), self.analysis_detail)
        self.analysis_curvature = QtWidgets.QComboBox(self)
        for label, key in [('Gaussian', 'gaussian'), ('Minimum', 'minimum'), ('Maximum', 'maximum'),
                           ('Mean curvature', 'mean')]:
            self.analysis_curvature.addItem(self.translate(label), key)
        checks.addRow(self.translate('Curvature'), self.analysis_curvature)
        self.analysis_limit = QtWidgets.QDoubleSpinBox(self)
        self.analysis_limit.setDecimals(5)
        self.analysis_limit.setRange(.00001, 100000.)
        self.analysis_limit.setValue(.04)
        self.analysis_limit.setKeyboardTracking(False)
        checks.addRow(self.translate('Limit'), self.analysis_limit)
        self.analysis_message = QtWidgets.QLabel(self)
        self.analysis_message.setWordWrap(True)
        checks.addRow(self.analysis_message)
        self.analysis_form = checks
        for field in (self.analysis_mode, self.analysis_curvature):
            field.currentIndexChanged.connect(self._refresh_inspection)
        for field in (self.analysis_detail, self.analysis_limit):
            field.valueChanged.connect(self._refresh_inspection)
        self._refresh_inspection(render=False)
        layout.addWidget(analysis)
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
        if len(profiles) == 1 or self.face_profile:
            self.profile = profiles[0] if profiles else None
            self._show_path()
            self._refresh_preview()
        else:
            self.select_profile()

    def _eligible_stock_edges(self):
        if self.stock is None or not hasattr(self.stock, 'edges'):
            return {}
        edges = self.stock.edges()
        if len(edges) > 1024:
            return {}
        ids = self.source.body_names.get(self.base_id, ())
        if self.hidden_body_ids and ids and len(ids) == len(self.stock.solids()):
            saved_body = self.solid_path[0].get('body_id') if self.solid_path else None
            visible = {hash(edge.wrapped) for index, body in enumerate(self.stock.solids())
                       if ids[index] not in self.hidden_body_ids or ids[index] == saved_body
                       for edge in body.edges()}
        else:
            visible = None
        return {i: edge for i, edge in enumerate(edges)
                if edge.geom_type in NATIVE_PATH_TYPES and not edge.is_closed
                and (visible is None or hash(edge.wrapped) in visible)}

    def update_body_visibility(self, hidden_body_ids):
        hidden = frozenset(hidden_body_ids or ())
        if hidden == self.hidden_body_ids:
            return
        self.hidden_body_ids = hidden
        self.stock_edges = self._eligible_stock_edges()
        self.edge_button.setVisible(bool(self.stock_edges))
        self.chain_pending.intersection_update(self.stock_edges)
        if self.choosing_edge or self.choosing_chain:
            self._show_path()
        if not self.choosing_profile or self.choosing_face:
            self._refresh_preview()

    def _profile_section(self):
        if self.face_profile:
            identity = self.face_profile['feature_id']
            shape = self.source.results[identity]
            index = resolve_reference(self.face_profile, shape, identity,
                                      body_names=self.source.body_names.get(identity))
            return identity, shape.faces()[index]
        identity, index = self.profile
        return identity, self.source.results[identity].profiles[index]

    def _model_actor(self):
        return self.history_view.actor if self.history_view is not None else self.manager.plotter.actors.get('main_part')

    def toggle_face(self):
        if self.stock is None:
            return
        if self.choosing_face:
            self.choosing_face = False
            if self.profile or self.face_profile:
                self._show_path()
                self._refresh_preview()
            else:
                self.select_profile()
            return
        self.choosing_face = True
        self.choosing_edge = self.choosing_guide = self.choosing_surface = False
        self.choosing_chain = False
        self._clear_actors()
        self._refresh_preview()

    def toggle_edge(self):
        if self.choosing_profile or not self.stock_edges:
            return
        self.choosing_edge = not self.choosing_edge
        self.choosing_chain = False
        self.choosing_face = self.choosing_guide = self.choosing_surface = False
        self._show_path()
        self._refresh_preview()

    def toggle_chain(self):
        if self.choosing_profile or not self.stock_edges:
            return False
        self.choosing_chain = not self.choosing_chain
        self.choosing_edge = self.choosing_face = self.choosing_guide = self.choosing_surface = False
        self.chain_pending.clear()
        if self.choosing_chain and self.solid_chain and self.solid_path:
            try:
                names = self.source.body_names.get(self.base_id)
                self.chain_pending = {resolve_reference(ref, self.stock, self.base_id, body_names=names)
                                      for ref in self.solid_path[:-1]}
            except (ValueError, RuntimeError):
                self.chain_pending.clear()
        self._show_path()
        self._refresh_preview()
        return True

    def finish_chain(self):
        if not self.choosing_chain or len(self.chain_pending) < 2:
            return False
        try:
            self.solid_path = solid_chain_references(
                self.stock, self.base_id, self.source.body_names.get(self.base_id), self.chain_pending)
        except (ValueError, RuntimeError) as error:
            self.message.setText(self.translate(str(error)))
            return False
        self.solid_chain = True
        self.path.clear()
        self.choosing_chain = False
        self.chain_pending.clear()
        self._show_path()
        self._refresh_preview()
        return True

    def extend_path(self):
        try:
            if not self.path or len({identity for identity, _ in self.path}) != 1:
                raise ValueError('Select seed curves in one sketch for tangent chaining.')
            seed = self.path[0]
            plan, _ = resolve_tangent_plan([list(ref) for ref in self.path], seed[0], self.source.results)
            if len(plan.paths) != 1:
                raise ValueError('The selected seeds do not form one tangent chain.')
            self.path = [seed, *(tuple(ref) for ref in plan.references if tuple(ref) != seed)]
            self._show_path()
            self._refresh_preview()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))

    def _clear_actors(self):
        for actor in self.actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.actors.clear()

    def _restore_base_visibility(self):
        if self.preview_base_visibility is not None:
            actor, visible = self.preview_base_visibility
            actor.SetVisibility(visible)
            self.preview_base_visibility = None

    def _clear_preview(self):
        self.inspection.clear()
        self._restore_base_visibility()
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
        self.candidate = self.result_shape = None
        self.edited_feature = None
        self.ok.setEnabled(False)

    def _cleanup(self, result):
        self.inspection.clear()
        self._restore_base_visibility()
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
        self.choosing_face = self.choosing_edge = self.choosing_chain = False
        self.chain_pending.clear()
        self.face_profile = None
        self.choosing_guide = False
        self.choosing_surface = False
        self.profile = None
        self.guide_button.setEnabled(False)
        self.edge_button.setEnabled(False)
        self.chain_button.setEnabled(False)
        self.tangent_button.setEnabled(False)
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
        self.edge_button.setEnabled(bool(self.stock_edges))
        self.chain_button.setEnabled(len(self.stock_edges) >= 2)
        self.tangent_button.setEnabled(bool(self.path) and not self.choosing_edge and not self.choosing_chain and not self.choosing_guide)
        self.surface_button.setEnabled(self.base_id is not None)
        self._clear_actors()
        _, section = self._profile_section()
        actor = self.manager.plotter.add_mesh(
            b123d_to_pro_mesh(section), color='#3498db',
            opacity=.25, pickable=False, reset_camera=False, render=False)
        self.actors[actor] = None
        if self.choosing_edge or self.choosing_chain:
            for index, edge in self.stock_edges.items():
                color = '#ffb03b' if self.choosing_chain and index in self.chain_pending else '#258399'
                actor = self.manager.draw_sketch_edge(edge, color, 3)
                self.actors[actor] = index
        else:
            if self.solid_path:
                try:
                    native = sweep_model_path(self.solid_path, self.solid_chain, self.source.results, self.source.body_names)
                    for edge in native:
                        self.actors[self.manager.draw_sketch_edge(edge, '#ffb03b', 4, pickable=False)] = None
                except (ValueError, RuntimeError):
                    pass  # The graph preview reports the unresolved path.

            for ref, edge in self.curves.items():
                color = '#ffb03b' if ref in self.path else '#b482e0' if ref in self.guide else '#258399'
                actor = self.manager.draw_sketch_edge(edge, color, 3)
                self.actors[actor] = ref
        self.manager.plotter.reset_camera_clipping_range()

    def scene_click(self):
        if self.choosing_face:
            index, point = self.manager._get_face_under_mouse(self._model_actor())
            if index < 0:
                return
            try:
                face = self.stock.faces()[index]
                if face.geom_type != cad.GeomType.PLANE:
                    raise ValueError('Select a planar face as the sweep section.')
                self.face_profile = make_reference(self.base_id, self.stock, 'face', index,
                                                  self.source.body_names.get(self.base_id), anchor=point, body_frame=True)
            except (ValueError, RuntimeError) as exc:
                self.message.setText(str(exc))
                return
            self.profile = None
            self.choosing_face = False
            self._show_path()
            self._refresh_preview()
            return
        if self.choosing_chain:
            picker = self.manager._pick_actor(self.actors, tolerance=.006)
            if picker is None or (index := self.actors.get(picker.GetActor())) is None:
                return
            if index in self.chain_pending:
                self.chain_pending.remove(index)
            elif len(self.chain_pending) >= MAX_MODEL_SWEEP_EDGES:
                self.message.setText(self.translate('Limit the model path to 16 edges.'))
                return
            else:
                self.chain_pending.add(index)
            self._show_path()
            self._refresh_preview()
            return
        if self.choosing_edge:
            picker = self.manager._pick_actor(self.actors, tolerance=.006)
            if picker is None or (index := self.actors.get(picker.GetActor())) is None:
                return
            try:
                self.solid_path = path_plane_references(self.stock, self.base_id,
                    self.source.body_names.get(self.base_id), index, extended=True)
            except (ValueError, RuntimeError) as exc:
                self.message.setText(str(exc))
                return
            self.path.clear()
            self.solid_chain = False
            self.choosing_edge = False
            self._show_path()
            self._refresh_preview()
            return
        if self.choosing_surface:
            actor = self._model_actor()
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
        if not self.choosing_profile and not self.choosing_guide and self.inspection.pick_face():
            self._refresh_inspection()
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
            if not self.choosing_guide and self.solid_path:
                self.solid_path = None
                self.solid_chain = False
                self.path = [selection]
                self._show_path()
                self._refresh_preview()
                return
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
        self.tangent_button.setEnabled(bool(self.path) and not self.choosing_guide)
        self._refresh_preview()

    def toggle_guide(self):
        self.choosing_guide = not self.choosing_guide
        self.choosing_face = self.choosing_edge = self.choosing_surface = self.choosing_chain = False
        self._show_path()
        if self.choosing_guide:
            self.guide_surface = None
        self._refresh_preview()

    def toggle_surface(self):
        self.choosing_surface = not self.choosing_surface
        self.choosing_face = self.choosing_edge = self.choosing_guide = self.choosing_chain = False
        self._show_path()
        self._refresh_preview()

    def cancel_geometry_pick(self):
        if self.choosing_face:
            self.toggle_face()
            return True
        if self.choosing_chain:
            self.toggle_chain()
            return True
        if self.choosing_edge:
            self.toggle_edge()
            return True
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

    def _candidate_from(self, feature):
        return FeatureGraph([*self.source.features, feature], self.source.parameters, previous=self.source)

    def _scope_selection(self, operation):
        mode = self.scope_mode.currentData()
        if operation not in BOOL_OPERATIONS or mode == 'legacy':
            return None
        if mode == 'keep' and self.saved_scope is not None:
            ids = self.saved_scope['bodies']
        else:
            ids = available_sweep_targets(self.stock, self.source.body_names.get(self.base_id), self.hidden_body_ids)
        if not ids:
            raise ValueError('No eligible visible bodies are available for this Sweep.')
        return {'mode': mode, 'bodies': list(ids)}

    def _visible_scope_preview(self, candidate, shape, feature):
        names = candidate.body_names.get(feature.id, ())
        visible = [body for body, name in zip(shape.solids(), names, strict=True)
                   if name not in self.hidden_body_ids]
        if (actor := self._model_actor()) is not None:
            self.preview_base_visibility = (actor, actor.GetVisibility())
            actor.SetVisibility(False)
        return cad.Part(visible) if visible else None

    def _refresh_inspection(self, *_args, render=True):
        mode = self.analysis_mode.currentData()
        self.analysis_form.setRowVisible(self.analysis_detail, mode in ('zebra', 'isocurves'))
        self.analysis_form.setRowVisible(self.analysis_curvature, mode == 'curvature')
        self.analysis_form.setRowVisible(self.analysis_limit, mode == 'curvature')
        try:
            note = self.inspection.update(mode, detail=self.analysis_detail.value(),
                                          curvature_mode=self.analysis_curvature.currentData(),
                                          curvature_limit=self.analysis_limit.value())
        except (ValueError, RuntimeError) as exc:
            note = str(exc)
        self.analysis_message.setText(self.translate(note))
        self.analysis_form.setRowVisible(self.analysis_message, bool(note))
        if render:
            self.manager.plotter.render()

    def _refresh_preview(self):
        self._clear_preview()
        self.guide_button.setText('Done picking rail' if self.choosing_guide else
                                 f'Guide Rail · {len(self.guide)}' if self.guide else 'Select Guide Rail')
        self.surface_button.setText('Cancel surface selection' if self.choosing_surface else
                                    'Guide Surface · Change' if self.guide_surface else 'Select Guide Surface')
        self.clear_surface.setVisible(self.guide_surface is not None)
        self.form.setRowVisible(self.scaling, bool(self.guide) or self.choosing_guide)
        self.form.setRowVisible(self.scope_mode, self.operation.currentData() in BOOL_OPERATIONS)
        self.face_button.setText(self.translate('Cancel face selection' if self.choosing_face else 'Select Planar Face'))
        self.edge_button.setText(self.translate('Cancel edge selection' if self.choosing_edge else 'Select Solid Edge'))
        self.chain_button.setText(self.translate('Cancel edge chain selection' if self.choosing_chain else 'Select Model Edge Chain'))
        self.finish_chain_button.setVisible(self.choosing_chain)
        self.finish_chain_button.setEnabled(self.choosing_chain and len(self.chain_pending) >= 2)
        if self.choosing_face:
            self.message.setText('Click the planar face that defines the sweep section.')
        elif self.choosing_chain:
            self.message.setText(self.translate('Pick connected edges on one body. Pick again to remove an edge.')
                                 + f' ({len(self.chain_pending)})')
        elif self.choosing_edge:
            self.message.setText('Click one finite edge to use as the sweep path.')
        elif self.choosing_surface:
            self.message.setText('Click the face that contains the sweep path.')
        elif not self.path and not self.solid_path:
            self.message.setText('Click the segments of a connected path. Click again to remove a segment.')
        else:
            try:
                source_id, _ = self._profile_section()
                if self.face_profile is not None:
                    selection = {'face_profile': self.face_profile}
                else:
                    selection = self.manager.profile_selection_parameters(self.source.results[source_id], self.profile[1])
                if self.solid_path:
                    selection['solid_path'] = self.solid_path
                    if self.solid_chain:
                        selection[SOLID_PATH_CHAIN] = True
                else:
                    selection['path'] = [list(ref) for ref in self.path]
                fraction = self.fraction.stored_expression() or self.fraction.value()
                if fraction != 1.:
                    selection['fraction'] = fraction
                selection['orientation'] = self.orientation.currentData()
                taper = self.taper.stored_expression() or self.taper.value()
                if taper:
                    selection['sweep_taper'] = taper
                if self.guide and self.scaling.currentData() != 'none':
                    selection['rail_scaling'] = self.scaling.currentData()
                selection['twist'] = self.twist.stored_expression() or self.twist.value()
                selection['operation'] = self.operation.currentData()
                if (scope := self._scope_selection(selection['operation'])) is not None:
                    selection[SCOPE] = scope
                if self.guide:
                    selection['guide'] = [list(ref) for ref in self.guide]
                    if fraction != 1.:
                        selection[RAIL_PREFIX] = True
                if self.guide_surface:
                    selection['guide_surface'] = self.guide_surface
                if self.base_id:
                    selection['base_id'] = self.base_id
                if self.feature is not None:
                    feature = replace(self.feature, input_id=source_id, parameters=selection)
                else:
                    feature = Feature.create('Sweep', 'sweep', selection, source_id)
                candidate = self._candidate_from(feature)
                if scope is not None and scope['mode'] == 'auto':
                    touched = list(candidate.reviewed_touched.get(feature.id, ()))
                    if set(touched) != set(scope['bodies']):
                        selection[SCOPE] = {'mode': 'auto', 'bodies': touched}
                        feature = replace(feature, parameters=selection)
                        candidate = self._candidate_from(feature)
                shape = candidate.results[feature.id]
                if selection['operation'] == 'new_body':
                    preview = shape.solids()[-1]
                elif scope is not None:
                    preview = self._visible_scope_preview(candidate, shape, feature)
                else:
                    preview = shape
                if preview is not None:
                    mesh = b123d_to_pro_mesh(preview)
                    self.preview = self.manager.plotter.add_mesh(mesh, color='#1ca989', opacity=.42,
                                                                  pickable=False, reset_camera=False, render=False)
                    self.inspection.bind(self.preview, mesh, preview)
                self.candidate, self.result_shape = candidate, shape
                self.edited_feature = feature
                self.ok.setEnabled(True)
                message = ('Click segments for the guide rail.' if self.choosing_guide else
                           f'{len(self.path) or len(self.solid_path or [None, None]) - 1} path segments selected. Click OK to apply the sweep.')
                if scope is not None:
                    message += f" Affected bodies: {len(selection[SCOPE]['bodies'])}."
                self.message.setText(message)
            except (ValueError, RuntimeError) as exc:
                self._restore_base_visibility()
                self.message.setText(str(exc))
        self._refresh_inspection(render=False)
        self.manager.plotter.render()
