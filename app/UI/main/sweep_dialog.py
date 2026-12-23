"""Scene selection and a transactional preview for a sketch sweep."""
from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import SelectionInput, preview_checkbox
from UI.main.sweep_preview_inspection import SweepInspection
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_index
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.plane_along_path import NATIVE_PATH_TYPES, path_plane_references, solid_chain_references
from UI.model.thin_tangent_chain import resolve_tangent_plan
from UI.model.parametric_sketch import ParametricSketch
from UI.model.sweep_curved_rail import CURVED_RAIL_SCALE, SPATIAL_RAIL_ROTATION
from UI.model.sweep_planar_normal_rail import PLANAR_NORMAL_RAIL
from UI.model.sweep_interior_guide import INTERIOR_GUIDE
from UI.model.sweep_round_guide_path import ROUND_GUIDE_KINDS, ROUND_GUIDE_PATH
from UI.model.sweep_surface_guide import guide_choices, is_independent_guide, resolve_independent_guide
from UI.model.sweep_surface_isopath import ISO_GUIDE_PATH, ISO_PATH_FIELDS, isopath_available, native_isopath
from UI.model.sketch_sweep import MAX_MODEL_SWEEP_EDGES, RAIL_PREFIX, SOLID_PATH_CHAIN, sweep_curves, sweep_model_path
from UI.model.sweep_scope import BOOL_OPERATIONS, SCOPE, available_sweep_targets
from UI.model.parallel_sweep_native import EXACT_PARALLEL_SWEEP, EXACT_PARALLEL_TAPER
from UI.model.sweep_exact_parallel_twist import EXACT_PARALLEL_TWIST
from UI.model.sweep_synchronized_curved_rail import SYNCHRONIZED_CURVED_RAIL
from UI.model.parallel_polygon_taper import POLYGON_PARALLEL_TAPER
from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE, exact_guide_ref
from UI.model.sweep_model_rail import (
    CIRCULAR_RAIL, CLOSED_CIRCULAR_RAIL, MAX_RAIL_EDGES, MODEL_GUIDE_RAIL, native_guide_references, rebuild_model_guide,
)


from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.component_graph import active_component_creation
from UI.model.component_sketch_scope import read_sketch_scope
from UI.model.component_sweep_scope import COMPONENT_SWEEP_SCOPE
from UI.model.pipe_component import install_component_result


class SweepDialog(QtWidgets.QDialog):
    kind = 'sweep'
    def __init__(self, manager, parent=None, *, feature=None, hidden_body_ids=(), hidden_surface_ids=(), translate=None):
        super().__init__(parent)
        self.translate = translate or (lambda text: text)
        self.setWindowTitle(self.translate('Edit Sweep' if feature is not None else 'Sweep'))
        self.setProperty('anchorUnderCube', True)
        self.manager = manager
        self.inspection = SweepInspection(manager)
        self.graph = manager.parametric_graph
        self.revision = self.graph.to_data()
        self.feature = feature
        self.source = self.graph.before(feature.id) if feature is not None else self.graph
        settings = feature.parameters if feature is not None else {}
        self.base_id = settings.get('base_id') if feature is not None else self.source.latest_solid_id
        self.component_occurrence=getattr(manager,'active_component_occurrence',None)
        self.saved_component=settings.get(COMPONENT_SWEEP_SCOPE)
        if feature is not None and self.component_occurrence is not None and (
                self.saved_component is None or self.saved_component['occurrence']!=self.component_occurrence):
            raise ValueError('Activate Root or the original owner before editing this Sweep.')
        occurrence=self.saved_component['occurrence'] if self.saved_component else self.component_occurrence
        self.component_scope=None
        self.component_targets=()
        if occurrence is not None:
            owner=active_component_creation(self.source,occurrence)
            if owner is None:
                raise ValueError('The reviewed Sweep component owner changed.')
            self.component_scope={'component':owner[0],'occurrence':occurrence,'body':None}
            if self.base_id:
                self.component_targets=active_extrude_targets(self.source,occurrence)
        self.profile = None
        self.path = []
        self.guide = []
        self.model_guide = settings.get(MODEL_GUIDE_RAIL)
        self.choosing_model_guide = False
        self.rail_pending = set()
        self.guide_surface = settings.get('guide_surface')
        self.hidden_surface_ids = frozenset(hidden_surface_ids or ())
        self.surface_choices = ()
        self.surface_choice_error = None
        self.guide_highlight = self.isopath_actor = None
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
        owned_ids=None
        if self.component_scope is not None:
            identity=(self.component_scope['component'],self.component_scope['occurrence'])
            owned_ids={step.id for step in self.source.features if step.kind=='planar_sketch'
                       and read_sketch_scope(step.parameters)==identity}
        self.curves = {key:edge for key,edge in sweep_curves(self.source.results)
                       if owned_ids is None or key[0] in owned_ids}
        self.sections = [(feature_id, index, face)
                         for feature_id, sketch in self.source.results.items() if isinstance(sketch, ParametricSketch)
                         and (owned_ids is None or feature_id in owned_ids)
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
        self.section_picker = self._selection_field('Profile', self.select_profile, self.select_profile)
        profile_buttons = QtWidgets.QHBoxLayout()
        profile_buttons.addWidget(self.section_picker, 1)
        self.face_button = QtWidgets.QPushButton(self.translate('Planar Face'), self)
        self.face_button.clicked.connect(self.toggle_face)
        self.face_button.setVisible(self.stock is not None and self.component_scope is None)
        profile_buttons.addWidget(self.face_button, 1)
        layout.addLayout(profile_buttons)
        self.path_picker = self._selection_field('Sweep Path', self.select_sketch_path, self.remove_path)
        layout.addWidget(self.path_picker)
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
        self.rail_picker = self._selection_field('Guide Rail', self.toggle_guide, self.remove_rail)
        self.guide_button = self.rail_picker.button
        self.clear_rail = self.rail_picker.clear_button
        self.clear_rail.setObjectName('sweep-clear-guide-rail')
        layout.addWidget(self.rail_picker)
        rail_buttons = QtWidgets.QHBoxLayout()
        self.native_rail_button = QtWidgets.QPushButton(self.translate('Select Model Rail Edges'), self)
        self.native_rail_button.setObjectName('sweep-select-model-rail')
        self.native_rail_button.clicked.connect(self.toggle_model_guide)
        self.native_rail_button.setVisible(bool(self.stock_edges))
        rail_buttons.addWidget(self.native_rail_button, 1)
        self.finish_rail = QtWidgets.QPushButton(self.translate('Use Rail'), self)
        self.finish_rail.setObjectName('sweep-use-model-rail')
        self.finish_rail.clicked.connect(self.finish_model_guide)
        self.finish_rail.hide()
        rail_buttons.addWidget(self.finish_rail)
        layout.addLayout(rail_buttons)
        self.surface_picker = self._selection_field('Guide Surface', self.toggle_surface, self.remove_surface)
        self.surface_button = self.surface_picker.button
        self.clear_surface = self.surface_picker.clear_button
        layout.addWidget(self.surface_picker)
        self.independent_surface = QtWidgets.QComboBox(self)
        self.independent_surface.setObjectName('sweep-independent-surface')
        self.independent_surface.setAccessibleName(self.translate('Independent Guide Surface'))
        self._reload_surface_choices()
        self.independent_surface.currentIndexChanged.connect(self._select_independent_guide)
        layout.addWidget(self.independent_surface)
        form = QtWidgets.QFormLayout()
        form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        self.orientation = QtWidgets.QComboBox()
        for label, key in [('Follow path', 'follow'), ('Parallel to profile', 'parallel'), ('Frenet', 'frenet')]:
            self.orientation.addItem(self.translate(label), key)
        self.orientation.setCurrentIndex(self.orientation.findData(settings.get('orientation', 'follow')))
        self.orientation.currentIndexChanged.connect(self._settings_changed)
        form.addRow(self.translate('Orientation'), self.orientation)
        self.exact_parallel = QtWidgets.QCheckBox(self.translate('Exact Parallel Translation'), self)
        self.exact_parallel.setObjectName('sweep-exact-parallel-translation')
        self.exact_parallel.setToolTip(self.translate(
            'Keep the section orientation fixed along an advancing path. Circles, ellipses, splines and holes are preserved.'))
        self.exact_parallel.setChecked(settings.get(EXACT_PARALLEL_SWEEP, False))
        form.addRow(self.exact_parallel)
        self.exact_parallel_twist = QtWidgets.QCheckBox(self.translate('Exact Parallel Twist'), self)
        self.exact_parallel_twist.setObjectName('sweep-exact-parallel-twist')
        self.exact_parallel_twist.setToolTip(self.translate(
            'Rotate the section around the advancing path point while keeping every section plane parallel.'))
        self.exact_parallel_twist.setChecked(settings.get(EXACT_PARALLEL_TWIST, False))
        self.exact_parallel.toggled.connect(self._switch_parallel_mode)
        self.exact_parallel_twist.toggled.connect(self._switch_parallel_mode)
        form.addRow(self.exact_parallel_twist)
        self.exact_parallel_taper = QtWidgets.QCheckBox(self.translate('Circular taper by plane height'), self)
        self.exact_parallel_taper.setObjectName('sweep-exact-parallel-taper')
        self.exact_parallel_taper.setToolTip(self.translate(
            'Change circular outer and hole radii by the normal distance between profile planes, not by travel length.'))
        self.exact_parallel_taper.setChecked(settings.get(EXACT_PARALLEL_TAPER, False))
        form.addRow(self.exact_parallel_taper)
        self.polygon_parallel_taper = QtWidgets.QCheckBox(self.translate('Polygon taper by plane height'), self)
        self.polygon_parallel_taper.setObjectName('sweep-exact-polygon-taper')
        self.polygon_parallel_taper.setToolTip(self.translate(
            'Offset each straight side of a convex profile while keeping its corners and convex holes.'))
        self.polygon_parallel_taper.setChecked(settings.get(POLYGON_PARALLEL_TAPER, False))
        self.exact_parallel_taper.toggled.connect(self._switch_parallel_taper)
        self.polygon_parallel_taper.toggled.connect(self._switch_parallel_taper)
        form.addRow(self.polygon_parallel_taper)
        self.fraction = ExpressionSpinBox(self)
        self.fraction.setObjectName('sweep-distance-fraction')
        self.fraction.setDecimals(5)
        self.fraction.setRange(.00001, 1.)
        self.fraction.setSingleStep(.05)
        self.fraction.load_parameter(settings.get('fraction', 1.), self.source.values_for())
        self.fraction.valueChanged.connect(self._settings_changed)
        self.fraction.editingFinished.connect(self._settings_changed)
        form.addRow(self.translate('Path fraction'), self.fraction)
        self.twist = ExpressionSpinBox()
        self.twist.setRange(-3600., 3600.)
        self.twist.setSuffix('°')
        self.twist.load_parameter(settings.get('twist', 0.), self.source.values_for())
        self.twist.valueChanged.connect(self._settings_changed)
        form.addRow(self.translate('Twist'), self.twist)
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
        for label, key in [('No scaling', 'none'), ('Scale', 'scale'), ('Stretch', 'stretch')]:
            self.scaling.addItem(self.translate(label), key)
        self.scaling.setCurrentIndex(max(0, self.scaling.findData(settings.get('rail_scaling', 'none'))))
        self.scaling.currentIndexChanged.connect(self._settings_changed)
        form.addRow(self.translate('Profile Scaling'), self.scaling)
        self.exact_round_rail = QtWidgets.QCheckBox(self.translate('Exact Concentric Arcs'), self)
        self.exact_round_rail.setObjectName('sweep-exact-concentric-rail')
        self.exact_round_rail.setToolTip(self.translate(
            'Use concentric arc chains with matching end angles. Their internal joints may differ. Distance trims both.'))
        self.exact_round_rail.setChecked(settings.get(CIRCULAR_RAIL, False))
        form.addRow(self.exact_round_rail)
        self.closed_round_rail = QtWidgets.QCheckBox(self.translate('Use two full sketch circles'), self)
        self.closed_round_rail.setObjectName('sweep-closed-circular-rail')
        self.closed_round_rail.setToolTip(self.translate(
            'Use the selected profile as the starting meridian. Distance 100% makes a closed solid with no end caps.'))
        self.closed_round_rail.setChecked(settings.get(CLOSED_CIRCULAR_RAIL, False))
        self.closed_round_rail.toggled.connect(self._settings_changed)
        form.addRow(self.closed_round_rail)
        self.exact_curved_rail = QtWidgets.QCheckBox(self.translate('Exact Curved Rail Scaling'), self)
        self.exact_curved_rail.setObjectName('sweep-exact-curved-rail')
        self.exact_curved_rail.setToolTip(self.translate(
            'Scale or stretch along a straight path using a curved rail in one axial plane. Distance trims at the same axial station.'))
        self.exact_curved_rail.setChecked(settings.get(CURVED_RAIL_SCALE, False))
        self.exact_round_rail.toggled.connect(self._switch_rail_mode)
        self.exact_curved_rail.toggled.connect(self._switch_rail_mode)
        form.addRow(self.exact_curved_rail)
        self.spatial_rail = QtWidgets.QCheckBox(self.translate('Rotate section with spatial rail'), self)
        self.spatial_rail.setObjectName('sweep-spatial-rail-rotation')
        self.spatial_rail.setToolTip(self.translate(
            'Scale and rotate the section around a straight path by the native guide at each station.'))
        self.spatial_rail.setChecked(settings.get(SPATIAL_RAIL_ROTATION, False))
        self.spatial_rail.toggled.connect(self._switch_spatial_rail)
        form.addRow(self.spatial_rail)
        self.normal_rail = QtWidgets.QCheckBox(self.translate('Exact Normal Rail Stretch'), self)
        self.normal_rail.setObjectName('sweep-planar-normal-rail')
        self.normal_rail.setToolTip(self.translate(
            'Stretch a section along a curved planar spine and normal guide with matching polynomial spans.'))
        self.normal_rail.setChecked(settings.get(PLANAR_NORMAL_RAIL, False))
        self.normal_rail.toggled.connect(self._switch_rail_mode)
        form.addRow(self.normal_rail)
        self.synchronized_rail = QtWidgets.QComboBox(self)
        self.synchronized_rail.setObjectName('sweep-exact-synchronized-guide')
        for label, key in (('Off',None),('Synchronized Scale','scale'),('Synchronized Stretch','stretch'),
                           ('Synchronized Rotate and Scale','rotate')):
            self.synchronized_rail.addItem(self.translate(label),key)
        self.synchronized_rail.setCurrentIndex(max(0,self.synchronized_rail.findData(settings.get(SYNCHRONIZED_CURVED_RAIL))))
        self.synchronized_rail.currentIndexChanged.connect(self._switch_synchronized_rail)
        form.addRow(self.translate('Exact Synchronized Rail'),self.synchronized_rail)
        self.certified_guide = QtWidgets.QCheckBox(self.translate('Verify Exact Guide Trim'), self)
        self.certified_guide.setObjectName('sweep-certified-guide-surface')
        self.certified_guide.setToolTip(self.translate(
            'Verify the path against every planar trim boundary, or use native face edges on a curved guide.'))
        self.certified_guide.setChecked(settings.get(CERTIFIED_GUIDE_SURFACE, False))
        self.certified_guide.toggled.connect(self._settings_changed)
        form.addRow(self.certified_guide)
        self.interior_guide=QtWidgets.QCheckBox(self.translate('Exact Interior Isocurve Guide'),self)
        self.interior_guide.setObjectName('sweep-exact-interior-guide')
        self.interior_guide.setToolTip(self.translate('Accept a complete native interior U/V curve only if it stays inside the actual curved face trim.'))
        self.interior_guide.setChecked(settings.get(INTERIOR_GUIDE,False))
        self.interior_guide.toggled.connect(self._settings_changed)
        form.addRow(self.interior_guide)
        self.round_guide_path = QtWidgets.QCheckBox(self.translate('Exact Round Guide Path'), self)
        self.round_guide_path.setObjectName('sweep-exact-round-guide-path')
        self.round_guide_path.setToolTip(self.translate(
            'Verify the complete selected path on a native round face, even when both surface parameters change.'))
        self.round_guide_path.setChecked(settings.get(ROUND_GUIDE_PATH, False))
        self.round_guide_path.toggled.connect(self._toggle_round_guide)
        form.addRow(self.round_guide_path)

        iso_settings = settings.get(ISO_GUIDE_PATH,{})
        self.iso_path = QtWidgets.QCheckBox(self.translate('Path from Surface Isocurve'),self)
        self.iso_path.setObjectName('sweep-path-from-isocurve')
        self.iso_path.setChecked(bool(iso_settings))
        self.iso_path.toggled.connect(self._toggle_isopath)
        form.addRow(self.iso_path)
        self.iso_family = QtWidgets.QComboBox(self)
        self.iso_family.setObjectName('sweep-isocurve-family')
        self.iso_family.addItem(self.translate('Constant U'),'u')
        self.iso_family.addItem(self.translate('Constant V'),'v')
        self.iso_family.setCurrentIndex(self.iso_family.findData(iso_settings.get('family','u')))
        self.iso_family.currentIndexChanged.connect(self._settings_changed)
        form.addRow(self.translate('Native parameter family'),self.iso_family)
        self.iso_fields = {}
        for field,label,default in (('constant','Constant parameter fraction',.5),
                                    ('start','Path start parameter fraction',.1),
                                    ('end','Path end parameter fraction',.9)):
            spin = ExpressionSpinBox(self)
            spin.setObjectName('sweep-iso-'+field)
            spin.setDecimals(6)
            spin.setRange(.000001,.999999) if field=='constant' else spin.setRange(0.,1.)
            spin.setSingleStep(.05)
            spin.load_parameter(iso_settings.get(field,default),self.source.values_for())
            spin.valueChanged.connect(self._settings_changed)
            spin.editingFinished.connect(self._settings_changed)
            self.iso_fields[field]=spin
            form.addRow(self.translate(label),spin)
        form.setRowVisible(self.certified_guide, self.guide_surface is not None)
        self.form = form
        self.operation = QtWidgets.QComboBox()
        saved_owned_boolean=self.saved_component is not None and self.saved_component['body'] is not None
        if not saved_owned_boolean:
            self.operation.addItem(self.translate('New body'), 'new_body')
        if self.base_id is not None and (self.component_scope is None or self.component_targets and
                                         (self.saved_component is None or saved_owned_boolean)):
            for label, key in [('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')]:
                self.operation.addItem(self.translate(label), key)
        self.operation.setCurrentIndex(self.operation.findData(settings.get('operation', 'new_body')))
        self.operation.currentIndexChanged.connect(self._settings_changed)
        form.addRow(self.translate('Operation'), self.operation)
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
        self.component_target=QtWidgets.QComboBox(self)
        self.component_target.setObjectName('sweep-component-target')
        self.component_target.addItem(self.translate('Select a reviewed component body'),None)
        for index,record in self.component_targets:
            self.component_target.addItem(self.translate('Body {number}').format(number=index+1),record)
        if saved_owned_boolean:
            self.component_target.setCurrentIndex(max(0,self.component_target.findData(self.saved_component)))
        elif len(self.component_targets)==1:
            self.component_target.setCurrentIndex(1)
        self.component_target.currentIndexChanged.connect(self._settings_changed)
        form.addRow(self.translate('Owned body'),self.component_target)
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
        self.analysis_group = analysis
        for field in (self.analysis_mode, self.analysis_curvature):
            field.currentIndexChanged.connect(self._refresh_inspection)
        for field in (self.analysis_detail, self.analysis_limit):
            field.valueChanged.connect(self._refresh_inspection)
        self._refresh_inspection(render=False)
        self.show_preview = preview_checkbox(self, self.translate, self._refresh_preview)
        layout.addWidget(self.show_preview)
        layout.addWidget(analysis)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel, self)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self.ok.setText(self.translate('OK'))
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText(self.translate('Cancel'))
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

    def _selection_field(self, label, pick, clear):
        localized = self.translate(label)
        field = SelectionInput(localized, pick, clear)
        field.button.setAccessibleName(self.translate('Select {field}').format(field=localized))
        caption = self.translate('Clear {field}').format(field=localized)
        field.clear_button.setAccessibleName(caption)
        field.clear_button.setToolTip(caption)
        return field

    def _sync_pick_fields(self):
        self._sync_independent_guide()
        section = bool(self.profile or self.face_profile)
        path_count = 1 if self.iso_path.isChecked() else len(self.solid_path) - 1 if self.solid_chain and self.solid_path else (
            1 if self.solid_path else len(self.path))
        self.section_picker.set_selection(
            self.translate('Profile selected' if section else 'Select Profile'), section,
            picking=self.choosing_profile and not self.choosing_face)
        self.path_picker.set_selection(
            self.translate('Native isocurve path' if self.iso_path.isChecked() else 'Path · {count}' if path_count else 'Select Sweep Path').format(count=path_count),
            bool(path_count), picking=self.choosing_chain or self.choosing_edge)
        self.path_picker.button.setEnabled(section and bool(self.curves))
        rail_label = ('Done picking rail' if self.choosing_guide else 'Guide Rail selected' if self.model_guide
                      else 'Guide Rail · {count}' if self.guide else 'Select Guide Rail')
        self.rail_picker.set_selection(self.translate(rail_label).format(count=len(self.guide)),
                                       bool(self.model_guide or self.guide),
                                       picking=self.choosing_guide or self.choosing_model_guide)
        self.surface_picker.set_selection(
            self.translate('Cancel surface selection' if self.choosing_surface else
                           'Guide Surface · Change' if self.guide_surface else 'Select Guide Surface'),
            self.guide_surface is not None, picking=self.choosing_surface)

    def _reload_surface_choices(self):
        self.surface_choice_error = None
        try:
            self.surface_choices = guide_choices(self.source,self.hidden_surface_ids,self.guide_surface)
        except ValueError as exc:
            self.surface_choice_error = self.translate(str(exc))
            # Too many visible faces must not prevent a stock or previously
            # authored Sweep from being opened. Retain only the exact saved
            # independent selection until the visible set is narrowed.
            all_ids = {identity for _,identity,_,_ in self.source.surface_body_steps()}
            self.surface_choices = guide_choices(self.source,all_ids,self.guide_surface)
        with QtCore.QSignalBlocker(self.independent_surface):
            self.independent_surface.clear()
            self.independent_surface.addItem(self.surface_choice_error or
                                            self.translate('Select an independent guide surface'),None)
            for choice in self.surface_choices:
                caption = self.translate('{name} · Timeline {row} · Face {face}').format(
                    name=choice.name,row=choice.row,face=choice.face_number)
                self.independent_surface.addItem(caption,choice.reference)
        self.independent_surface.setToolTip(self.surface_choice_error or
                                            self.translate('Independent Guide Surface'))
        self.independent_surface.setVisible(bool(self.surface_choices) or
                                            bool(self.surface_choice_error) or is_independent_guide(self.guide_surface))

    def update_surface_visibility(self,hidden_ids):
        hidden = frozenset(hidden_ids or ())
        if hidden == self.hidden_surface_ids:
            return
        self.hidden_surface_ids = hidden
        self._reload_surface_choices()
        self._sync_pick_fields()
        if not self.choosing_profile:
            self._refresh_preview()

    def _sync_independent_guide(self):
        if any(choice.feature_id in self.hidden_surface_ids and choice.reference!=self.guide_surface
               for choice in self.surface_choices):
            self._reload_surface_choices()
        independent = is_independent_guide(self.guide_surface)
        with QtCore.QSignalBlocker(self.independent_surface):
            index = next((i for i in range(1, self.independent_surface.count())
                          if self.independent_surface.itemData(i) == self.guide_surface), 0)
            self.independent_surface.setCurrentIndex(index)
        self.independent_surface.setEnabled(not self.choosing_profile and bool(self.surface_choices))
        self.certified_guide.setEnabled(not independent)
        available = isopath_available(self.guide_surface)
        self.iso_path.setEnabled(available and not self.choosing_profile)
        if not available:
            self._disable_isopath()
        self.form.setRowVisible(self.iso_path,available)
        active = self.iso_path.isChecked()
        for widget in (self.iso_family,*self.iso_fields.values()):
            self.form.setRowVisible(widget,active)
        round_available = self._round_guide_available()
        if active or not round_available or not self.certified_guide.isChecked():
            with QtCore.QSignalBlocker(self.round_guide_path):
                self.round_guide_path.setChecked(False)
        self.round_guide_path.setEnabled(round_available and not self.choosing_profile and not active)
        self.form.setRowVisible(self.round_guide_path, round_available and self.certified_guide.isChecked())
        self.interior_guide.setEnabled(not active and not self.round_guide_path.isChecked())
        if active:
            with QtCore.QSignalBlocker(self.interior_guide):
                self.interior_guide.setChecked(True)
        with QtCore.QSignalBlocker(self.certified_guide):
            if independent:
                self.certified_guide.setChecked(True)

    def _round_guide_available(self):
        ref = (self.guide_surface or {}).get('reference', {})
        kind = ref.get('geometry', ref.get('local', {}).get('geometry'))
        return kind in {item.name for item in ROUND_GUIDE_KINDS}

    def _toggle_round_guide(self, checked):
        if checked:
            self._disable_isopath()
            with QtCore.QSignalBlocker(self.interior_guide):
                self.interior_guide.setChecked(False)
        self._refresh_preview()

    def _disable_isopath(self):
        with QtCore.QSignalBlocker(self.iso_path):
            self.iso_path.setChecked(False)

    def _isopath_record(self,*,expressions=True):
        record = {'family':self.iso_family.currentData()}
        for field in ISO_PATH_FIELDS:
            spin = self.iso_fields[field]
            record[field]=(spin.stored_expression() if expressions else None) or spin.value()
        return record

    def _toggle_isopath(self,enabled):
        if enabled and not isopath_available(self.guide_surface):
            self._disable_isopath()
            return
        if enabled:
            self.path.clear()
            self.guide.clear()
            self.solid_path = self.model_guide = None
            self.solid_chain = False
            self.choosing_face = self.choosing_edge = self.choosing_chain = False
            self.choosing_guide = self.choosing_surface = self.choosing_model_guide = False
            self.chain_pending.clear()
            self.rail_pending.clear()
            with QtCore.QSignalBlocker(self.interior_guide):
                self.interior_guide.setChecked(True)
        if not self.choosing_profile and not self.choosing_face:
            self._show_path()
        self._refresh_preview()

    def _clear_guide_highlight(self):
        if self.isopath_actor is not None:
            self.manager.plotter.remove_actor(self.isopath_actor,render=False)
            self.isopath_actor = None
        if self.guide_highlight is not None:
            self.manager.plotter.remove_actor(self.guide_highlight, render=False)
            self.guide_highlight = None

    def _show_guide_highlight(self):
        self._clear_guide_highlight()
        if self.choosing_profile or not is_independent_guide(self.guide_surface):
            return
        reference = self.guide_surface['reference']
        try:
            face = resolve_independent_guide(self.guide_surface, self.source.results[reference['feature_id']])
            self.guide_highlight = self.manager.plotter.add_mesh(
                b123d_to_pro_mesh(face), color='#b482e0', opacity=.32, pickable=False,
                reset_camera=False, render=False)
            if self.iso_path.isChecked():
                path = native_isopath(face,self._isopath_record(expressions=False),lambda value:value)
                self.isopath_actor = self.manager.draw_sketch_edge(path,'#ffb03b',4,pickable=False)
        except (ValueError, KeyError, RuntimeError):
            # Candidate validation reports a missing/changed saved face.
            return

    def _select_independent_guide(self, index):
        if self.choosing_profile:
            self._sync_independent_guide()
            return
        selection = self.independent_surface.itemData(index)
        if selection is None:
            if is_independent_guide(self.guide_surface):
                self.remove_surface()
            return
        self.guide_surface = selection
        with QtCore.QSignalBlocker(self.round_guide_path):
            self.round_guide_path.setChecked(False)
        self._reload_surface_choices()
        if not isopath_available(selection):
            self._disable_isopath()
        self.guide.clear()
        self.model_guide = None
        self.choosing_surface = self.choosing_guide = self.choosing_face = False
        self.choosing_edge = self.choosing_chain = self.choosing_model_guide = False
        self.chain_pending.clear()
        self.rail_pending.clear()
        with QtCore.QSignalBlocker(self.certified_guide), QtCore.QSignalBlocker(self.interior_guide):
            self.certified_guide.setChecked(True)
            self.interior_guide.setChecked(selection['reference']['geometry'] != 'PLANE')
        with (QtCore.QSignalBlocker(self.exact_round_rail), QtCore.QSignalBlocker(self.exact_curved_rail),
              QtCore.QSignalBlocker(self.spatial_rail), QtCore.QSignalBlocker(self.normal_rail),
              QtCore.QSignalBlocker(self.closed_round_rail), QtCore.QSignalBlocker(self.scaling),
              QtCore.QSignalBlocker(self.synchronized_rail)):
            self.synchronized_rail.setCurrentIndex(0)
            self.exact_round_rail.setChecked(False)
            self.closed_round_rail.setChecked(False)
            self.exact_curved_rail.setChecked(False)
            self.spatial_rail.setChecked(False)
            self.normal_rail.setChecked(False)
            self.scaling.setCurrentIndex(self.scaling.findData('none'))
        self._show_path()
        self._refresh_preview()

    def accept(self):
        if (self.manager.parametric_graph is not self.graph or self.graph.to_data() != self.revision
                or getattr(self.manager,'active_component_occurrence',None)!=self.component_occurrence):
            self._clear_preview()
            self.message.setText(self.translate('The model changed. Reopen Sweep to review the selected curves.'))
            self.manager.plotter.render()
            return
        if self.candidate is None or self.choosing_model_guide:
            return
        super().accept()

    def _eligible_stock_edges(self):
        if self.component_scope is not None or self.stock is None or not hasattr(self.stock, 'edges'):
            return {}
        edges = self.stock.edges()
        if len(edges) > 1024:
            return {}
        ids = self.source.body_names.get(self.base_id, ())
        if self.hidden_body_ids and ids and len(ids) == len(self.stock.solids()):
            saved_bodies = {references[0].get('body_id') for references in (self.solid_path, self.model_guide)
                            if references}
            visible = {hash(edge.wrapped) for index, body in enumerate(self.stock.solids())
                       if ids[index] not in self.hidden_body_ids or ids[index] in saved_bodies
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
        self.native_rail_button.setVisible(bool(self.stock_edges))
        self.chain_pending.intersection_update(self.stock_edges)
        self.rail_pending.intersection_update(self.stock_edges)
        if self.choosing_edge or self.choosing_chain or self.choosing_model_guide:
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
        self.choosing_model_guide = False
        self.rail_pending.clear()
        self.choosing_edge = self.choosing_guide = self.choosing_surface = False
        self.choosing_chain = False
        self._clear_actors()
        self._refresh_preview()

    def toggle_edge(self):
        if self.choosing_profile or not self.stock_edges:
            return
        self._disable_isopath()
        self.choosing_edge = not self.choosing_edge
        self.choosing_model_guide = False
        self.rail_pending.clear()
        self.choosing_chain = False
        self.choosing_face = self.choosing_guide = self.choosing_surface = False
        self._show_path()
        self._refresh_preview()

    def toggle_chain(self):
        if self.choosing_profile or not self.stock_edges:
            return False
        self._disable_isopath()
        self.choosing_chain = not self.choosing_chain
        self.choosing_model_guide = False
        self.rail_pending.clear()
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

    def toggle_model_guide(self):
        self._disable_isopath()
        if self.choosing_profile or not self.stock_edges:
            return False
        self.choosing_model_guide = not self.choosing_model_guide
        self.choosing_edge = self.choosing_chain = self.choosing_face = False
        self.choosing_guide = self.choosing_surface = False
        self.rail_pending.clear()
        if self.choosing_model_guide and self.model_guide:
            names = self.source.body_names.get(self.base_id)
            try:
                self.rail_pending = {resolve_reference(ref, self.stock, self.base_id, tolerance=1.e-6, body_names=names)
                                     for ref in self.model_guide[:-1] if ref['feature_id'] == self.base_id}
            except (ValueError, RuntimeError):
                self.rail_pending.clear()
        self._show_path()
        self._refresh_preview()
        return True

    def finish_model_guide(self):
        if not self.choosing_model_guide or not self.rail_pending:
            return False
        try:
            self.model_guide = native_guide_references(
                self.stock, self.base_id, self.source.body_names.get(self.base_id), self.rail_pending)
        except (ValueError, RuntimeError) as error:
            self.message.setText(self.translate(str(error)))
            return False
        self.guide.clear()
        self.guide_surface = None
        self.choosing_model_guide = False
        self.rail_pending.clear()
        self._show_path()
        self._refresh_preview()
        return True

    def _switch_synchronized_rail(self, index):
        if index > 0:
            with QtCore.QSignalBlocker(self.orientation):
                self.orientation.setCurrentIndex(self.orientation.findData('parallel'))
            for control in (self.exact_round_rail,self.closed_round_rail,self.exact_curved_rail,self.spatial_rail,
                            self.normal_rail,self.exact_parallel,self.exact_parallel_twist):
                with QtCore.QSignalBlocker(control):
                    control.setChecked(False)
            with QtCore.QSignalBlocker(self.scaling):
                self.scaling.setCurrentIndex(self.scaling.findData('none'))
        self._settings_changed()

    def _switch_rail_mode(self,checked):
        if checked:
            with QtCore.QSignalBlocker(self.synchronized_rail):
                self.synchronized_rail.setCurrentIndex(0)
            sender=self.sender()
            for control in (self.exact_round_rail, self.exact_curved_rail, self.normal_rail):
                if control is not sender:
                    with QtCore.QSignalBlocker(control):
                        control.setChecked(False)
            required = ('stretch' if sender is self.normal_rail else 'scale' if sender is self.exact_curved_rail
                        and self.scaling.currentData() == 'none' else None)
            if required is not None:
                with QtCore.QSignalBlocker(self.scaling):
                    self.scaling.setCurrentIndex(self.scaling.findData(required))
        if not self.exact_round_rail.isChecked():
            with QtCore.QSignalBlocker(self.closed_round_rail):
                self.closed_round_rail.setChecked(False)
        if not self.exact_curved_rail.isChecked():
            with QtCore.QSignalBlocker(self.spatial_rail):
                self.spatial_rail.setChecked(False)
        self._settings_changed()

    def _switch_spatial_rail(self, checked):
        if checked:
            with QtCore.QSignalBlocker(self.scaling):
                self.scaling.setCurrentIndex(self.scaling.findData('scale'))
        self._settings_changed()

    def remove_rail(self):
        self.model_guide = None
        self.guide.clear()
        self.choosing_model_guide = self.choosing_guide = False
        self.rail_pending.clear()
        self.exact_round_rail.setChecked(False)
        self.exact_curved_rail.setChecked(False)
        self.normal_rail.setChecked(False)
        self.synchronized_rail.setCurrentIndex(0)
        self.scaling.setCurrentIndex(self.scaling.findData('none'))
        if not (self.choosing_profile or self.choosing_face):
            self._show_path()
        self._refresh_preview()

    def select_sketch_path(self):
        if self.choosing_profile or not self.curves:
            return
        self._disable_isopath()
        self.choosing_face = self.choosing_edge = self.choosing_chain = self.choosing_model_guide = False
        self.choosing_guide = self.choosing_surface = False
        self.chain_pending.clear()
        self.rail_pending.clear()
        self._show_path()
        self._refresh_preview()

    def remove_path(self):
        self._disable_isopath()
        self.path.clear()
        self.solid_path = None
        self.solid_chain = False
        self.choosing_edge = self.choosing_chain = False
        self.chain_pending.clear()
        if not (self.choosing_profile or self.choosing_face):
            self._show_path()
        self._refresh_preview()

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
        self._clear_guide_highlight()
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
        self._clear_guide_highlight()
        self._clear_actors()
        self._clear_preview()
        self.choosing_profile = True
        self.choosing_face = self.choosing_edge = self.choosing_chain = self.choosing_model_guide = False
        self.chain_pending.clear()
        self.rail_pending.clear()
        self.face_profile = None
        self.choosing_guide = False
        self.choosing_surface = False
        self.profile = None
        self.guide_button.setEnabled(False)
        self.edge_button.setEnabled(False)
        self.chain_button.setEnabled(False)
        self.native_rail_button.setEnabled(False)
        self.tangent_button.setEnabled(False)
        self.surface_button.setEnabled(False)
        for feature_id, index, face in self.sections:
            actor = self.manager.plotter.add_mesh(b123d_to_pro_mesh(face), color='#3498db', opacity=.48,
                                                   reset_camera=False, render=False)
            self.actors[actor] = feature_id, index
        self._sync_pick_fields()
        self.message.setText(self.translate('Click a closed sketch profile in the scene.'))
        self.manager.plotter.reset_camera_clipping_range()
        self.manager.plotter.render()

    def _show_path(self):
        self.choosing_profile = False
        self.guide_button.setEnabled(True)
        self.edge_button.setEnabled(bool(self.stock_edges))
        self.chain_button.setEnabled(len(self.stock_edges) >= 2)
        self.native_rail_button.setEnabled(bool(self.stock_edges))
        self.tangent_button.setEnabled(bool(self.path) and not self.choosing_edge and not self.choosing_chain and not self.choosing_guide)
        self.surface_button.setEnabled(self.base_id is not None)
        self._clear_actors()
        _, section = self._profile_section()
        actor = self.manager.plotter.add_mesh(
            b123d_to_pro_mesh(section), color='#3498db',
            opacity=.25, pickable=False, reset_camera=False, render=False)
        self.actors[actor] = None
        if self.choosing_edge or self.choosing_chain or self.choosing_model_guide:
            for index, edge in self.stock_edges.items():
                if self.choosing_model_guide:
                    color = '#b482e0' if index in self.rail_pending else '#258399'
                else:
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

            if self.model_guide:
                try:
                    native = rebuild_model_guide(self.model_guide, self.source.results, self.source.body_names)
                    for edge in native:
                        self.actors[self.manager.draw_sketch_edge(edge, '#b482e0', 4, pickable=False)] = None
                except (ValueError, RuntimeError):
                    pass  # Preview rebuild will report the invalid reference.
            for ref, edge in (() if self.iso_path.isChecked() else self.curves.items()):
                color = '#ffb03b' if ref in self.path else '#b482e0' if ref in self.guide else '#258399'
                actor = self.manager.draw_sketch_edge(edge, color, 3)
                self.actors[actor] = ref
        self.manager.plotter.reset_camera_clipping_range()

    def scene_click(self):
        if self.choosing_model_guide:
            picker = self.manager._pick_actor(self.actors, tolerance=.006)
            if picker is None or (index := self.actors.get(picker.GetActor())) is None:
                return
            if index in self.rail_pending:
                self.rail_pending.remove(index)
            elif len(self.rail_pending) < MAX_RAIL_EDGES:
                self.rail_pending.add(index)
            else:
                self.message.setText(self.translate('Limit the model guide to 16 edges.'))
                return
            self._show_path()
            self._refresh_preview()
            return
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
                try:
                    reference = make_reference(self.base_id, body, 'face', index, names, body_frame=True)
                    if reference.get('body_frame') is True:
                        reference['track_survivors'] = False
                    self.guide_surface = {'kind': 'face', 'reference': reference}
                    self._reload_surface_choices()
                    self._disable_isopath()
                except (ValueError, RuntimeError) as exc:
                    self.message.setText(self.translate(str(exc)))
                    return
                with QtCore.QSignalBlocker(self.interior_guide), QtCore.QSignalBlocker(self.round_guide_path):
                    self.interior_guide.setChecked(False)
                    self.round_guide_path.setChecked(False)
                with QtCore.QSignalBlocker(self.certified_guide):
                    self.certified_guide.setChecked(body.faces()[index].geom_type == cad.GeomType.PLANE
                                                   and reference.get('body_frame') is True)
                self.guide.clear()
                self.model_guide = None
                self.exact_round_rail.setChecked(False)
                self.exact_curved_rail.setChecked(False)
                self.normal_rail.setChecked(False)
                self.scaling.setCurrentIndex(self.scaling.findData('none'))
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
                if self.choosing_guide:
                    self.guide_surface = None
                    if self.model_guide is not None:
                        self.model_guide = None
                        self._show_path()
                        self._refresh_preview()
                        return
                actor.GetProperty().SetColor(*((.70, .51, .88) if self.choosing_guide else (1., .69, .23)))
        self.tangent_button.setEnabled(bool(self.path) and not self.choosing_guide)
        self._refresh_preview()

    def toggle_guide(self):
        self._disable_isopath()
        self.choosing_guide = not self.choosing_guide
        self.choosing_face = self.choosing_edge = self.choosing_surface = self.choosing_chain = self.choosing_model_guide = False
        self.rail_pending.clear()
        self._show_path()
        self._refresh_preview()

    def toggle_surface(self):
        self.choosing_surface = not self.choosing_surface
        self.choosing_face = self.choosing_edge = self.choosing_guide = self.choosing_chain = self.choosing_model_guide = False
        self.rail_pending.clear()
        self._show_path()
        self._refresh_preview()

    def cancel_geometry_pick(self):
        if self.choosing_model_guide:
            self.toggle_model_guide()
            return True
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
        was_iso = self.iso_path.isChecked()
        self._disable_isopath()
        self.guide_surface = None
        self._reload_surface_choices()
        self.choosing_surface = False
        if was_iso and not (self.choosing_profile or self.choosing_face):
            self._show_path()
        self._refresh_preview()

    def _switch_parallel_mode(self, checked):
        if checked:
            other = self.exact_parallel if self.sender() is self.exact_parallel_twist else self.exact_parallel_twist
            with QtCore.QSignalBlocker(other):
                other.setChecked(False)
            with QtCore.QSignalBlocker(self.synchronized_rail):
                self.synchronized_rail.setCurrentIndex(0)
        self._settings_changed()

    def _switch_parallel_taper(self, checked):
        if checked:
            other = (self.polygon_parallel_taper if self.sender() is self.exact_parallel_taper
                     else self.exact_parallel_taper)
            with QtCore.QSignalBlocker(other):
                other.setChecked(False)
        self._settings_changed()

    def _settings_changed(self):
        if not self.choosing_profile:
            self._refresh_preview()

    def _candidate_from(self, feature):
        if self.feature is None and self.component_scope is not None and feature.parameters.get('operation')=='new_body':
            return install_component_result(self.source,feature,occurrence=self.component_occurrence)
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
        self._sync_pick_fields()
        self._show_guide_highlight()
        self.analysis_group.setVisible(self.show_preview.isChecked())
        self.form.setRowVisible(self.certified_guide, self.guide_surface is not None)
        self.form.setRowVisible(self.interior_guide,self.guide_surface is not None and self.certified_guide.isChecked()
                                and self.guide_surface.get('reference',{}).get(
                                    'geometry',self.guide_surface.get('reference',{}).get('local',{}).get('geometry'))!='PLANE')
        self.form.setRowVisible(self.exact_parallel, self.orientation.currentData() == 'parallel')
        self.form.setRowVisible(self.exact_parallel_twist, self.orientation.currentData() == 'parallel')
        self.form.setRowVisible(self.exact_parallel_taper, self.orientation.currentData() == 'parallel' and self.exact_parallel.isChecked())
        self.form.setRowVisible(self.polygon_parallel_taper, self.orientation.currentData() == 'parallel' and self.exact_parallel.isChecked())
        has_rail = bool(self.guide or self.model_guide)
        self.form.setRowVisible(self.scaling, has_rail or self.choosing_guide)
        self.form.setRowVisible(self.exact_round_rail, has_rail or self.choosing_guide or self.choosing_model_guide)
        self.form.setRowVisible(self.closed_round_rail, (has_rail or self.choosing_guide)
                                and self.exact_round_rail.isChecked())
        self.form.setRowVisible(self.exact_curved_rail, has_rail or self.choosing_guide or self.choosing_model_guide)
        self.form.setRowVisible(self.spatial_rail, (has_rail or self.choosing_guide or self.choosing_model_guide)
                                and self.exact_curved_rail.isChecked())
        self.form.setRowVisible(self.normal_rail, has_rail or self.choosing_guide or self.choosing_model_guide)
        self.form.setRowVisible(self.synchronized_rail, has_rail or self.choosing_guide or self.choosing_model_guide)
        active_sync = has_rail and self.synchronized_rail.currentData() is not None
        self.scaling.setEnabled(not (active_sync or self.normal_rail.isChecked() or
                                    self.exact_curved_rail.isChecked() and self.spatial_rail.isChecked()))
        # A zero twist or taper has no effect in a guided sweep. Keep a
        # nonzero value visible so an incompatible draft can be corrected.
        guided = has_rail or self.guide_surface is not None
        self.form.setRowVisible(self.twist, not guided or self.twist.value() != 0.)
        self.form.setRowVisible(self.taper, not guided or self.taper.value() != 0.)
        self.native_rail_button.setText(self.translate('Cancel native rail selection' if self.choosing_model_guide
                                                     else 'Change Rail' if self.model_guide
                                                     else 'Select Model Rail Edges'))
        self.finish_rail.setVisible(self.choosing_model_guide)
        self.finish_rail.setEnabled(bool(self.rail_pending))

        self.form.setRowVisible(self.scope_mode,self.operation.currentData() in BOOL_OPERATIONS and self.component_scope is None)
        self.form.setRowVisible(self.component_target,self.operation.currentData() in BOOL_OPERATIONS and self.component_scope is not None)
        self.face_button.setText(self.translate('Cancel face selection' if self.choosing_face else 'Planar Face'))
        self.edge_button.setText(self.translate('Cancel edge selection' if self.choosing_edge else 'Select Solid Edge'))
        self.chain_button.setText(self.translate('Cancel edge chain selection' if self.choosing_chain else 'Select Model Edge Chain'))
        self.finish_chain_button.setVisible(self.choosing_chain)
        self.finish_chain_button.setEnabled(self.choosing_chain and len(self.chain_pending) >= 2)
        if self.choosing_model_guide:
            self.message.setText(self.translate('Select connected rail edges on one body, then use the rail.')
                                 + f' ({len(self.rail_pending)})')
        elif self.choosing_face:
            self.message.setText('Click the planar face that defines the sweep section.')
        elif self.choosing_profile:
            self.message.setText(self.translate('Click a closed sketch profile in the scene.'))
        elif self.choosing_chain:
            self.message.setText(self.translate('Pick connected edges on one body. Pick again to remove an edge.')
                                 + f' ({len(self.chain_pending)})')
        elif self.choosing_edge:
            self.message.setText('Click one finite edge to use as the sweep path.')
        elif self.choosing_surface:
            self.message.setText('Click the face that contains the sweep path.')
        elif not self.path and not self.solid_path and not self.iso_path.isChecked():
            self.message.setText('Click the segments of a connected path. Click again to remove a segment.')
        else:
            try:
                source_id, _ = self._profile_section()
                if self.face_profile is not None:
                    selection = {'face_profile': self.face_profile}
                else:
                    selection = self.manager.profile_selection_parameters(self.source.results[source_id], self.profile[1])
                if self.iso_path.isChecked():
                    selection[ISO_GUIDE_PATH]=self._isopath_record()
                elif self.solid_path:
                    selection['solid_path'] = self.solid_path
                    if self.solid_chain:
                        selection[SOLID_PATH_CHAIN] = True
                else:
                    selection['path'] = [list(ref) for ref in self.path]
                fraction = self.fraction.stored_expression() or self.fraction.value()
                if fraction != 1.:
                    selection['fraction'] = fraction
                selection['orientation'] = self.orientation.currentData()
                if selection['orientation'] == 'parallel' and self.exact_parallel_twist.isChecked():
                    selection[EXACT_PARALLEL_TWIST] = True
                elif selection['orientation'] == 'parallel' and self.exact_parallel.isChecked():
                    selection[EXACT_PARALLEL_SWEEP] = True
                    if self.exact_parallel_taper.isChecked():
                        selection[EXACT_PARALLEL_TAPER] = True
                    elif self.polygon_parallel_taper.isChecked():
                        selection[POLYGON_PARALLEL_TAPER] = True
                taper = self.taper.stored_expression() or self.taper.value()
                if taper:
                    selection['sweep_taper'] = taper
                if has_rail and self.synchronized_rail.currentData() is None and self.scaling.currentData() != 'none':
                    selection['rail_scaling'] = self.scaling.currentData()
                selection['twist'] = self.twist.stored_expression() or self.twist.value()
                selection['operation'] = self.operation.currentData()
                scope=None
                owned=self.component_scope is not None
                if owned:
                    record=self.component_scope if selection['operation']=='new_body' else self.component_target.currentData()
                    if not record:
                        raise ValueError('Select a reviewed component body')
                    selection[COMPONENT_SWEEP_SCOPE]=record
                elif (scope := self._scope_selection(selection['operation'])) is not None:
                    selection[SCOPE] = scope
                if self.guide:
                    selection['guide'] = [list(ref) for ref in self.guide]
                if self.model_guide:
                    selection[MODEL_GUIDE_RAIL] = self.model_guide
                if has_rail and self.synchronized_rail.currentData() is not None:
                    selection[SYNCHRONIZED_CURVED_RAIL] = self.synchronized_rail.currentData()
                elif has_rail and self.normal_rail.isChecked():
                    selection[PLANAR_NORMAL_RAIL] = True
                elif has_rail and self.exact_round_rail.isChecked():
                    selection[CIRCULAR_RAIL] = True
                    if self.closed_round_rail.isChecked():
                        selection[CLOSED_CIRCULAR_RAIL] = True
                elif has_rail and self.exact_curved_rail.isChecked():
                    selection[CURVED_RAIL_SCALE] = True
                    if self.spatial_rail.isChecked():
                        selection[SPATIAL_RAIL_ROTATION] = True
                elif has_rail and fraction != 1.:
                    selection[RAIL_PREFIX] = True
                if self.guide_surface:
                    selection['guide_surface'] = self.guide_surface
                    if self.certified_guide.isChecked():
                        exact_guide_ref(self.guide_surface)
                        selection[CERTIFIED_GUIDE_SURFACE] = True
                        if self.round_guide_path.isChecked() and self._round_guide_available():
                            selection[ROUND_GUIDE_PATH] = True
                        elif self.interior_guide.isChecked() and self.form.isRowVisible(self.interior_guide):
                            selection[INTERIOR_GUIDE]=True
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
                if self.show_preview.isChecked():
                    if selection['operation'] == 'new_body':
                        preview = shape.solids()[-1]
                    elif scope is not None or owned:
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
                count = len(self.path) or len(self.solid_path or [None, None]) - 1
                if selection.get(CLOSED_CIRCULAR_RAIL) and not self.choosing_guide:
                    message = self.translate('Exact circular sweep over {fraction:.1%} of the full circles.').format(
                        fraction=self.fraction.value())
                elif selection.get(CIRCULAR_RAIL) and not self.choosing_guide:
                    message = self.translate('Exact circular sweep over {fraction:.1%} of the matched arcs.').format(
                        fraction=self.fraction.value())
                elif selection.get(CURVED_RAIL_SCALE) and not self.choosing_guide:
                    message = self.translate('Exact curved guide scaling over {fraction:.1%} of the axial path.').format(
                        fraction=self.fraction.value())
                else:
                    message = self.translate('Click segments for the guide rail.' if self.choosing_guide else
                                             'Path segments: {count}. Click OK to apply the sweep.').format(count=count)
                if scope is not None:
                    message += ' ' + self.translate('Affected bodies: {count}.').format(count=len(selection[SCOPE]['bodies']))
                self.message.setText(message)
            except (ValueError, RuntimeError) as exc:
                self._restore_base_visibility()
                self.message.setText(self.translate(str(exc)))
        self._refresh_inspection(render=False)
        self.manager.plotter.render()
