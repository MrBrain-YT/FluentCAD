"""Pick faces and splitting tools without modifying the current document."""
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets
from vtkmodules.vtkRenderingCore import vtkCamera

from UI.main.timeline_preview import TimelinePreview
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.boundary_fill_tool_options import BOUNDARY_TOOL_OPTIONS, MAX_OFFSET, tool_identity
from UI.model.expressions import evaluate_expression
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.edge_selection import face_edge_indices, nearest_screen_edge
from UI.model.component_extrude_scope import _members
from UI.model.component_split_face_scope import (
    COMPONENT_SPLIT_FACE, certify_component_split_face, component_face_owner,
    pack_component_split_face, review_component_split_face,
)
from UI.model.feature_graph import Feature, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.operation_geometry import extrusion_target, resolve_operation_geometry
from UI.model.round_surface_support import ANALYTIC_CLOSEST, ROUND_SUPPORT_TYPES
from UI.model.split_face import (
    apply_face_patches, prepare_face_patches, split_face_selections, split_face_tools, splitting_sketch,
)
from UI.model.document_units import LENGTH_UNITS
from UI.model.split_face_review import patch_reviews, same_patch_locus, same_seam_locus
from UI.model.split_face_groups import MAX_GROUPS, SPLIT_FACE_GROUPS, group_options, review_split_face_groups
from UI.model.split_face_native_edge import NATIVE_EDGE_KINDS
from UI.model.split_body_surface import split_tool_geometry
from UI.model.split_face_analytic_rays import AXIAL_SPLIT_TARGETS
from UI.model.cone_line_projection import CONE_VECTOR_SPLIT
from UI.model.generated_split_projection import GENERATED_VECTOR_SPLIT,GENERATED_CLOSEST_SPLIT
from UI.model.spline_iso_vector import (
    CONIC_SPLINE_SPLIT, CURVES_SPLINE_OPENINGS_SPLIT, RATIONAL_SPLINE_SPLIT, SPLINE_ISO_SPLIT, WEIGHTED_SPLINE_SPLIT,
    spline_iso_target, weighted_spline_target,
)
from UI.model.sketch_spline_meridian_closest import PARALLEL_SPLINE_MODES_BY_KIND
from UI.model.split_face_spherical_conic_trim import TRIMMED_CONIC_SPHERE_SPLIT
from UI.model.split_face_complete_surface import COMPLETE_SURFACE_SPLIT, COMPLETE_SURFACE_TOOLS
from UI.model.split_face_round_curves import (
    CENTRAL_CONIC_SPHERE_SPLIT, CLOSEST_ROUND_CURVES_SPLIT, EQUATORIAL_SPLINE_SPLIT,
    MERIDIAN_SPLINE_SPLIT, ROUND_CURVE_TARGETS,
)
from UI.model.split_face_projected_edges import (
    CLIP_AXIAL_SPLIT, CLIP_PLANAR_SPLIT, EXACT_SPLIT_PROJECTION, EXTENDED_ROUND_SPLIT, NATIVE_SPLIT_EDGE,
    PLANAR_NATIVE_CONIC_SPLIT, uses_extended_round_projection,
)
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody
from UI.model.transforms import body_index_for_face


def _curve_mesh(edges):
    points, cells = [], []
    for edge in edges:
        count = 2 if edge.geom_type == cad.GeomType.LINE else 97
        start = len(points)
        points.extend(tuple(edge.position_at(t)) for t in np.linspace(0., 1., count))
        cells.extend([count, *range(start, start + count)])
    mesh = pv.PolyData(np.asarray(points))
    mesh.lines = np.asarray(cells, dtype=np.int64)
    return mesh


class SplitFaceDialog(QtWidgets.QDialog):
    kind = 'split_face'

    def __init__(self, manager, parent=None, *, feature_id=None, translate=None):
        super().__init__(parent)
        self.setWindowTitle('Edit Split Face' if feature_id is not None else 'Split Face')
        self.text = translate or str
        self.manager = manager
        self.current_part = manager.current_part
        self.graph = manager.parametric_graph
        self.feature_id = feature_id
        self.candidate = None
        self.history_preview = None
        self.saved_camera = None
        self.features = self.graph.features if self.graph is not None else ()
        self.source_features = self.features
        self.source_id = self.graph.latest_solid_id if self.graph is not None else None
        self.source = self.current_part
        saved = self._read_feature() if feature_id is not None else None
        self.groups = list((saved or {}).get(SPLIT_FACE_GROUPS, ()))
        self.editing_group = None
        self.work_valid = False
        self.names = self.graph.body_names.get(self.source_id, ()) if self.graph is not None else ()
        self.results = {feature.id: self.graph.results[feature.id] for feature in self.source_features
                        if feature.id in self.graph.results}
        self.opening_occurrence = getattr(manager, 'active_component_occurrence', None)
        scope = saved.get(COMPONENT_SPLIT_FACE) if saved is not None else None
        self.component_occurrence = (self.opening_occurrence if saved is None else scope['occurrence'] if scope else None)
        if self.opening_occurrence is not None and self.opening_occurrence != self.component_occurrence:
            raise ValueError('Activate the original component or Root to edit this Split Face.')
        self.component_prefix = None
        self.component_owner = None
        self.owned_indices = None
        if self.component_occurrence is not None:
            from types import SimpleNamespace
            self.component_prefix = SimpleNamespace(
                features=self.source_features, results=self.results,
                feature_step={step.id: step for step in self.source_features}.get)
            self.component_owner, members = _members(
                self.component_prefix, self.component_occurrence, self.names, self.source)
            self.owned_indices = frozenset(i for i, _ in members)
            if not self.owned_indices:
                raise ValueError('Component Split Face requires a body owned by this occurrence.')
        self.face_indices = (set() if self.groups else set(manager.selected_face_ids) if saved is None else {
            resolve_operation_geometry(selection, self.source, self.source_id, self.names)[0]
            for selection in split_face_selections(saved)})
        if saved is None and self.owned_indices is not None:
            self.face_indices = {index for index in self.face_indices if self._owned_scene_face(index)}
        self.selected_tools = list(split_face_tools(saved)) if saved is not None and not self.groups else []
        self.pick_mode = None
        self.variables = self.graph.values_for(feature_id) if self.graph else {}
        self.result_shape = None
        self.tool_actors = {}
        self.highlights = []
        self.controls = {}
        self.sketches = self._find_sketches()
        self.tool_options = {
            'sketch': [(name, {'kind': 'sketch', 'feature_id': feature_id})
                       for feature_id, (name, _) in self.sketches.items()],
            'plane': self._available_planes(),
            'surface': [(feature.name, {'kind': 'surface', 'feature_id': feature.id})
                        for feature in self.source_features
                        if self.component_occurrence is None
                        and isinstance(self.results.get(feature.id), (SurfaceBody, SewnSurfaceBody))],
        }

        self.face_button = QtWidgets.QPushButton()
        self.face_button.clicked.connect(lambda: self.pick('face'))
        self.tool_kind = QtWidgets.QComboBox()
        if self.sketches:
            self.tool_kind.addItem(self.text('Sketch'),'sketch')
        self.tool_kind.addItem(self.text('Plane'),'plane')
        if (len(self.source.solids()) if self.owned_indices is None else len(self.owned_indices)) > 1:
            self.tool_kind.addItem(self.text('Face'),'face')
            self.tool_kind.addItem(self.text('Solid edge'),NATIVE_SPLIT_EDGE)
        if self.tool_options['surface']:
            self.tool_kind.addItem(self.text('Surface'),'surface')
        self.complete_sections = QtWidgets.QCheckBox(self.text('Verify every surface cut'))
        self.complete_sections.setObjectName('splitFaceCompleteSections')
        self.complete_sections.setToolTip(self.text(
            'Require every selected surface, face or plane to create its own complete dividing cut.'))
        self.complete_sections.setChecked((saved or {}).get(COMPLETE_SURFACE_SPLIT) is True)
        self.projection = QtWidgets.QComboBox()
        for title, key in (('Sketch Normal', 'sketch_normal'), ('Closest Point', 'closest'), ('Along Vector', 'vector')):
            self.projection.addItem(self.text(title),key)
        self.projection.setCurrentIndex(max(0, self.projection.findData((saved or {}).get('split_projection', 'sketch_normal'))))
        self.exact_projected = QtWidgets.QCheckBox(self.text('Split with projected edges'))
        self.exact_projected.setChecked(bool((saved or {}).get(EXACT_SPLIT_PROJECTION)))
        self.exact_projected.setToolTip(self.text(
            'Keep the entire curves on the selected face. Along Vector uses the first forward hit.'))
        self.planar_conics = QtWidgets.QCheckBox(self.text('Keep exact circles and ellipses'))
        self.planar_conics.setObjectName('splitFacePlanarNativeConics')
        self.planar_conics.setToolTip(self.text(
            'Keep native circular and elliptic edges when projecting along a vector onto a flat face.'))
        self.planar_conics.setChecked((saved or {}).get(PLANAR_NATIVE_CONIC_SPLIT) is True)
        self.clip_planar = QtWidgets.QCheckBox(self.text('Clip curves to face boundaries'))
        self.clip_planar.setChecked(bool((saved or {}).get(CLIP_PLANAR_SPLIT) or (saved or {}).get(CLIP_AXIAL_SPLIT)))
        self.clip_planar.setToolTip(self.text('Clip at planar boundaries or at the radial sides of an axial circular cut.'))
        self.reverse_vector = QtWidgets.QCheckBox(self.text('Reverse projection vector'))
        self.reverse_vector.setChecked(bool((saved or {}).get('split_reverse_vector')))
        self.cone_lines = QtWidgets.QCheckBox(self.text('Exact cone line projection'))
        self.cone_lines.setToolTip(self.text('Project a straight source in the chosen direction onto one exact cone section.'))
        self.cone_lines.setChecked(bool((saved or {}).get(CONE_VECTOR_SPLIT)))
        self.closest_round_curves=QtWidgets.QCheckBox(self.text('Extended closest round curves'))
        self.closest_round_curves.setToolTip(self.text('Project native conics or transverse splines onto supported finite round faces; only dividing seams are accepted.'))
        self.closest_round_curves.setChecked(bool((saved or {}).get(CLOSEST_ROUND_CURVES_SPLIT)))
        self.round_spline_mode = QtWidgets.QComboBox()
        self.round_spline_mode.setObjectName('splitFaceRoundSplineMode')
        for label, mode in (('None', 'none'), ('Meridian spline cuts', 'meridian'),
                            ('Equatorial spline cuts', 'equatorial'),
                            ('Central conic on sphere', 'central_conic'),
                            ('Central conic clipped to sphere boundary', 'trimmed_conic')):
            self.round_spline_mode.addItem(self.text(label), mode)
        self.round_spline_mode.setToolTip(self.text(
            'Select a supported exact spline cut or a conic in a plane through the sphere center. '
            'The projected edge must divide the selected face.'))
        self._set_round_spline_mode(group_options(saved or {}))
        self.rational_spline_vector = QtWidgets.QCheckBox(self.text('Exact rational spline cuts'))
        self.rational_spline_vector.setObjectName('splitFaceRationalSplineVector')
        self.rational_spline_vector.setToolTip(self.text(
            'Project weighted source splines along the vector onto a compatible spline face, without fitting.'))
        self.rational_spline_vector.setChecked(any(key in (saved or {}) for key in (RATIONAL_SPLINE_SPLIT, WEIGHTED_SPLINE_SPLIT, CURVES_SPLINE_OPENINGS_SPLIT)))
        self.conic_spline_vector = QtWidgets.QCheckBox(self.text('Exact circle and ellipse cuts'))
        self.conic_spline_vector.setObjectName('splitFaceConicSplineVector')
        self.conic_spline_vector.setToolTip(self.text(
            'Project complete or trimmed circles and ellipses along a vector onto compatible spline faces.'))
        self.conic_spline_vector.setChecked(CONIC_SPLINE_SPLIT in (saved or {}))
        self.vector = QtWidgets.QComboBox()
        for axis in 'XYZ':
            self.vector.addItem(axis, {'kind': 'world', 'axis': axis})
        for feature in self.source_features:
            if isinstance(self.results.get(feature.id), cad.Axis) and self._allows_feature(feature, 'datum'):
                self.vector.addItem(feature.name, {'kind': 'datum', 'feature_id': feature.id})
        selected_axis = (saved or {}).get('split_axis')
        if self.component_occurrence is None and self.feature_id is None and len(manager.selected_edge_indices) == 1:
            index, = manager.selected_edge_indices
            if (0 <= index < len(self.source.edges()) and self.source.edges()[index].geom_type == cad.GeomType.LINE):
                try:
                    record = ({'kind': 'edge', 'reference': make_reference(self.source_id, self.source, 'edge', index,
                                                                          self.names, body_frame=True)}
                              if self.source_id is not None else {'kind': 'edge', 'index': index})
                except ValueError:
                    pass
                else:
                    self.vector.addItem('Selected straight edge', record)
        if selected_axis is not None and self.vector.findData(selected_axis) < 0:
            self.vector.addItem('Saved straight edge or axis', selected_axis)
        self.vector.setCurrentIndex(max(0, self.vector.findData(selected_axis)))
        self.tool_choices = QtWidgets.QComboBox()
        self.tool_button = QtWidgets.QPushButton()
        self.tool_button.clicked.connect(lambda: self.pick('tool'))
        self.tool_list = QtWidgets.QListWidget()
        self.tool_list.setFixedHeight(72)
        self.remove_tool_button = QtWidgets.QPushButton(self.text('Remove selected tool'))
        self.remove_tool_button.clicked.connect(self._remove_tool)
        self.tool_list.currentRowChanged.connect(lambda row: self.remove_tool_button.setEnabled(row >= 0))
        settings = QtWidgets.QWidget()
        settings_layout = QtWidgets.QGridLayout(settings)
        settings_layout.setContentsMargins(0,0,0,0)
        self.adjusted_tool_settings = settings
        self.adjusted_tool_offset = ExpressionSpinBox()
        self.adjusted_tool_offset.setDecimals(5)
        self.adjusted_tool_offset.setRange(-MAX_OFFSET,MAX_OFFSET)
        self.adjusted_tool_offset.setKeyboardTracking(False)
        self.adjusted_tool_offset.set_length_unit(manager.document_units)
        self.adjusted_tool_offset.setAccessibleName(self.text('Signed tool offset'))
        self.adjusted_tool_extend = QtWidgets.QCheckBox(self.text('Extend Splitting Tool'))
        self.apply_adjusted_tool = QtWidgets.QPushButton(self.text('Set tool options'))
        self.apply_adjusted_tool.clicked.connect(self._set_adjusted_tool)
        settings_layout.addWidget(QtWidgets.QLabel(self.text('Signed tool offset')),0,0)
        settings_layout.addWidget(self.adjusted_tool_offset,0,1)
        settings_layout.addWidget(self.adjusted_tool_extend,1,0,1,2)
        settings_layout.addWidget(self.apply_adjusted_tool,2,0,1,2)
        self.tool_list.currentRowChanged.connect(self._load_adjusted_tool)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.group_panel = QtWidgets.QWidget()
        group_layout = QtWidgets.QVBoxLayout(self.group_panel)
        group_layout.setContentsMargins(0, 0, 0, 0)
        self.group_list = QtWidgets.QListWidget()
        self.group_list.setAccessibleName(self.text('Reviewed split groups'))
        self.group_list.setMaximumHeight(76)
        group_layout.addWidget(self.group_list)
        actions = QtWidgets.QGridLayout()
        self.pin_group = QtWidgets.QPushButton(self.text('Add split group'))
        self.edit_group = QtWidgets.QPushButton(self.text('Edit group'))
        self.remove_group = QtWidgets.QPushButton(self.text('Remove group'))
        self.cancel_group = QtWidgets.QPushButton(self.text('Discard group edits'))
        for i, action in enumerate((self.pin_group, self.edit_group, self.remove_group, self.cancel_group)):
            actions.addWidget(action, i//2, i%2)
        group_layout.addLayout(actions)
        self.pin_group.clicked.connect(self._pin_group)
        self.edit_group.clicked.connect(self._edit_group)
        self.remove_group.clicked.connect(self._remove_group)
        self.cancel_group.clicked.connect(self._discard_group_edits)
        self.group_list.currentRowChanged.connect(self._sync_group_controls)
        self.patch_summary = QtWidgets.QTreeWidget()
        self.patch_summary.setAccessibleName(self.text('Reviewed Split Face regions'))
        self.patch_summary.setHeaderLabels([self.text('Region'),self.text('Area'),self.text('New seam length')])
        self.patch_summary.setRootIsDecorated(True)
        self.patch_summary.setMaximumHeight(125)
        self.patch_summary.setUniformRowHeights(True)
        self.patch_summary.currentItemChanged.connect(self._pick_patch_preview)
        self.patch_actor = None
        self.working_highlight = None
        self.reviewed_patches = ()
        self.reviewed_surface_cuts = ()
        self.review_context = None
        self.seam_actor = None
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        self.form = QtWidgets.QFormLayout()
        self.form.addRow(self.text('Faces to split'), self.face_button)
        self.form.addRow(self.text('Tool type'), self.tool_kind)
        self.setProperty('anchorUnderCube', True)
        self.form.addRow(self.text('Projection'), self.projection)
        self.form.addRow('', self.exact_projected)
        self.form.addRow('', self.complete_sections)
        self.form.addRow('', self.planar_conics)
        self.form.addRow('', self.clip_planar)
        self.form.addRow('', self.reverse_vector)
        self.form.addRow('',self.cone_lines)
        self.form.addRow('',self.closest_round_curves)
        self.form.addRow(self.text('Exact round cuts'), self.round_spline_mode)
        self.form.addRow('', self.rational_spline_vector)
        self.form.addRow('', self.conic_spline_vector)
        self.form.addRow(self.text('Direction'), self.vector)
        self.form.addRow(self.text('Add from list'), self.tool_choices)
        self.form.addRow(self.tool_button)
        self.form.addRow(self.text('Selected tools'), self.tool_list)
        self.form.addRow(self.remove_tool_button)
        self.form.addRow('',self.adjusted_tool_settings)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        layout.addWidget(self.group_panel)
        layout.addWidget(self.patch_summary)
        layout.addWidget(self.message)
        layout.addWidget(self.buttons)

        if self.selected_tools:
            kind = self.tool_kind.findData(self.selected_tools[0]['kind'])
            if kind >= 0:
                self.tool_kind.setCurrentIndex(kind)
        self._populate_tools()
        self._refresh_tool_list()
        self._refresh_group_list()

        self.main_actor = manager.plotter.actors.get('main_part')
        self.selection_actor = manager.highlight_actor
        self.selection_visible = self.selection_actor is not None and self.selection_actor.GetVisibility()
        if feature_id is not None:
            self.history_preview = TimelinePreview(manager)
            self.history_preview.show_solid(self.source_id, pickable=True)
            self.main_actor = self.history_preview.actor
            self.saved_camera = vtkCamera()
            self.saved_camera.DeepCopy(manager.plotter.camera)
            manager.plotter.reset_camera(render=False, bounds=self.main_actor.bounds)
        elif self.selection_visible:
            self.selection_actor.SetVisibility(False)
        self.body_opacity = self.main_actor.GetProperty().GetOpacity() if self.main_actor is not None else 1.
        if self.groups:
            self.pick_mode = None
        elif not self.face_indices:
            self.pick_mode = 'face'
        elif not self.selected_tools:
            self.pick_mode = 'tool'
        self.tool_kind.currentIndexChanged.connect(self._change_tool_kind)
        self.projection.currentIndexChanged.connect(self.update_preview)
        self.vector.currentIndexChanged.connect(self.update_preview)
        self.exact_projected.toggled.connect(self.update_preview)
        self.clip_planar.toggled.connect(self.update_preview)
        self.planar_conics.toggled.connect(self.update_preview)
        self.complete_sections.toggled.connect(self.update_preview)
        self.reverse_vector.toggled.connect(self.update_preview)
        self.cone_lines.toggled.connect(self.update_preview)
        self.closest_round_curves.toggled.connect(self.update_preview)
        self.round_spline_mode.currentIndexChanged.connect(self.update_preview)
        self.rational_spline_vector.toggled.connect(self.update_preview)
        self.conic_spline_vector.toggled.connect(self.update_preview)
        self.tool_choices.currentIndexChanged.connect(self._add_tool_from_list)
        self.finished.connect(self.clear_preview)
        self.update_preview()

    def _read_feature(self):
        for index, feature in enumerate(self.features):
            if feature.id != self.feature_id:
                continue
            if self.can_edit(self.graph, feature):
                self.source_features = self.features[:index]
                self.source_id = feature.input_id
                self.source = self.graph.results[self.source_id]
                return feature.parameters
            break
        raise ValueError('Choose an active Split Face operation with an available input body.')

    @staticmethod
    def can_edit(graph, feature):
        return (feature.kind == 'split_face' and not feature.suppressed
                and feature.input_id in graph.body_names and bool(graph.body_names[feature.input_id]))

    def _allows_feature(self, step, kind):
        if self.owned_indices is None:
            return True
        scope = {'component': self.component_owner, 'occurrence': self.component_occurrence}
        return component_face_owner(scope, step, kind)

    def _owned_scene_face(self, face):
        return self.owned_indices is None or body_index_for_face(self.source, face) in self.owned_indices

    def _find_sketches(self):
        sketches = {}
        for feature in self.source_features:
            if (feature.kind not in ('planar_sketch', 'rectangle_sketch') or feature.id not in self.results
                    or not self._allows_feature(feature, 'sketch')):
                continue
            _, edges = splitting_sketch(self.results[feature.id])
            if edges:
                sketches[feature.id] = (feature.name, edges)
        return sketches

    def _available_planes(self):
        axes = (('XY', (0, 0, 1)), ('XZ', (0, 1, 0)), ('YZ', (1, 0, 0)))
        planes = [(label, {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(normal)})
                  for label, normal in axes]
        if self.component_occurrence is None:
            planes.extend((label, selection) for label, selection in self.manager.extrusion_planes()
                          if 'feature_id' not in selection or selection['feature_id'] in self.results)
        else:
            planes.extend((step.name, {'kind': 'plane', 'feature_id': step.id}) for step in self.source_features
                          if isinstance(self.results.get(step.id), cad.Plane) and self._allows_feature(step, 'plane'))
        return planes

    def _change_tool_kind(self):
        self._hide_tools()
        self._populate_tools()
        if self.tool_kind.currentData() == NATIVE_SPLIT_EDGE:
            if self.projection.currentData() == 'sketch_normal':
                self.projection.setCurrentIndex(self.projection.findData('closest'))
            self.exact_projected.setChecked(True)
        if self.pick_mode != 'face':
            self.pick_mode = 'tool'
        self.update_preview()

    def _populate_tools(self):
        kind = self.tool_kind.currentData()
        with QtCore.QSignalBlocker(self.tool_choices):
            self.tool_choices.clear()
            self.tool_choices.addItem(self.text('Choose a tool'),None)
            for label, selection in self.tool_options.get(kind, ()):
                self.tool_choices.addItem(label, selection)
        self.form.setRowVisible(self.tool_choices, kind not in ('face', NATIVE_SPLIT_EDGE))
        self.tool_choices.setEnabled(self.tool_choices.count() > 1)

    def _tool_label(self, tool):
        tool = tool_identity(tool)
        kind = tool['kind']
        if kind == 'face':
            index = self._tool_face_index(tool)
            owner = body_index_for_face(self.source, index)
            return f'Body {owner + 1} · Face {index + 1}' if owner is not None else 'Face (unavailable)'
        if kind == NATIVE_SPLIT_EDGE:
            try:
                index, _ = resolve_operation_geometry(dict(tool, kind='edge'), self.source, self.source_id, self.names)
            except ValueError:
                return 'Solid edge (unavailable)'
            return f'Solid edge {index + 1}'
        label = next((name for name, selection in self.tool_options[kind] if selection == tool), None)
        if label is not None:
            return f'{self.text(kind.title())} · {label}'
        feature_id = tool.get('feature_id')
        label = next((feature.name for feature in self.source_features if feature.id == feature_id), kind.title())
        return f'{label} (unavailable)' if feature_id is not None else label

    def _tool_face_index(self, tool):
        try:
            return resolve_operation_geometry(tool_identity(tool), self.source, self.source_id, self.names)[0]
        except ValueError:
            return None

    def _tool_faces(self):
        return {index: tool for tool in self.selected_tools if tool['kind'] == 'face'
                and (index := self._tool_face_index(tool)) is not None}

    def _refresh_tool_list(self, row=0):
        with QtCore.QSignalBlocker(self.tool_list):
            self.tool_list.clear()
            for tool in self.selected_tools:
                name = self._tool_label(tool)
                options = tool.get(BOUNDARY_TOOL_OPTIONS)
                if options is not None:
                    name += ' · '+self.text('Offset: {distance}').format(distance=options['offset'])
                    if options['extend']:
                        name += ' · '+self.text('Extended')
                self.tool_list.addItem(name)
            current = min(row,self.tool_list.count()-1)
            self.tool_list.setCurrentRow(current)
        self.remove_tool_button.setEnabled(current>=0)
        self._load_adjusted_tool(current)

    def _number(self,value,dimension):
        return evaluate_expression(value,self.variables,expected=dimension)

    def _load_adjusted_tool(self,index):
        tool = self.selected_tools[index] if 0<=index<len(self.selected_tools) else {}
        show = bool(self.graph is not None and tool.get('kind') in ('plane','face','surface'))
        self.form.setRowVisible(self.adjusted_tool_settings,show)
        if show:
            options = tool.get(BOUNDARY_TOOL_OPTIONS,{})
            self.adjusted_tool_extend.setEnabled(tool['kind']!='plane')
            self.adjusted_tool_extend.setChecked(options.get('extend',False))
            self.adjusted_tool_offset.load_parameter(options.get('offset',0.),self.variables)

    def _set_adjusted_tool(self):
        index = self.tool_list.currentRow()
        if not 0<=index<len(self.selected_tools):
            return
        old = self.selected_tools[index]
        if old.get('kind') not in ('face','surface','plane'):
            return
        field = self.adjusted_tool_offset
        if not field.apply_input(field.lineEdit().text(),formatted=True):
            self.message.setText(self.text('Enter a valid signed tool offset.'))
            return
        expression = field.stored_expression()
        offset = field.value() if expression is None else expression
        extend = self.adjusted_tool_extend.isEnabled() and self.adjusted_tool_extend.isChecked()
        record = tool_identity(old)
        if extend or offset!=0.:
            record[BOUNDARY_TOOL_OPTIONS] = {'extend':extend,'offset':offset}
        if record!=old:
            self.selected_tools[index] = record
            self._refresh_tool_list(index)
            self.update_preview()

    def _add_tool_from_list(self):
        tool = self.tool_choices.currentData()
        with QtCore.QSignalBlocker(self.tool_choices):
            self.tool_choices.setCurrentIndex(0)
        if tool is not None and all(tool_identity(record)!=tool for record in self.selected_tools):
            self.selected_tools.append(tool)
            self._refresh_tool_list(len(self.selected_tools) - 1)
            self.update_preview()

    def _remove_tool(self):
        row = self.tool_list.currentRow()
        if row < 0:
            return
        del self.selected_tools[row]
        self._refresh_tool_list(row)
        self.update_preview()

    def pick(self, mode):
        self.pick_mode = None if self.pick_mode == mode else mode
        self.update_preview()

    def _hide_tools(self):
        for actor in self.tool_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.tool_actors.clear()

    def _show_tools(self):
        plotter = self.manager.plotter
        faces = self.source.faces()
        target = cad.Compound([faces[i] for i in sorted(self.face_indices)]) if self.face_indices else self.source
        bounds = target.bounding_box()
        for index, (_, tool) in enumerate(self.tool_options[self.tool_kind.currentData()]):
            is_sketch = tool['kind'] == 'sketch'
            if is_sketch:
                mesh = _curve_mesh(self.sketches[tool['feature_id']][1])
            elif tool['kind'] == 'surface':
                sheet = split_tool_geometry(tool, self.source, self.source_id, self.names, self.results)
                mesh = b123d_to_pro_mesh(sheet, .025, .16)
            else:
                plane = extrusion_target(tool, self.source, self.source_id, self.names, self.results)
                point = plane.to_local_coords(bounds.center())
                center = plane.from_local_coords((point.X, point.Y, 0.))
                size = max(.2, .8 * bounds.size.length)
                mesh = pv.Plane(center=tuple(center), direction=tuple(plane.z_dir), i_size=size,
                                j_size=size, i_resolution=1, j_resolution=1)
            actor = plotter.add_mesh(mesh, name=f'split_face_tool_{index}', line_width=3, lighting=False,
                                     reset_camera=False, render=False, pickable=True)
            self.tool_actors[actor] = tool

    def _style_tools(self):
        for actor, tool in self.tool_actors.items():
            selected = tool in self.selected_tools
            prop = actor.GetProperty()
            prop.SetColor(*pv.Color('#54e6ad' if selected else '#4cbbca').float_rgb)
            if tool['kind'] in ('plane', 'surface'):
                prop.SetOpacity(.45 if selected else .26)
            else:
                prop.SetLineWidth(4 if selected else 3)

    def scene_click(self):
        if self.pick_mode == 'face':
            face, _ = self.manager._get_face_under_mouse(self.main_actor)
            if face >= 0:
                if not self._owned_scene_face(face):
                    self.message.setText(self.text('Choose a face on a body owned by the active component.'))
                    return
                cutter_bodies = {body_index_for_face(self.source, index) for index in self._tool_faces()}
                if face not in self.face_indices and body_index_for_face(self.source, face) in cutter_bodies:
                    self.message.setText(self.text('Choose a target face from a body that is not used as a splitting tool.'))
                    return
                self.face_indices.symmetric_difference_update((face,))
                self.update_preview()
        elif self.pick_mode == 'tool':
            if self.tool_kind.currentData() == 'face':
                self._pick_tool_face()
            elif self.tool_kind.currentData() == NATIVE_SPLIT_EDGE:
                self._pick_native_edge()
            else:
                hit = self.manager._pick_actor(self.tool_actors, tolerance=.007)
                if hit is not None:
                    self._toggle_tool(self.tool_actors[hit.GetActor()])

    def _pick_native_edge(self):
        face, _ = self.manager._get_face_under_mouse(self.main_actor)
        if face >= 0 and not self._owned_scene_face(face):
            self.message.setText(self.text('Choose a face on a body owned by the active component.'))
            return
        edges, candidates = face_edge_indices(self.source, face)
        if not candidates:
            return
        renderer = self.manager.plotter.renderer

        def display(point):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()

        index = nearest_screen_edge(edges, (i for i in candidates if edges[i].geom_type in NATIVE_EDGE_KINDS),
                                    self.manager.plotter.iren.get_event_position(), display)
        if index is None:
            return
        try:
            selection = ({'kind': NATIVE_SPLIT_EDGE, 'index': index} if self.source_id is None else
                         {'kind': NATIVE_SPLIT_EDGE, 'reference': make_reference(
                             self.source_id, self.source, 'edge', index, self.names, body_frame=True)})
            self._toggle_tool(selection)
        except ValueError as exc:
            self.message.setText(self.text(str(exc)))

    def _pick_tool_face(self):
        face, _ = self.manager._get_face_under_mouse(self.main_actor)
        if face < 0:
            return
        if not self._owned_scene_face(face):
            self.message.setText(self.text('Choose a face on a body owned by the active component.'))
            return
        tool = self._tool_faces().get(face)
        if tool is not None:
            self._toggle_tool(tool)
            return
        owner = body_index_for_face(self.source, face)
        target_bodies = {body_index_for_face(self.source, index) for index in self.face_indices}
        if owner is None or owner in target_bodies:
            self.message.setText(self.text('Choose a splitting face on a different body from the faces being split.'))
            return
        try:
            self._toggle_tool(self._face_selection(face, self.names))
        except ValueError as exc:
            self.message.setText(self.text(str(exc)))

    def _toggle_tool(self, tool):
        identity = tool_identity(tool)
        prior = [tool_identity(record) for record in self.selected_tools]
        if identity in prior:
            row = prior.index(identity)
            self.selected_tools.pop(row)
        else:
            row = len(self.selected_tools)
            self.selected_tools.append(tool)
        self._refresh_tool_list(row)
        self.update_preview()

    def _face_selection(self, index, names):
        if self.source_id is None:
            return {'kind': 'face', 'index': index}
        reference = make_reference(self.source_id, self.source, 'face', index, names, body_frame=True)
        return {'kind': 'face', 'reference': reference}

    def _refresh_group_list(self, row=0):
        with QtCore.QSignalBlocker(self.group_list):
            self.group_list.clear()
            for i, recipe in enumerate(self.groups, 1):
                self.group_list.addItem(self.text('Group {index} · Faces: {faces} · Tools: {tools}').format(
                    index=i, faces=len(recipe['faces']), tools=len(recipe['tools'])))
            self.group_list.setCurrentRow(min(row, self.group_list.count()-1))
        self._sync_group_controls()

    def _sync_group_controls(self, *_):
        can_select = self.group_list.currentRow() >= 0 and self.editing_group is None
        self.group_list.setVisible(bool(self.groups))
        self.edit_group.setVisible(bool(self.groups))
        self.remove_group.setVisible(bool(self.groups))
        self.edit_group.setEnabled(can_select and not (self.face_indices or self.selected_tools))
        self.remove_group.setEnabled(can_select)
        self.cancel_group.setVisible(bool(self.groups) and bool(self.face_indices or self.selected_tools or self.editing_group is not None))
        self.pin_group.setEnabled(self.work_valid and (self.editing_group is not None or len(self.groups) < MAX_GROUPS))
        self.pin_group.setText(self.text('Replace split group' if self.editing_group is not None else 'Add split group'))

    def _staged_rows(self, working=None):
        rows = list(self.groups)
        if working is not None:
            if self.editing_group is None:
                rows.append(working)
            else:
                rows[self.editing_group] = working
        return rows

    def _load_work(self, recipe=None):
        self.pick_mode = None
        self.work_valid = False
        self.face_indices = set() if recipe is None else {
            resolve_operation_geometry(selection, self.source, self.source_id, self.names)[0]
            for selection in recipe['faces']}
        self.selected_tools = [] if recipe is None else list(recipe['tools'])
        options = group_options(recipe or {})
        controls = (self.tool_kind, self.projection, self.vector, self.exact_projected, self.clip_planar, self.reverse_vector,self.cone_lines,self.closest_round_curves, self.round_spline_mode, self.rational_spline_vector, self.conic_spline_vector, self.planar_conics, self.complete_sections)
        with ExitStack() as stack:
            for control in controls:
                stack.enter_context(QtCore.QSignalBlocker(control))
            self.projection.setCurrentIndex(self.projection.findData(options['projection']))
            axis = options['axis_selection']
            if axis is not None and self.vector.findData(axis) < 0:
                self.vector.addItem('Saved straight edge or axis', axis)
            self.vector.setCurrentIndex(max(0, self.vector.findData(axis)))
            self.exact_projected.setChecked(options['exact_projected'])
            self.clip_planar.setChecked(options['clip_planar'] or options['clip_axial'])
            self.planar_conics.setChecked(options['native_planar_conics'])
            self.complete_sections.setChecked(options['complete_surface_sections'])
            self.reverse_vector.setChecked(options['reverse_vector'])
            self.cone_lines.setChecked(options['cone_lines'])
            self.closest_round_curves.setChecked(options['closest_round_curves'])
            self._set_round_spline_mode(options)
            self.rational_spline_vector.setChecked(options['rational_spline_vector'] or options['weighted_spline_vector']
                                                   or options['opened_spline_chart'] is not None)
            self.conic_spline_vector.setChecked(options['conic_spline_chart'] is not None)
            if self.selected_tools:
                index = self.tool_kind.findData(self.selected_tools[0]['kind'])
                if index >= 0:
                    self.tool_kind.setCurrentIndex(index)
        self._populate_tools()
        self._refresh_tool_list()

    def _pin_group(self):
        if not self.work_valid:
            return
        try:
            rows = self._staged_rows(self._working_parameters(self.names))
            review_split_face_groups(self.source, self.source_id, self.names, rows, self.results, draft=True, number=self._number)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.text(str(exc)))
            return
        row = self.editing_group if self.editing_group is not None else len(rows)-1
        self.groups = rows
        self.editing_group = None
        self._load_work()
        self._refresh_group_list(row)
        self.update_preview()

    def _edit_group(self):
        row = self.group_list.currentRow()
        if not 0 <= row < len(self.groups) or self.face_indices or self.selected_tools:
            return
        try:
            self._load_work(self.groups[row])
        except ValueError as exc:
            self.message.setText(self.text(str(exc)))
            return
        self.editing_group = row
        self.update_preview()

    def _remove_group(self):
        row = self.group_list.currentRow()
        if self.editing_group is None and 0 <= row < len(self.groups):
            self.groups.pop(row)
            self._refresh_group_list(row)
            self.update_preview()

    def _discard_group_edits(self):
        self.editing_group = None
        self._load_work()
        self.update_preview()

    def _require_current(self):
        if (self.manager.current_part is not self.current_part or self.manager.parametric_graph is not self.graph
                or self.graph is not None and self.features != self.graph.features
                or getattr(self.manager, 'active_component_occurrence', None) != self.opening_occurrence):
            raise ValueError('The model changed. Reopen Split Face to refresh the selection.')

    def _scope_recipe(self, recipe):
        return pack_component_split_face(self.component_prefix, self.component_owner, self.component_occurrence,
                                         self.source, self.source_id, self.names, recipe)

    def feature_parameters(self, names):
        self._require_current()
        if self.groups:
            if self.face_indices or self.selected_tools or self.editing_group is not None:
                raise ValueError('Add the current split group or discard its edits before applying.')
            recipe = self.groups[0] if len(self.groups) == 1 else {SPLIT_FACE_GROUPS: list(self.groups)}
        else:
            recipe = self._working_parameters(names)
        return recipe if self.component_occurrence is None else self._scope_recipe(recipe)

    def _working_parameters(self, names):
        self._require_current()
        faces = [self._face_selection(index, names) for index in sorted(self.face_indices)]
        result = {'faces': faces, 'tools': list(self.selected_tools)}
        if self.complete_sections.isChecked() and self.selected_tools and all(
                tool['kind'] in COMPLETE_SURFACE_TOOLS for tool in self.selected_tools):
            result[COMPLETE_SURFACE_SPLIT] = True
        if any(tool['kind'] in ('sketch', NATIVE_SPLIT_EDGE) for tool in self.selected_tools):
            mode = self.projection.currentData()
            if mode != 'sketch_normal':
                result['split_projection'] = mode
            if mode != 'sketch_normal' and self.exact_projected.isChecked():
                result[EXACT_SPLIT_PROJECTION] = True
                if any(uses_extended_round_projection(self.source.faces()[i], mode) for i in self.face_indices):
                    result[EXTENDED_ROUND_SPLIT] = True
                if self._planar_targets() and mode == 'vector' and self.planar_conics.isChecked():
                    result[PLANAR_NATIVE_CONIC_SPLIT] = True
                if self._vector_spline_targets():
                    conic = self.conic_spline_vector.isChecked()
                    if conic or self.rational_spline_vector.isChecked():
                        faces = self.source.faces()
                        weighted = [weighted_spline_target(faces[i]) for i in self.face_indices]
                        if any(weighted) and not all(weighted):
                            raise ValueError('Use separate Split Face groups for weighted and unweighted spline targets.')
                        openings = [bool(faces[i].inner_wires()) for i in self.face_indices]
                        if any(openings) and not all(openings):
                            raise ValueError('Use separate Split Face groups for targets with and without openings.')
                        chart = 'weighted' if all(weighted) else 'affine'
                        if conic:
                            result[CONIC_SPLINE_SPLIT] = chart + '_openings' if all(openings) else chart
                        elif all(openings):
                            result[CURVES_SPLINE_OPENINGS_SPLIT] = chart
                        else:
                            result[WEIGHTED_SPLINE_SPLIT if all(weighted) else RATIONAL_SPLINE_SPLIT] = True
                    else:
                        result[SPLINE_ISO_SPLIT] = True
                elif self.face_indices and all(self.source.faces()[i].geom_type==cad.GeomType.EXTRUSION for i in self.face_indices):
                    result[GENERATED_VECTOR_SPLIT if mode=='vector' else GENERATED_CLOSEST_SPLIT]=True
                elif self._closest_round_targets() and self.round_spline_mode.currentData() != 'none':
                    round_mode = self.round_spline_mode.currentData()
                    targets = tuple(self.source.faces()[i].geom_type for i in self.face_indices)
                    if round_mode == 'equatorial' and not all(kind in PARALLEL_SPLINE_MODES_BY_KIND for kind in targets):
                        raise ValueError('Equatorial split curves require Closest Point on an eligible sphere or torus.')
                    if round_mode in ('central_conic', 'trimmed_conic') and any(kind != cad.GeomType.SPHERE for kind in targets):
                        raise ValueError('Central conic cuts require Closest Point on a spherical face.')
                    result[{'equatorial': EQUATORIAL_SPLINE_SPLIT, 'meridian': MERIDIAN_SPLINE_SPLIT,
                            'central_conic': CENTRAL_CONIC_SPHERE_SPLIT,
                            'trimmed_conic': TRIMMED_CONIC_SPHERE_SPLIT}[round_mode]] = True
                elif self.closest_round_curves.isChecked() and self._closest_round_targets():
                    result[CLOSEST_ROUND_CURVES_SPLIT]=True
                elif self.cone_lines.isChecked() and self._cone_targets():
                    result[CONE_VECTOR_SPLIT] = True
                elif self.clip_planar.isChecked() and self._planar_targets():
                    result[CLIP_PLANAR_SPLIT] = True
                elif self.clip_planar.isChecked() and self._axial_targets():
                    result[CLIP_AXIAL_SPLIT] = True
            elif mode == 'closest' and any(self.source.faces()[i].geom_type in ROUND_SUPPORT_TYPES for i in self.face_indices):
                result[ANALYTIC_CLOSEST] = True
            if mode == 'vector':
                result['split_axis'] = self.vector.currentData()
                if EXACT_SPLIT_PROJECTION in result and self.reverse_vector.isChecked():
                    result['split_reverse_vector'] = True
        return result

    def _set_round_spline_mode(self, options):
        mode = ('trimmed_conic' if options['trimmed_conic_sphere'] else 'central_conic' if options['central_conic_sphere'] else 'equatorial' if options['equatorial_splines']
                else 'meridian' if options['meridian_splines'] else 'none')
        self.round_spline_mode.setCurrentIndex(self.round_spline_mode.findData(mode))

    def _closest_round_targets(self):
        faces=self.source.faces()
        return (bool(self.face_indices) and self.projection.currentData()=='closest'
                and all(faces[i].geom_type in ROUND_CURVE_TARGETS for i in self.face_indices))

    def _vector_spline_targets(self):
        faces = self.source.faces()
        return (bool(self.face_indices) and self.projection.currentData() == 'vector'
                and all(spline_iso_target(faces[i]) for i in self.face_indices))

    def _cone_targets(self):
        faces = self.source.faces()
        return (bool(self.face_indices) and self.projection.currentData()=='vector'
                and all(faces[i].geom_type==cad.GeomType.CONE for i in self.face_indices))

    def _planar_targets(self):
        faces = self.source.faces()
        return bool(self.face_indices) and all(faces[i].geom_type == cad.GeomType.PLANE for i in self.face_indices)

    def _axial_targets(self):
        faces = self.source.faces()
        return (bool(self.face_indices) and self.projection.currentData() == 'vector'
                and all(faces[i].geom_type in AXIAL_SPLIT_TARGETS for i in self.face_indices))

    def _clear_patch_actor(self):
        if self.patch_actor is not None:
            self.manager.highlight_renderer.RemoveActor(self.patch_actor)
            self.patch_actor = None

    def _pick_patch_preview(self, item, _previous):
        self._clear_patch_actor()
        entry = item.data(0, QtCore.Qt.UserRole) if item is not None else None
        selecting_cut = entry is not None and entry[0] == 'tool'
        if selecting_cut:
            review = self.reviewed_surface_cuts[entry[1]]
            self.patch_actor = self.manager._highlight_geometry(
                _curve_mesh(review.seams), '#8cc8ff', width=6)
        elif entry is not None:
            group, region = entry
            face = self.reviewed_patches[group].patches[region]
            span = face.bounding_box().size.length
            tolerance = min(.015, max(1.e-6, span*.0005))
            mesh = b123d_to_pro_mesh(face, tolerance, .14)
            # Original and partitioned faces use different chords on curved
            # supports. Lift only the preview mesh above their tessellation.
            normals = mesh.point_data.get('Normals')
            if normals is not None and len(normals) == mesh.n_points:
                mesh.points = np.asarray(mesh.points, dtype=float)+np.asarray(normals)*(tolerance*3.)
            self.patch_actor = self.manager._highlight_geometry(mesh, '#38d3a9', opacity=.55)
        if self.working_highlight is not None:
            self.working_highlight.SetVisibility(self.patch_actor is None)
        if self.seam_actor is not None:
            self.seam_actor.SetVisibility(not selecting_cut)
        self.manager.plotter.render()

    def _clear_review(self):
        self._clear_patch_actor()
        with QtCore.QSignalBlocker(self.patch_summary):
            self.patch_summary.clear()
            self.patch_summary.hide()
        self.reviewed_patches = ()
        self.reviewed_surface_cuts = ()
        self.review_context = None

    def _selected_review_geometry(self, recipes):
        if self.review_context != recipes:
            return None, None
        chosen = self.patch_summary.currentItem()
        entry = chosen.data(0, QtCore.Qt.UserRole) if chosen is not None else None
        if entry is None:
            return None, None
        if entry[0] == 'tool':
            return None, self.reviewed_surface_cuts[entry[1]]
        group, region = entry
        review = self.reviewed_patches[group]
        return (review.original, review.patches[region]), None

    def _present_patch_review(self, replacement_map, surface_cuts, recipes):
        tr = self.text
        previous_patch, previous_cut = self._selected_review_geometry(recipes)
        self._clear_patch_actor()
        matching = []
        with QtCore.QSignalBlocker(self.patch_summary):
            self.patch_summary.clear()
            self.reviewed_patches = tuple(patch_reviews(replacement_map))
            self.reviewed_surface_cuts = tuple(surface_cuts)
            self.review_context = deepcopy(recipes)
            self.patch_summary.setVisible(bool(self.reviewed_patches))
            unit = self.manager.document_units
            factor = LENGTH_UNITS[unit]
            source_faces = tuple(self.source.faces())
            for i, review in enumerate(self.reviewed_patches):
                source = next((idx+1 for idx, face in enumerate(source_faces) if face.is_same(review.original)), i+1)
                row = QtWidgets.QTreeWidgetItem(self.patch_summary, [
                    tr('Face {index}').format(index=source),
                    f'{sum(review.areas)/factor**2:.5g} {unit}²',
                    f'{review.seam_length/factor:.5g} {unit}'])
                match_owner = previous_patch is not None and review.original.is_same(previous_patch[0])
                for j, area in enumerate(review.areas):
                    item = QtWidgets.QTreeWidgetItem(row, [tr('Region {index}').format(index=j+1),
                                                           f'{area/factor**2:.5g} {unit}²', ''])
                    item.setData(0, QtCore.Qt.UserRole, (i, j))
                    if match_owner and same_patch_locus(previous_patch[1], review.patches[j]):
                        matching.append(item)
                if len(self.reviewed_patches) == 1 or match_owner:
                    row.setExpanded(True)
            if surface_cuts:
                root = QtWidgets.QTreeWidgetItem(self.patch_summary, [tr('Verified tool cuts'), '', ''])
                root.setExpanded(True)
                for i, cut in enumerate(self.reviewed_surface_cuts):
                    tool = recipes[cut.group_index]['tools'][cut.tool_index]
                    caption = tr('Face {face} · {tool}').format(
                        face=cut.target_index+1, tool=self._tool_label(tool))
                    if len(recipes) > 1:
                        caption = tr('Group {index}').format(index=cut.group_index+1) + ' · ' + caption
                    item = QtWidgets.QTreeWidgetItem(root, [caption, '', f'{cut.length/factor:.5g} {unit}'])
                    item.setToolTip(0, caption)
                    item.setData(0, QtCore.Qt.UserRole, ('tool', i))
                    if (previous_cut is not None
                            and (cut.group_index, cut.target_index, cut.tool_index)
                            == (previous_cut.group_index, previous_cut.target_index, previous_cut.tool_index)
                            and same_seam_locus(previous_cut.seams, cut.seams)):
                        matching.append(item)
            selected = matching[0] if len(matching) == 1 else None
            self.patch_summary.setCurrentItem(selected)
        # Signals blocked during rebuilding are not queued. Redraw from
        # fresh geometry only after both the table and actors are ready.
        self._pick_patch_preview(selected, None)

    def _clear_highlights(self):
        for actor in self.highlights:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.highlights.clear()
        self.working_highlight = None
        self.seam_actor = None

    def update_preview(self):
        manager = self.manager
        self._clear_highlights()
        self.result_shape = None
        self._clear_patch_actor()
        self.patch_summary.hide()
        self.work_valid = False
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        count = len(self.face_indices)
        selecting = self.pick_mode == 'face'
        template = self.text('{count} selected · Done' if selecting else '{count} selected · Pick faces')
        self.face_button.setText(template.format(count=count))
        picking = self.pick_mode == 'tool'
        picking_surfaces = picking and self.tool_kind.currentData() == 'face'
        picking_edges = picking and self.tool_kind.currentData() == NATIVE_SPLIT_EDGE
        curve_kinds = ('sketch', NATIVE_SPLIT_EDGE)
        sketch_modes = self.tool_kind.currentData() in curve_kinds or any(tool['kind'] in curve_kinds for tool in self.selected_tools)
        surface_review = (all(tool['kind'] in COMPLETE_SURFACE_TOOLS for tool in self.selected_tools)
                          if self.selected_tools else self.tool_kind.currentData() in COMPLETE_SURFACE_TOOLS)
        self.form.setRowVisible(self.complete_sections, surface_review)
        self.form.setRowVisible(self.projection, sketch_modes)
        self.form.setRowVisible(self.vector, sketch_modes and self.projection.currentData() == 'vector')
        self.form.setRowVisible(self.exact_projected, sketch_modes and self.projection.currentData() != 'sketch_normal')
        self.form.setRowVisible(self.clip_planar, sketch_modes and self.projection.currentData() != 'sketch_normal'
                                and self.exact_projected.isChecked() and (self._planar_targets() or self._axial_targets()))
        self.form.setRowVisible(self.planar_conics, sketch_modes and self.exact_projected.isChecked()
                                and self.projection.currentData() == 'vector' and self._planar_targets())
        native_closest = sketch_modes and self.exact_projected.isChecked() and self._closest_round_targets()
        clipped_spherical = native_closest and self.round_spline_mode.currentData() == 'trimmed_conic'
        self.exact_projected.setToolTip(self.text(
            'Only interior arcs divide the face. Segments on an existing spherical boundary are not cuts.'
            if clipped_spherical else
            'Keep the entire curves on the selected face. Along Vector uses the first forward hit.'))
        self.form.setRowVisible(self.round_spline_mode, native_closest)
        exact_spline = sketch_modes and self.exact_projected.isChecked() and self._vector_spline_targets()
        self.form.setRowVisible(self.rational_spline_vector, exact_spline)
        self.form.setRowVisible(self.conic_spline_vector, exact_spline)
        self.rational_spline_vector.setEnabled(not self.conic_spline_vector.isChecked())
        self.form.setRowVisible(self.closest_round_curves, native_closest)
        self.closest_round_curves.setEnabled(self.round_spline_mode.currentData() == 'none')
        self.form.setRowVisible(self.cone_lines,sketch_modes and self.exact_projected.isChecked() and self._cone_targets())
        self.clip_planar.setEnabled(not (self.cone_lines.isChecked() and self._cone_targets()))
        self.form.setRowVisible(self.reverse_vector, sketch_modes and self.projection.currentData() == 'vector'
                                and self.exact_projected.isChecked())
        show_tool_actors = picking and not picking_surfaces and not picking_edges
        self.tool_button.setText(self.text('Finish picking' if picking else 'Pick tools in scene'))
        if self.main_actor is not None:
            self.main_actor.GetProperty().SetOpacity(min(.3, self.body_opacity) if show_tool_actors else self.body_opacity)
        if show_tool_actors and not self.tool_actors:
            self._show_tools()
        elif not show_tool_actors:
            self._hide_tools()
        self._style_tools()
        if self.face_indices:
            self.working_highlight = manager._highlight_geometry(
                manager._face_mesh(self.face_indices,self.main_actor),'#63acff',opacity=.32)
            self.highlights.append(self.working_highlight)
        pinned = set()
        for recipe in self.groups:
            for selection in recipe['faces']:
                try:
                    i, _ = resolve_operation_geometry(selection, self.source, self.source_id, self.names)
                except ValueError:
                    continue
                if i not in self.face_indices:
                    pinned.add(i)
        if pinned:
            self.highlights.append(manager._highlight_geometry(manager._face_mesh(pinned, self.main_actor),
                                                                '#728efd', opacity=.24))
        tool_faces = self._tool_faces()
        if tool_faces:
            self.highlights.append(manager._highlight_geometry(
                manager._face_mesh(tool_faces, self.main_actor), '#54e6ad', opacity=.45))
        source_edges = []
        for tool in self.selected_tools:
            if tool['kind'] == NATIVE_SPLIT_EDGE:
                try:
                    _, edge = resolve_operation_geometry(dict(tool, kind='edge'), self.source, self.source_id, self.names)
                except ValueError:
                    continue
                source_edges.append(edge)
        if source_edges:
            self.highlights.append(manager._highlight_geometry(_curve_mesh(source_edges), '#54e6ad', width=3))
        if selecting:
            hint = 'Click faces to add or remove them.'
        elif picking_surfaces:
            hint = 'Click faces on other bodies to add or remove them.'
        elif picking_edges:
            hint = 'Click a straight edge, conic or planar spline on another body.'
        elif picking:
            hint = {'plane': 'Click splitting planes to add or remove them.',
                    'surface': 'Click splitting surfaces to add or remove them.'}.get(
                        self.tool_kind.currentData(), 'Click splitting sketches to add or remove them.')
        elif self.groups and not (self.face_indices or self.selected_tools):
            hint = 'Apply reviewed groups or select faces for another group.'
        elif not self.face_indices:
            hint = 'Choose one or more faces to split.'
        elif not self.selected_tools:
            hint = 'Pick splitting tools in the scene, or add sketches and planes from the list.'
        elif surface_review and self.complete_sections.isChecked():
            hint = 'Review the separate cuts from every surface. Click OK to divide the selected faces.'
        elif clipped_spherical:
            hint = 'Review the interior arcs. Existing spherical boundaries are not cuts. Click OK to divide the face.'
        elif (self.exact_projected.isChecked() and self.planar_conics.isChecked()
              and self.projection.currentData() == 'vector' and self._planar_targets()
              and any(self.source.faces()[i].inner_wires() for i in self.face_indices)):
            hint = 'Review the cuts between openings. The original opening rims are preserved. Click OK to divide the face.'
        else:
            hint = 'Click OK to divide the selected faces.'
        self.message.setText(self.text(hint))
        working = bool(self.face_indices and self.selected_tools)
        pending = bool(self.face_indices or self.selected_tools or self.editing_group is not None)
        if working or self.groups:
            try:
                params = self._working_parameters(self.names) if working else None
                recipes = self._staged_rows(params) if self.groups else None
                if self.component_occurrence is not None:
                    recipe = {SPLIT_FACE_GROUPS: recipes} if recipes is not None else params
                    checked = self._scope_recipe(recipe)
                    indices, _ = review_component_split_face(
                        self.component_prefix, self.source, self.source_id, self.names, checked)
                surface_cuts = []
                if self.groups:
                    self.result_shape,seams,patches = review_split_face_groups(self.source,self.source_id,self.names,
                        recipes,self.results,draft=True,number=self._number,include_patches=True,
                        section_reviews=surface_cuts)
                else:
                    patches,seams = prepare_face_patches(self.source,params['faces'],params['tools'],
                        source_id=self.source_id,names=self.names,results=self.results,number=self._number,
                        section_reviews=surface_cuts,**group_options(params))
                    self.result_shape = apply_face_patches(self.source,patches)
                if self.component_occurrence is not None:
                    certify_component_split_face(self.source, self.result_shape, self.names, indices)
                if seams:
                    self.seam_actor = manager._highlight_geometry(_curve_mesh(seams), '#f3b842', width=4)
                    self.highlights.append(self.seam_actor)
                try:
                    self._present_patch_review(patches, surface_cuts, tuple(recipes or (params,)))
                except ValueError:
                    # Optional measurement must not invalidate a proven solid.
                    self._clear_review()
                self.work_valid = working
                self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(not self.groups or not pending)
                if self.groups and working:
                    self.message.setText(self.text('Add the current split group or discard its edits before applying.'))
            except (ValueError, RuntimeError) as exc:
                self.result_shape = None
                self._clear_review()
                self.message.setText(f'{self.text(str(exc))}\n{self.text(hint)}' if selecting or picking else self.text(str(exc)))
        else:
            self._clear_review()
        self._sync_group_controls()
        manager.refresh_camera_clipping()
        manager.plotter.render()

    def accept(self):
        if self.result_shape is None or not self.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled():
            return
        if self.feature_id is not None or self.component_occurrence is not None:
            try:
                params = self.feature_parameters(self.names)
                if self.feature_id is None:
                    step = Feature.create('Split Face', 'split_face', params, self.source_id)
                    self.candidate = self.graph.inserting(len(self.features), [step])
                else:
                    existing = next(feature for feature in self.features if feature.id == self.feature_id)
                    self.candidate = (self.graph if params == existing.parameters
                                      else self.graph.replacing(replace(existing, parameters=params)))
            except RebuildError as exc:
                prefix = 'A later feature could not rebuild. ' if exc.feature_id != self.feature_id else ''
                self.message.setText(self.text(prefix) + self.text(str(exc)))
                return
            except (ValueError, RuntimeError) as exc:
                self.message.setText(self.text(str(exc)))
                return
        super().accept()

    def clear_preview(self, *args):
        self._clear_review()
        self._hide_tools()
        self._clear_highlights()
        if self.main_actor is not None:
            self.main_actor.GetProperty().SetOpacity(self.body_opacity)
        if self.history_preview is not None:
            self.manager.plotter.camera.DeepCopy(self.saved_camera)
            self.history_preview.close()
        elif self.selection_visible:
            self.selection_actor.SetVisibility(True)
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
