"""Create or edit a Loft with selections made in the viewport."""
from dataclasses import replace
import math

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import clear_selection_button, preview_checkbox
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.loft_section_markers import LoftSectionMarkers
from UI.main.solid_preview_analysis_panel import SolidPreviewAnalysisPanel

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.axial_point_loft import AXIAL_POINT_TIPS
from UI.model.polygon_point_loft import POLYGON_POINT_TIPS
from UI.model.elliptical_direction_loft import ELLIPTICAL_DIRECTION
from UI.model.elliptical_direction_bore import ELLIPTICAL_DIRECTION_BORE
from UI.model.variable_axial_point_loft import VARIABLE_AXIAL_TIPS, OFFSET_AXIAL_CENTERS, ROTATED_AXIAL_SECTIONS
from UI.model.rectangular_loft_direction import RECTANGLE_DIRECTION
from UI.model.polygon_direction_loft import POLYGON_DIRECTION
from UI.model.polygon_loft_wall_support import POLYGON_WALL_ENDS
from UI.model.closed_elliptical_polygon_loft import ELLIPTICAL_POLYGON_RING
from UI.model.closed_rectangular_loft import RECTANGULAR_RING
from UI.model.closed_rotating_ellipse_loft import ROTATING_ELLIPSE_RING
from UI.model.closed_polygon_ring import (
    CLOSED_POLYGON_RING, CLOSED_POLYGON_BORE, CLOSED_POLYGON_CORNERS, CLOSED_POLYGON_RESAMPLE,
    CLOSED_POLYGON_MULTI_BORE,
)
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.loft_end_conditions import resolve_loft_support
from UI.model.loft_corner_mapping import corner_options
from UI.model.loft_guide_chains import loft_guide_chain_specs, reviewed_loft_guide_chain
from UI.model.loft_patch_continuity import support_meets_section
from UI.model.loft_model_guides import (MAX_MODEL_RAILS, MODEL_GUIDES, grow_model_guide, is_model_guide_edge,
                                      model_guide_reference, resolve_model_guide_shapes)
from UI.model.loft_point_tips import loft_tip_position
from UI.model.loft_section_sources import loft_face_selection, loft_native_rims, loft_section_source, resolve_loft_section
from UI.model.loft_rims import hole_keys_for_curve, section_rims
from UI.model.parametric_sketch import ParametricSketch
from UI.model.sketch_sweep import sweep_curves
from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.component_loft_scope import COMPONENT_LOFT_TARGET
from UI.model.pipe_component import install_component_result
from UI.model.sweep_scope import BOOL_OPERATIONS, available_sweep_targets


_ELLIPTICAL_SECTIONS = {
    'elliptical_polygon': None,
    'elliptical_bores': None,
    'elliptical_corners_bores': 'corners',
    'elliptical_resample_bores': 'resample',
    'elliptical_corners': 'corners',
    'elliptical_resample': 'resample',
}
_NAMED_CORNER_RINGS = frozenset({
    'polygon_corners', 'polygon_resample', 'elliptical_corners', 'elliptical_resample',
    'elliptical_corners_bores', 'elliptical_resample_bores',
})


_ELLIPTICAL_BORE_SECTIONS = frozenset({
    'elliptical_bores', 'elliptical_corners_bores', 'elliptical_resample_bores',
})
_CLOSED_BORE_SECTIONS = _ELLIPTICAL_BORE_SECTIONS | {'polygon_multi_bore'}


def _saved_elliptical_section(options):
    wanted = options.get('correspondence')
    moving = options.get('moving_bores') is True
    return next((key for key, mode in _ELLIPTICAL_SECTIONS.items()
                 if mode == wanted and (key in _ELLIPTICAL_BORE_SECTIONS) == moving), 'elliptical_polygon')


class LoftDialog(QtWidgets.QDialog):
    kind = 'loft'

    def __init__(self, manager, parent=None, *, feature_id=None, translate=None, hidden_body_ids=()):
        super().__init__(parent)
        self.translate = translate or (lambda text: text)
        self.setWindowTitle(self.translate('Loft'))
        self.setProperty('anchorUnderCube', True)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.revision = self.graph.to_data()
        self.component_occurrence = getattr(manager, 'active_component_occurrence', None)
        self.hidden_body_ids = frozenset(hidden_body_ids or ())
        self.preview_base_visibility = None
        features = self.graph.features
        self.edited_feature = None
        self.following_features = []
        self.source_features = features
        if feature_id is not None:
            position = next((i for i, feature in enumerate(features) if feature.id == feature_id), None)
            if position is None or features[position].kind != 'loft' or feature_id not in self.graph.results:
                raise ValueError('Choose an active Loft in the timeline.')
            self.edited_feature = features[position]
            self.source_features = features[:position]
            self.following_features = features[position + 1:]
            self.setWindowTitle(self.translate('Edit Loft'))
        self.source_results = {feature.id: self.graph.results[feature.id] for feature in self.source_features
                               if feature.id in self.graph.results}
        self.source_graph = self.graph.before(feature_id) if feature_id is not None else self.graph
        saved = self.edited_feature.parameters if self.edited_feature is not None else {}
        self.base_id = saved.get('base_id') if self.edited_feature is not None else self.graph.latest_solid_id
        self.saved_scope = saved.get('loft_body_scope')
        self.saved_component_target=saved.get(COMPONENT_LOFT_TARGET)
        if feature_id and self.component_occurrence is not None and (
                self.saved_component_target is None or self.saved_component_target['occurrence']!=self.component_occurrence):
            raise ValueError('Activate Root or the original owner before editing this Loft.')
        occurrence=self.saved_component_target['occurrence'] if self.saved_component_target else self.component_occurrence
        self.component_targets=()
        if occurrence is not None and self.base_id:
            try:
                self.component_targets=active_extrude_targets(self.source_graph,occurrence)
            except ValueError:
                if self.saved_component_target is not None:
                    raise
        self.component_boolean=bool(self.saved_component_target or (self.edited_feature is None and self.component_targets))

        self.native_selections = {}
        self.hidden_native_faces = {}
        self.native_sections = set()
        self.face_sections_active = False
        self.preselected_supports = self._selected_supports()
        self.preselected_support_matches = {}
        self.support_source = None
        self.source_actor = None
        self.sections = []
        self.corner_refs = {}
        self.corner_actor = None
        self.corner_cache = {}
        self.markers = None
        self.adding_profile = False
        self.guides = []
        self.guide_chains = []
        self.model_guides = []
        self.model_guide_keys = []
        self.model_guide_actors = {}
        self.model_guides_loaded = False
        self.model_guide_source = next((feature.id for feature in reversed(self.source_features)
                                        if hasattr(shape := self.source_results.get(feature.id), 'solids')
                                        and shape.solids()), None)
        self.hole_matches = {}
        self.pending_hole = None
        self.hole_actors = {}
        self.section_pairs = []
        self.section_rim_cache = {}
        self.preselected_holes = {}
        self.applied_hole_preselection = set()
        self.preselected_pending = {}
        self.support_side = None
        self.support_faces = {}
        self.rim_modes = {}
        self.rim_choices = {}
        self.end_sections = {}
        self.end_rims = {}
        self.rim_highlight = []
        self.support_buttons = {}
        self.clear_support_buttons = {}
        self.end_modes = {}
        self.guide_actors = {}
        self.actors = {}
        self.hidden = []
        self.preview = self.candidate = self.result_shape = None
        profiles = [(feature.id, index, face, f'{position}. {feature.name} · Profile {index + 1}')
                    for position, feature in enumerate(self.source_features, 1)
                    if isinstance(sketch := self.source_results.get(feature.id), ParametricSketch)
                    for index, face in enumerate(sketch.profiles)]
        native = self._native_profiles()
        profiles.extend(native)
        self.native_sections = {(fid, index) for fid, index, _, _ in native}
        self.tip_sources = self._available_points()
        self.tip_pick_side = None
        self.tip_pick_buttons = {}
        self.tip_clear_buttons = {}
        self.tip_cloud = None
        self.tip_candidates = []
        if not profiles or len(profiles) < 2 and not self.tip_sources:
            raise ValueError('Create two closed profiles or one closed profile and a named point before starting Loft.')
        sections, curves = manager.selected_sketch_operation_inputs()
        available_curves = dict(sweep_curves(self.source_results)) if curves else {}
        hole_curves = self._load_hole_preselection(profiles, curves, available_curves)
        if self.edited_feature is not None:
            self._load_feature()
        else:
            available_sections = {(feature_id, index) for feature_id, index, _, _ in profiles}
            self.sections = [section for section in sections if section in available_sections]
            source = self.graph.latest_solid_id
            if source and manager.current_part is self.graph.latest_solid:
                face_ids = set(manager.selected_face_ids)
                primary = manager.selected_face_id
                ordered = [primary, *sorted(index for index in face_ids if index != primary)]
                self.sections.extend((source, i) for i in ordered
                                     if i in face_ids and (source, i) in self.native_sections)
            self.guides = [ref for ref in curves if ref in available_curves and ref not in hole_curves
                           and not available_curves[ref].is_closed]

        layout = QtWidgets.QVBoxLayout(self)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.order = QtWidgets.QListWidget(self)
        self.order.setAccessibleName('Loft section order')
        layout.addWidget(self.order)
        controls = QtWidgets.QHBoxLayout()
        self.add_profile_button = QtWidgets.QToolButton(self)
        self.add_profile_button.setText('+')
        self.add_profile_button.setAccessibleName(self.translate('Add Loft profile'))
        self.add_profile_button.setToolTip(self.translate('Pick a section to insert after the selected row.'))
        self.add_profile_button.setCheckable(True)
        self.add_profile_button.toggled.connect(self._begin_profile_insert)
        controls.addWidget(self.add_profile_button)
        self.up = QtWidgets.QPushButton('Move Up', self)
        self.down = QtWidgets.QPushButton('Move Down', self)
        remove = QtWidgets.QPushButton('Remove', self)
        self.up.clicked.connect(lambda: self.move_section(-1))
        self.down.clicked.connect(lambda: self.move_section(1))
        remove.clicked.connect(lambda: self.remove_section(self.order.currentRow()))
        self.order.currentRowChanged.connect(lambda row: self._update_controls(row, remove))
        self.order.currentRowChanged.connect(lambda _row: self._sync_markers())
        self.order.currentRowChanged.connect(lambda _row: self._sync_corner_picker())
        for button in (self.up, self.down, remove):
            button.setEnabled(False)
            controls.addWidget(button)
        self.clear_sections = clear_selection_button(self, self.translate, 'Loft profiles', self._clear_sections)
        self.clear_sections.setObjectName('loft-clear-profiles')
        controls.addWidget(self.clear_sections)
        layout.addLayout(controls)
        self.face_sections = QtWidgets.QCheckBox(self.translate('Select Planar Faces'), self)
        self.face_sections.setObjectName('loft-planar-face-selection')
        self.face_sections.setEnabled(bool(self.native_sections))
        self.face_sections.toggled.connect(self._toggle_face_sections)
        layout.addWidget(self.face_sections)
        self.match_corners = QtWidgets.QCheckBox(self.translate('Match Corners'), self)
        self.match_corners.setObjectName('loft-match-corners')
        matches = self.edited_feature.parameters.get('loft_corner_refs') if self.edited_feature else None
        self.match_corners.setChecked(matches is not None)
        self.corner_choices = QtWidgets.QComboBox(self)
        self.corner_choices.setObjectName('loft-current-corner')
        self.corner_choices.setToolTip(self.translate('Select a matching corner in each section.'))
        self.match_corners.toggled.connect(self._change_corner_mode)
        self.corner_choices.currentIndexChanged.connect(self._change_corner)
        layout.addWidget(self.match_corners)
        layout.addWidget(self.corner_choices)
        settings = QtWidgets.QFormLayout()
        self.guide_mode = QtWidgets.QComboBox()
        self.guide_mode.addItem(self.translate('Rails'), 'rails')
        self.guide_mode.addItem(self.translate('Centerline'), 'centerline')
        self.operation = QtWidgets.QComboBox()
        if self.saved_component_target is None:
            self.operation.addItem('New body', 'new_body')
        if self.base_id and (self.component_occurrence is None or self.component_boolean):
            for label, key in [('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')]:
                self.operation.addItem(self.translate(label), key)
        if self.edited_feature is None and self.component_occurrence is None:
            self.operation.addItem(self.translate('New Component'), 'new_component')
        if self.edited_feature is not None:
            params = self.edited_feature.parameters
            self.guide_mode.setCurrentIndex(self.guide_mode.findData(params.get('guide_mode', 'rails')))
            self.operation.setCurrentIndex(self.operation.findData(params.get('operation', 'new_body')))
        self.closed = QtWidgets.QCheckBox(self.translate('Closed'), self)
        self.closed.setObjectName('loft-closed')
        self.closed.setToolTip(self.translate('Close ordered sections around a circular centerline without end caps.'))
        if self.edited_feature is not None:
            self.closed.setChecked(self.edited_feature.parameters.get('closed', False))
        settings.addRow(self.closed)
        self.ring_sections = QtWidgets.QComboBox(self)
        self.ring_sections.setObjectName('loft-closed-section-type')
        self.ring_sections.addItem(self.translate('Circular or elliptical'), 'round')
        self.ring_sections.addItem(self.translate('Rectangular'), 'rectangle')
        self.ring_sections.addItem(self.translate('Ellipses with rotated axes'), 'rotating_ellipse')
        self.ring_sections.addItem(self.translate('Matched convex polygons'), 'polygon')
        self.ring_sections.addItem(self.translate('Matched polygons with moving bore'), 'polygon_bore')
        self.ring_sections.addItem(self.translate('Different polygons with named corners'), 'polygon_corners')
        self.ring_sections.addItem(self.translate('Different polygon side counts'), 'polygon_resample')
        self.ring_sections.addItem(self.translate('Matched polygons with several moving bores'), 'polygon_multi_bore')
        self.ring_sections.addItem(self.translate('Matched polygons on an elliptical centerline'), 'elliptical_polygon')
        self.ring_sections.addItem(self.translate('Different polygons with named corners along an ellipse'),
                                   'elliptical_corners')
        self.ring_sections.addItem(self.translate('Different polygon side counts along an ellipse'),
                                   'elliptical_resample')
        self.ring_sections.addItem(self.translate('Matched polygons with moving bores along an ellipse'),
                                   'elliptical_bores')
        self.ring_sections.addItem(self.translate('Named polygon corners and moving bores along an ellipse'),
                                   'elliptical_corners_bores')
        self.ring_sections.addItem(self.translate('Different side counts and moving bores along an ellipse'),
                                   'elliptical_resample_bores')
        ring_key = (_saved_elliptical_section(saved[ELLIPTICAL_POLYGON_RING]) if ELLIPTICAL_POLYGON_RING in saved else
                    'polygon_multi_bore' if saved.get(CLOSED_POLYGON_MULTI_BORE, False) else
                    'polygon_resample' if saved.get(CLOSED_POLYGON_RESAMPLE, False) else
                    'polygon_corners' if saved.get(CLOSED_POLYGON_CORNERS, False) else
                    'polygon_bore' if saved.get(CLOSED_POLYGON_BORE, False) else
                    'polygon' if saved.get(CLOSED_POLYGON_RING, False) else
                    'rectangle' if saved.get(RECTANGULAR_RING, False) else
                    'rotating_ellipse' if saved.get(ROTATING_ELLIPSE_RING, False) else 'round')
        self.ring_sections.setCurrentIndex(self.ring_sections.findData(ring_key))
        self.ring_sections.setToolTip(self.translate('Align rectangular sides with the radial and axial directions.'))
        settings.addRow(self.translate('Ring sections'), self.ring_sections)
        ellipse = saved.get(ELLIPTICAL_POLYGON_RING, {})
        self.ellipse_datum = QtWidgets.QComboBox(self)
        self.ellipse_datum.setObjectName('loft-ellipse-datum')
        self.ellipse_datum.addItem(self.translate('Select an earlier construction plane'), None)
        for source in self.source_features:
            plane = self.source_results.get(source.id)
            if source.kind == 'datum_plane' and isinstance(plane, cad.Plane):
                self.ellipse_datum.addItem(source.name, source.id)
        self.ellipse_datum.setCurrentIndex(max(0, self.ellipse_datum.findData(ellipse.get('plane'))))
        self.ellipse_datum.setToolTip(self.translate(
            'The plane origin and its local X and Y axes define the elliptical centerline.'))
        settings.addRow(self.translate('Centerline plane'), self.ellipse_datum)
        self.ellipse_radius_inputs = {}
        for key, label in (('x_radius', 'Centerline X radius'), ('y_radius', 'Centerline Y radius')):
            radius = ExpressionSpinBox(self)
            radius.setObjectName(f'loft-ellipse-{key}')
            radius.setDecimals(6)
            radius.setRange(1.e-4, 1.e6)
            radius.set_length_unit(getattr(manager, 'document_units', 'mm'))
            radius.load_parameter(ellipse.get(key, 10.), self.source_graph.values_for())
            settings.addRow(self.translate(label), radius)
            self.ellipse_radius_inputs[key] = radius
            radius.valueChanged.connect(self._refresh_preview)
            radius.lineEdit().textEdited.connect(self._refresh_preview)
        self.ellipse_datum.currentIndexChanged.connect(self._refresh_preview)

        self.tangent_edges = QtWidgets.QComboBox(self)
        self.tangent_edges.setObjectName('loft-tangent-edges')
        for label, key in [('Default', None), ('Merge', 'merge'), ('Keep', 'keep')]:
            self.tangent_edges.addItem(self.translate(label), key)
        if self.edited_feature is not None:
            current = self.edited_feature.parameters.get('loft_tangent_edges')
            self.tangent_edges.setCurrentIndex(max(0, self.tangent_edges.findData(current)))
        settings.addRow(self.translate('Tangent Edges'), self.tangent_edges)
        settings.addRow(self.translate('Guide type'), self.guide_mode)
        settings.addRow(self.translate('Operation'), self.operation)
        self.scope_mode = QtWidgets.QComboBox(self)
        self.scope_mode.setObjectName('loft-objects-to-cut')
        saved_operation = saved.get('operation')
        if self.edited_feature is not None and self.saved_scope is None and saved_operation in BOOL_OPERATIONS:
            self.scope_mode.addItem(self.translate('All bodies (legacy)'), 'legacy')
        self.scope_mode.addItem(self.translate('Auto-select visible bodies'), 'auto')
        if self.saved_scope:
            self.scope_mode.addItem(self.translate('Keep previously selected bodies'), 'keep')
            self.scope_mode.setCurrentIndex(self.scope_mode.findData('keep'))
        settings.addRow(self.translate('Objects To Cut'), self.scope_mode)
        self.component_target=QtWidgets.QComboBox(self)
        self.component_target.setObjectName('loft-component-target')
        self.component_target.addItem(self.translate('Select a reviewed component body'),None)
        for index,record in self.component_targets:
            self.component_target.addItem(self.translate('Body {number}').format(number=index+1),record)
        if self.saved_component_target is not None:
            self.component_target.setCurrentIndex(max(0,self.component_target.findData(self.saved_component_target)))
        elif len(self.component_targets)==1:
            self.component_target.setCurrentIndex(1)
        settings.addRow(self.translate('Owned body'),self.component_target)
        self.component_name = QtWidgets.QLineEdit(self)
        self.component_name.setMaxLength(80)
        self.component_name.setPlaceholderText(self.translate('Loft Component'))
        settings.addRow(self.translate('Component name'), self.component_name)
        self.settings_form = settings
        self.scope_mode.currentIndexChanged.connect(self._refresh_preview)
        self.component_target.currentIndexChanged.connect(self._refresh_preview)
        self.component_name.textChanged.connect(self._refresh_preview)
        layout.addLayout(settings)
        self.guide_mode.currentIndexChanged.connect(self._refresh_preview)
        self.operation.currentIndexChanged.connect(self._refresh_preview)
        self.closed.toggled.connect(self._change_ring_section_type)
        self._closed_polygon_corner_selection = self.ring_sections.currentData() in _NAMED_CORNER_RINGS
        self.ring_sections.currentIndexChanged.connect(self._change_ring_section_type)
        self.tangent_edges.currentIndexChanged.connect(self._refresh_preview)
        self.choose_guides = QtWidgets.QCheckBox(self.translate('Select Guides'), self)
        self.choose_guides.setToolTip('Click open guide curves in the scene. Click again to remove a guide.')
        self.choose_guides.toggled.connect(self._toggle_guides)
        layout.addWidget(self.choose_guides)
        self.guide_source = QtWidgets.QComboBox(self)
        self.guide_source.setObjectName('loft-guide-source')
        self.guide_source.addItem(self.translate('Sketch curves'), 'sketch')
        if self.model_guide_source is not None or self.model_guides:
            self.guide_source.addItem(self.translate('Model edges'), 'model')
        self.guide_source.setCurrentIndex(1 if self.model_guides else 0)
        self.guide_source.currentIndexChanged.connect(self._change_guide_source)
        layout.addWidget(self.guide_source)
        self.guide_review = QtWidgets.QWidget(self)
        self.guide_review.setObjectName('loft-guide-review')
        review_row = QtWidgets.QHBoxLayout(self.guide_review)
        review_row.setContentsMargins(0, 0, 0, 0)
        self.guide_selection = QtWidgets.QComboBox(self.guide_review)
        self.guide_selection.setObjectName('loft-selected-guides')
        self.guide_selection.setAccessibleName(self.translate('Selected Loft guides'))
        self.guide_selection.currentIndexChanged.connect(self._review_guide_selection)
        self.remove_guide = QtWidgets.QPushButton(self.translate('Remove Guide'), self.guide_review)
        self.remove_guide.setObjectName('loft-remove-guide')
        self.remove_guide.clicked.connect(self._remove_reviewed_guide)
        review_row.addWidget(self.guide_selection, 1)
        review_row.addWidget(self.remove_guide)
        self.clear_guides = clear_selection_button(self.guide_review, self.translate, 'Loft guides', self._clear_guides)
        self.clear_guides.setObjectName('loft-clear-guides')
        review_row.addWidget(self.clear_guides)
        layout.addWidget(self.guide_review)
        self.grow_guide = QtWidgets.QPushButton(self.translate('Extend selected rail by tangency'), self)
        self.grow_guide.setObjectName('loft-extend-tangent-rail')
        self.grow_guide.clicked.connect(self._grow_guide_chain)
        layout.addWidget(self.grow_guide)
        self.match_holes = QtWidgets.QCheckBox('Match Holes', self)
        self.match_holes.setEnabled(False)
        self.match_holes.toggled.connect(self._toggle_hole_matching)
        layout.addWidget(self.match_holes)
        self.match_panel = QtWidgets.QWidget(self)
        matches = QtWidgets.QVBoxLayout(self.match_panel)
        matches.setContentsMargins(0, 0, 0, 0)
        self.match_interval = QtWidgets.QComboBox(self)
        self.match_interval.setAccessibleName('Adjacent sections for hole matching')
        self.match_interval.currentIndexChanged.connect(self._change_match_interval)
        matches.addWidget(self.match_interval)
        self.match_list = QtWidgets.QListWidget(self)
        self.match_list.setAccessibleName('Manual hole matches')
        self.match_list.setMaximumHeight(85)
        matches.addWidget(self.match_list)
        self.remove_match = QtWidgets.QPushButton('Remove Match', self)
        self.remove_match.setEnabled(False)
        self.match_list.currentRowChanged.connect(self._highlight_match)
        self.remove_match.clicked.connect(self._remove_match)
        matches.addWidget(self.remove_match)
        layout.addWidget(self.match_panel)
        self.match_panel.hide()
        ends = QtWidgets.QFormLayout()
        for side, name in (('start', 'First section'), ('end', 'Last section')):
            rim = QtWidgets.QComboBox(self)
            rim.setAccessibleName(name + ' contour')
            rim.currentIndexChanged.connect(lambda _index, side=side: self._change_rim(side))
            mode = QtWidgets.QComboBox(self)
            mode.setAccessibleName(name + ' continuity')
            for label, value in (('Position', None), ('Tangent (G1)', 'tangent'), ('Curvature (G2)', 'curvature')):
                mode.addItem(label, value)
            pick = QtWidgets.QPushButton('Pick Face', self)
            pick.setAccessibleName('Pick support face for ' + name.lower())
            pick.setEnabled(False)
            pick.clicked.connect(lambda _checked=False, side=side: self.choose_support(side))
            mode.currentIndexChanged.connect(lambda _index, side=side: self._change_end(side))
            row = QtWidgets.QHBoxLayout()
            row.addWidget(rim)
            row.addWidget(mode)
            row.addWidget(pick)
            clear = clear_selection_button(
                self, self.translate, 'Loft first support face' if side == 'start' else 'Loft last support face',
                lambda _checked=False, target=side: self._clear_support(target))
            clear.setObjectName(f'loft-{side}-clear-support')
            clear.setEnabled(False)
            self.clear_support_buttons[side] = clear
            row.addWidget(clear)
            ends.addRow(name, row)
            self.rim_choices[side] = rim
            self.end_modes[side] = mode
            self.support_buttons[side] = pick
        layout.addLayout(ends)
        self.tip_form = QtWidgets.QFormLayout()
        self.tip_widgets = {}
        tip_settings = self.edited_feature.parameters.get('loft_point_tips', {}) if self.edited_feature else {}
        for side, label in (('start', 'First point'), ('end', 'Last point')):
            entry = tip_settings.get(side, {})
            point = QtWidgets.QComboBox(self)
            point.setObjectName(f'loft-{side}-point')
            point.addItem(self.translate('No point'), None)
            for title, record in self.tip_sources:
                point.addItem(title, record)
            saved = {key: value for key, value in entry.items() if key not in ('mode', 'weight')}
            point.setCurrentIndex(max(0, point.findData(saved or None)))
            mode = QtWidgets.QComboBox(self)
            mode.setObjectName(f'loft-{side}-point-mode')
            mode.addItem(self.translate('Sharp'), 'sharp')
            mode.addItem(self.translate('Point Tangent'), 'point_tangent')
            mode.setCurrentIndex(max(0, mode.findData(entry.get('mode', 'sharp'))))
            weight = ExpressionSpinBox(self)
            weight.setObjectName(f'loft-{side}-tip-weight')
            weight.setDecimals(4)
            weight.setRange(.1, 5.)
            weight.setSingleStep(.1)
            weight.setToolTip(self.translate('Tangency Weight'))
            weight.load_parameter(entry.get('weight', 1.), self.graph.values_for())
            controls = QtWidgets.QHBoxLayout()
            pick_point = QtWidgets.QPushButton(self.translate('Pick Point'), self)
            pick_point.setAccessibleName(f'Pick {side} Loft point')
            pick_point.setEnabled(bool(self.tip_sources))
            pick_point.clicked.connect(lambda _checked=False, target=side: self._toggle_point_pick(target))
            self.tip_pick_buttons[side] = pick_point
            controls.addWidget(point)
            controls.addWidget(pick_point)
            clear_point = clear_selection_button(
                self, self.translate, 'Loft start point' if side == 'start' else 'Loft end point',
                lambda _checked=False, target=side: self._clear_tip(target))
            clear_point.setObjectName(f'loft-{side}-clear-point')
            self.tip_clear_buttons[side] = clear_point
            controls.addWidget(clear_point)
            controls.addWidget(mode)
            controls.addWidget(weight)
            self.tip_form.addRow(self.translate(label), controls)
            self.tip_widgets[side] = point, mode, weight
            point.currentIndexChanged.connect(self._refresh_preview)
            mode.currentIndexChanged.connect(self._refresh_preview)
            weight.valueChanged.connect(self._refresh_preview)
            weight.editingFinished.connect(self._refresh_preview)
        self.variable_axial = QtWidgets.QCheckBox(self.translate('Independent ellipse axes'), self)
        self.variable_axial.setObjectName('loftVariableAxialPointTangency')
        self.variable_axial.setToolTip(self.translate(
            'Allow different ellipse widths and heights at coaxial stations. At least one point must be rounded.'))
        self.variable_axial.setChecked(bool(self.edited_feature and
                                            self.edited_feature.parameters.get(VARIABLE_AXIAL_TIPS, False)))
        self.tip_form.addRow(self.variable_axial)
        self.offset_axial = QtWidgets.QCheckBox(self.translate('Offset section centers'), self)
        self.offset_axial.setObjectName('loftOffsetAxialCenters')
        self.offset_axial.setToolTip(self.translate(
            'Allow different centers and offset point tips while the section planes remain parallel.'))
        self.offset_axial.setChecked(bool(self.edited_feature and
                                          self.edited_feature.parameters.get(OFFSET_AXIAL_CENTERS, False)))
        self.offset_axial.toggled.connect(self._refresh_preview)
        self.tip_form.addRow(self.offset_axial)
        self.rotated_axial = QtWidgets.QCheckBox(self.translate('Rotated ellipse sections'), self)
        self.rotated_axial.setObjectName('loftRotatedAxialSections')
        self.rotated_axial.setToolTip(self.translate(
            'Allow different ellipse directions in parallel planes, with smooth changes in the section shape.'))
        self.rotated_axial.setChecked(bool(self.edited_feature and
                                           self.edited_feature.parameters.get(ROTATED_AXIAL_SECTIONS, False)))
        self.rotated_axial.toggled.connect(self._refresh_preview)
        self.tip_form.addRow(self.rotated_axial)
        self.polygon_point = QtWidgets.QCheckBox(self.translate('Matched polygon point ends'), self)
        self.polygon_point.setObjectName('loftPolygonPointTangency')
        self.polygon_point.setToolTip(self.translate(
            'Round the point of matching convex polygons. Match a corner in each section; side creases remain.'))
        self.polygon_point.setChecked(bool(self.edited_feature and
                                            self.edited_feature.parameters.get(POLYGON_POINT_TIPS, False)))
        self.variable_axial.toggled.connect(self._change_point_section_law)
        self.polygon_point.toggled.connect(self._change_point_section_law)
        self.tip_form.addRow(self.polygon_point)
        layout.addLayout(self.tip_form)
        self.direction_form = QtWidgets.QFormLayout()
        self.direction_widgets = {}
        params = self.edited_feature.parameters if self.edited_feature else {}
        values = self.graph.before(self.edited_feature.id).values_for() if self.edited_feature else self.graph.values_for()
        for side, label in (('start', 'First direction'), ('end', 'Last direction')):
            settings = params.get('loft_takeoff', {}).get(side, {})
            enabled = QtWidgets.QCheckBox(self.translate('Direction'), self)
            enabled.setObjectName(f'loft-{side}-direction')
            enabled.setChecked(bool(settings))
            angle = ExpressionSpinBox(self)
            angle.setObjectName(f'loft-{side}-takeoff-angle')
            angle.setRange(5., 175.)
            angle.setSuffix('°')
            angle.setToolTip(self.translate('Takeoff Angle from the section plane. 90° leaves the plane normally.'))
            angle.load_parameter(settings.get('angle', 90.), values)
            weight = ExpressionSpinBox(self)
            weight.setObjectName(f'loft-{side}-takeoff-weight')
            weight.setRange(.1, 5.)
            weight.setDecimals(4)
            weight.setToolTip(self.translate('Takeoff Weight'))
            weight.load_parameter(settings.get('weight', 1.), values)
            tangent_weight = ExpressionSpinBox(self)
            tangent_weight.setObjectName(f'loft-{side}-tangency-weight')
            tangent_weight.setRange(.1, 5.)
            tangent_weight.setDecimals(4)
            tangent_weight.setToolTip(self.translate('Tangency Weight for the G1/G2 support.'))
            tangent_weight.load_parameter(params.get('loft_tangency_weights', {}).get(side, 1.), values)
            controls = QtWidgets.QHBoxLayout()
            for item in (enabled, angle, weight, tangent_weight):
                controls.addWidget(item)
            self.direction_form.addRow(self.translate(label), controls)
            self.direction_widgets[side] = enabled, angle, weight, tangent_weight
            enabled.toggled.connect(self._refresh_preview)
            for spin in (angle, weight, tangent_weight):
                spin.valueChanged.connect(self._refresh_preview)
                spin.editingFinished.connect(self._refresh_preview)
        self.ellipse_end_conditions = QtWidgets.QCheckBox(self.translate('Ellipse End Conditions'), self)
        self.ellipse_end_conditions.setObjectName('loftEllipseEndConditions')
        self.ellipse_end_conditions.setToolTip(self.translate(
            'Direction sets the angle in both principal-axis meridians. Tangent and Smooth use complete extrusion walls.'))
        self.ellipse_end_conditions.setChecked(bool(params.get(ELLIPTICAL_DIRECTION, False)))
        self.ellipse_end_conditions.toggled.connect(self._switch_direction_shape)
        self.direction_form.addRow(self.ellipse_end_conditions)
        self.ellipse_bore = QtWidgets.QCheckBox(self.translate('Concentric elliptical bore'), self)
        self.ellipse_bore.setObjectName('loftEllipseDirectionBore')
        self.ellipse_bore.setToolTip(self.translate(
            'Keep one concentric hole with opposite inner and outer takeoff slopes. Direction only.'))
        self.ellipse_bore.setChecked(bool(params.get(ELLIPTICAL_DIRECTION_BORE, False)))
        self.ellipse_bore.toggled.connect(self._refresh_preview)
        self.direction_form.addRow(self.ellipse_bore)
        self.polygon_direction = QtWidgets.QCheckBox(self.translate('Polygon Direction'), self)
        self.polygon_direction.setObjectName('loftPolygonDirection')
        self.polygon_direction.setToolTip(self.translate(
            'Use weighted Direction on convex sections with matching side directions. Match multiple bores explicitly.'))
        self.polygon_direction.setChecked(bool(params.get(POLYGON_DIRECTION, False)))
        self.polygon_direction.toggled.connect(self._switch_direction_shape)
        self.direction_form.addRow(self.polygon_direction)
        self.polygon_wall_fields = {}
        self.polygon_wall_rows = {}
        wall_settings = params.get(POLYGON_WALL_ENDS, {})
        self.polygon_wall_choices = self._polygon_support_options(wall_settings)
        for side in ('start', 'end'):
            existing = wall_settings.get(side, {})
            mode = QtWidgets.QComboBox(self)
            mode.setObjectName(f'loft-polygon-wall-{side}-mode')
            for label, key in (('No wall support', None), ('Tangent G1', 'tangent'), ('Smooth G2', 'curvature')):
                mode.addItem(self.translate(label), key)
            mode.setCurrentIndex(max(0, mode.findData(existing.get('mode'))))
            body = QtWidgets.QComboBox(self)
            body.setObjectName(f'loft-polygon-wall-{side}-body')
            body.addItem(self.translate('Select polygon wall body'), None)
            for caption, record in self.polygon_wall_choices:
                body.addItem(caption, record)
            selected = ({key: existing[key] for key in ('source_id', 'body')} if existing else None)
            body.setCurrentIndex(max(0, body.findData(selected)))
            weight = ExpressionSpinBox(self)
            weight.setObjectName(f'loft-polygon-wall-{side}-weight')
            weight.setRange(.1, 5.)
            weight.setDecimals(4)
            weight.setToolTip(self.translate('Tangency Weight for the G1/G2 support.'))
            weight.load_parameter(existing.get('weight', 1.), values)
            row = QtWidgets.QWidget(self)
            controls = QtWidgets.QVBoxLayout(row)
            controls.setContentsMargins(0, 0, 0, 0)
            controls.setSpacing(2)
            controls.addWidget(mode)
            support_fields = QtWidgets.QHBoxLayout()
            support_fields.addWidget(body, 1)
            support_fields.addWidget(weight)
            controls.addLayout(support_fields)
            self.direction_form.addRow(self.translate('Start polygon wall' if side == 'start' else 'End polygon wall'), row)
            self.polygon_wall_rows[side] = row
            self.polygon_wall_fields[side] = (mode, body, weight)
            mode.currentIndexChanged.connect(self._refresh_preview)
            body.currentIndexChanged.connect(self._refresh_preview)
            weight.valueChanged.connect(self._refresh_preview)
            weight.editingFinished.connect(self._refresh_preview)
        layout.addLayout(self.direction_form)
        self.preview_analysis = SolidPreviewAnalysisPanel(self.manager, self, translate=self.translate)
        self.show_preview = preview_checkbox(self, self.translate, self._refresh_preview)
        layout.addWidget(self.show_preview)
        layout.addWidget(self.preview_analysis)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel, self)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(self._cleanup)

        self.labels = {}
        self.profile_actors = {}
        self.markers = LoftSectionMarkers(self.manager.plotter, self._choose_marker)
        try:
            self._open_scene(profiles)
        except Exception:
            self._cleanup(None)
            raise

    def _native_profiles(self):
        params = self.edited_feature.parameters if self.edited_feature else {}
        before = self.graph.before(self.edited_feature.id) if self.edited_feature else self.graph
        latest = before.latest_solid_id
        saved = {}
        for section in params.get('sections', []):
            if 'face_reference' not in section:
                continue
            identity = loft_section_source(section)
            index, _, _ = resolve_loft_section(section, self.source_results[identity],
                                                self.graph.body_names.get(identity))
            saved[identity, index] = section
        self.native_selections.update(saved)
        records = []
        for feature in self.source_features:
            shape = self.source_results.get(feature.id)
            if shape is None or not hasattr(shape, 'solids') or not shape.solids():
                continue
            if feature.id != latest and not any(fid == feature.id for fid, _ in saved):
                continue
            faces = shape.faces()
            for index, face in enumerate(faces):
                key = feature.id, index
                if key not in saved and (latest != feature.id or index >= 256):
                    continue
                if face.geom_type == cad.GeomType.PLANE:
                    records.append((feature.id, index, face, f'{feature.name} · Face {index + 1}'))
        return records

    def _available_face_sections(self, source_id):
        shape = self.source_results[source_id]
        names = self.source_graph.body_names.get(source_id, ())
        if len(names) != len(shape.solids()):
            return set()
        hidden = [body for body, name in zip(shape.solids(), names, strict=True) if name in self.hidden_body_ids]
        if not hidden:
            return set()
        blocked = {hash(face.wrapped) for body in hidden for face in body.faces()}
        return {index for index, face in enumerate(shape.faces()) if hash(face.wrapped) in blocked}

    def _refresh_face_visibility(self):
        for identity in {identity for identity, _ in self.native_sections}:
            self.hidden_native_faces[identity] = self._available_face_sections(identity)
        for key, actor in self.profile_actors.items():
            native = key in self.native_sections
            hidden = native and key[1] in self.hidden_native_faces.get(key[0], ())
            visible = key in self.sections or (not hidden and native == self.face_sections_active)
            actor.SetVisibility(visible)
    def _section_face(self, section):
        source, index = section
        result = self.source_results[source]
        return result.faces()[index] if section in self.native_sections else result.profiles[index]

    def _section_parameters(self, section):
        source, index = section
        result = self.source_results[source]
        if section in self.native_sections:
            if section not in self.native_selections:
                self.native_selections[section] = loft_face_selection(
                    result, source, self.graph.body_names.get(source), index)
            return self.native_selections[section]
        return {'sketch_id': source, **self.manager.profile_selection_parameters(result, index)}

    def _toggle_face_sections(self, active):
        self.face_sections_active = bool(active)
        if active:
            self._clear_point_pick()
            self.choose_guides.setChecked(False)
            self.match_holes.setChecked(False)
            self.support_side = None
            self._clear_rim_highlight()
        self._refresh_face_visibility()
        self._refresh_preview()

    def _current_section(self):
        row = self.order.currentRow()
        return self.sections[row] if 0 <= row < len(self.sections) else None

    def _remove_corner_actor(self):
        if self.corner_actor is not None:
            self.manager.plotter.remove_actor(self.corner_actor, render=False)
            self.corner_actor = None

    def _sync_corner_picker(self):
        self._remove_corner_actor()
        self.corner_choices.setVisible(self.match_corners.isChecked())
        section = self._current_section()
        selected = self.corner_refs.get(section)
        with QtCore.QSignalBlocker(self.corner_choices):
            self.corner_choices.clear()
            self.corner_choices.addItem(self.translate('Choose a corner'), None)
            if not self.match_corners.isChecked() or section is None:
                self.corner_choices.setEnabled(False)
                return
            identity = section[0]
            face = self._section_face(section)
            source, names = self.source_results[identity], self.graph.body_names.get(identity)
            outer_only = (self.closed.isChecked()
                          and self.ring_sections.currentData() in _ELLIPTICAL_BORE_SECTIONS)
            cache_key = section, outer_only
            if cache_key not in self.corner_cache:
                try:
                    self.corner_cache[cache_key] = corner_options(identity, source, face, names,
                                                                   outer_only=outer_only)
                except (ValueError, RuntimeError):
                    self.corner_cache[cache_key] = []
            for label, ref, pos in self.corner_cache[cache_key]:
                self.corner_choices.addItem(label, ref)
                if ref == selected:
                    self.corner_choices.setCurrentIndex(self.corner_choices.count() - 1)
                    self.corner_actor = self.manager.plotter.add_mesh(
                        pv.PolyData(np.asarray([tuple(pos)], dtype=np.float64)), color='#ffc05c',
                        point_size=17, render_points_as_spheres=True, pickable=False, reset_camera=False, render=False)
            self.corner_choices.setEnabled(self.corner_choices.count() > 1)
        self.manager.plotter.render()

    def _change_ring_section_type(self, _index):
        use_corners = self.closed.isChecked() and self.ring_sections.currentData() in _NAMED_CORNER_RINGS
        if use_corners or self._closed_polygon_corner_selection:
            with QtCore.QSignalBlocker(self.match_corners):
                self.match_corners.setChecked(use_corners)
            self._sync_corner_picker()
        self._closed_polygon_corner_selection=use_corners
        self._refresh_preview()
        if self.match_holes.isChecked():
            self._show_hole_matches()

    def _change_corner_mode(self, _checked):
        self._sync_corner_picker()
        self._refresh_preview()

    def _change_corner(self, _index):
        section = self._current_section()
        if section is None or not self.match_corners.isChecked():
            return
        if (reference := self.corner_choices.currentData()) is None:
            self.corner_refs.pop(section, None)
        else:
            self.corner_refs[section] = reference
        self._sync_corner_picker()
        self._refresh_preview()

    def _available_points(self):
        points = []
        for feature in self.source_features:
            result = self.source_results.get(feature.id)
            if feature.kind == 'datum_point' and isinstance(result, cad.Vector):
                points.append((feature.name, {'kind': 'datum_point', 'feature_id': feature.id}))
            elif isinstance(result, ParametricSketch) and result.constraint_status is not None:
                for name in sorted(result.constraint_status.points):
                    points.append((f'{feature.name} · {name}', {
                        'kind': 'sketch_point', 'feature_id': feature.id, 'name': name,
                    }))
                    if len(points) == 512:
                        return points
        return points[:512]

    def _clear_point_pick(self):
        self.tip_pick_side = None
        if self.tip_cloud is not None:
            self.manager.plotter.remove_actor(self.tip_cloud, render=False)
            self.tip_cloud = None
        self.tip_candidates = []
        for button in self.tip_pick_buttons.values():
            button.setText(self.translate('Pick Point'))

    def _toggle_point_pick(self, side):
        was_active = self.tip_pick_side == side
        self._clear_point_pick()
        if not was_active:
            self.add_profile_button.setChecked(False)
            self.choose_guides.setChecked(False)
            self.match_holes.setChecked(False)
            self.support_side = None
            self._clear_rim_highlight()
            for label, ref in self.tip_sources:
                try:
                    point = loft_tip_position(ref, self.source_results)
                except ValueError:
                    continue
                self.tip_candidates.append((label, ref, tuple(point)))
            if self.tip_candidates:
                self.tip_pick_side = side
                self.tip_pick_buttons[side].setText(self.translate('Cancel Pick'))
                coordinates = np.asarray([point for _, _, point in self.tip_candidates], dtype=np.float64)
                self.tip_cloud = self.manager.plotter.add_mesh(
                    pv.PolyData(coordinates), color='#ffc05c', point_size=11., render_points_as_spheres=True,
                    pickable=False, reset_camera=False, render=False)
        self._refresh_preview()

    def _pick_point_tip(self):
        renderer = self.manager.plotter.renderer
        iren = self.manager.plotter.iren.interactor
        x, y = iren.GetEventPosition()
        scale = getattr(self.manager.plotter, 'devicePixelRatioF', lambda: 1.)()
        candidates = []
        for label, ref, point in self.tip_candidates:
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            u, v, depth = renderer.GetDisplayPoint()
            distance = math.hypot(u - x, v - y)
            if distance <= 10 * scale and 0 <= depth <= 1:
                candidates.append((distance, depth, label, ref))
        if not candidates:
            self.message.setText(self.translate('Click one of the marked named points.'))
            return
        candidates.sort(key=lambda hit: (hit[0], hit[1], hit[2]))
        distance, depth, _, ref = candidates[0]
        if len(candidates) > 1 and abs(candidates[1][0] - distance) < .75 and abs(candidates[1][1] - depth) < 1.e-6:
            self.message.setText(self.translate('Several points coincide here. Choose the intended name in the list.'))
            return
        combo = self.tip_widgets[self.tip_pick_side][0]
        index = combo.findData(ref)
        self._clear_point_pick()
        if index >= 0:
            with QtCore.QSignalBlocker(combo):
                combo.setCurrentIndex(index)
        self._refresh_preview()

    def _clear_tip(self, side):
        if self.tip_pick_side == side:
            self._clear_point_pick()
        combo = self.tip_widgets[side][0]
        with QtCore.QSignalBlocker(combo):
            combo.setCurrentIndex(0)
        self._refresh_preview()

    def _change_point_section_law(self, checked):
        if checked:
            if self.sender() is self.variable_axial:
                with QtCore.QSignalBlocker(self.polygon_point):
                    self.polygon_point.setChecked(False)
            elif self.sender() is self.polygon_point:
                with QtCore.QSignalBlocker(self.variable_axial):
                    self.variable_axial.setChecked(False)
                if not self.match_corners.isChecked():
                    self.match_corners.setChecked(True)
        self._refresh_preview()

    def _tip_parameters(self):
        selections = {}
        for side, (point, mode, weight) in self.tip_widgets.items():
            reference = point.currentData()
            self.tip_clear_buttons[side].setEnabled(reference is not None)
            mode.setVisible(bool(reference))
            weight.setVisible(bool(reference) and mode.currentData() == 'point_tangent')
            if reference is None:
                continue
            entry = {**reference, 'mode': mode.currentData()}
            if entry['mode'] == 'point_tangent':
                entry['weight'] = weight.stored_expression() or weight.value()
            selections[side] = entry
        rounded = any(entry['mode'] == 'point_tangent' for entry in selections.values())
        self.tip_form.setRowVisible(self.variable_axial, rounded)
        self.tip_form.setRowVisible(self.polygon_point, rounded)
        self.tip_form.setRowVisible(self.offset_axial, rounded and self.variable_axial.isChecked())
        self.tip_form.setRowVisible(self.rotated_axial, rounded and self.variable_axial.isChecked())
        return selections

    def _polygon_support_options(self, saved):
        if self.component_occurrence is not None:
            return ()
        saved_pairs = {(row['source_id'], row['body']) for row in saved.values()}
        sources = {source for source, _ in saved_pairs} | {self.base_id}
        options = []
        for feature in reversed(self.source_features):
            source = feature.id
            shape = self.source_results.get(source)
            if source not in sources or not hasattr(shape, 'solids'):
                continue
            names = self.source_graph.body_names.get(source, ())
            for index, name in enumerate(names):
                if not name or names.count(name) != 1:
                    continue
                if ((source, name) not in saved_pairs and
                        (source != self.base_id or name in self.hidden_body_ids)):
                    continue
                caption = self.translate('Body {number}').format(number=index+1)
                options.append((f'{caption} · {feature.name}', {'source_id': source, 'body': name}))
        return tuple(options)

    def _polygon_wall_parameters(self):
        records = {}
        if not self.polygon_direction.isChecked():
            return records
        for side, (mode, body, weight) in self.polygon_wall_fields.items():
            key = mode.currentData()
            if key is None:
                continue
            target = body.currentData()
            if target is None:
                raise ValueError('Select a named support body and a valid Polygon Loft end weight.')
            records[side] = {**target, 'mode': key, 'weight': weight.stored_expression() or weight.value()}
        return records

    def _switch_direction_shape(self, checked):
        if checked:
            sender = self.sender()
            companion = self.polygon_direction if sender is self.ellipse_end_conditions else self.ellipse_end_conditions
            with QtCore.QSignalBlocker(companion):
                companion.setChecked(False)
            if sender is self.polygon_direction:
                with QtCore.QSignalBlocker(self.ellipse_bore):
                    self.ellipse_bore.setChecked(False)
        self._refresh_preview()

    def _direction_parameters(self):
        takeoff, weights = {}, {}
        any_support = False
        for side, (enabled, angle, weight, tangent_weight) in self.direction_widgets.items():
            angle.setVisible(enabled.isChecked())
            weight.setVisible(enabled.isChecked())
            active_end = self.end_sections.get(side)
            supported = any(rim[0] == side and rim[1] == active_end for rim in self.rim_modes)
            any_support = any_support or supported
            tangent_weight.setVisible(supported)
            if enabled.isChecked():
                takeoff[side] = {'angle': angle.stored_expression() or angle.value(),
                                 'weight': weight.stored_expression() or weight.value()}
            if supported:
                value = tangent_weight.stored_expression() or tangent_weight.value()
                if value != 1.:
                    weights[side] = value
        self.direction_form.setRowVisible(self.ellipse_end_conditions, bool(takeoff) or any_support)
        self.direction_form.setRowVisible(self.ellipse_bore, bool(takeoff) and self.ellipse_end_conditions.isChecked())
        self.direction_form.setRowVisible(self.polygon_direction, bool(takeoff or self.polygon_wall_choices))
        visible_walls = self.polygon_direction.isChecked() and bool(self.polygon_wall_choices)
        for side, (mode, body, weight) in self.polygon_wall_fields.items():
            self.direction_form.setRowVisible(self.polygon_wall_rows[side], visible_walls)
            has_wall = visible_walls and mode.currentData() is not None
            body.setVisible(has_wall)
            weight.setVisible(has_wall)
        return takeoff, weights

    def _open_scene(self, profiles):
        plotter = self.manager.plotter
        hidden = [*(plotter.actors.get(profile['name']) for profile in self.manager.profiles),
                  *self.manager.sketch_spatial_actors]
        if self.edited_feature is not None:
            hidden.extend((plotter.actors.get('main_part'), self.manager.highlight_actor,
                           *self.manager.edge_selection_actors))
            self.support_source = next((feature.id for feature in reversed(self.source_features)
                                        if hasattr(shape := self.source_results.get(feature.id), 'solids')
                                        and shape.solids()), None)
            if self.support_source is not None:
                self.source_actor = plotter.add_mesh(b123d_to_pro_mesh(self.source_results[self.support_source]),
                                                     color='#b0b0b0', reset_camera=False, render=False)
        for actor in hidden:
            if actor is not None and actor.GetVisibility():
                actor.SetVisibility(False)
                self.hidden.append(actor)
        for feature_id, index, face, label in profiles:
            selection = feature_id, index
            selected = selection in self.sections
            actor = plotter.add_mesh(b123d_to_pro_mesh(face), color='#ffb03b' if selected else '#3498db',
                                     opacity=.48, reset_camera=False, render=False)
            self.actors[actor] = selection
            self.profile_actors[selection] = actor
            if selection in self.native_sections and not selected:
                actor.SetVisibility(False)
            self.labels[selection] = label
        self._refresh_face_visibility()
        for section in self.sections:
            self.order.addItem(self.labels[section])
        if self.sections:
            self.order.setCurrentRow(0)
        self._sync_corner_picker()
        if self.guides or self.guide_chains or self.model_guides:
            self._show_guides(False)
        plotter.reset_camera_clipping_range()
        self._refresh_preview()

    def _choose_marker(self, key):
        if key in self.sections:
            row = self.sections.index(key)
            self.order.setCurrentRow(row)
            self._sync_markers()

    def _sync_markers(self):
        if self.markers is None:
            return
        entries = [(section, tuple(self._section_face(section).center()), self.labels[section])
                   for section in self.sections if section in self.labels]
        row = self.order.currentRow()
        current = self.sections[row] if 0 <= row < len(self.sections) else None
        if (self.choose_guides.isChecked() or self.match_holes.isChecked() or self.support_side is not None
                or self.tip_pick_side is not None):
            entries = []
        self.markers.set_sections(entries, current)

    def _begin_profile_insert(self, checked):
        self.adding_profile = bool(checked)
        if checked:
            self._clear_point_pick()
            if self.choose_guides.isChecked():
                self.choose_guides.setChecked(False)
            if self.match_holes.isChecked():
                self.match_holes.setChecked(False)
            self.support_side = None
            self._clear_rim_highlight()
            self.message.setText(self.translate('Click a section to insert after the selected profile.'))
        self._sync_markers()

    def _load_feature(self):
        params = self.edited_feature.parameters
        for selection in params['sections']:
            identity = loft_section_source(selection)
            index, _, _ = resolve_loft_section(selection, self.source_results[identity],
                                                self.graph.body_names.get(identity))
            self.sections.append((identity, index))
        self.guides = [tuple(reference) for reference in params.get('guides', [])]
        if 'loft_corner_refs' in params:
            self.corner_refs = dict(zip(self.sections, params['loft_corner_refs'], strict=True))
        self.guide_chains = params.get('loft_guide_chains', [])
        self.model_guides = params.get(MODEL_GUIDES, [])
        self._sync_model_guide_keys()
        closed_named_bores = (params.get(CLOSED_POLYGON_MULTI_BORE) is True
                              or params.get(ELLIPTICAL_POLYGON_RING, {}).get('moving_bores') is True)
        pairs = self._current_hole_pairs(closed_multi=closed_named_bores)
        for level, left, right in params.get('hole_matches', []):
            self.hole_matches.setdefault(pairs[level], []).append((left, right))

        for side, level in (('start', 0), ('end', -1)):
            section = self.sections[level]
            conditions = params.get('rim_ends', {}).get(side, {})
            legacy = params.get('ends', {}).get(side)
            if legacy is not None:
                reference = legacy['face']
                source_id = reference['feature_id']
                face = resolve_loft_support(self._section_face(section), reference, self.source_results[source_id],
                                            source_id, self.graph.body_names.get(source_id))
                keys = [key for key, rim in self._section_rims(section) if support_meets_section(rim, face)]
                if not keys or None in keys:
                    raise ValueError('The legacy Loft support cannot be assigned to an unambiguous contour.')
                conditions = dict.fromkeys(keys, legacy)
            for rim, condition in conditions.items():
                key = side, section, rim
                self.rim_modes[key] = condition['mode']
                self.support_faces[key] = condition['face']

    def _selected_supports(self):
        manager = self.manager
        if not manager.selected_face_ids or manager.current_part is None:
            return []
        actor = manager.plotter.actors.get('main_part')
        if actor is None or not actor.GetVisibility():
            return []
        faces = manager.current_part.faces()
        pending = {faces[index] for index in manager.selected_face_ids if 0 <= index < len(faces)}
        supports = []
        for source_id, shape in reversed(tuple(self.source_results.items())):
            if not pending:
                break
            if not hasattr(shape, 'solids') or not shape.solids():
                continue
            for index, face in enumerate(shape.faces()):
                if face not in pending:
                    continue
                try:
                    reference = make_reference(source_id, shape, 'face', index, self.graph.body_names.get(source_id))
                except ValueError:
                    continue
                supports.append((face, reference))
                pending.remove(face)
        return supports

    def _update_controls(self, row, remove):
        self.up.setEnabled(row > 0)
        self.down.setEnabled(0 <= row < len(self.sections) - 1)
        remove.setEnabled(row >= 0)
        self.clear_sections.setEnabled(bool(self.sections))

    def _restore_base_visibility(self):
        if self.preview_base_visibility is not None:
            actor, visible = self.preview_base_visibility
            actor.SetVisibility(visible)
            self.preview_base_visibility = None

    def _scope_selection(self, operation):
        mode = self.scope_mode.currentData()
        if operation not in BOOL_OPERATIONS or mode == 'legacy':
            return None
        if mode == 'keep' and self.saved_scope is not None:
            ids = self.saved_scope['bodies']
        else:
            ids = available_sweep_targets(self.source_results.get(self.base_id),
                                         self.source_graph.body_names.get(self.base_id), self.hidden_body_ids)
        if not ids:
            raise ValueError('No eligible visible bodies are available for this Loft.')
        return {'mode': mode, 'bodies': list(ids)}

    def update_body_visibility(self, hidden_body_ids):
        hidden = frozenset(hidden_body_ids or ())
        if hidden != self.hidden_body_ids:
            self.hidden_body_ids = hidden
            self._refresh_face_visibility()
            self._refresh_preview()

    def _scope_preview(self, graph, shape, feature_id):
        names = graph.body_names.get(feature_id, ())
        visible = [body for body, name in zip(shape.solids(), names, strict=True)
                   if name not in self.hidden_body_ids]
        actor = self.source_actor if self.edited_feature else self.manager.plotter.actors.get('main_part')
        if actor is not None:
            self.preview_base_visibility = (actor, actor.GetVisibility())
            actor.SetVisibility(False)
        return cad.Part(visible) if visible else None

    def _remove_preview(self):
        self._restore_base_visibility()
        self.preview_analysis.clear()
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None

    def _cleanup(self, _result):
        self._clear_point_pick()
        self._remove_corner_actor()
        if self.markers is not None:
            self.markers.dispose()
            self.markers = None
        self._remove_preview()
        self._clear_rim_highlight()
        self._clear_hole_actors()
        for actor in (*self.actors, *self.guide_actors, *self.model_guide_actors):
            self.manager.plotter.remove_actor(actor, render=False)
        if self.source_actor is not None:
            self.manager.plotter.remove_actor(self.source_actor, render=False)
            self.source_actor = None
        self.actors.clear()
        self.guide_actors.clear()
        self.model_guide_actors.clear()
        self.model_guides_loaded = False
        for actor in self.hidden:
            actor.SetVisibility(True)
        self.hidden.clear()
        self.manager.plotter.reset_camera_clipping_range()
        self.manager.plotter.render()

    def accept(self):
        if (self.manager.parametric_graph is not self.graph or self.graph.to_data() != self.revision
                or getattr(self.manager, 'active_component_occurrence', None) != self.component_occurrence):
            self._remove_preview()
            self.candidate = self.result_shape = None
            self.ok.setEnabled(False)
            self.message.setText(self.translate('The modeling context changed while editing the Loft.'))
            self.manager.plotter.render()
            return
        if self.candidate is not None and self.ok.isEnabled():
            super().accept()

    def cancel_geometry_pick(self):
        if self.tip_pick_side is not None:
            self._clear_point_pick()
            self._refresh_preview()
        elif self.support_side is not None:
            self.choose_support(self.support_side)
        elif self.match_holes.isChecked():
            self.match_holes.setChecked(False)
        elif self.choose_guides.isChecked():
            self.choose_guides.setChecked(False)
        else:
            return False
        return True

    def scene_click(self):
        if self.tip_pick_side is not None:
            self._pick_point_tip()
            return
        if self.support_side is not None:
            try:
                if self.edited_feature is not None and self.source_actor is None:
                    raise ValueError('There is no solid support before this Loft in the timeline.')
                index, _ = (self.manager._get_face_under_mouse() if self.edited_feature is None
                            else self.manager._get_face_under_mouse(self.source_actor))
                if index < 0:
                    raise ValueError('Click a visible solid face to set the support.')
                if self.edited_feature is None:
                    reference = self.manager.operation_geometry_selection('face', index)['reference']
                else:
                    source_id = self.support_source
                    reference = make_reference(source_id, self.source_results[source_id], 'face', index,
                                               self.graph.body_names.get(source_id))
            except (ValueError, RuntimeError) as exc:
                self.message.setText(str(exc))
                return
            self._apply_support(self.support_side, reference)
            return
        if self.match_holes.isChecked():
            self._pick_hole()
            return
        guides_mode = self.choose_guides.isChecked()
        if not guides_mode and not self.adding_profile and self.preview_analysis.pick_face():
            return
        guide_actors = self.model_guide_actors if self.guide_source.currentData() == 'model' else self.guide_actors
        actors = ({actor: key for actor, key in guide_actors.items() if actor.GetVisibility()} if guides_mode else {
            actor: key for actor, key in self.actors.items()
            if (key in self.native_sections) == self.face_sections_active and actor.GetVisibility()
            and (key not in self.native_sections or key in self.sections
                 or key[1] not in self.hidden_native_faces.get(key[0], ()))
        })
        picker = self.manager._pick_actor(actors, tolerance=.006)
        if picker is None:
            return
        actor = picker.GetActor()
        selection = actors.get(actor)
        if selection is None:
            return
        if guides_mode:
            if self.guide_source.currentData() == 'model':
                self._toggle_model_guide(selection)
                return
            group = next((chain for chain in self.guide_chains
                          if any(tuple(item[:2]) == selection for item in chain)), None)
            if group is not None:
                self.guide_chains = [chain for chain in self.guide_chains if chain is not group]
            elif selection in self.guides:
                self.guides.remove(selection)
            else:
                self.guides.append(selection)
            self._show_guides(True)
            self._refresh_preview()
            return
        if self.adding_profile:
            if selection in self.sections:
                self._choose_marker(selection)
                return
            row = self.order.currentRow()
            position = row + 1 if row >= 0 else len(self.sections)
            self.sections.insert(position, selection)
            self.profile_actors[selection].GetProperty().SetColor(1., .69, .23)
            self.order.insertItem(position, self.labels[selection])
            self.order.setCurrentRow(position)
            self.add_profile_button.setChecked(False)
            self._refresh_preview()
            return
        if selection in self.sections:
            self.remove_section(self.sections.index(selection))
            return
        self.sections.append(selection)
        self.profile_actors[selection].GetProperty().SetColor(1., .69, .23)
        self.order.addItem(self.labels[selection])
        self.order.setCurrentRow(len(self.sections) - 1)
        self._refresh_preview()

    def _toggle_guides(self, active):
        if active:
            self._clear_point_pick()
            self.match_holes.setChecked(False)
            self.support_side = None
            self._clear_rim_highlight()
        self._show_guides(active)
        self.manager.plotter.reset_camera_clipping_range()
        self._refresh_preview()

    def _change_guide_source(self):
        self._show_guides(self.choose_guides.isChecked())
        self.manager.plotter.reset_camera_clipping_range()
        self._refresh_preview()

    def _sync_model_guide_keys(self):
        shapes = (resolve_model_guide_shapes(self.model_guides, self.source_results, self.source_graph.body_names)
                  if self.model_guides else [])
        self.model_guide_keys = [[(source, i) for i in indices] for source, indices, _ in shapes]

    def _set_model_guides(self, groups):
        old = self.model_guides
        self.model_guides = groups
        try:
            self._sync_model_guide_keys()
        except (ValueError, RuntimeError):
            self.model_guides = old
            raise
        self._load_model_guide_actors()
        self._show_guides(True)
        self._refresh_preview()

    def _toggle_model_guide(self, key):
        groups = list(self.model_guides)
        try:
            index = next((i for i, group in enumerate(self.model_guide_keys) if key in group), None)
            if index is not None:
                del groups[index]
            else:
                if len(groups) >= MAX_MODEL_RAILS:
                    raise ValueError('Limit model Loft guides to 24 rails.')
                source, edge = key
                groups.append([model_guide_reference(source, self.source_results[source],
                                                    self.source_graph.body_names.get(source), edge)])
            self._set_model_guides(groups)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))

    def _selected_guide_key(self):
        data = self.guide_selection.currentData()
        return tuple(data) if data is not None else (None, None)

    def _review_guide_selection(self):
        # Changing which reviewed rail is highlighted has no model effect.
        self._show_guides(self.choose_guides.isChecked(), rebuild_review=False)
        self._update_guide_buttons()
        self.manager.plotter.render()

    def _sync_guide_review(self, model):
        old = self.guide_selection.currentData()
        with QtCore.QSignalBlocker(self.guide_selection):
            self.guide_selection.clear()
            if model:
                for i, group in enumerate(self.model_guide_keys):
                    source, edge = group[0]
                    if len(group) == 1:
                        label = self.translate('Model edge {number}').format(number=edge + 1)
                    else:
                        label = self.translate('Model chain ({count} edges)').format(count=len(group))
                    name = next((item.name for item in self.source_features if item.id == source), source)
                    self.guide_selection.addItem(f'{name} · {label}', ('model', i))
            else:
                for i, (source, token) in enumerate(self.guides):
                    name = next((item.name for item in self.source_features if item.id == source), source)
                    label = self.translate('Sketch curve {name}').format(name=token)
                    self.guide_selection.addItem(f'{name} · {label}', ('sketch', i))
                for i, chain in enumerate(self.guide_chains):
                    label = self.translate('Sketch chain ({count} curves)').format(count=len(chain))
                    self.guide_selection.addItem(label, ('sketch_chain', i))
            index = self.guide_selection.findData(old) if old else -1
            if index < 0:
                index = self.guide_selection.count() - 1
            self.guide_selection.setCurrentIndex(index)

    def _update_guide_buttons(self):
        picking = self.choose_guides.isChecked()
        model = self.guide_source.currentData() == 'model'
        kind, index = self._selected_guide_key()
        self.guide_review.setVisible(picking and kind is not None)
        self.remove_guide.setEnabled(kind is not None)
        self.clear_guides.setEnabled(bool(self.model_guides if model else self.guides or self.guide_chains))
        if model:
            can_extend = kind == 'model' and len(self.model_guides[index]) == 1
        else:
            can_extend = kind == 'sketch' and self.guide_mode.currentData() == 'rails'
        self.grow_guide.setVisible(picking and (model or self.guide_mode.currentData() == 'rails'))
        self.grow_guide.setEnabled(can_extend)

    def _clear_guides(self):
        # The source picker changes which field is reviewed, not which other
        # rails participate in the feature.
        if self.guide_source.currentData() == 'model':
            self._set_model_guides([])
        else:
            self.guides.clear()
            self.guide_chains.clear()
            self._show_guides(self.choose_guides.isChecked())
            self._refresh_preview()

    def _remove_reviewed_guide(self):
        kind, index = self._selected_guide_key()
        if kind == 'model':
            self._set_model_guides(self.model_guides[:index] + self.model_guides[index + 1:])
            return
        if kind == 'sketch':
            self.guides.pop(index)
        elif kind == 'sketch_chain':
            self.guide_chains = self.guide_chains[:index] + self.guide_chains[index + 1:]
        else:
            return
        self._show_guides(True)
        self._refresh_preview()

    def _grow_model_guide(self, index):
        if len(self.model_guides[index]) != 1:
            return
        try:
            reserved = {key for i, group in enumerate(self.model_guide_keys) if i != index for key in group}
            group = grow_model_guide(self.model_guides[index][0], self.source_results,
                                     self.source_graph.body_names, reserved)
            self._set_model_guides([*self.model_guides[:index], group, *self.model_guides[index + 1:]])
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))

    def _grow_guide_chain(self):
        kind, index = self._selected_guide_key()
        if kind == 'model':
            self._grow_model_guide(index)
            return
        if kind != 'sketch' or self.guide_mode.currentData() != 'rails':
            return
        try:
            chain = reviewed_loft_guide_chain(self.guides[index], self.source_results)
            grouped = loft_guide_chain_specs([*self.guide_chains, chain])
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        self.guide_chains = [*self.guide_chains, chain]
        self.guides = [ref for ref in self.guides if ref not in grouped]
        self._show_guides(True)
        self._refresh_preview()

    def _load_model_guide_actors(self):
        self.model_guides_loaded = True
        selected = {key for group in self.model_guide_keys for key in group}
        existing = set(self.model_guide_actors.values())
        sources = {identity for identity, _ in selected}
        if self.model_guide_source is not None:
            sources.add(self.model_guide_source)
        for source in sorted(sources):
            shape = self.source_results[source]
            names = self.source_graph.body_names.get(source, ())
            hidden = {hash(edge.wrapped) for index, body in enumerate(shape.solids())
                      if index < len(names) and names[index] in self.hidden_body_ids for edge in body.edges()}
            count = 0
            for index, edge in enumerate(shape.edges()):
                key = source, index
                if not is_model_guide_edge(edge):
                    continue
                if key not in selected and (source != self.model_guide_source or hash(edge.wrapped) in hidden
                                            or count >= 256):
                    continue
                if source == self.model_guide_source:
                    count += 1
                if key not in existing:
                    actor = self.manager.draw_sketch_edge(edge, '#258399', 3)
                    self.model_guide_actors[actor] = key

    def _show_guides(self, active, *, rebuild_review=True):
        model = self.guide_source.currentData() == 'model'
        if not self.model_guides_loaded and (self.model_guides or active and model):
            self._load_model_guide_actors()
        if rebuild_review:
            self._sync_guide_review(model)
        kind, index = self._selected_guide_key()
        focused = set(self.model_guide_keys[index]) if kind == 'model' else set()
        model_selected = {key for group in self.model_guide_keys for key in group}
        merged = {key for group in self.model_guide_keys if len(group) > 1 for key in group}
        for actor, key in self.model_guide_actors.items():
            color = (.74, .41, .96) if key in merged else ((1., .69, .23) if key in model_selected else (.15, .51, .60))
            actor.GetProperty().SetColor(*color)
            actor.GetProperty().SetLineWidth(5. if active and key in focused else 3.)
            actor.SetVisibility(active and model or key in model_selected)
        if not self.guide_actors and (self.guides or self.guide_chains or active and not model):
            for reference, edge in sweep_curves(self.source_results):
                if not edge.is_closed:
                    actor = self.manager.draw_sketch_edge(edge, '#258399', 3)
                    self.guide_actors[actor] = reference
        grouped = {tuple(part[:2]) for chain in self.guide_chains for part in chain}
        if kind == 'sketch':
            focused = {self.guides[index]}
        elif kind == 'sketch_chain':
            focused = {tuple(part[:2]) for part in self.guide_chains[index]}
        else:
            focused = set()
        for actor, reference in self.guide_actors.items():
            chosen = reference in self.guides or reference in grouped
            color = (.74, .41, .96) if reference in grouped else ((1., .69, .23) if chosen else (.15, .51, .60))
            actor.GetProperty().SetColor(*color)
            actor.GetProperty().SetLineWidth(5. if active and reference in focused else 3.)
            actor.SetVisibility(active and not model or chosen)

    def _section_rims(self, section):
        native = section in self.native_sections
        ready = native and hasattr(self, 'ring_sections')
        named_native = ready and (not self.closed.isChecked()
                                  or self.ring_sections.currentData() in _ELLIPTICAL_BORE_SECTIONS)
        native_conics = ready and not self.closed.isChecked()
        cache_key = section, named_native, native_conics
        if cache_key not in self.section_rim_cache:
            feature_id, _ = section
            source = self.source_results[feature_id]
            face = self._section_face(section)
            if native:
                selection = None
                if named_native:
                    try:
                        selection = self._section_parameters(section)
                    except (ValueError, RuntimeError):
                        pass
                rims = loft_native_rims(face, selection=selection, shape=source,
                                       names=self.graph.body_names.get(feature_id), allow_named_bores=named_native,
                                       allow_conics=native_conics)
            else:
                rims = section_rims(source, face)
            self.section_rim_cache[cache_key] = rims
        return self.section_rim_cache[cache_key]

    def _load_hole_preselection(self, profiles, selected, curves):
        by_sketch = {}
        for ref in selected:
            if ref in curves:
                by_sketch.setdefault(ref[0], []).append(ref)
        hole_curves = set()
        for feature_id, index, face, _ in profiles:
            if feature_id not in by_sketch or not face.inner_wires():
                continue
            section = feature_id, index
            selected_rims = []
            for ref in by_sketch[feature_id]:
                keys = hole_keys_for_curve(curves[ref], self._section_rims(section))
                if keys:
                    hole_curves.add(ref)
                if len(keys) == 1 and keys[0] is not None and keys[0] not in selected_rims:
                    selected_rims.append(keys[0])
            if selected_rims:
                self.preselected_holes[section] = selected_rims
        return hole_curves

    def _seed_hole_matches(self, pair):
        token = frozenset(pair)
        if token in self.applied_hole_preselection:
            return False
        self.applied_hole_preselection.add(token)
        existing = self.hole_matches.get(pair, [])
        if not all(any(key is not None for key, _ in self._section_rims(section)[1:]) for section in pair):
            return False
        selected = [[key for key in self.preselected_holes.get(section, ())
                     if all(match[side] != key for match in existing)] for side, section in enumerate(pair)]
        matches = list(zip(*selected))
        if matches:
            self.hole_matches[pair] = [*existing, *matches]
        pending = [(side, key) for side, keys in enumerate(selected) for key in keys[len(matches):]]
        if pending:
            self.preselected_pending[pair] = pending
        return bool(matches or pending)

    def _load_pending_hole(self):
        pending = self.preselected_pending.get(self._active_pair(), ())
        self.pending_hole = pending[0] if self.match_holes.isChecked() and pending else None

    def _active_pair(self):
        index = self.match_interval.currentIndex()
        return self.section_pairs[index] if 0 <= index < len(self.section_pairs) else None

    def _current_hole_pairs(self, *, closed_multi):
        pairs=list(zip(self.sections,self.sections[1:]))
        if closed_multi and len(self.sections)>=3:
            pairs.append((self.sections[-1],self.sections[0]))
        return pairs

    def _sync_section_pairs(self):
        pairs = self._current_hole_pairs(closed_multi=self.closed.isChecked()
                                         and self.ring_sections.currentData() in _CLOSED_BORE_SECTIONS)
        self.match_holes.setEnabled(any(
            all(any(key is not None for key, _ in self._section_rims(section)[1:]) for section in pair)
            for pair in pairs))
        if not self.match_holes.isEnabled():
            was_active = self.match_holes.isChecked()
            with QtCore.QSignalBlocker(self.match_holes):
                self.match_holes.setChecked(False)
            self.match_panel.hide()
            self.pending_hole = None
            if was_active:
                self._clear_hole_actors()
        if pairs == self.section_pairs:
            return 0
        current = self._active_pair()
        if current is not None and current not in pairs:
            current = current[::-1]
        old_matches = self.hole_matches
        old_pending = self.preselected_pending
        self.hole_matches = {}
        self.preselected_pending = {}
        for pair in pairs:
            if pair in old_matches:
                self.hole_matches[pair] = old_matches[pair]
            elif pair[::-1] in old_matches:
                self.hole_matches[pair] = [(right, left) for left, right in old_matches[pair[::-1]]]
            if pair in old_pending:
                self.preselected_pending[pair] = old_pending[pair]
            elif pair[::-1] in old_pending:
                self.preselected_pending[pair] = [(1 - side, key) for side, key in old_pending[pair[::-1]]]
        # Toggling to an open or unperforated variant can temporarily hide
        # only the final pair. Preserve that reviewed seam when the section
        # order did not change; a reordered or deleted station is different.
        adjacent = self._current_hole_pairs(closed_multi=False)
        closed_pairs = self._current_hole_pairs(closed_multi=True)
        if (len(closed_pairs) > len(adjacent) and pairs == adjacent and self.section_pairs == closed_pairs
                and closed_pairs[-1] in old_matches):
            self.hole_matches[closed_pairs[-1]] = old_matches[closed_pairs[-1]]
        dropped = sum(map(len, old_matches.values())) - sum(map(len, self.hole_matches.values()))
        self.section_pairs = pairs
        seeded = [pair for pair in pairs if self.preselected_holes and self._seed_hole_matches(pair)]
        if seeded and not self.match_holes.isChecked():
            if self.choose_guides.isChecked():
                with QtCore.QSignalBlocker(self.choose_guides):
                    self.choose_guides.setChecked(False)
                self._show_guides(False)
            self.support_side = None
            self._clear_rim_highlight()
            with QtCore.QSignalBlocker(self.match_holes):
                self.match_holes.setChecked(True)
            self.match_panel.show()
            current = seeded[0]
        with QtCore.QSignalBlocker(self.match_interval):
            self.match_interval.clear()
            for level, (left, right) in enumerate(pairs, 1):
                destination=1 if level==len(self.sections) else level+1
                self.match_interval.addItem(f'{level} → {destination} · {self.labels[left]} → {self.labels[right]}')
            if current in pairs:
                self.match_interval.setCurrentIndex(pairs.index(current))
        self._load_pending_hole()
        self._show_hole_matches()
        return dropped

    def _clear_hole_actors(self):
        for actor in self.hole_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.hole_actors.clear()

    def _supported_hole_matches(self, pair):
        rows = self.hole_matches.get(pair, ())
        if not rows or pair is None:
            return []
        keys = [{key for key, _ in self._section_rims(section)[1:] if key is not None}
                for section in pair]
        return [row for row in rows if row[0] in keys[0] and row[1] in keys[1]]

    def _show_hole_matches(self):
        self._clear_hole_actors()
        self.match_list.clear()
        pair = self._active_pair()
        if pair is None or not self.match_holes.isChecked():
            return
        matches = self._supported_hole_matches(pair)
        labels = []
        for side, section in enumerate(pair):
            labels.append({})
            for number, (key, face) in enumerate(self._section_rims(section)[1:], 1):
                if key is None:
                    continue
                labels[side][key] = f'Hole {number}'
                for edge in face.outer_wire().edges():
                    actor = self.manager.draw_sketch_edge(edge, '#5dc5fa', 5)
                    self.hole_actors[actor] = side, key
        for left, right in matches:
            self.match_list.addItem(f'{labels[0][left]} → {labels[1][right]}')
        self._highlight_match(-1)

    def _highlight_match(self, row):
        self.remove_match.setEnabled(row >= 0)
        matches = self._supported_hole_matches(self._active_pair())
        selected = matches[row] if 0 <= row < len(matches) else None
        for actor, (side, key) in self.hole_actors.items():
            if (side, key) == self.pending_hole or (selected is not None and key == selected[side]):
                color = (1., .8, .28)
            elif any(match[side] == key for match in matches):
                color = (.11, .66, .54)
            else:
                color = (.36, .77, .98)
            actor.GetProperty().SetColor(*color)
        if row >= 0:
            self.manager.plotter.render()

    def _toggle_hole_matching(self, active):
        if active:
            self._clear_point_pick()
            self.choose_guides.setChecked(False)
            self.support_side = None
            self._clear_rim_highlight()
        self.match_panel.setVisible(active)
        self._change_match_interval()

    def _change_match_interval(self, _index=None):
        self._load_pending_hole()
        self._show_hole_matches()
        self._refresh_preview()

    def _pick_hole(self):
        pair = self._active_pair()
        if pair is None:
            return
        side = 0 if self.pending_hole is None else 1 - self.pending_hole[0]
        actors = [actor for actor, selection in self.hole_actors.items() if selection[0] == side]
        picker = self.manager._pick_actor(actors, tolerance=.012)
        if picker is None:
            return
        _, key = self.hole_actors[picker.GetActor()]
        matches = self._supported_hole_matches(pair)
        if any(match[side] == key for match in matches):
            self.message.setText('This hole is already matched. Remove its match to choose another.')
            return
        if self.pending_hole is None:
            self.pending_hole = side, key
        else:
            pending_side, pending_key = self.pending_hole
            match = (pending_key, key) if pending_side == 0 else (key, pending_key)
            self.hole_matches.setdefault(pair, []).append(match)
            pending = self.preselected_pending.get(pair)
            if pending and pending[0] == self.pending_hole:
                pending.pop(0)
            self._load_pending_hole()
        self._show_hole_matches()
        self._refresh_preview()

    def _remove_match(self):
        pair = self._active_pair()
        row = self.match_list.currentRow()
        if pair is None or row < 0:
            return
        visible = self._supported_hole_matches(pair)
        if row >= len(visible):
            return
        matches = self.hole_matches[pair]
        matches.remove(visible[row])
        if not matches:
            del self.hole_matches[pair]
        self._load_pending_hole()
        self._show_hole_matches()
        self._refresh_preview()

    def _rim_setting_key(self, side):
        return side, self.end_sections.get(side), self.rim_choices[side].currentData()

    def _matching_preselected_supports(self, key):
        if key not in self.preselected_support_matches:
            side, _, rim_key = key
            rim = self.end_rims[side].get(rim_key)
            self.preselected_support_matches[key] = [
                reference for face, reference in self.preselected_supports
                if rim is not None and support_meets_section(rim[1], face)
            ]
        return self.preselected_support_matches[key]

    def _show_rim_settings(self, side):
        key = self._rim_setting_key(side)
        selected = key[2] is not None
        mode = self.end_modes[side]
        value = self.rim_modes.get(key)
        with QtCore.QSignalBlocker(mode):
            mode.setCurrentIndex(0 if value is None else mode.findData(value))
        mode.setEnabled(selected)
        pick = self.support_buttons[side]
        pick.setEnabled(selected and value is not None)
        pick.setText('Change Face' if value is not None and key in self.support_faces else 'Pick Face')
        self.clear_support_buttons[side].setEnabled(selected and value is not None and key in self.support_faces)

    def _sync_rims(self):
        for side, level in (('start', 0), ('end', -1)):
            section = self.sections[level] if len(self.sections) >= 2 else None
            if side in self.end_sections and self.end_sections[side] == section:
                continue
            self.end_sections[side] = section
            self._clear_rim_highlight()
            if self.support_side == side:
                self.support_side = None
            self.end_rims[side] = {}
            choice = self.rim_choices[side]
            with QtCore.QSignalBlocker(choice):
                choice.clear()
                if section is not None:
                    for number, (key, face) in enumerate(self._section_rims(section)):
                        label = 'Outer contour' if number == 0 else f'Hole {number}'
                        choice.addItem(label, key)
                        if key is None:
                            item = choice.model().item(choice.count() - 1)
                            item.setEnabled(False)
                            item.setToolTip('This hole has an ambiguous sketch reference.')
                        else:
                            self.end_rims[side][key] = label, face
            choice.setEnabled(section is not None)
            self._show_rim_settings(side)

    def _clear_rim_highlight(self):
        for actor in self.rim_highlight:
            self.manager.plotter.remove_actor(actor, render=False)
        self.rim_highlight.clear()

    def _highlight_rim(self, side):
        self._clear_rim_highlight()
        rim = self.end_rims[side].get(self.rim_choices[side].currentData())
        if rim is not None:
            for edge in rim[1].outer_wire().edges():
                actor = self.manager.draw_sketch_edge(edge, '#f5ce58', 4, pickable=False)
                self.rim_highlight.append(actor)

    def _change_rim(self, side):
        self.support_side = None
        self._show_rim_settings(side)
        self._highlight_rim(side)
        self._refresh_preview()

    def _change_end(self, side):
        mode = self.end_modes[side].currentData()
        key = self._rim_setting_key(side)
        if key[2] is None:
            return
        if mode is None:
            self.rim_modes.pop(key, None)
        else:
            self.rim_modes[key] = mode
            if key not in self.support_faces:
                matches = self._matching_preselected_supports(key)
                if len(matches) == 1:
                    self.support_faces[key] = matches[0]
        if mode is None and self.support_side == side:
            self.support_side = None
        self._show_rim_settings(side)
        self._refresh_preview()

    def choose_support(self, side):
        self._clear_point_pick()
        self.match_holes.setChecked(False)
        self.choose_guides.setChecked(False)
        key = self._rim_setting_key(side)
        matches = self._matching_preselected_supports(key)
        if len(matches) == 1 and matches[0] != self.support_faces.get(key):
            self._apply_support(side, matches[0])
            return
        self.support_side = side
        self.ok.setEnabled(False)
        self._highlight_rim(side)
        self.message.setText(f'Click a support face for {self.rim_choices[side].currentText().lower()} '
                             f'on the {"first" if side == "start" else "last"} section.')
        self.manager.plotter.render()

    def _clear_support(self, side):
        self.support_faces.pop(self._rim_setting_key(side), None)
        if self.support_side == side:
            self.support_side = None
        self._clear_rim_highlight()
        self._show_rim_settings(side)
        self._refresh_preview()

    def _apply_support(self, side, reference):
        self.support_faces[self._rim_setting_key(side)] = reference
        self.support_side = None
        self._clear_rim_highlight()
        self._show_rim_settings(side)
        self._refresh_preview()

    def _clear_sections(self):
        if not self.sections:
            return
        if self.adding_profile:
            with QtCore.QSignalBlocker(self.add_profile_button):
                self.add_profile_button.setChecked(False)
            self.adding_profile = False
        for selection in self.sections:
            self.profile_actors[selection].GetProperty().SetColor(.20, .60, .86)
        self.sections.clear()
        self.corner_refs.clear()
        self.support_faces.clear()
        self.rim_modes.clear()
        self._refresh_face_visibility()
        self.order.clear()
        self._sync_corner_picker()
        self._refresh_preview()

    def remove_section(self, row):
        if not 0 <= row < len(self.sections):
            return
        selection = self.sections.pop(row)
        self.profile_actors[selection].GetProperty().SetColor(.20, .60, .86)
        self.profile_actors[selection].SetVisibility((selection in self.native_sections) == self.face_sections_active)
        self.order.takeItem(row)
        self.order.setCurrentRow(min(row, len(self.sections) - 1))
        self._refresh_preview()

    def move_section(self, step):
        row = self.order.currentRow()
        target = row + step
        if not 0 <= row < len(self.sections) or not 0 <= target < len(self.sections):
            return
        self.sections.insert(target, self.sections.pop(row))
        self.order.insertItem(target, self.order.takeItem(row))
        self.order.setCurrentRow(target)
        self._refresh_preview()

    def _rebuild_preview(self, params):
        if self.edited_feature is None:
            if self.base_id:
                params['base_id'] = self.base_id
            feature = Feature.create('Loft', 'loft', params)
        else:
            saved = {key: value for key, value in self.edited_feature.parameters.items()
                     if key not in ('sections', 'guides', 'guide_mode', 'operation', 'hole_matches', 'ends',
                                    'rim_ends', 'closed', 'loft_tangent_edges', 'loft_point_tips',
                                    'loft_takeoff', 'loft_tangency_weights', 'loft_body_scope', 'loft_guide_chains',
                                    'loft_corner_refs', COMPONENT_LOFT_TARGET, MODEL_GUIDES, RECTANGULAR_RING, ROTATING_ELLIPSE_RING,
                                    CLOSED_POLYGON_RING, CLOSED_POLYGON_BORE, CLOSED_POLYGON_CORNERS,
                                    CLOSED_POLYGON_RESAMPLE, CLOSED_POLYGON_MULTI_BORE, ELLIPTICAL_POLYGON_RING,
                                    AXIAL_POINT_TIPS, VARIABLE_AXIAL_TIPS, OFFSET_AXIAL_CENTERS, ROTATED_AXIAL_SECTIONS, POLYGON_POINT_TIPS, ELLIPTICAL_DIRECTION, ELLIPTICAL_DIRECTION_BORE, RECTANGLE_DIRECTION, POLYGON_DIRECTION, POLYGON_WALL_ENDS)}
            feature = replace(self.edited_feature, parameters={**saved, **params})
        prefix = [*self.source_features, feature]
        preview = FeatureGraph(prefix, self.graph.parameters, previous=self.source_graph)
        if (scope := params.get('loft_body_scope')) is not None and scope['mode'] == 'auto':
            ids = list(preview.reviewed_touched.get(feature.id, ()))
            if set(ids) != set(scope['bodies']):
                params['loft_body_scope'] = {'mode': 'auto', 'bodies': ids}
                feature = replace(feature, parameters={**feature.parameters, 'loft_body_scope': params['loft_body_scope']})
                preview = FeatureGraph([*self.source_features, feature], self.graph.parameters,
                                       previous=self.source_graph)
        if feature.id in preview.blocked:
            raise ValueError(preview.blocked[feature.id])
        shape = preview.results[feature.id]
        creates = self.operation.currentData() == 'new_component'
        if self.edited_feature is None and (creates or self.component_occurrence is not None and COMPONENT_LOFT_TARGET not in params):
            candidate = install_component_result(self.graph, feature, occurrence=self.component_occurrence,
                                                 create_name=self.component_name.text() if creates else None)
        elif not self.following_features:
            candidate = self.graph if feature == self.edited_feature else preview
        else:
            try:
                candidate = FeatureGraph([*self.source_features, feature, *self.following_features],
                                         self.graph.parameters, previous=preview)
            except RebuildError as exc:
                if not any(item.id == exc.feature_id for item in self.following_features):
                    raise
                return shape, preview, feature.id, None, str(exc)
        return shape, preview, feature.id, candidate, None

    def _elliptical_polygon_parameters(self):
        plane = self.ellipse_datum.currentData()
        if not plane:
            raise ValueError(self.translate('Select an earlier construction plane'))
        from UI.model.expressions import model_expression

        result = {'plane': plane}
        section_mode = self.ring_sections.currentData()
        if section_mode in _ELLIPTICAL_BORE_SECTIONS:
            result['moving_bores'] = True
        if (mode := _ELLIPTICAL_SECTIONS[section_mode]) is not None:
            result['correspondence'] = mode
        for key, field in self.ellipse_radius_inputs.items():
            text = field.lineEdit().text()
            expr = field._expression(text)
            if not field.hasAcceptableInput():
                raise ValueError(self.translate('Enter two positive centerline radius lengths.'))
            result[key] = expr if model_expression(expr) or field.stored_expression() == expr else field._evaluate(expr)
        return result

    def _refresh_preview(self):
        dropped = self._sync_section_pairs()
        self._sync_rims()
        self.clear_sections.setEnabled(bool(self.sections))
        self._remove_preview()
        self.preview_analysis.setVisible(self.show_preview.isChecked())
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        selected_operation = self.operation.currentData()
        picking = self.choose_guides.isChecked()
        model = self.guide_source.currentData() == 'model'
        self.guide_source.setVisible(picking)
        self._update_guide_buttons()
        self.settings_form.setRowVisible(self.ring_sections, self.closed.isChecked())
        ellipse = self.closed.isChecked() and self.ring_sections.currentData() in _ELLIPTICAL_SECTIONS
        self.settings_form.setRowVisible(self.ellipse_datum, ellipse)
        for radius in self.ellipse_radius_inputs.values():
            self.settings_form.setRowVisible(radius, ellipse)

        self.settings_form.setRowVisible(self.scope_mode, selected_operation in BOOL_OPERATIONS and not self.component_boolean)
        self.settings_form.setRowVisible(self.component_target,selected_operation in BOOL_OPERATIONS and self.component_boolean)
        self.settings_form.setRowVisible(self.component_name, selected_operation == 'new_component')
        pick_hint = ('Click a connected centerline chain.' if self.guide_mode.currentData() == 'centerline'
                     else 'Click open curves that meet each section boundary.')
        if model:
            pick_hint = ('Click one open model edge for the centerline.' if self.guide_mode.currentData() == 'centerline'
                         else 'Click model edges crossing every section rim. Click again to remove a guide.')
        hint = (self.translate(pick_hint) if picking
                else 'Click at least two closed profiles in the scene.')
        point_tips = self._tip_parameters()
        takeoff, weights = self._direction_parameters()
        needed = 1 if point_tips else 2
        if len(self.sections) < needed:
            self.message.setText('Click a closed profile to attach to the chosen point.' if point_tips else hint)
        else:
            try:
                sections = [self._section_parameters(section) for section in self.sections]
                params = {'sections': sections, 'operation': 'new_body' if selected_operation == 'new_component'
                          else selected_operation, 'guide_mode': self.guide_mode.currentData()}
                scope=None
                owned=self.component_boolean and params['operation'] in BOOL_OPERATIONS
                if owned:
                    record=self.component_target.currentData()
                    if not record:
                        raise ValueError('Select a reviewed component body')
                    params[COMPONENT_LOFT_TARGET]=record
                elif (scope := self._scope_selection(params['operation'])) is not None:
                    params['loft_body_scope'] = scope
                if self.closed.isChecked():
                    params['closed'] = True
                    if self.ring_sections.currentData() in _ELLIPTICAL_SECTIONS:
                        params[ELLIPTICAL_POLYGON_RING] = self._elliptical_polygon_parameters()
                    elif self.ring_sections.currentData() == 'rectangle':
                        params[RECTANGULAR_RING] = True
                    elif self.ring_sections.currentData() == 'rotating_ellipse':
                        params[ROTATING_ELLIPSE_RING] = True
                    elif self.ring_sections.currentData() in ('polygon','polygon_bore','polygon_corners','polygon_resample','polygon_multi_bore'):
                        params[CLOSED_POLYGON_RING] = True
                        if self.ring_sections.currentData() in ('polygon_bore','polygon_multi_bore'):
                            params[CLOSED_POLYGON_BORE] = True
                            if self.ring_sections.currentData() == 'polygon_multi_bore':
                                params[CLOSED_POLYGON_MULTI_BORE] = True
                        elif self.ring_sections.currentData() in _NAMED_CORNER_RINGS:
                            params[CLOSED_POLYGON_CORNERS] = True
                            if self.ring_sections.currentData() == 'polygon_resample':
                                params[CLOSED_POLYGON_RESAMPLE] = True
                if point_tips:
                    params['loft_point_tips'] = point_tips
                    if any(item['mode'] == 'point_tangent' for item in point_tips.values()):
                        first_wire = self._section_face(self.sections[0]).outer_wire().edges()
                        elliptical = len(first_wire) == 1 and first_wire[0].geom_type == cad.GeomType.ELLIPSE
                        if self.polygon_point.isChecked():
                            params[POLYGON_POINT_TIPS] = True
                        elif self.variable_axial.isChecked():
                            params[VARIABLE_AXIAL_TIPS] = True
                            if self.offset_axial.isChecked():
                                params[OFFSET_AXIAL_CENTERS] = True
                            if self.rotated_axial.isChecked():
                                params[ROTATED_AXIAL_SECTIONS] = True
                        elif (len(sections) > 1 or len(point_tips) > 1 or elliptical
                                or self.edited_feature is not None
                                and self.edited_feature.parameters.get(AXIAL_POINT_TIPS, False)):
                            params[AXIAL_POINT_TIPS] = True
                polygon_supports = self._polygon_wall_parameters()
                if polygon_supports:
                    params[POLYGON_WALL_ENDS] = polygon_supports
                if self.polygon_direction.isChecked() and (takeoff or polygon_supports):
                    params[POLYGON_DIRECTION] = True
                if takeoff:
                    params['loft_takeoff'] = takeoff
                    boundary = self._section_face(self.sections[0]).outer_wire().edges()
                    if (not self.polygon_direction.isChecked() and not self.ellipse_end_conditions.isChecked()
                            and len(boundary) == 4 and all(edge.geom_type == cad.GeomType.LINE for edge in boundary)):
                        params[RECTANGLE_DIRECTION] = True
                if weights:
                    params['loft_tangency_weights'] = weights
                if (edges := self.tangent_edges.currentData()) is not None:
                    params['loft_tangent_edges'] = edges
                if self.guides:
                    params['guides'] = [list(ref) for ref in self.guides]
                elif params['guide_mode'] == 'centerline' and not self.model_guides:
                    raise ValueError('Select a connected centerline chain.')
                if self.model_guides:
                    params[MODEL_GUIDES] = self.model_guides
                if self.guide_chains:
                    params['loft_guide_chains'] = self.guide_chains
                if self.match_corners.isChecked():
                    if any(section not in self.corner_refs for section in self.sections):
                        raise ValueError('Select a matching corner in each section.')
                    params['loft_corner_refs'] = [self.corner_refs[section] for section in self.sections]
                matches = [[level, left, right] for level, pair in enumerate(self.section_pairs)
                           for left, right in self._supported_hole_matches(pair)]
                if matches:
                    params['hole_matches'] = matches
                for key, mode in self.rim_modes.items():
                    side, section, rim = key
                    if self.end_sections[side] != section:
                        continue
                    if key not in self.support_faces:
                        label = self.end_rims[side][rim][0].lower()
                        name = 'first' if side == 'start' else 'last'
                        if len(self._matching_preselected_supports(key)) > 1:
                            raise ValueError(f'Several selected faces match {label} on the {name} section. Pick a support face.')
                        raise ValueError(f'Pick a support face for {label} on the {name} section.')
                    params.setdefault('rim_ends', {}).setdefault(side, {})[rim] = {
                        'mode': mode, 'face': self.support_faces[key]}
                if self.ellipse_end_conditions.isChecked() and (takeoff or params.get('rim_ends')):
                    params[ELLIPTICAL_DIRECTION] = True
                    if self.ellipse_bore.isChecked() and takeoff:
                        params[ELLIPTICAL_DIRECTION_BORE] = True
                shape, prefix, feature_id, candidate, rebuild_error = self._rebuild_preview(params)
                if self.show_preview.isChecked():
                    preview = shape.solids()[-1] if params['operation'] == 'new_body' else shape
                    if scope is not None or owned:
                        preview = self._scope_preview(prefix, shape, feature_id)
                    if preview is not None:
                        mesh = b123d_to_pro_mesh(preview)
                        self.preview = self.manager.plotter.add_mesh(
                            mesh, color='#1ca989', opacity=.42,
                            pickable=False, reset_camera=False, render=False)
                        self.preview_analysis.bind(self.preview, mesh, preview)
                if rebuild_error is not None:
                    self.message.setText(f'A later feature could not rebuild. {rebuild_error}')
                else:
                    self.candidate, self.result_shape = candidate, shape
                    self.ok.setEnabled(self.support_side is None and self.pending_hole is None and self.tip_pick_side is None)
                if rebuild_error is None and self.choose_guides.isChecked():
                    self.message.setText(f'{len(self.guides) + len(self.guide_chains)} guides selected. {hint}')
                elif rebuild_error is None:
                    self.message.setText('Closed Loft connects the last section back to the first.'
                                         if self.closed.isChecked() else 'Loft follows the section order shown above.')
                if scope is not None and rebuild_error is None:
                    self.message.setText(self.message.text() + self.translate(' Affected bodies: {count}.')
                                         .format(count=len(params['loft_body_scope']['bodies'])))
            except (ValueError, RuntimeError) as exc:
                self._restore_base_visibility()
                self.message.setText(self.translate(str(exc)))
        if self.match_holes.isChecked() and (pair := self._active_pair()) is not None:
            side = 0 if self.pending_hole is None else 1 - self.pending_hole[0]
            section = self.match_interval.currentIndex() + side + 1
            instruction = (f'Click a hole contour in section {section}.'
                           if any(key is not None for key, _ in self._section_rims(pair[side])[1:])
                           else f'Section {section} has no unambiguous hole contours.')
            self.message.setText(f'{instruction}\n{self.message.text()}')
        if dropped:
            self.message.setText(f'Removed {dropped} hole match(es) between sections that are no longer adjacent.\n'
                                 f'{self.message.text()}')
        self._sync_markers()
        if self.tip_pick_side is not None:
            self.message.setText(self.translate('Click one of the marked named points.'))
        elif self.adding_profile:
            self.message.setText(self.translate('Click a section to insert after the selected profile.'))
        self.preview_analysis.refresh(render=False)
        self.manager.plotter.render()
