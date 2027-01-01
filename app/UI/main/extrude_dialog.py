"""Extrusion options and a reversible viewport preview."""
from PySide6 import QtCore, QtWidgets
import build123d as cad
import numpy as np
import pyvista as pv
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from UI.model.ModelConverter import b123d_to_pro_mesh, DisplayMesh
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.extrude_drag_preview import ExtrudeDragPreview
from UI.main.move_display_preview import MoveDisplayPreview, translation_for_new_pivot
from UI.main.extrude_handle import ExtrudeHandle, MoveAxisHandles, ParameterHandles, CompositeHandles, create_operation_handles
from UI.main.scene_pick_field import allow_clear
from UI.main.icons import tool_icon
from UI.main.fillet_sets import FilletSet, FilletSetList, RadiusPoints
from UI.model.document_units import LENGTH_UNITS
from UI.model.move_points import point_translation
from UI.model.align_faces import (align_circles, align_edges, align_faces, align_frames, align_to_fixed, align_vertices,
                                  fixed_target_options, is_fixed_align_reference, make_align_edge_anchor,
                                  make_spatial_align_anchor, resolve_fixed_target)
from UI.model.fillet_radius_law import arc_station_positions, radius_point_endpoints
from UI.model.hole_planar_limit import FINITE_HOLE_END, HOLE_END_CLEARANCE
from UI.model.hole_rims import MAX_HOLE_RIMS, hole_rim_anchors, inner_circular_rims, rim_edges_by_index
from UI.model.hole_round_limit import (ROUND_HOLE_LIMIT, is_round_limit_face, is_round_limit_selection,
                                      resolve_hole_limit)
from UI.model.hole_position_refs import (hole_reference_branch, hole_reference_distance, hole_reference_offsets,
                                         hole_reference_witness, is_circular_hole_edge, is_hole_reference_edge)
from UI.model.surface_operations import DEFAULT_HOLE_TIP_ANGLE, HOLE_DRILL_POINTS, hole_drill_point_available, hole_tip_length
from UI.main.operation_fields import OperationType, SelectionInput, compact_form, operation_heading, preview_checkbox


def body_scope_menu(manager, changed):
    part = getattr(manager, 'current_part', None)
    if part is None or not callable(getattr(part, 'solids', None)):
        return None
    solids = list(part.solids())
    if len(solids) < 2:
        return None
    # Keep the first local face as the persisted body reference. A nested
    # solid.faces() inside a global face search rebuilt the entire local
    # topology hundreds of thousands of times on large STEP assemblies.
    faces = manager._body_faces if getattr(manager, '_pick_part', None) is part else part.faces()
    face_ids = {face: i for i, face in enumerate(faces)}
    button = QtWidgets.QToolButton()
    button.setText('All bodies (choose…)')
    button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
    menu = QtWidgets.QMenu(button)
    button.setMenu(menu)
    for index, solid in enumerate(solids):
        first = TopExp_Explorer(solid.wrapped, TopAbs_FACE)
        if not first.More():
            raise ValueError('The selected body has no faces.')
        body_face = face_ids[cad.Face(TopoDS.Face_s(first.Current()))]
        action = menu.addAction(f'Body {index + 1}')
        action.setData(body_face)
        action.setCheckable(True)
        action.toggled.connect(changed)
    return button


def chosen_body_indices(button):
    if button is None:
        return []
    indices = [action.data() for action in button.menu().actions() if action.isChecked()]
    button.setText(f'{len(indices)} selected' if indices else 'All bodies (choose…)')
    return indices


def chosen_body_faces(manager, button):
    indices = chosen_body_indices(button)
    return [manager.operation_geometry_selection('face', index) for index in indices] if indices else None


class ExtrudeDialog(QtWidgets.QDialog):
    parameter_fields = ('distance', 'offset', 'taper', 'second_distance', 'second_taper', 'thickness',
                        'target_offset', 'second_target_offset')

    def __init__(self, manager, index, parent=None, *, target=None, curves=(), automatic_profile=None,
                 tangent_chain=None, hidden_body_ids=None, saved_cut_scope=None, saved_intersect_scope=None, editing=False,
                 directional_all=False, saved_wall=None, allow_active_component=False, saved_component_target=None,
                 lock_profiles=False):
        super().__init__(parent)
        self.manager = manager
        self.lock_profiles = lock_profiles
        self.component_context = None
        self.component_review = None
        component_targets = ()
        context_name = None
        if allow_active_component and (occurrence := getattr(manager, 'active_component_occurrence', None)) is not None:
            from UI.model.component_graph import active_component_creation

            graph = manager.parametric_graph
            record = active_component_creation(graph, occurrence) if graph is not None else None
            if record is None or graph.latest_solid is not manager.current_part:
                raise ValueError('The modeling context changed. Open Extrude again.')
            self.component_context = graph, occurrence
            self.component_review = graph, occurrence
            context_name = record[1].definition.name
        elif saved_component_target is not None:
            from UI.model.component_extrude_scope import validate_component_extrude_target
            from UI.model.component_graph import active_component_creation

            saved_component_target=validate_component_extrude_target(saved_component_target)
            graph=manager.parametric_graph
            occurrence=saved_component_target['occurrence']
            record=active_component_creation(graph,occurrence)
            if record is None or record[0]!=saved_component_target['component']:
                raise ValueError('The reviewed editable component is no longer available.')
            self.component_review=graph,occurrence
            context_name=record[1].definition.name
        if self.component_review is not None and manager.current_part is not None:
            from UI.model.component_extrude_scope import active_extrude_targets
            try:
                component_targets=active_extrude_targets(*self.component_review)
            except ValueError:
                if saved_component_target is not None:
                    raise
        self._automatic_profile = automatic_profile
        self._new_through_all = not editing or directional_all
        if automatic_profile is not None:
            manager.selected_profile_indices = [automatic_profile]
            manager._refresh_profile_selection()
        self.indices = tuple(index) if isinstance(index, (list, tuple)) else () if index is None else (index,)
        self.index = self.indices[0] if self.indices else None
        self.curves = [tuple(ref) for ref in (tangent_chain['seeds'] if tangent_chain else curves)]
        self._chain_key = self._chain_plan = self._chain_edges = self._chain_error = self._chain_actor = None
        self.target_selection = None
        self.target_label = None
        self.picking_geometry = False
        self.picking_start = False
        self.start_selection = self.start_label = None
        self.picking_second = False
        self.second_selection = self.second_label = None
        self.result_shape = None
        self._distance_dragging = self._distance_drag_dirty = False
        self._distance_guide = self._distance_guide_key = self._distance_body_opacity = None
        self._cached_guide = None
        self._thin_basis = self._thin_basis_key = None
        self._handle_frame = None
        self._face_stock_opacity = None
        self.setWindowTitle('Extrude')
        self.setMinimumWidth(290)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 7, 8, 7)
        layout.setSpacing(5)
        form = compact_form()
        self.distance = self.number(0., -1000000., 1000000.)
        self.second_distance = self.number(0., 0., 1000000.)
        for field in (self.distance, self.second_distance):
            field.compact_length = True
            field.set_length_unit('mm')
        self.offset = self.number(0., -1000000., 1000000.)
        self.target_offset = self.number(0., -1000000., 1000000.)
        self.second_target_offset = self.number(0., -1000000., 1000000.)
        for field in (self.target_offset, self.second_target_offset):
            field.setToolTip('Offset from the selected target along this side of the extrusion.')
            field.valueChanged.connect(self.request_preview)
        self.taper = self.number(0., -88.9, 88.9)
        self.taper.setSuffix('°')
        self.second_taper = self.number(0., -88.9, 88.9)
        self.second_taper.setSuffix('°')
        self.thin = QtWidgets.QCheckBox(self)
        self.thin.hide()
        self.thin.setChecked(bool(self.curves))
        self.tool_type = OperationType(('Solid', tool_icon('extrude')), ('Thin', tool_icon('shell')),
                                       value=self.thin.isChecked())
        self.tool_type.changed.connect(self.thin.setChecked)
        self.thin.toggled.connect(self.tool_type.set_value)
        self.tool_type.setAccessibleName('Extrude type')
        self.tangent_chain = QtWidgets.QCheckBox('Tangent Chain')
        self.tangent_chain.setToolTip('Automatically follow one continuous, truly tangent sketch chain from each picked curve.')
        self.tangent_chain.setChecked(bool(tangent_chain))
        self._hidden_cut_ids = frozenset(hidden_body_ids) if hidden_body_ids is not None else None
        self._saved_scopes = {'cut': saved_cut_scope, 'intersect': saved_intersect_scope}
        self._reviewed_scope_ids = None
        self.cut_scope_mode = self._body_scope_control(editing, saved_cut_scope)
        self.intersect_scope_mode = self._body_scope_control(editing, saved_intersect_scope)
        self.cut_scope_note = QtWidgets.QLabel()
        self.cut_scope_note.setWordWrap(True)
        self.cut_scope_note.setTextFormat(QtCore.Qt.PlainText)
        self.thickness = self.number(1., .001, 1000000.)
        self.wall = QtWidgets.QComboBox()
        from UI.model.thin_wall import EXACT_WALL_LOCATIONS

        legacy_wall = editing and saved_wall is not None and saved_wall not in EXACT_WALL_LOCATIONS
        wall_options = (('Symmetric', 'symmetric'), ('Inside / left', 'inside'), ('Outside / right', 'outside')) if legacy_wall else (
            ('Center', 'center'), ('Side 1', 'side_1'), ('Side 2', 'side_2'))
        for label, key in wall_options:
            self.wall.addItem(label, key)
        self.wall.setToolTip('Side 1 follows the left of an open chain or the material side of a closed region.')
        self.start = QtWidgets.QComboBox()
        for label, key in [('Profile Plane', 'profile'), ('Offset', 'offset'), ('Object: Face', 'face'), ('Object: Plane', 'plane')]:
            self.start.addItem(label, key)
        self.pick_start = QtWidgets.QPushButton('Select in scene')
        self.start_plane = QtWidgets.QComboBox()
        self.extent = QtWidgets.QComboBox()
        self.extent.addItem('Distance', 'distance')
        self.extent.addItem('Through all (Cut / Intersect)', 'all')
        self.extent.addItem('To Object', 'to_object')
        self.second_extent = QtWidgets.QComboBox()
        self.second_extent.addItem('Distance', 'distance')
        self.second_extent.addItem('Through All (Cut / Intersect)', 'all')
        self.second_extent.addItem('To Object', 'to_object')
        self.target = QtWidgets.QComboBox()
        self.target.addItem('Face', 'face')
        self.target.addItem('Body', 'body')
        self.target.addItem('Plane', 'plane')
        self.pick_target = QtWidgets.QPushButton('Select in scene')
        self.pick_target.setAutoDefault(False)
        self.target_plane = QtWidgets.QComboBox()
        self.second_target = QtWidgets.QComboBox()
        for label, key in [('Face', 'face'), ('Body', 'body'), ('Plane', 'plane')]:
            self.second_target.addItem(label, key)
        self.target_extend = QtWidgets.QComboBox()
        self.second_target_extend = QtWidgets.QComboBox()
        self._refresh_extend_options(self.target_extend, 'face')
        self._refresh_extend_options(self.second_target_extend, 'face')
        self.pick_second = QtWidgets.QPushButton('Select in scene')
        self.second_plane = QtWidgets.QComboBox()
        self.reverse = QtWidgets.QCheckBox('Flip direction')
        self.profile_labels = {}
        self.profile_input = SelectionInput('profiles', self.focus_profile_selection, self.clear_profile_fields)
        self._revealed_sketch = False
        self.profile_count = self.profile_input.button
        allow_clear(self.profile_count, self.clear_profile_fields)
        self.profile_count.setToolTip('Pick profiles on the same plane. Hold Ctrl or Shift to add a sketch from the Browser or Timeline.')

        self.direction = QtWidgets.QComboBox()
        self.direction.addItem('One Side', 'one')
        self.direction.addItem('Two Sides', 'two')
        self.direction.addItem('Symmetric', 'symmetric')
        self.measurement = QtWidgets.QComboBox()
        self.measurement.addItem('Half Length', 'half')
        self.measurement.addItem('Whole Length', 'whole')
        self.measurement.setToolTip('Choose whether Distance measures one side or the complete extrusion.')
        self.operation = QtWidgets.QComboBox()
        if saved_component_target is None:
            self.operation.addItem('New body', 'new_body')
        if not editing and getattr(self.manager, 'parametric_graph', None) is not None and getattr(
                self.manager, 'active_component_occurrence', None) is None:
            self.operation.addItem('New Component', 'new_component')
        self.component_name = QtWidgets.QLineEdit()
        self.component_name.setMaxLength(80)
        self.component_name.setPlaceholderText('Extruded Component')
        if self.component_review is None or component_targets:
            self.operation.addItem('Join', 'join')
            self.operation.addItem('Cut', 'cut')
            self.operation.addItem('Intersect', 'intersect')
            if self.component_review is None and getattr(manager,'current_part',None) is not None:
                self.operation.setCurrentIndex(self.operation.findData('join'))
        self.component_target=QtWidgets.QComboBox()
        self.component_target.setObjectName('extrude-component-owned-body')
        self.component_target.addItem('Select an owned body',None)
        for index,record in component_targets:
            self.component_target.addItem(f'Body {index+1}',record)
        if saved_component_target is not None:
            selected=self.component_target.findData(saved_component_target)
            if selected<0:
                raise ValueError('The reviewed Extrude body no longer belongs to the original component.')
            self.component_target.setCurrentIndex(selected)
        elif len(component_targets)==1:
            self.component_target.setCurrentIndex(1)
        if target is not None:
            self.target_selection, face_index = target
            self.target_label = f'Face {face_index + 1}'
            self.extent.setCurrentIndex(self.extent.findData('to_object'))
            self._update_target_button()
        self.affected = None if self.component_review is not None else body_scope_menu(manager, self.request_preview)
        for button, selection_name in ((self.pick_target, 'target_selection'), (self.pick_start, 'start_selection'),
                                       (self.pick_second, 'second_selection')):
            allow_clear(button, lambda button=button, key=selection_name: self.clear_pick_field(button, key))
        form.addRow('Type', self.tool_type)
        form.addRow('Profiles', self.profile_input)
        form.addRow('Start', self.start)
        form.addRow('Start object', self.pick_start)
        form.addRow('Start plane', self.start_plane)
        form.addRow('Start offset', self.offset)
        form.addRow('Direction', self.direction)
        form.addRow('Measurement', self.measurement)
        self.primary_heading, self.second_heading = operation_heading('Side 1'), operation_heading('Side 2')
        form.addRow(self.primary_heading)
        form.addRow('Extent Type', self.extent)
        form.addRow('Target type', self.target)
        form.addRow('Target', self.pick_target)
        form.addRow('Target plane', self.target_plane)
        form.addRow('Extend', self.target_extend)
        form.addRow('Offset', self.target_offset)
        form.addRow(self.reverse)
        form.addRow('Distance', self.distance)
        form.addRow('Taper angle', self.taper)
        form.addRow(self.second_heading)
        form.addRow('Extent Type', self.second_extent)
        form.addRow('Distance', self.second_distance)
        form.addRow('Target type', self.second_target)
        form.addRow('Target', self.pick_second)
        form.addRow('Target plane', self.second_plane)
        form.addRow('Extend', self.second_target_extend)
        form.addRow('Offset', self.second_target_offset)
        form.addRow('Taper Angle', self.second_taper)
        form.addRow(self.tangent_chain)
        form.addRow('Wall Thickness', self.thickness)
        form.addRow('Wall Location', self.wall)
        form.addRow('Operation', self.operation)
        if context_name is not None:
            component_label = QtWidgets.QLabel(context_name)
            component_label.setTextFormat(QtCore.Qt.PlainText)
            component_label.setWordWrap(True)
            form.addRow('Active Component', component_label)
        form.addRow('Component name', self.component_name)
        form.addRow('Owned target body',self.component_target)
        if self.affected is not None:
            form.addRow('Affected bodies', self.affected)
        form.addRow('Objects To Cut', self.cut_scope_mode)
        form.addRow('Objects To Intersect', self.intersect_scope_mode)
        form.addRow(self.cut_scope_note)
        self.add_preview_control(form)
        layout.addLayout(form)
        self.form = form
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for control in (self.distance, self.second_distance, self.offset, self.taper, self.second_taper, self.thickness):
            control.valueChanged.connect(self.request_preview)
        self.configure_expressions()
        self.extent.currentIndexChanged.connect(self._target_mode_changed)
        self.target.currentIndexChanged.connect(self._target_mode_changed)
        self.target_plane.currentIndexChanged.connect(self.request_preview)
        self.target_extend.currentIndexChanged.connect(self.request_preview)
        self.reverse.toggled.connect(self.request_preview)
        self.pick_target.clicked.connect(self._toggle_target_picker)
        self.pick_start.clicked.connect(self._toggle_start_picker)
        self.start.currentIndexChanged.connect(self._start_mode_changed)
        self.start_plane.currentIndexChanged.connect(self.request_preview)
        self.second_extent.currentIndexChanged.connect(self._opposite_mode_changed)
        self.second_target.currentIndexChanged.connect(self._opposite_mode_changed)
        self.second_plane.currentIndexChanged.connect(self.request_preview)
        self.second_target_extend.currentIndexChanged.connect(self.request_preview)
        self.pick_second.clicked.connect(self._toggle_second_picker)
        self.thin.toggled.connect(self.request_preview)
        self.tangent_chain.toggled.connect(self.request_preview)
        self.cut_scope_mode.currentIndexChanged.connect(self.request_preview)
        self.intersect_scope_mode.currentIndexChanged.connect(self.request_preview)
        self.wall.currentIndexChanged.connect(self.request_preview)
        self.direction.currentIndexChanged.connect(self._direction_changed)
        self.measurement.currentIndexChanged.connect(self.request_preview)
        self.operation.currentIndexChanged.connect(self.request_preview)
        self.component_target.currentIndexChanged.connect(self.request_preview)
        self.handle = None
        self.finished.connect(self.clear_preview)
        self._update_profile_count()
        self.update_preview()

    def _body_scope_control(self, editing, saved_scope):
        control = QtWidgets.QComboBox()
        if editing and saved_scope is None:
            control.addItem('Keep original scope', 'legacy')
        if self._hidden_cut_ids is not None:
            control.addItem('Auto-Select', 'auto')
        if saved_scope:
            control.addItem(f"{len(saved_scope['bodies'])} reviewed bodies", 'keep')
            control.setCurrentIndex(control.findData('keep'))
        return control

    def _sync_profile_handle(self):
        self._handle_frame = None
        profiles = getattr(self.manager, 'profiles', ())
        if type(self.index) is int and 0 <= self.index < len(profiles):
            anchor = tuple(profiles[self.index]['face'].center())
            normal = self.manager.extrusion_profile_normal(self.index)
        elif self.thin.isChecked() and self.curves:
            try:
                faces, normal = self._thin_drag_profiles()
                anchor = tuple(faces[0].center())
            except (IndexError, ValueError, RuntimeError):
                return
        else:
            return
        anchor, normal = np.asarray(anchor, dtype=float), np.asarray(normal, dtype=float)
        self._handle_frame = (anchor, normal / np.linalg.norm(normal))
        if self.handle is None:
            try:
                self.handle = ExtrudeHandle(self)
            except (AttributeError, RuntimeError, ValueError):
                self.handle = None
        else:
            self.handle.anchor, self.handle.normal = self._handle_frame

    def _thin_drag_profiles(self):
        from UI.model.operation_geometry import thin_sketch_chains
        from UI.model.solid_operations import extrusion_wall_profiles

        width, wall = self.thickness.value(), self.wall.currentData()
        graph = getattr(self.manager, 'parametric_graph', None)
        self._refresh_tangent_chain()
        if self._chain_error is not None:
            raise ValueError(self._chain_error)
        if self.curves:
            identity = (id(graph), tuple(self.curves), bool(self._chain_plan))
        else:
            identity = tuple(id(self.manager.profiles[i]['face']) for i in self.indices)
        key = (identity, width, wall)
        if self._thin_basis_key != key:
            if self.curves:
                if graph is None:
                    raise ValueError('Thin Extrude requires a saved sketch.')
                record = self._chain_plan.record() if self._chain_plan is not None else None
                curves = self._chain_plan.references if record is not None else self.curves
                profiles, normal = thin_sketch_chains(curves, curves[0][0], graph.results, tangent_chain=record, wall=wall)
            else:
                profiles = tuple(self.manager.profiles[i]['face'] for i in self.indices)
                normal = self.manager.extrusion_profile_normal(self.index)
            faces = tuple(extrusion_wall_profiles(profiles, normal, width, wall))
            self._thin_basis_key, self._thin_basis = key, (faces, normal)
        return self._thin_basis

    @staticmethod
    def number(value, minimum, maximum):
        control = ExpressionSpinBox()
        control.setDecimals(3)
        control.setRange(minimum, maximum)
        control.setValue(value)
        control.setKeyboardTracking(False)
        return control

    def set_document_units(self, unit):
        names = ('distance', 'second_distance', 'offset', 'thickness', 'target_offset', 'second_target_offset')
        for name in names:
            if isinstance(field := getattr(self, name, None), ExpressionSpinBox):
                field.set_length_unit(unit)
        for name, field in getattr(self, 'controls', {}).items():
            lengths = {'diameter', 'depth', 'head_diameter', 'head_depth', 'outside', 'offset_u', 'offset_v',
                       'offset', 'value', 'end_radius', 'reference_1', 'reference_2', 'taper_length', 'tap_start', 'tap_length',
                       HOLE_END_CLEARANCE,
                       'dx', 'dy', 'dz', 'dX', 'dY', 'dZ',
                       'pX', 'pY', 'pZ', 'tX', 'tY', 'tZ', 'width', 'height', 'length', 'radius', 'radius2', 'cx', 'cy', 'cz'}
            if name in lengths and isinstance(field, ExpressionSpinBox):
                field.set_length_unit(unit)
        for editor in getattr(getattr(self, 'handle', None), 'value_editors', {}).values():
            editor.sync_field()

    def configure_expressions(self):
        graph = getattr(self.manager, 'parametric_graph', None)
        if graph is not None:
            variables = graph.values_for()
            for name in self.parameter_fields:
                getattr(self, name).variables = variables

    def saved_expressions(self, names):
        return {name: expression for name in names
                if (expression := getattr(self, name).stored_expression()) is not None}

    def feature_options(self, *, include_review=True, defer_affected=False):
        options = self.extrusion_options(defer_affected=defer_affected)
        if self.operation.currentData() == 'new_component':
            options['component_result_name'] = self.component_name.text()
        if (context := getattr(self, 'component_context', None)) is not None:
            options['component_context'] = context
        if include_review and (scope := self._active_body_policy()) is not None:
            operation, mode = scope
            if not self._reviewed_scope_ids:
                raise ValueError('Preview and review the bodies affected by this extrusion first.')
            options[f'extrude_{operation}_targets'] = {'mode': mode, 'bodies': list(self._reviewed_scope_ids)}
        names = []
        if self.extent.currentData() == 'distance':
            names.extend(('distance', 'taper'))
        if self.offset.isEnabled():
            names.append('offset')
        if self.second_distance.isEnabled():
            names.extend(('second_distance', 'second_taper'))
        if self.extent.currentData() == 'to_object':
            names.append('target_offset')
        if self.direction.currentData() == 'two' and self.second_extent.currentData() == 'to_object':
            names.append('second_target_offset')
        if self.thin.isChecked():
            names.append('thickness')
        options['expressions'] = self.saved_expressions(names)
        if self.start.currentData() == 'offset' and self.offset.isEnabled():
            options['start_offset_mode'] = True
        return options

    def request_preview(self, *args):
        """Coalesce rapid field and drag events without committing an old result."""
        self._stop_background_preview()
        if getattr(self, '_distance_dragging', False):
            self._distance_drag_dirty = True
            self.result_shape = None
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            return
        timer = getattr(self, '_preview_timer', None)
        if timer is None:
            timer = self._preview_timer = QtCore.QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(40)
            timer.timeout.connect(self.update_preview)
        self.result_shape = None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        if not timer.isActive():
            timer.start()

    def begin_distance_drag(self):
        if self._distance_dragging:
            return
        self._distance_dragging = True
        timer = getattr(self, '_preview_timer', None)
        self._distance_drag_dirty = timer is not None and timer.isActive()
        if self._distance_drag_dirty:
            timer.stop()

    def _distance_guide_range(self):
        mode = self.direction.currentData()
        if (self.extent.currentData() != 'distance'
                or mode == 'two' and self.second_extent.currentData() != 'distance'
                or self.start.currentData() not in ('profile', 'offset')
                or self.taper.value()
                or mode == 'two' and self.second_taper.value()):
            return None
        offset = self.effective_start_offset()
        distance = self.distance.value() * self.distance_scale()
        if mode == 'symmetric':
            first, last = -abs(distance), abs(distance)
        elif mode == 'two':
            opposite = self.second_distance.value()
            if distance <= 0 or opposite <= 0:
                return None
            first, last = -opposite, distance
        else:
            first, last = sorted((0., distance))
        return offset + first, offset + last

    def update_distance_drag_preview(self):
        if not (self._distance_dragging and self._distance_drag_dirty):
            return
        self._show_distance_guide()

    def _show_distance_guide(self):
        plotter = self.manager.plotter
        if 'extrude_preview' in plotter.actors:
            plotter.remove_actor('extrude_preview', render=False)
        if self._opacities:
            self._clear_material_preview()
        body = self.preview_body()
        if body is not None:
            body.SetVisibility(getattr(self, '_body_original_visibility', True))
        if self._waiting_for_distance():
            self._clear_distance_guide()
            self.message.clear()
            return
        if not self._result_preview_enabled():
            self._clear_distance_guide()
            self.message.setText('Release to update the exact result.')
            return
        limits = self._distance_guide_range()
        if limits is None or self._handle_frame is None or self.handle is None or self.picking_geometry:
            self._clear_distance_guide()
            self.message.setText('Release to update the exact preview.')
            return

        operation = self.operation.currentData()
        handle = self.handle
        try:
            if self.thin.isChecked():
                faces, _ = self._thin_drag_profiles()
            else:
                faces = tuple(self.manager.profiles[index]['face'] for index in self.indices)
        except (IndexError, ValueError, RuntimeError):
            self._clear_distance_guide()
            self.message.setText('Release to update the exact preview.')
            return
        key = (tuple(id(face) for face in faces), tuple(handle.normal), tuple(handle.anchor), operation)
        if self._distance_guide is None or key != self._distance_guide_key:
            self._clear_distance_guide()
            try:
                # Numeric edits and the transition from dragging to exact
                # preview need the same unit prism. Only its transform changes.
                if self._cached_guide is not None and key == self._cached_guide[0]:
                    guide = self._cached_guide[1]
                    guide.reopen()
                else:
                    guide = ExtrudeDragPreview(plotter, faces, handle.normal, handle.anchor, operation)
                self._cached_guide = key, guide
                self._distance_guide_key, self._distance_guide = key, guide
            except (ValueError, RuntimeError):
                self.message.setText('Release to update the exact preview.')
                return
            if body is not None and operation in ('cut', 'intersect'):
                prop = body.GetProperty()
                opacity = prop.GetOpacity()
                self._distance_body_opacity = prop, opacity
                prop.SetOpacity(min(opacity, .35))
        if self._distance_guide is not None:
            if self._distance_guide.update(*limits) and hasattr(self.manager, 'refresh_camera_clipping'):
                self.manager.refresh_camera_clipping()
            self.message.setText('Tool volume. Release to see the exact result.')

    def _clear_distance_guide(self):
        if self._distance_guide is not None:
            self._distance_guide.close()
            self._distance_guide = None
        if self._distance_body_opacity is not None:
            prop, opacity = self._distance_body_opacity
            prop.SetOpacity(opacity)
            self._distance_body_opacity = None
        self._distance_guide_key = None

    def end_distance_drag(self):
        self._distance_dragging = False
        dirty, self._distance_drag_dirty = self._distance_drag_dirty, False
        self._clear_distance_guide()
        if dirty:
            self.update_preview()
        return dirty

    def flush_preview(self):
        timer = getattr(self, '_preview_timer', None)
        if timer is None or not timer.isActive():
            return False
        timer.stop()
        self.update_preview()
        return True

    def accept(self):
        # Keyboard tracking is disabled, so apply the text before committing.
        # Do not silently accept the previous value for an incomplete expression.
        for field in self.findChildren(QtWidgets.QAbstractSpinBox):
            if not field.isEnabled():
                continue
            if not field.hasAcceptableInput():
                field.setFocus()
                return
            field.interpretText()
        if getattr(self, '_distance_dragging', False):
            return  # A guide is not an exact result; finish the gesture first.
        self.flush_preview()
        if self.result_shape is not None:
            # Clearing the transient tool, replacing the stock and updating
            # the browser all run synchronously in the finished handlers.
            if (prepared := getattr(self, 'prepared_display', None)) is not None:
                from UI.main.geometry_jobs import install_display
                with install_display(self.manager.plotter, prepared):
                    super().accept()
            else:
                super().accept()

    def update_preview(self, *args):
        if self._distance_dragging:
            self.request_preview()
            return
        self._stop_background_preview()
        self._clear_distance_guide()
        is_distance = self.extent.currentData() == 'distance'
        to_object = self.extent.currentData() == 'to_object'
        use_plane = self.target.currentData() == 'plane'
        two = self.direction.currentData() == 'two'
        second_distance = two and self.second_extent.currentData() == 'distance'
        second_limit = two and self.second_extent.currentData() == 'to_object'
        second_plane = self.second_target.currentData() == 'plane'
        self.form.setRowVisible(self.target, to_object)
        self.form.setRowVisible(self.pick_target, to_object)
        self.form.setRowVisible(self.target_plane, to_object and use_plane)
        self.form.setRowVisible(self.target_extend, to_object and not use_plane)
        self.form.setRowVisible(self.target_offset, to_object)
        self.target_offset.setEnabled(to_object)
        self.form.setRowVisible(self.reverse, to_object or second_limit or self.directional_through_all())
        self.form.setRowVisible(self.primary_heading, two)
        self.form.setRowVisible(self.second_heading, two)
        self.form.setRowVisible(self.measurement, self.direction.currentData() == 'symmetric')
        self.form.setRowVisible(self.second_extent, two)
        self.form.setRowVisible(self.second_target, second_limit)
        self.form.setRowVisible(self.pick_second, second_limit)
        self.form.setRowVisible(self.second_plane, second_limit and second_plane)
        self.form.setRowVisible(self.second_target_extend, second_limit and not second_plane)
        self.form.setRowVisible(self.second_target_offset, second_limit)
        self.second_target_offset.setEnabled(second_limit)
        self.form.setRowVisible(self.tangent_chain, self.thin.isChecked() and getattr(self.manager, 'parametric_graph', None) is not None)
        self.form.setRowVisible(self.thickness, self.thin.isChecked())
        self.form.setRowVisible(self.wall, self.thin.isChecked())
        start_allowed = self.extent.currentData() != 'all' or two or self.directional_through_all()
        start_mode = self.start.currentData()
        self.form.setRowVisible(self.start, start_allowed)
        self.form.setRowVisible(self.pick_start, start_allowed and start_mode in ('face', 'plane'))
        self.form.setRowVisible(self.start_plane, start_allowed and start_mode == 'plane')
        use_offset = start_allowed and start_mode != 'profile'
        self.form.setRowVisible(self.second_taper, second_distance)
        self.form.setRowVisible(self.distance, is_distance)
        self.form.setRowVisible(self.taper, is_distance)
        self.form.setRowVisible(self.second_distance, second_distance)
        self.form.setRowVisible(self.offset, use_offset)
        if self.affected is not None:
            self.form.setRowVisible(self.affected, self.operation.currentData() not in ('new_body', 'new_component'))
        self.form.setRowVisible(self.component_name, self.operation.currentData() == 'new_component')
        self.form.setRowVisible(self.component_target,self.component_review is not None
                                and self.operation.currentData() in ('join','cut','intersect'))
        active = self.active_body_scope_control()
        self.form.setRowVisible(self.cut_scope_mode, active is self.cut_scope_mode)
        self.form.setRowVisible(self.intersect_scope_mode, active is self.intersect_scope_mode)
        self.form.setRowVisible(self.cut_scope_note, active is not None)
        if active is not None:
            active.setEnabled(not chosen_body_indices(self.affected))
        self.distance.setEnabled(is_distance)
        self.offset.setEnabled(use_offset)
        self.taper.setEnabled(is_distance)
        self.second_distance.setEnabled(second_distance)
        self.second_taper.setEnabled(second_distance)
        self._refresh_tangent_chain()
        self._update_profile_count()
        self._sync_geometry_pickers()
        self._restore_face_stock()
        if self._start_background_preview():
            return
        self._update_common_preview(discard_stale=True, waiting=self._waiting_for_distance())
        self._finish_extrusion_preview()

    def _finish_extrusion_preview(self):
        if (self._result_preview_enabled() and self._face_profile_mode()
                and not self.picking_geometry and not self.show_changes.isChecked()):
            if (body := self.preview_body()) is not None and self.result_shape is not None:
                prop = body.GetProperty()
                opacity = prop.GetOpacity()
                self._face_stock_opacity = (prop, opacity)
                prop.SetOpacity(min(opacity, .18))
                body.SetVisibility(getattr(self, '_body_original_visibility', True))
        self._sync_profile_handle()
        self._finish_preview()

    def _stop_background_preview(self, *, interrupt=False):
        if (job := getattr(self, '_geometry_job', None)) is not None:
            self._geometry_job = None
            if interrupt:
                from UI.main.geometry_jobs import process
                process.interrupt(job.cancel)
            else:
                job.cancel.set()

    def _profile_inputs(self):
        if self.thin.isChecked() and self.curves:
            return dict(picks=[])  # The curve chain is already in the options.
        records = [self.manager.profiles[i] for i in self.indices]
        anchors = [tuple(map(float, r['pick_point'])) if r.get('pick_point') is not None else None
                   for r in records]
        if self._face_profile_mode():
            return dict(picks=[(int(r['face_index']), a) for r, a in zip(records, anchors)])
        if self.manager.parametric_graph is not None:
            if any(not r.get('sketch_id') or r.get('temporary') for r in records):
                raise ValueError('Select profiles from sketches or planar faces, not both.')
            return dict(sketch_picks=[(r['sketch_id'], int(r.get('profile_index', 0)), a)
                                      for r, a in zip(records, anchors)])
        normal = self.manager.extrusion_profile_normal(self.indices[0])
        return dict(profile_faces=[r['face'] for r in records], normal=tuple(map(float, normal)))

    def _background_inputs(self):
        picks = self._profile_inputs()
        args = self.extrusion_arguments()[1:]
        options = (self.feature_options(include_review=False, defer_affected=True)
                   if self.manager.parametric_graph is not None else self.extrusion_options())
        scope = self._active_body_policy()
        return picks, args, options, (*scope, self._scope_candidate_ids(*scope)) if scope is not None else None

    def _start_background_preview(self):
        from UI.model.cad_pick_locator import DENSE_CELLS
        history = getattr(self, 'history_operation', None)
        if (getattr(self.manager, '_dense_extrude', False)
                and (history is None or self.manager._canonical_body_mesh is None)):
            # Wait for the saved controls and the source display. Constructor
            # defaults are not an extrusion the user asked to evaluate.
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            return True
        if (type(self) is not ExtrudeDialog or self.picking_geometry or self._waiting_for_distance()
                or not (self.indices or self.thin.isChecked() and self.curves)
                or self.component_review is not None or getattr(self, 'component_context', None) is not None
                or getattr(self.manager, 'active_component_occurrence', None) is not None
                or self.operation.currentData() == 'new_component'
                or self.curves and self.manager.parametric_graph is None
                or getattr(self.manager, 'marker_edit', None) is not None):
            return False
        previous = getattr(self.manager, 'reusable_display', lambda: None)()
        if previous is None or previous[1].n_cells < DENSE_CELLS:
            return False
        part, mesh = previous
        graph = self.manager.parametric_graph
        if graph is not None and graph.latest_solid is not part:
            return False
        token = getattr(graph, 'evaluation_token', None)
        from UI.main.geometry_jobs import Job, process
        from shiboken6 import isValid
        self.reviewed_extrusion = self.prepared_display = self.result_shape = None
        self._reviewed_scope_ids = None
        self.cut_scope_note.clear()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        if not hasattr(self, '_body_original_visibility') and (body := self.preview_body()) is not None:
            self._body_original_visibility = bool(body.GetVisibility())
        self._sync_profile_handle()
        try:
            picks, args, options, scope = self._background_inputs()
            task = dict(kind='extrude', args=args, options=options, **picks,
                        changes=self._result_preview_enabled() and self.show_changes.isChecked())
            if history is not None:
                task['edit'] = (history.feature.id, history.feature.name)
            if scope is not None:
                task['scope'] = scope
        except (ValueError, RuntimeError) as error:
            self._clear_distance_guide()
            self.message.setText(str(error))
            self._finish_preview()
            return True

        drawn = None
        if getattr(history, '_initial_display', None) is not None:
            initial, history._initial_display = history._initial_display, None
            if (initial.matches(history.original_graph.latest_solid, .05) and not task['changes']
                    and history._initial_inputs == (picks, args, options, scope)):
                from UI.model.geometry_exchange import GeometryResult
                self._clear_distance_guide()
                self.prepared_display = initial
                self.reviewed_extrusion = graph, history.original_graph, history.feature
                result = GeometryResult(initial.part, history.original_graph, initial, ())
                self._update_common_preview(discard_stale=True, calculated=result)
                self._finish_extrusion_preview()
                return True

        def part_ready():
            if (isValid(self) and job is self._geometry_job and not job.cancel.is_set()
                    and self.manager.current_part is part and self.manager.parametric_graph is graph
                    and token is getattr(graph, 'evaluation_token', None)):
                self.message.setText('Preparing model display…')

        def show_changed(delta):
            nonlocal drawn
            if (not isValid(self) or job is not self._geometry_job or job.cancel.is_set()
                    or self.manager.current_part is not part or self.manager.parametric_graph is not graph
                    or token is not getattr(graph, 'evaluation_token', None)
                    or not self._result_preview_enabled() or not self._face_profile_mode()
                    or self.show_changes.isChecked() or self.picking_geometry
                    or not getattr(self, '_body_original_visibility', False)):
                return
            body = self.preview_body()
            if body is None:
                return
            # The exact Boolean is ready. Keep OK disabled until the full
            # display, topology and picking index have also been prepared.
            self._clear_distance_guide()
            try:
                drawn = self._add_result_mesh(delta)
            except (ValueError, RuntimeError):
                return  # The normal completion handler can still draw it.
            prop = body.GetProperty()
            self._distance_body_opacity = prop, prop.GetOpacity()
            prop.SetOpacity(min(prop.GetOpacity(), .18))
            self.manager.refresh_camera_clipping()
            self.manager.plotter.render()

        def complete(result, error):
            if not isValid(self) or job is not self._geometry_job or job.cancel.is_set():
                return
            self._geometry_job = None
            self._clear_distance_guide()
            if (self.manager.current_part is not part or self.manager.parametric_graph is not graph
                    or token is not getattr(graph, 'evaluation_token', None)):
                error = 'The model changed. Open Extrude again.'
            if error or result is None:
                if drawn is not None:
                    self.manager.plotter.remove_actor(drawn, render=False)
                self.message.setText(error)
                self._finish_preview()
                return
            self.prepared_display = result.display
            if graph is not None:
                # Keep just the last input for re-editing from the timeline.
                # It is the same stock still held by the geometry process.
                result.display.extrusion_source = (graph, token, mesh, mesh.GetMeshMTime(),
                                                   getattr(result.display, 'changed_mesh', None))
                feature = result.graph.features[-1]
                self.reviewed_extrusion = graph, result.graph, feature
                if scope is not None:
                    key = f'extrude_{scope[0]}_targets'
                    self._reviewed_scope_ids = tuple(feature.parameters[key]['bodies'])
                    count = len(result.graph.reviewed_touched.get(feature.id, self._reviewed_scope_ids))
                    self.cut_scope_note.setText(f'{count} bodies lose material' if scope[0] == 'cut'
                                                else f'{count} bodies intersect the extrusion')
                self._reviewed_inputs = (token, picks, args, self.feature_options(defer_affected=True))
            self._update_common_preview(discard_stale=True, calculated=result, drawn=drawn)
            self._finish_extrusion_preview()

        prepared = getattr(self.manager, '_prepared_body_descriptions', None)
        descriptions = (prepared[2] if graph is None and prepared is not None
                        and prepared[0] is part and prepared[1] is self.preview_body() else None)

        def calculate(cancel):
            result = process.evaluate(task, part, graph, mesh, cancel, preview=job.signals.preview.emit,
                                      part_ready=job.signals.part_ready.emit)
            if (descriptions is not None and result is not None and not cancel.is_set()
                    and hasattr(result.display, 'changed_mesh')):
                # The browser should not repeat optimal bounds calculations
                # for untouched bodies when the user next clicks an eye.
                result.display.body_descriptions = descriptions.for_edit(result.part)
            return result

        job = self._geometry_job = Job(calculate, complete)
        job.signals.part_ready.connect(part_ready, QtCore.Qt.QueuedConnection)
        job.signals.preview.connect(show_changed, QtCore.Qt.QueuedConnection)
        job.start()
        self._show_distance_guide()
        self.message.setText('Calculating exact extrusion…')
        self._finish_preview()
        return True

    def _waiting_for_distance(self):
        # Zero is the resting position of a new handle, not a solid to build.
        return bool(self.indices or self.thin.isChecked() and self.curves) and (
            self.extent.currentData() == 'distance' and self.distance.value() == 0
            or self.direction.currentData() == 'two'
            and self.second_extent.currentData() == 'distance' and self.second_distance.value() == 0)

    def _direction_changed(self):
        if self.picking_second and self.direction.currentData() != 'two':
            self.picking_second = self.picking_geometry = False
        if (self.picking_start and self.direction.currentData() != 'two' and self.extent.currentData() == 'all'
                and not self.directional_through_all()):
            self.picking_start = self.picking_geometry = False
        self.request_preview()

    def _start_mode_changed(self):
        self.picking_start = self.picking_second = self.picking_geometry = False
        if self.start.currentData() == 'plane' and not self.start_plane.count():
            self.start_plane.addItem('Select a plane', None)
            for label, selection in self.manager.extrusion_planes():
                self.start_plane.addItem(label, selection)
        self.request_preview()

    def _toggle_start_picker(self):
        self.picking_second = False
        self.picking_start = not self.picking_start
        self.picking_geometry = self.picking_start
        self.update_preview()

    @staticmethod
    def _refresh_extend_options(field, kind):
        if field.property('extendTargetKind') == kind:
            return
        field.setProperty('extendTargetKind', kind)
        previous = field.currentData()
        with QtCore.QSignalBlocker(field):
            field.clear()
            if kind == 'face':
                field.addItem('To Selected Face', 'to_target')
                field.addItem('To Adjacent Faces', 'adjacent_faces')
                field.setToolTip('Terminate at the selected face or a connected patch including that face.')
            elif kind == 'body':
                field.addItem('To Body', 'to_target')
                field.addItem('Through Body', 'through_body')
                field.setToolTip('Stop at the front surface or pass through to the far surface of the selected body.')
            else:
                field.addItem('To Plane', 'to_target')
                field.setToolTip('')
            field.setCurrentIndex(max(0, field.findData(previous)))

    def _opposite_mode_changed(self):
        self._refresh_extend_options(self.second_target_extend, self.second_target.currentData())
        self.picking_second = self.picking_geometry = False
        if self.second_selection and self.second_selection['kind'] != self.second_target.currentData():
            self.second_selection = self.second_label = None
        if self.second_target.currentData() == 'plane' and not self.second_plane.count():
            self.second_plane.addItem('Select a plane', None)
            for label, selection in self.manager.extrusion_planes():
                self.second_plane.addItem(label, selection)
        self.request_preview()

    def _toggle_second_picker(self):
        self.picking_start = False
        self.picking_second = not self.picking_second
        self.picking_geometry = self.picking_second
        self.update_preview()

    def _target_mode_changed(self, *args):
        self._refresh_extend_options(self.target_extend, self.target.currentData())
        self.picking_geometry = self.picking_start = self.picking_second = False
        if not self.target_selection or self.target_selection['kind'] != self.target.currentData():
            self.target_selection = None
            self.target_label = None
        self._update_target_button()
        if self.extent.currentData() == 'to_object' and self.target.currentData() == 'plane' and not self.target_plane.count():
            self.target_plane.addItem('Select a plane', None)
            for label, selection in self.manager.extrusion_planes():
                self.target_plane.addItem(label, selection)
        self.request_preview()

    def _toggle_target_picker(self):
        self.picking_start = self.picking_second = False
        self.picking_geometry = not self.picking_geometry
        self._update_target_button()
        self.update_preview()

    def _update_target_button(self):
        target_label = self.target_label
        if self.target.currentData() == 'plane':
            target_label = self.target_plane.currentText() if self.target_plane.currentData() else None
        label = f'{target_label} · Change' if target_label else 'Select in scene'
        is_active = self.picking_geometry and not self.picking_second and not self.picking_start
        self.pick_target.setText('Cancel selection' if is_active else label)

    def _sync_geometry_pickers(self):
        self._update_target_button()
        start_label = self.start_label
        second_label = self.second_label
        if self.start.currentData() == 'plane':
            start_label = self.start_plane.currentText() if self.start_plane.currentData() else None
        if self.second_target.currentData() == 'plane':
            second_label = self.second_plane.currentText() if self.second_plane.currentData() else None
        for button, active, label in ((self.pick_start, self.picking_start, start_label),
                                      (self.pick_second, self.picking_second, second_label)):
            button.setText('Cancel selection' if active else f'{label} · Change' if label else 'Select in scene')

    def _picking_extrude_plane(self):
        if self.picking_start:
            return self.start_plane if self.start.currentData() == 'plane' else None
        if self.picking_second:
            return self.second_plane if self.second_target.currentData() == 'plane' else None
        return self.target_plane if self.target.currentData() == 'plane' else None

    def _pick_extrude_plane(self, combo):
        from UI.main.construction_pick import pick_reference_actor

        graph = getattr(self.manager, 'parametric_graph', None)
        eligible = {}
        if graph is not None:
            for index in range(combo.count()):
                reference = combo.itemData(index)
                feature_id = reference.get('feature_id') if isinstance(reference, dict) else None
                if isinstance(graph.results.get(feature_id), cad.Plane):
                    actor = self.manager.plotter.actors.get(self.manager.datum_actor_name(feature_id))
                    if actor is not None and actor.GetVisibility() and actor.GetPickable():
                        eligible[index] = actor
        if (match := pick_reference_actor(self.manager, eligible)) is None:
            self.message.setText('Click a visible named construction plane or choose one from the list.')
            return
        self.picking_geometry = self.picking_start = self.picking_second = False
        combo.setCurrentIndex(match)
        self.request_preview()

    def focus_profile_selection(self):
        if getattr(self, 'lock_profiles', False):
            return
        if self.picking_geometry:
            self.cancel_geometry_pick()
        plotter = self.manager.plotter
        if isinstance(plotter, QtWidgets.QWidget):
            plotter.setFocus()

    def _clear_tangent_chain_actor(self):
        if (actor := getattr(self, '_chain_actor', None)) is not None:
            self.manager.highlight_renderer.RemoveActor(actor)
            self._chain_actor = None

    def _refresh_tangent_chain(self):
        from UI.model.thin_tangent_chain import resolve_tangent_plan

        graph = getattr(self.manager, 'parametric_graph', None)
        sketch_id = self.curves[0][0] if self.curves else None
        sketch = graph.results.get(sketch_id) if graph is not None and sketch_id is not None else None
        enabled = self.thin.isChecked() and self.tangent_chain.isChecked() and bool(self.curves)
        key = (enabled, id(sketch), tuple(self.curves))
        if key == self._chain_key:
            return
        self._chain_key = key
        self._chain_plan = self._chain_edges = self._chain_error = None
        self._clear_tangent_chain_actor()
        if not enabled:
            return
        if graph is None:
            self._chain_error = 'Tangent Chain requires one planar sketch.'
            return
        try:
            self._chain_plan, self._chain_edges = resolve_tangent_plan(self.curves, sketch_id, graph.results)
            self._sync_tangent_chain_actor()
        except (ValueError, KeyError, RuntimeError) as exc:
            self._chain_plan = self._chain_edges = None
            self._chain_error = str(exc)

    def _sync_tangent_chain_actor(self):
        from vtkmodules.vtkRenderingCore import vtkRenderer

        if not isinstance(getattr(self.manager, 'highlight_renderer', None), vtkRenderer):
            return
        from UI.main.thin_chain_overlay import edge_overlay_mesh

        edges = tuple(self._chain_edges[token] for path in self._chain_plan.paths for token, _ in path)
        if (mesh := edge_overlay_mesh(edges)) is not None:
            self._chain_actor = self.manager._highlight_geometry(mesh, '#41c9ae', opacity=.9, width=3.)

    def _update_profile_count(self):
        if self.curves and self._chain_plan is not None:
            template = '{count} curves from {seeds} seeds'
            count = len(self._chain_plan.references)
        else:
            template = '{count} curves selected' if self.curves else '{count} selected' if self.indices else 'Select'
            count = len(self.curves or self.indices)
        label = self.profile_labels.get(template, template).format(count=count, seeds=len(self.curves))
        self.profile_input.set_selection(label, bool(self.curves or self.indices), picking=not self.picking_geometry)

    def toggle_thin_curve(self, ref):
        self._refresh_tangent_chain()
        if self._chain_plan is not None and ref[0] == self._chain_plan.sketch_id:
            for path in self._chain_plan.paths:
                tokens = {name for name, _ in path}
                if ref[1] in tokens:
                    self.curves[:] = [seed for seed in self.curves if seed[0] != ref[0] or seed[1] not in tokens]
                    return
        if ref in self.curves:
            self.curves.remove(ref)
        else:
            self.curves.append(ref)

    def scene_click(self):
        if getattr(self, 'lock_profiles', False):
            return
        if self.picking_geometry:
            if (plane_field := self._picking_extrude_plane()) is not None:
                self._pick_extrude_plane(plane_field)
                return
            kind = ('face' if self.picking_start else self.second_target.currentData() if self.picking_second
                    else self.target.currentData())
            try:
                selection, index = self.manager.pick_extrusion_target(kind)
                if self.picking_start and self.manager.current_part.faces()[index].geom_type != cad.GeomType.PLANE:
                    raise ValueError('Click a planar start face in the scene.')
            except (IndexError, ValueError) as exc:
                self.message.setText(str(exc))
                return
            self.picking_geometry = False
            if self.picking_start:
                self.picking_start = False
                self.start_selection = selection
                self.start_label = f'Face {index + 1}'
                self.request_preview()
                return
            if self.picking_second:
                self.picking_second = False
                self.second_selection = selection
                self.second_label = f'{kind.title()} at face {index + 1}'
                self.request_preview()
                return
            self.target_selection = selection
            self.target_label = f'Face {index + 1}' if kind == 'face' else f'Body at face {index + 1}'
            self._update_target_button()
            self.request_preview()
            return
        if self.thin.isChecked() and (graph := getattr(self.manager, 'parametric_graph', None)) is not None:
            from UI.model.sketch_projection_curves import projectable_sketch_curves
            sources = self.manager.sketch_curve_sources
            picker = self.manager._pick_actor(sources, tolerance=.006)
            if picker is not None and (source := sources.get(picker.GetActor())) is not None:
                sketch_id, index = source
                curves = projectable_sketch_curves(graph.results.get(sketch_id))
                if 0 <= index < len(curves):
                    ref = (sketch_id, curves[index][0])
                    self.toggle_thin_curve(ref)
                    self._update_profile_count()
                    self.request_preview()
                    return
        if self._face_profile_mode():
            self._pick_face_profile()
        elif self.manager._select_profile(toggle=True, occlude_with_solid=True):
            self._apply_profile_selection()
        elif self.manager.current_part is not None and (
                not self.manager.profiles or (not self.thin.isChecked()
                    and (not (self.indices or self.curves) or self._automatic_profile is not None))):
            self._pick_face_profile()

    def choose_sketch(self, feature_id, *, additive=False):
        if getattr(self, 'lock_profiles', False):
            return False
        manager = self.manager
        graph = manager.parametric_graph
        sketch = graph.results.get(feature_id) if graph is not None else None
        profiles = getattr(sketch, 'profiles', None)
        if profiles is None:
            return False
        if not profiles:
            if not self.thin.isChecked():
                self.message.setText('The selected sketch has no closed profiles.')
                return False
            from UI.model.thin_tangent_chain import candidate_curves

            try:
                curves = candidate_curves(sketch)
            except ValueError as exc:
                self.message.setText(str(exc))
                return False
            if not curves:
                self.message.setText('The selected sketch has no eligible open curves.')
                return False
            manager.clear_temporary_face_profile()
            manager.show_parametric_profiles(feature_id, append=True)
            self._revealed_sketch = manager.show_profile_selection_geometry(feature_id, 'extrude')
            manager.selected_profile_indices.clear()
            manager._refresh_profile_selection()
            self.indices, self.index = (), None
            self.curves[:] = [(feature_id, name) for name in curves]
            self.request_preview()
            return True
        manager.clear_temporary_face_profile()
        existing = list(manager.extrusion_profile_indices()) if additive and self._automatic_profile is None else []
        manager.show_parametric_profiles(feature_id, append=True)
        prior_sketches = [manager.profiles[i].get('sketch_id') for i in existing]
        self._revealed_sketch = manager.show_profile_selection_geometry(
            feature_id, 'extrude', additional=prior_sketches) or self._revealed_sketch
        selected = frozenset(getattr(sketch, 'whole_sketch_extrude_indices', range(len(profiles))))
        added = [i for i, profile in enumerate(manager.profiles)
                 if profile.get('sketch_id') == feature_id and profile['profile_index'] in selected]
        manager.selected_profile_indices = list(dict.fromkeys([*existing, *added]))
        manager._refresh_profile_selection()
        self._apply_profile_selection()
        return True

    def _apply_profile_selection(self):
        self._automatic_profile = None
        self.curves.clear()
        self.indices = self.manager.extrusion_profile_indices()
        self.index = self.indices[0] if self.indices else None
        self._sync_profile_handle()
        self._update_profile_count()
        self.request_preview()

    def _face_profile_mode(self):
        profiles = getattr(self.manager, 'profiles', ())
        return bool(self.indices and all(type(i) is int and 0 <= i < len(profiles)
                                         and profiles[i].get('temporary') for i in self.indices))

    def _restore_face_stock(self):
        if (saved := getattr(self, '_face_stock_opacity', None)) is not None:
            prop, opacity = saved
            prop.SetOpacity(opacity)
            self._face_stock_opacity = None

    def _pick_face_profile(self):
        manager = self.manager
        index, _ = manager._get_face_under_mouse()
        if index < 0:
            return
        selected = [manager.profiles[i]['face_index'] for i in self.indices] if self._face_profile_mode() else []
        if index in selected:
            selected.remove(index)
        else:
            selected.append(index)
        anchor = tuple(manager.cell_picker.GetPickPosition())
        try:
            if not manager.set_extrusion_face_profiles(selected, {index: anchor}):
                return
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self._apply_profile_selection()

    def preview_body(self):
        history = getattr(self.manager, 'operation_history_preview', None)
        return history.actor if history is not None else self.manager.plotter.actors.get('main_part')

    def _result_preview_enabled(self):
        control=getattr(self,'show_result_preview',None)
        return control is None or control.isChecked()

    def add_result_preview_control(self,form):
        self.show_result_preview=preview_checkbox(self,str,self._toggle_result_preview)
        form.addRow(self.show_result_preview)

    def _toggle_result_preview(self):
        visible=self._result_preview_enabled()
        if (changes:=getattr(self,'show_changes',None)) is not None:
            changes.setEnabled(visible)
        if not visible:
            self._restore_face_stock()
            if hasattr(self,'_distance_guide'):
                self._clear_distance_guide()
            if hasattr(self,'show_changes'):
                self._clear_material_preview()
            self.manager.plotter.remove_actor('extrude_preview',render=False)
            body=self.preview_body()
            if body is not None:
                body.SetVisibility(getattr(self,'_body_original_visibility',True))
            self.manager.plotter.render()
        # The result geometry remains validated even when its overlay is
        # hidden. Never apply the previous candidate after a field change.
        if getattr(self,'_distance_dragging',False):
            self.request_preview()
        elif not self.flush_preview():
            self.update_preview()

    def add_preview_control(self, form):
        self.add_result_preview_control(form)
        self.show_changes = QtWidgets.QCheckBox('Highlight added and removed material')
        self.show_changes.toggled.connect(self.request_preview)
        form.addRow(self.show_changes)
        self._opacities = {}

    def clear_pick_field(self, button, key):
        if type(self) is ExtrudeDialog:
            plane_controls = {'start_selection': (self.start, self.start_plane),
                              'target_selection': (self.target, self.target_plane),
                              'second_selection': (self.second_target, self.second_plane)}
            if key in plane_controls:
                mode, combo = plane_controls[key]
                if mode.currentData() == 'plane' and combo.count():
                    combo.setCurrentIndex(0)
        setattr(self, key, None)
        if key in ('target_selection', 'start_selection', 'second_selection'):
            setattr(self, key.replace('_selection', '_label'), None)
        if key == 'axis_selection':
            self.axis_label = None
        self.cancel_geometry_pick()
        button.setText('Select in scene')
        self.request_preview()

    def clear_profile_fields(self):
        if getattr(self, 'lock_profiles', False):
            return
        self.indices = ()
        self.index = None
        if hasattr(self, 'curves'):
            self.curves.clear()
            self._update_profile_count()
            self.manager.clear_temporary_face_profile()
        self.manager.selected_profile_indices.clear()
        self.manager._refresh_profile_selection()
        self.request_preview()

    def _clear_material_preview(self):
        for key in ('operation_added', 'operation_removed'):
            self.manager.plotter.remove_actor(key, render=False)
        for actor, opacity in getattr(self, '_opacities', {}).items():
            actor.GetProperty().SetOpacity(opacity)
        if hasattr(self, '_opacities'):
            self._opacities.clear()

    def _material_preview(self, result, body):
        from UI.model.solid_operations import _solid_result
        source = self.manager.current_part
        if not isinstance(source, cad.Shape) or not isinstance(result, cad.Shape):
            return False
        try:
            added, removed = (_solid_result(result.cut(source)), _solid_result(source.cut(result)))
            previews = [(name, b123d_to_pro_mesh(shape, .02, .15), color)
                        for name, shape, color in (('operation_added', added, '#43cbb7'),
                                                  ('operation_removed', removed, '#ef7d78'))
                        if shape is not None and shape.solids()]
        except (ValueError, RuntimeError):
            return False
        return self._show_material(previews, body)

    def _show_material(self, previews, body):
        if not previews or body is None:
            return False
        self.manager.plotter.remove_actor('extrude_preview', render=False)
        self._opacities[body] = body.GetProperty().GetOpacity()
        body.GetProperty().SetOpacity(.20)
        body.SetVisibility(True)
        for name, mesh, color in previews:
            self.manager.plotter.add_mesh(mesh, name=name, color=color, opacity=.82, pickable=False,
                                          reset_camera=False, render=False)
        return True

    def preview_mesh(self, shape):
        if (source := getattr(self.manager, 'reusable_display', lambda: None)()) is not None:
            # Large assemblies use the full-quality mesh here. Direct-mode
            # confirmation can install it without a second CAD conversion.
            self.prepared_display = DisplayMesh(shape, source)
            return self.prepared_display.mesh
        return b123d_to_pro_mesh(shape, 0.01, 0.1)

    def _add_result_mesh(self, mesh):
        return self.manager.plotter.add_mesh(mesh, name='extrude_preview', color='#5aade0',
                                             opacity=0.84, culling='back', smooth_shading=True,
                                             pickable=False, reset_camera=False, render=False)

    def _update_common_preview(self, *, live_geometry=False, discard_stale=False, waiting=False,
                               calculated=None, drawn=None):
        self.result_shape = None
        body = self.preview_body()
        if body is not None and not hasattr(self, '_body_original_visibility'):
            self._body_original_visibility = bool(body.GetVisibility())
        picking = getattr(self, 'picking_geometry', False) and not live_geometry
        if picking or waiting:
            if hasattr(self, 'show_changes'):
                self._clear_material_preview()
            self.manager.plotter.remove_actor('extrude_preview', render=False)
            if body is not None:
                body.SetVisibility(True if picking else self._body_original_visibility)
            self.message.setText(self.pick_instruction() if picking else '')
            if waiting:
                self._reviewed_scope_ids = None
                self.cut_scope_note.clear()
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            return
        try:
            shape = self.build_shape() if calculated is None else calculated.part
            if not self._result_preview_enabled():
                if hasattr(self,'show_changes'):
                    self._clear_material_preview()
                self.manager.plotter.remove_actor('extrude_preview',render=False)
                if body is not None:
                    body.SetVisibility(getattr(self,'_body_original_visibility',True))
                    if hasattr(self,'_body_original_opacity'):
                        body.GetProperty().SetOpacity(self._body_original_opacity)
                self.result_shape=shape
                self.message.clear()
                self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)
                return
            mesh = self.preview_mesh(shape) if calculated is None else calculated.display.mesh
            if (calculated is not None and body is not None and self._body_original_visibility
                    and self._face_profile_mode() and not self.show_changes.isChecked()):
                # The stock actor stays visible as context for face extrusions.
                # Only the exact changed solids need another GPU upload.
                mesh = getattr(calculated.display, 'changed_mesh', mesh)
            changes = False
            if (control := getattr(self, 'show_changes', None)) is not None:
                self._clear_material_preview()
                changes = control.isChecked() and (self._material_preview(shape, body) if calculated is None
                                                    else self._show_material(calculated.changes, body))
            if not changes:
                if drawn is None or self.manager.plotter.actors.get('extrude_preview') is not drawn:
                    self._add_result_mesh(mesh)
                if body is not None:
                    if live_geometry:
                        prop = body.GetProperty()
                        if not hasattr(self, '_body_original_opacity'):
                            self._body_original_opacity = prop.GetOpacity()
                        prop.SetOpacity(min(.22, self._body_original_opacity))
                        body.SetVisibility(self._body_original_visibility)
                    else:
                        body.SetVisibility(False)
            self.result_shape = shape
            if hasattr(self.manager, 'refresh_camera_clipping'): self.manager.refresh_camera_clipping()
            self.message.clear()
        except Exception as exc:
            self.message.setText(getattr(self,'text',str)(str(exc)))
            if discard_stale:
                self._clear_material_preview()
                self.manager.plotter.remove_actor('extrude_preview', render=False)
            if body is not None and 'extrude_preview' not in self.manager.plotter.actors and not getattr(self, '_opacities', {}):
                if live_geometry:
                    body.SetVisibility(self._body_original_visibility)
                else:
                    body.SetVisibility(True)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.result_shape is not None)

    def _finish_preview(self):
        if translate := getattr(self, 'panel_translate', None):
            translate(self)
        if self.handle is not None:
            self.handle.sync(render=False)
        self.manager.plotter.render()

    def cancel_geometry_pick(self):
        if not getattr(self, 'picking_geometry', False):
            return False
        self.picking_geometry = False
        for flag in ('picking_start', 'picking_second', 'picking_limit', 'picking_opposite_limit', 'picking_depth',
                     'picking_centers', 'neutral_pick', 'parting_pick'):
            if hasattr(self, flag):
                setattr(self, flag, False)
        if hasattr(self, '_show_sketch_lines') and isinstance(self, RevolveDialog):
            self._show_sketch_lines()
        self.update_preview()
        return True

    def pick_instruction(self):
        if self._picking_extrude_plane() is not None:
            return 'Click a visible named construction plane or choose one from the list.'
        if self.picking_start:
            return 'Click a planar start face in the scene.'
        if self.picking_second:
            return f'Click a face of the opposite target {self.second_target.currentData()}.'
        return f'Click a face of the target {self.target.currentData()} in the scene.'

    def extrusion_arguments(self):
        extent = self.extent.currentData()
        distance_mode = extent == 'distance'
        two = self.direction.currentData() == 'two'
        target = self.target_plane.currentData() if self.target.currentData() == 'plane' else self.target_selection
        return (self.indices, self.distance.value() if distance_mode else 0, self.operation.currentData(),
                self.effective_start_offset(), self.taper.value() if distance_mode else 0,
                distance_mode and self.direction.currentData() == 'symmetric',
                self.second_distance.value() if two and self.second_extent.currentData() == 'distance' else None,
                extent, target if extent == 'to_object' else None,
                self.reverse.isChecked() and (extent == 'to_object' or self.directional_through_all()
                                              or two and self.second_extent.currentData() == 'to_object'))

    def update_cut_visibility(self, hidden_body_ids):
        if self._hidden_cut_ids is None or hidden_body_ids is None:
            return
        hidden = frozenset(hidden_body_ids)
        if hidden == self._hidden_cut_ids:
            return
        self._hidden_cut_ids = hidden
        scope = self._active_body_policy()
        if self.component_review is not None or scope is not None and scope[1] == 'auto':
            self.request_preview()

    def active_body_scope_control(self):
        if self.component_review is not None:
            return None
        operation = self.operation.currentData()
        if operation == 'cut' and self.cut_scope_mode.count():
            return self.cut_scope_mode
        if operation == 'intersect' and self.directional_through_all() and self.intersect_scope_mode.count():
            return self.intersect_scope_mode
        return None

    def _active_body_policy(self):
        if (control := self.active_body_scope_control()) is None or chosen_body_indices(self.affected):
            return None
        mode = control.currentData()
        return (self.operation.currentData(), mode) if mode in ('auto', 'keep') else None

    def _scope_candidate_ids(self, operation, mode):
        if mode == 'keep':
            return self._saved_scopes[operation]['bodies']
        graph = getattr(self.manager, 'parametric_graph', None)
        base = self.manager.profile_operation_base()
        source = graph.results.get(base) if graph is not None else None
        names = graph.body_names.get(base, ()) if graph is not None else ()
        if source is None or not hasattr(source, 'solids') or len(names) != len(source.solids()):
            raise ValueError('The visible Extrude bodies could not be identified.')
        candidates = [name for name in names if name not in self._hidden_cut_ids]
        if not candidates:
            raise ValueError('Show at least one body before Auto-Select Extrude.')
        return candidates

    def build_shape(self):
        self._reviewed_scope_ids = None
        self.reviewed_extrusion = None
        self._reviewed_inputs = None
        self.cut_scope_note.clear()
        if not (self.indices or self.thin.isChecked() and self.curves):
            raise ValueError('Select a profile or planar face, or choose a sketch in the Browser or Timeline.')
        scope = self._active_body_policy()
        # A dense parametric face extrusion otherwise runs the same Boolean
        # twice, first for preview and again when appending the feature.
        graph = getattr(self.manager, 'parametric_graph', None)
        if (scope is None and graph is not None and type(self) is ExtrudeDialog
                and self.component_review is None and self.operation.currentData() != 'new_component'
                and not self.thin.isChecked() and self._face_profile_mode()
                and getattr(self.manager, 'marker_edit', None) is None
                and getattr(self.manager, 'reusable_display', lambda: None)() is not None
                and graph.latest_solid is self.manager.current_part):
            feature = self.manager.extrusion_feature(*self.extrusion_arguments(), **self.feature_options())
            candidate = graph.inserting(len(graph.features), [feature])
            if candidate.latest_solid_id != feature.id:
                raise ValueError('The selected profile could not be extruded.')
            self.reviewed_extrusion = graph, candidate, feature
            return candidate.latest_solid
        options = self.extrusion_options()
        if scope is None:
            return self.manager.build_extrusion(*self.extrusion_arguments(), **options)
        operation, mode = scope
        picked = self._scope_candidate_ids(operation, mode)
        options.update({f'{operation}_scope_body_ids': picked, f'capture_{operation}_scope': True})
        result, touched = self.manager.build_extrusion(*self.extrusion_arguments(), **options)
        self._reviewed_scope_ids = tuple(picked) if mode == 'keep' else tuple(touched)
        self.cut_scope_note.setText(f'{len(touched)} bodies lose material' if operation == 'cut'
                                    else f'{len(touched)} bodies intersect the extrusion')
        return result

    def commit_extrusion(self):
        manager = self.manager
        reviewed = getattr(self, 'reviewed_extrusion', None)
        inputs = getattr(self, '_reviewed_inputs', None) if reviewed is not None else None
        args, options = self.extrusion_arguments(), self.feature_options(defer_affected=inputs is not None)
        if reviewed is not None:
            original, candidate, feature = reviewed
            if (manager.parametric_graph is not original or manager.current_part is not original.latest_solid
                    or manager.active_component_occurrence is not None or manager.marker_edit is not None):
                raise ValueError('The model changed. Open Extrude again.')
            if inputs is not None:
                # The worker resolved the exact picks on this same stock.
                # Rebuilding their geometric references traverses every body.
                if (inputs != (original.evaluation_token, self._profile_inputs(), args[1:], options)
                        or candidate.latest_solid is not self.result_shape):
                    raise ValueError('The model changed. Open Extrude again.')
                matches = True
            else:
                current = manager.extrusion_feature(*args, **options)
                matches = current.parameters == feature.parameters and current.input_id == feature.input_id
            if candidate.latest_solid is self.result_shape and matches:
                prepared = getattr(self, 'prepared_display', None)
                manager.install_parametric_graph(candidate, prepared=prepared,
                                                 preserve_camera=hasattr(prepared, 'topology'))
                manager.parametric_sketch_id = None
                return
        manager.commit_parametric_extrusion(*args, **options)

    def directional_through_all(self):
        return bool(getattr(self, '_new_through_all', False) and (
            self.extent.currentData() == 'all' or self.direction.currentData() == 'two'
            and self.second_extent.currentData() == 'all'))

    def effective_start_offset(self):
        available = self.extent.currentData() != 'all' or self.direction.currentData() == 'two' or self.directional_through_all()
        return self.offset.value() if available and self.start.currentData() != 'profile' else 0.

    def distance_scale(self):
        return .5 if self.direction.currentData() == 'symmetric' and self.measurement.currentData() == 'whole' else 1.

    def extrusion_options(self, *, defer_affected=False):
        options = {'directional_all': True} if self.directional_through_all() else {}
        if self.distance_scale() == .5:
            options['distance_measurement'] = 'whole'
        if self.thin.isChecked():
            options.update(thickness=self.thickness.value(), wall=self.wall.currentData())
            if self.curves:
                self._refresh_tangent_chain()
                if self._chain_error is not None:
                    raise ValueError(self._chain_error)
                if self._chain_plan is not None:
                    options['curves'] = self._chain_plan.references
                    options['thin_tangent_chain'] = self._chain_plan.record()
                else:
                    options['curves'] = [list(ref) for ref in self.curves]
        mode = self.start.currentData()
        two = self.direction.currentData() == 'two'
        if self.extent.currentData() == 'to_object':
            if self.target_offset.value():
                options['target_offset'] = self.target_offset.value()
            extend = self.target_extend.currentData()
            if extend not in (None, 'to_target'):
                options['target_extend'] = extend
        if mode in ('face', 'plane') and (self.extent.currentData() != 'all' or two or self.directional_through_all()):
            start = self.start_selection if mode == 'face' else self.start_plane.currentData()
            if start is None:
                raise ValueError('Select the start object.')
            options['start'] = start
        if two:
            opposite = self.second_extent.currentData()
            options.update(second_extent=opposite, second_taper=self.second_taper.value() if opposite == 'distance' else 0.)
            if opposite == 'to_object':
                target = self.second_plane.currentData() if self.second_target.currentData() == 'plane' else self.second_selection
                if target is None:
                    raise ValueError('Select the opposite target object.')
                options['second_target'] = target
                if self.second_target_offset.value():
                    options['second_target_offset'] = self.second_target_offset.value()
                extend = self.second_target_extend.currentData()
                if extend not in (None, 'to_target'):
                    options['second_target_extend'] = extend
        elif self.direction.currentData() == 'symmetric' and self.extent.currentData() != 'distance':
            raise ValueError('Use Distance for a symmetric extrusion.')
        if self.component_review is not None and self.operation.currentData() in ('join','cut','intersect'):
            from UI.model.component_extrude_scope import COMPONENT_EXTRUDE_TARGET

            record=self.component_target.currentData()
            if record is None:
                raise ValueError('Select one owned target body for the component Extrude.')
            if self._hidden_cut_ids is not None and record['body'] in self._hidden_cut_ids:
                raise ValueError('Show the reviewed component Extrude target body before applying.')
            options[COMPONENT_EXTRUDE_TARGET]=record
        elif self.operation.currentData() not in ('new_body', 'new_component'):
            if defer_affected:
                if indices := chosen_body_indices(self.affected):
                    options['affected_face_indices'] = indices
            elif affected := chosen_body_faces(self.manager, self.affected):
                options['affected'] = affected
        return options

    def clear_preview(self, *args):
        self._stop_background_preview(interrupt=True)
        self._clear_tangent_chain_actor()
        if hasattr(self, '_distance_dragging'):
            self._distance_dragging = self._distance_drag_dirty = False
            self._clear_distance_guide()
            self._cached_guide = None
        self._restore_face_stock()
        automatic = getattr(self, '_automatic_profile', None)
        if (automatic is not None and args == (QtWidgets.QDialog.Rejected,)
                and self.manager.selected_profile_indices == [automatic]):
            self.manager.selected_profile_indices.clear()
            self.manager._refresh_profile_selection()
        if getattr(self, '_revealed_sketch', False):
            self.manager.finish_profile_visibility('extrude')
            self._revealed_sketch = False
        timer = getattr(self, '_preview_timer', None)
        if timer is not None:
            timer.stop()
        handle = getattr(self, 'handle', None)
        if handle is not None:
            handle.close()
            self.handle = None
        self.manager.plotter.remove_actor('extrude_preview', render=False)
        if hasattr(self, 'show_changes'):
            self._clear_material_preview()
        body = self.preview_body()
        if body is not None:
            body.SetVisibility(getattr(self, '_body_original_visibility', True))
        self.manager.plotter.render()


class RevolveDialog(ExtrudeDialog):
    SCENE_LIMITS = {'to_face': 'face', 'to_body': 'body', 'to_vertex': 'vertex'}
    parameter_fields = ('angle', 'second_angle')

    def __init__(self, manager, index, parent=None, *, axis=None, allow_active_component=False,
                 saved_component_scope=None, hidden_body_ids=None, translate=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.text = translate or str
        self.component_context=self.component_review=None
        self.component_owner=None
        self._hidden_revolve_ids=frozenset(hidden_body_ids or ())
        self.saved_component_scope=saved_component_scope
        targets=()
        active=getattr(manager,'active_component_occurrence',None)
        if (allow_active_component and active is not None) or saved_component_scope is not None:
            from UI.model.component_graph import active_component_creation
            from UI.model.component_extrude_scope import active_extrude_targets
            graph=manager.parametric_graph
            occurrence=active if saved_component_scope is None else saved_component_scope['occurrence']
            record=active_component_creation(graph,occurrence)
            if record is None or graph.latest_solid is not manager.current_part:
                raise ValueError('The modeling context changed. Open Revolve again.')
            self.component_owner=record[0]
            self.component_review=(graph,occurrence)
            if saved_component_scope is None:
                self.component_context=self.component_review
            elif saved_component_scope['component']!=self.component_owner:
                raise ValueError('The reviewed Revolve component owner changed.')
            if manager.current_part is not None:
                targets=active_extrude_targets(graph,occurrence)
        self.indices = tuple(index) if isinstance(index, (list, tuple)) else (index,)
        self.index = self.indices[0]
        self.result_shape = None
        self.handle = None
        self.picking_geometry = False
        self.picking_limit = False
        self.picking_opposite_limit = False
        self.limit_selection = None
        self._revolve_limit_pick_label = None
        self.axis_selection = None
        self.axis_label = None
        self.setWindowTitle('Revolve')
        self.setMinimumWidth(290)
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.profile_count = QtWidgets.QLabel()
        allow_clear(self.profile_count, self.clear_profile_fields)
        form.addRow('Profiles', self.profile_count)
        self.angle = self.number(360., -360., 360.)
        self.angle.setSuffix('°')
        self.second_angle = self.number(45., .001, 359.999)
        self.second_angle.setSuffix('°')
        self.direction = QtWidgets.QComboBox()
        directions=[('Partial','one'),('Full (360°)','full'),('Symmetric (angle per side)','symmetric'),('Two sides','two')]
        if self.component_review is None:
            directions += [('To face','to_face'),('To body','to_body'),('To plane','to_plane'),
                           ('To vertex','to_vertex'),('To surface','to_surface'),('To two surfaces','to_two_surfaces')]
        for label,key in directions:
            self.direction.addItem(label,key)
        self.pick_limit = QtWidgets.QPushButton('Select in scene')
        self.limit_plane = QtWidgets.QComboBox()
        self.limit_surface = QtWidgets.QComboBox()
        self.limit_surface.setObjectName('revolveLimitSurface')
        self.opposite_surface = QtWidgets.QComboBox()
        self.opposite_surface.setObjectName('revolveOppositeSurface')
        self.pick_opposite_surface = QtWidgets.QPushButton('Select in scene')
        self.pick_opposite_surface.setAutoDefault(False)
        self.flip_limit = QtWidgets.QCheckBox('Flip direction')
        self.axis = QtWidgets.QComboBox()
        self.axis.addItem('Sketch horizontal axis', 'horizontal')
        self.axis.addItem('Sketch vertical axis', 'vertical')
        self.axis.addItem('Straight sketch line', 'sketch_line')
        if self.component_review is None:
            self.axis.addItem('Straight edge or cylindrical face', 'model_geometry')
        if axis is not None:
            self.axis_selection, self.axis_label = axis
            kind = self.axis_selection['kind']
            self.axis.setCurrentIndex(self.axis.findData('sketch_line' if kind == 'sketch_curve' else 'model_geometry'))
        self.pick_axis = QtWidgets.QPushButton('Select in scene')
        self.pick_axis.setAutoDefault(False)
        self.project_axis = QtWidgets.QCheckBox('Project axis onto profile plane')
        self.operation = QtWidgets.QComboBox()
        ops=[('New body','new_body')]
        if self.component_review is None or targets:
            ops += [('Join','join'),('Cut','cut'),('Intersect','intersect')]
        if saved_component_scope is not None:
            # Changing from New Body to boolean (or the reverse) could leave
            # an existing body assignment pointing to a different result.
            want_new=saved_component_scope['body'] is None
            ops=[(label,key) for label,key in ops if (key=='new_body')==want_new]
        for label,key in ops:
            self.operation.addItem(label,key)
        self.affected = None if self.component_review is not None else body_scope_menu(manager,self.request_preview)
        self.component_target=QtWidgets.QComboBox(self)
        self.component_target.setObjectName('revolve-component-owned-body')
        self.component_target.addItem('Select an owned body',None)
        for i,record in targets:
            self.component_target.addItem(f'Body {i+1}',record)
        if saved_component_scope is not None and saved_component_scope['body'] is not None:
            chosen=self.component_target.findData(saved_component_scope)
            if chosen<1:
                raise ValueError('The reviewed Revolve target is missing.')
            self.component_target.setCurrentIndex(chosen)
        elif len(targets)==1:
            self.component_target.setCurrentIndex(1)
        self.add_preview_control(form)
        allow_clear(self.pick_axis, lambda: self.clear_pick_field(self.pick_axis, 'axis_selection'))
        allow_clear(self.pick_limit, lambda: self.clear_pick_field(self.pick_limit, 'limit_selection'))
        form.addRow('Axis', self.axis)
        form.addRow('Geometry', self.pick_axis)
        form.addRow(self.project_axis)
        form.addRow('Direction', self.direction)
        form.addRow('Angle', self.angle)
        form.addRow('Opposite angle', self.second_angle)
        form.addRow('Limit object', self.pick_limit)
        form.addRow('Limit plane', self.limit_plane)
        allow_clear(self.limit_surface,lambda:self.limit_surface.setCurrentIndex(0))
        form.addRow('Limit surface', self.limit_surface)
        allow_clear(self.opposite_surface, lambda: self.opposite_surface.setCurrentIndex(0))
        form.addRow('Opposite surface', self.opposite_surface)
        form.addRow('Pick opposite surface', self.pick_opposite_surface)
        form.addRow(self.flip_limit)
        form.addRow('Operation', self.operation)
        form.addRow('Owned target body',self.component_target)
        if self.affected is not None:
            form.addRow('Affected bodies', self.affected)
        layout.addLayout(form)
        self.form = form
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.angle.valueChanged.connect(self.request_preview)
        self.second_angle.valueChanged.connect(self.request_preview)
        self.configure_expressions()
        self.flip_limit.toggled.connect(self.request_preview)
        self.limit_plane.currentIndexChanged.connect(self.request_preview)
        self.limit_surface.currentIndexChanged.connect(self.request_preview)
        self.opposite_surface.currentIndexChanged.connect(self.request_preview)
        self.direction.currentIndexChanged.connect(self._limit_mode_changed)
        self.pick_limit.clicked.connect(lambda: self._toggle_limit_picker())
        self.pick_opposite_surface.clicked.connect(lambda: self._toggle_limit_picker(opposite=True))
        self.axis.currentIndexChanged.connect(self._axis_mode_changed)
        self.pick_axis.clicked.connect(self._toggle_axis_picker)
        self.project_axis.toggled.connect(self.request_preview)
        self.operation.currentIndexChanged.connect(self.request_preview)
        self.component_target.currentIndexChanged.connect(self.request_preview)
        self.finished.connect(self.clear_preview)
        self.update_preview()
        try:
            self.handle = create_operation_handles(self, [(self.angle, 'revolve', True)])
        except (AttributeError, RuntimeError, ValueError):
            self.handle = None

    def update_cut_visibility(self,hidden_ids):
        self._hidden_revolve_ids=frozenset(hidden_ids or ())
        self.request_preview()

    def build_shape(self):
        if self.component_context is not None and (self.manager.parametric_graph is not self.component_context[0]
                or self.manager.active_component_occurrence!=self.component_context[1]):
            raise ValueError('The modeling context changed. Open Revolve again.')
        return self.manager.build_revolution(self.profile_selection(), self.current_axis(),
                                             self.effective_angle(), self.operation.currentData(), **self.revolution_options())

    def effective_angle(self):
        return 360. if self.direction.currentData() == 'full' else self.angle.value()

    def profile_selection(self):
        return self.indices[0] if len(self.indices) == 1 else self.indices

    def feature_options(self):
        options = self.revolution_options()
        direction = self.direction.currentData()
        names = ('angle', 'second_angle') if direction == 'two' else ('angle',) if direction in ('one', 'symmetric') else ()
        expressions = self.saved_expressions(names)
        if direction == 'symmetric' and 'angle' in expressions:
            expressions['second_angle'] = expressions['angle']
        options['expressions'] = expressions
        if self.component_context is not None:
            options['component_context']=self.component_context
        return options

    def revolution_options(self):
        direction = self.direction.currentData()
        options = {}
        if self.project_axis.isChecked():
            options['project_axis'] = True
        if direction == 'full':
            options['full_revolution'] = True
        elif direction == 'symmetric':
            options['second_angle'] = self.angle.value()
        elif direction == 'two':
            options['second_angle'] = self.second_angle.value()
        elif direction == 'to_two_surfaces':
            target, opposite = self.limit_surface.currentData(), self.opposite_surface.currentData()
            if target is None or opposite is None:
                raise ValueError(self.text('Select a finite stopping surface for each Revolve side.'))
            if target == opposite:
                raise ValueError(self.text('Choose two different finite stopping surfaces for the two Revolve sides.'))
            options.update(target=target, opposite_target=opposite, reverse=self.flip_limit.isChecked())
        elif direction in ('to_plane','to_surface') or direction in self.SCENE_LIMITS:
            limit = (self.limit_plane.currentData() if direction=='to_plane' else
                     self.limit_surface.currentData() if direction=='to_surface' else self.limit_selection)
            if limit is None:
                raise ValueError('Select the revolution limit.')
            options.update(target=limit, reverse=self.flip_limit.isChecked())
        if self.component_review is not None:
            from UI.model.component_revolve_scope import COMPONENT_REVOLVE_SCOPE
            occurrence=self.component_review[1]
            record={'component':self.component_owner,'occurrence':occurrence,'body':None}
            if self.operation.currentData()!='new_body':
                record=self.component_target.currentData()
                if record is None or record['body'] in self._hidden_revolve_ids:
                    raise ValueError('Select one visible owned target body for the component Revolve.')
            options[COMPONENT_REVOLVE_SCOPE]=record
        elif self.operation.currentData() != 'new_body' and (affected := chosen_body_faces(self.manager, self.affected)):
            options['affected'] = affected
        return options

    def _limit_mode_changed(self):
        self.picking_limit = self.picking_geometry = self.picking_opposite_limit = False
        self._show_sketch_lines()
        direction = self.direction.currentData()
        if direction in self.SCENE_LIMITS and self.limit_selection and self.limit_selection['kind'] != self.SCENE_LIMITS[direction]:
            self.limit_selection = None
            self._revolve_limit_pick_label = None
            self.pick_limit.setText(self.text('Select in scene'))
        if direction == 'to_plane' and not self.limit_plane.count():
            self.limit_plane.addItem('Select a plane', None)
            for label, selection in self.manager.extrusion_planes():
                self.limit_plane.addItem(label, selection)
        if direction in ('to_surface', 'to_two_surfaces'):
            available = self.manager.revolution_surfaces()
            for selector in (self.limit_surface, self.opposite_surface):
                if not selector.count():
                    selector.addItem(self.text('Select a stopping surface'), None)
                    for label, selection in available:
                        selector.addItem(label, selection)
        self.request_preview()

    def _toggle_limit_picker(self, *, opposite=False):
        direction = self.direction.currentData()
        if opposite and direction != 'to_two_surfaces':
            return
        if direction not in ('to_surface', 'to_two_surfaces') and direction not in self.SCENE_LIMITS:
            return
        self.picking_limit = not self.picking_limit or self.picking_opposite_limit != opposite
        self.picking_opposite_limit = opposite and self.picking_limit
        self.picking_geometry = self.picking_limit
        self._show_sketch_lines()
        self.update_preview()

    def current_axis(self):
        mode = self.axis.currentData()
        return mode if mode in ('horizontal', 'vertical') else self.axis_selection

    def _axis_mode_changed(self, *args):
        self.axis_selection = self.axis_label = None
        self.picking_geometry = False
        self.picking_limit = self.picking_opposite_limit = False
        self._show_sketch_lines()
        self.request_preview()

    def _show_sketch_lines(self):
        self.manager.plotter.remove_actor('revolve_axis_candidates', render=False)
        if self.index is not None and self.picking_geometry and not self.picking_limit and self.axis.currentData() == 'sketch_line':
            segments = self.manager.sketch_axis_segments(self.index)
            if segments:
                points = np.array([point for _, segment in segments for point in segment])
                self.manager.plotter.add_lines(points, name='revolve_axis_candidates', color='#f39c12', width=3)

    def _toggle_axis_picker(self):
        was_axis_pick = self.picking_geometry and not self.picking_limit
        self.picking_limit = self.picking_opposite_limit = False
        self.picking_geometry = not was_axis_pick
        self._show_sketch_lines()
        self.update_preview()

    def pick_instruction(self):
        if self.picking_limit:
            direction = self.direction.currentData()
            if direction in ('to_surface', 'to_two_surfaces'):
                if self.picking_opposite_limit:
                    return self.text('Click the visible stopping surface for the opposite side.')
                return self.text('Click a visible named stopping surface or choose it from the list.')
            kind = self.SCENE_LIMITS[direction]
            if kind == 'body':
                return 'Click a face of the body that stops the revolution.'
            return f'Click a limit {kind} in the scene.'
        if self.axis.currentData() == 'sketch_line':
            return 'Click a highlighted straight line in the sketch.'
        return 'Click a straight model edge or a cylindrical face.'

    def scene_click(self):
        if not self.picking_geometry:
            if self.manager._select_profile(toggle=True):
                self.indices = self.manager.extrusion_profile_indices()
                self.index = self.indices[0] if self.indices else None
                self.request_preview()
            return
        if self.picking_limit:
            direction = self.direction.currentData()
            if direction in ('to_surface', 'to_two_surfaces'):
                selector, other = ((self.opposite_surface, self.limit_surface) if self.picking_opposite_limit
                                   else (self.limit_surface, self.opposite_surface))
                skip = other.currentData() if direction == 'to_two_surfaces' else None
                matches = {i: selector.itemData(i) for i in range(1, selector.count()) if selector.itemData(i) != skip}
                index = self.manager.pick_revolution_surface(matches)
                if index not in matches:
                    self.message.setText(self.pick_instruction())
                    return
                self.picking_limit = self.picking_geometry = self.picking_opposite_limit = False
                selector.setCurrentIndex(index)
                self.request_preview()
                return
            kind = self.SCENE_LIMITS[direction]
            try:
                if kind == 'vertex':
                    self.limit_selection, index = self.manager.pick_revolution_vertex()
                else:
                    self.limit_selection, index = self.manager.pick_extrusion_target(kind)
            except ValueError as exc:
                self.message.setText(str(exc))
                return
            self.picking_limit = self.picking_geometry = False
            label = f'Body at face {index + 1}' if kind == 'body' else f'{kind.title()} {index + 1}'
            self._revolve_limit_pick_label = f'{label} · Change'
            self.pick_limit.setText(self._revolve_limit_pick_label)
            self.request_preview()
            return
        try:
            self.axis_selection, self.axis_label = self.manager.pick_revolution_axis(
                self.index, self.axis.currentData() == 'sketch_line')
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self.picking_geometry = False
        self._show_sketch_lines()
        self.request_preview()

    def clear_preview(self, *args):
        self.manager.plotter.remove_actor('revolve_axis_candidates', render=False)
        super().clear_preview(*args)

    def update_preview(self, *args):
        self.profile_count.setText(f'{len(self.indices)} selected · Click profiles in the scene')
        custom = self.axis.currentData() in ('sketch_line', 'model_geometry')
        direction = self.direction.currentData()
        surface_mode = direction in ('to_surface', 'to_two_surfaces')
        paired = direction == 'to_two_surfaces'
        limited = direction == 'to_plane' or surface_mode or direction in self.SCENE_LIMITS
        self.form.setRowVisible(self.pick_axis, custom)
        self.form.setRowVisible(self.angle, not limited and direction != 'full')
        self.form.setRowVisible(self.second_angle, direction == 'two')
        self.form.setRowVisible(self.pick_limit, direction in self.SCENE_LIMITS or surface_mode)
        self.form.setRowVisible(self.pick_opposite_surface, paired)
        if self.picking_limit and not self.picking_opposite_limit:
            self.pick_limit.setText(self.text('Cancel selection'))
        elif surface_mode:
            self.pick_limit.setText(self.text('Select in scene'))
        elif self.limit_selection is not None and direction in self.SCENE_LIMITS:
            index_label = self._revolve_limit_pick_label
            self.pick_limit.setText(index_label or 'Saved limit · Change')
        else:
            self.pick_limit.setText(self.text('Select in scene'))
        self.form.setRowVisible(self.limit_plane, direction == 'to_plane')
        self.form.setRowVisible(self.limit_surface, surface_mode)
        self.form.setRowVisible(self.opposite_surface, paired)
        self.pick_opposite_surface.setText(self.text(
            'Cancel selection' if self.picking_limit and self.picking_opposite_limit else 'Select in scene'))
        self.form.setRowVisible(self.flip_limit, limited)
        self.form.setRowVisible(self.component_target,self.component_review is not None and self.operation.currentData()!='new_body')
        self.form.setRowVisible(self.project_axis,self.component_review is None)
        if self.affected is not None:
            self.form.setRowVisible(self.affected, self.operation.currentData() != 'new_body')
        label = f'{self.axis_label} · Change' if self.axis_label else 'Select in scene'
        self.pick_axis.setText('Cancel selection' if self.picking_geometry and not self.picking_limit else label)
        self.pick_axis.setEnabled(bool(self.indices))
        self.angle.setEnabled(not limited and direction != 'full' and not self.picking_geometry
                              and self.current_axis() is not None)
        self._update_common_preview(discard_stale=surface_mode)
        self._finish_preview()

class PrimitiveDialog(ExtrudeDialog):
    """A centered solid primitive with a live preview."""
    def __init__(self, manager, kind, parent=None, *, parametric=False, context_name=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.manager = manager
        self.kind = kind
        self.graph = manager.parametric_graph if parametric else None
        self.component_occurrence = manager.active_component_occurrence if parametric else None
        self.model_dimension_scope = self.graph.model_dimensions_for() if self.graph is not None else {}
        self.primitive_candidate = None
        self.inline_fields = []
        self._inline_plan = None
        self.result_shape = None
        self.handle = None
        self.setWindowTitle(kind.capitalize())
        self.setMinimumWidth(300)
        layout = QtWidgets.QVBoxLayout(self)
        if context_name is not None:
            context = QtWidgets.QLabel(f'{context_name} — positions use root XYZ.')
            context.setTextFormat(QtCore.Qt.PlainText)
            context.setWordWrap(True)
            layout.addWidget(context)
        form = QtWidgets.QFormLayout()
        labels = {'box': ('Length', 'Width', 'Height'),
                  'cylinder': ('Radius', 'Height'), 'sphere': ('Radius',),
                  'cone': ('Bottom radius', 'Top radius', 'Height'),
                  'torus': ('Major radius', 'Tube radius')}[kind]
        self.dimensions = []
        self.position = []
        unit = getattr(manager, 'document_units', 'mm')
        for index, label in enumerate(labels):
            default = 0. if kind == 'cone' and index == 1 else 3. if kind == 'torus' and index == 1 else 10.
            control = self.number(default, 0., 1000000.)
            control.set_length_unit(unit)
            self.dimensions.append(control)
            self._add_primitive_field(form, label, control, unit)
        for label in ('Center X', 'Center Y', 'Center Z'):
            control = self.number(0., -1000000., 1000000.)
            control.set_length_unit(unit)
            self.position.append(control)
            self._add_primitive_field(form, label, control, unit)
        self.operation = QtWidgets.QComboBox()
        options = [('New body', 'new_body')]
        if not parametric:
            options += [('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')]
        for label, key in options:
            self.operation.addItem(label, key)
        form.addRow('Operation', self.operation)
        self.add_result_preview_control(form)
        layout.addLayout(form)
        if self.model_dimension_scope:
            names = sorted(self.model_dimension_scope, key=lambda name: int(name[1:]))
            hint = QtWidgets.QLabel('Available model dimensions: ' + ', '.join(names[:8])
                                   + ('…' if len(names) > 8 else ''))
            hint.setTextFormat(QtCore.Qt.PlainText)
            hint.setWordWrap(True)
            hint.setToolTip(', '.join(names))
            layout.addWidget(hint)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for control in self.dimensions + self.position:
            control.valueChanged.connect(self.request_preview)
        self.operation.currentIndexChanged.connect(self.request_preview)
        self.finished.connect(self.clear_preview)
        self.update_preview()
        axes = {'box': ('X', 'Y', 'Z'), 'cylinder': ('X', 'Z'), 'sphere': ('X',),
                'cone': ('X', 'Y', 'Z'), 'torus': ('X', 'Y')}[kind]
        try:
            self.handle = create_operation_handles(self, [(field, axis, False) for field, axis in zip(self.dimensions, axes)])
        except (AttributeError, RuntimeError, ValueError):
            self.handle = None

    def _add_primitive_field(self, form, label, control, unit):
        if self.graph is None:
            form.addRow(label, control)
            return
        from UI.main.inline_dimension_field import InlineDimensionField

        control.variables = self.graph.values_for() | self.model_dimension_scope
        inline = InlineDimensionField(control, label, unit, self.request_preview)
        self.inline_fields.append(inline)
        form.addRow(label, inline)

    def _prepare_inline_primitive(self):
        from UI.model.inline_parameters import prepare_inline_parameters, reserved_reference_names

        # Do not involve the parameter machinery when numeric fields are unchanged.
        if not any(field.toggle.isChecked() or field.number.stored_expression() for field in self.inline_fields):
            return None
        parameters = self.graph.parameters
        measurements = {name: value for name, value in self.graph.values_for().items() if name not in parameters}
        return prepare_inline_parameters(parameters, [field.input() for field in self.inline_fields],
                                         scoped_values=measurements | self.model_dimension_scope,
                                         reserved_names=reserved_reference_names(self.graph))

    def primitive_parameters(self):
        return ([control.value() for control in self.dimensions], [control.value() for control in self.position])

    def build_shape(self):
        self._inline_plan = None
        plan = self._prepare_inline_primitive()
        boundary = len(self.dimensions)
        arguments = self.primitive_parameters() if plan is None else (plan.values[:boundary], plan.values[boundary:])
        shape = self.manager.build_primitive(self.kind, *arguments, self.operation.currentData())
        self._inline_plan = plan
        return shape

    def accept(self):
        if self.graph is None:
            return super().accept()
        for control in self.dimensions + self.position:
            if control.isEnabled():
                if not control.hasAcceptableInput():
                    control.setFocus()
                    return
                displayed = control.prefix() + control.textFromValue(control.value()) + control.suffix()
                if control.lineEdit().text() != displayed:
                    control.interpretText()
        if not self.flush_preview():
            self.update_preview()
        if self.result_shape is None:
            return
        try:
            if (self.manager.parametric_graph is not self.graph
                    or self.manager.current_part is not self.graph.latest_solid
                    or self.manager.active_component_occurrence != self.component_occurrence):
                raise ValueError('The modeling context changed. Open the primitive command again.')
            if (plan := self._inline_plan) is not None:
                from UI.model.component_graph import build_component_primitive

                boundary = len(self.dimensions)
                self.primitive_candidate = build_component_primitive(
                    self.graph, self.component_occurrence, self.kind,
                    list(plan.arguments[:boundary]), list(plan.arguments[boundary:]), parameters=plan.parameters)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return
        QtWidgets.QDialog.accept(self)

    def update_preview(self, *args):
        self._update_common_preview(discard_stale=True)
        self._finish_preview()


class TransformDialog(ExtrudeDialog):
    """Transform all bodies or an explicit selection of solid bodies."""
    MANUAL_MOVE_MODES = ('free', 'translate', 'rotate')

    def __init__(self, manager, kind, parent=None, *, translate=None, align=False, open_faces=None):
        from UI.model import transforms
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.kind, self.transforms = manager, kind, transforms
        self.translate = translate if translate is not None else lambda text: text
        self.align_command = align
        self.open_faces = open_faces if kind == 'move' and not align else None
        self.result_shape = None
        self._move_display = MoveDisplayPreview(manager) if kind == 'move' else None
        self._move_exact_key = None
        self.handle = None
        if kind == 'move':
            self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(self.translate('Align' if align else {'move': 'Move / Copy', 'scale': 'Scale', 'mirror': 'Mirror',
                             'rectangular': 'Rectangular pattern', 'circular': 'Circular pattern'}[kind]))
        self.setMinimumWidth(300)
        layout = QtWidgets.QVBoxLayout(self)
        if kind != 'move':
            description = QtWidgets.QLabel('Select a face before opening this dialog to target its body.')
            description.setWordWrap(True)
            layout.addWidget(description)
        form = QtWidgets.QFormLayout()
        self.controls = {}
        self.selected_body = None if kind == 'move' else manager.selected_body_index()
        self.picking_geometry = False
        self.scope = QtWidgets.QComboBox()
        if kind == 'move':
            self.target_face_index = manager.selected_face_id
            self._move_handle_attempted = False
            self._move_handle_mode = None
            self._move_collecting = False
            self._move_pick_actor = None
            self._move_pick_key = ()
            self._move_bodies = tuple(manager.current_part.solids()) if manager.current_part is not None else ()
            self._move_target_cache = None
            self._move_selected = self._initial_move_targets()
            self.selected_body = min(self._move_selected, default=None)
            self.scope.addItem(self.translate('Selected bodies'), 'selected')
            if not align:
                self.scope.addItem(self.translate('All bodies'), 'all')
            self._body_move_scope_index = self.scope.currentIndex()
            if self.open_faces is not None:
                self.scope.addItem(self.translate('Faces'), 'faces')
            self.picking_geometry = bool(self._move_bodies) and not self._move_selected
            self.scope.currentIndexChanged.connect(self.change_move_scope)
        else:
            self.scope.addItem(self.translate('All bodies'), 'all')
            if self.selected_body is not None:
                self.scope.addItem('Selected body', 'selected')
                self.scope.setCurrentIndex(1)
            self.scope.currentIndexChanged.connect(self.request_preview)
        if not align:
            form.addRow(self.translate('Move Object' if self.open_faces is not None else 'Target'), self.scope)
        if kind == 'move':
            self.body_button = QtWidgets.QPushButton()
            self.body_button.clicked.connect(self.toggle_move_pick)
            allow_clear(self.body_button, self.clear_move_target)
            form.addRow(self.translate('Bodies'), self.body_button)
            self.form = form
        def number(key, label, value=0., minimum=-1000000., maximum=1000000., *, on_change=None):
            widget = self.number(value, minimum, maximum)
            widget.valueChanged.connect(on_change or self.request_preview)
            self.controls[key] = widget
            form.addRow(label, widget)
        def integer(key, label, value):
            widget = QtWidgets.QSpinBox()
            widget.setRange(1, 100)
            widget.setValue(value)
            widget.valueChanged.connect(self.request_preview)
            self.controls[key] = widget
            form.addRow(label, widget)
        def copy_option(default=False):
            widget = QtWidgets.QCheckBox('Create Copy' if kind == 'move' else 'Keep original bodies')
            widget.setChecked(default)
            widget.toggled.connect(self.request_preview)
            self.controls['copy'] = widget
            form.addRow(widget)
        if kind == 'move':
            self.move_mode = QtWidgets.QComboBox()
            if align:
                self.move_mode.addItem(self.translate('Align'), 'align')
                self.move_mode.hide()
                self.align_geometry = QtWidgets.QComboBox()
                self.align_geometry.addItem(self.translate('Planar faces'), 'face')
                self.align_geometry.addItem(self.translate('Straight edges'), 'edge')
                self.align_geometry.addItem(self.translate('Solid vertices'), 'vertex')
                self.align_geometry.addItem(self.translate('Circular rims'), 'circle')
                self.align_geometry.addItem(self.translate('Coordinate systems'), 'frame')
                self.align_geometry.setToolTip(self.translate('Choose the same geometry type on the moving and stationary bodies.'))
                form.addRow(self.translate('Align geometry'), self.align_geometry)
                self.align_geometry.currentIndexChanged.connect(self.change_align_geometry)
                self.align_fixed_source = QtWidgets.QComboBox()
                form.addRow(self.translate('Source frame'), self.align_fixed_source)
                self.align_fixed_target = QtWidgets.QComboBox()
                form.addRow(self.translate('Destination reference'), self.align_fixed_target)
                self._populate_align_fixed_target()
                self.align_fixed_source.currentIndexChanged.connect(self.change_align_fixed_source)
                self.align_fixed_target.currentIndexChanged.connect(self.change_align_fixed_target)
            else:
                self.move_mode_row = QtWidgets.QWidget(self)
                self.move_mode_row.setAccessibleName(self.translate('Move Type'))
                options = QtWidgets.QHBoxLayout(self.move_mode_row)
                options.setContentsMargins(0, 0, 0, 0)
                options.setSpacing(2)
                self.move_mode_group = QtWidgets.QButtonGroup(self.move_mode_row)
                for title, key, icon in (('Free Move', 'free', 'move'),
                                         ('Translate', 'translate', 'move_linear'),
                                         ('Rotate', 'rotate', 'move_rotation'),
                                         ('Point to Point', 'points', 'move_between_points'),
                                         ('Point to Position', 'position', 'move_absolute_position')):
                    label = self.translate(title)
                    index = self.move_mode.count()
                    self.move_mode.addItem(label, key)
                    button = QtWidgets.QToolButton(self.move_mode_row)
                    button.setIcon(tool_icon(icon))
                    button.setIconSize(QtCore.QSize(22, 22))
                    button.setText(label)
                    tip = self.translate('Drag the center grip to move parallel to the view.') if key == 'free' else ''
                    button.setToolTip(f'{label}\n{tip}' if tip else label)
                    button.setAccessibleName(label)
                    button.setCheckable(True)
                    button.setChecked(index == 0)
                    self.move_mode_group.addButton(button, index)
                    options.addWidget(button)
                options.addStretch(1)
                self.move_mode.setParent(self)
                self.move_mode.hide()
                self.move_mode_group.idClicked.connect(self.move_mode.setCurrentIndex)
                self.move_mode.currentIndexChanged.connect(
                    lambda index: self.move_mode_group.button(index).setChecked(True) if index >= 0 else None)
                form.addRow(self.translate('Move Type'), self.move_mode_row)
            self.move_mode.currentIndexChanged.connect(self.change_move_mode)
            self.move_anchors = {'origin': None, 'destination': None, 'pivot': None}
            self._move_pivot_ghost = None
            self.move_pivot_set = False
            self._move_pivot = (0., 0., 0.)
            self._move_pivot_targets = None
            self._move_offset_residual = [0., 0., 0.]
            self._rotate_pivot_compensation = (0., 0., 0.)
            self.move_anchor_buttons = {}
            self.move_anchor_actors = []
            self.move_anchor_pick = None
            self.move_anchor_markers = ()
            labels = ('Source Face', 'Destination Face') if align else ('Source Point', 'Destination Point')
            for key, title in zip(('origin', 'destination'), labels):
                button = self.move_anchor_buttons[key] = QtWidgets.QPushButton()
                button.clicked.connect(lambda checked=False, role=key: self.select_move_anchor(role))
                allow_clear(button, lambda role=key: self.clear_move_anchor(role))
                form.addRow(self.translate(title), button)
            for axis in 'XYZ':
                number('t' + axis, self.translate('Destination ' + axis))
            for index, axis in enumerate('XYZ'):
                number('d' + axis, 'Translation ' + axis,
                       on_change=lambda _value, key=index: self._edit_move_offset(key))
            for axis in 'XYZ': number('r' + axis, 'Rotation ' + axis + ' (°)', 0, -360, 360)
            self.pivot_button = QtWidgets.QPushButton()
            self.pivot_button.clicked.connect(lambda: self.select_move_anchor('pivot'))
            self.pivot_button.setToolTip(self.translate('Move the rotation center without moving the bodies.'))
            form.addRow(self.translate('Rotation pivot'), self.pivot_button)
            for axis in 'XYZ':
                number('p' + axis, 'Pivot ' + axis, on_change=self._edit_move_pivot)
                self.controls['p' + axis].setToolTip(self.pivot_button.toolTip())
            copy_option()
            self.referenced_move = None
            if not align:
                from UI.main.referenced_move_controls import ReferencedMoveControls
                self.referenced_move = ReferencedMoveControls(self, form)
            if align:
                hidden_copy = self.controls['copy']
                form.setRowVisible(hidden_copy, False)
                hidden_copy.setEnabled(False)
                flip = self.controls['flip'] = QtWidgets.QCheckBox(self.translate('Flip'))
                flip.setToolTip(self.translate('Point both face normals in the same direction.'))
                flip.toggled.connect(self.request_preview)
                form.addRow(flip)
                self.align_roll = 0
                roll = self.controls['align_roll'] = QtWidgets.QPushButton(self.translate('Angle: {degrees}°').format(degrees=0))
                roll.setToolTip(self.translate('Click to rotate another 90° about the aligned direction.'))
                roll.clicked.connect(self.cycle_align_angle)
                form.addRow(roll)
        elif kind == 'scale':
            mode = self.controls['scale_mode'] = QtWidgets.QComboBox()
            mode.addItem(self.translate('Uniform'), 'uniform')
            mode.addItem(self.translate('Non Uniform'), 'non_uniform')
            form.addRow(self.translate('Scale Type'), mode)
            number('factor', self.translate('Scale factor'), 1., 0., 1000000.)
            for axis in 'XYZ':
                number('factor' + axis, self.translate('Scale factor ' + axis), 1., 0., 1000000.)
            self._scale_form = form
            self.sync_scale_rows()
            mode.currentIndexChanged.connect(self.change_scale_mode)
            for axis in 'XYZ': number('p' + axis, 'Center ' + axis)
            copy_option()
        elif kind == 'mirror':
            self.mirror_face_index = None
            self.target_face_index = manager.selected_face_id
            mode = self.controls['plane'] = QtWidgets.QComboBox()
            for name in ('XY', 'XZ', 'YZ'):
                mode.addItem(name, name)
            mode.addItem(self.translate('Planar face'), 'face')
            graph = manager.parametric_graph
            for label, selection in manager.extrusion_planes():
                if graph is None or 'feature_id' in selection:
                    mode.addItem(label, selection)
            self.mirror_form = form
            self.mirror_face_button = QtWidgets.QPushButton()
            self.mirror_face_button.clicked.connect(self.toggle_mirror_face)
            allow_clear(self.mirror_face_button, self.clear_mirror_face)
            form.addRow(self.translate('Mirror plane'), mode)
            form.addRow(self.translate('Reference face'), self.mirror_face_button)
            mode.currentIndexChanged.connect(self.change_mirror_plane)
            self.sync_mirror_face_row()
            number('offset', 'Plane offset')
            copy_option(True)
        elif kind == 'rectangular':
            self.target_face_index = manager.selected_face_id
            self.rectangular_form = form
            self.rectangular_edge_pick = None
            self.rectangular_edge_indices = {'X': None, 'Y': None}
            self.rectangular_edge_buttons = {}
            for direction, default_count in (('X', 2), ('Y', 1)):
                mode = self.controls['axis' + direction] = QtWidgets.QComboBox()
                for name in ('X', 'Y', 'Z'):
                    mode.addItem(name, name)
                mode.setCurrentIndex(mode.findData(direction))
                mode.addItem(self.translate('Straight edge'), 'edge')
                graph = manager.parametric_graph
                if graph is not None:
                    for index, feature in enumerate(graph.features, start=1):
                        if isinstance(graph.results.get(feature.id), cad.Axis):
                            mode.addItem(f'{index}. {feature.name}', {'kind': 'datum_axis', 'feature_id': feature.id})
                button = self.rectangular_edge_buttons[direction] = QtWidgets.QPushButton()
                button.clicked.connect(lambda checked=False, key=direction: self.toggle_rectangular_edge(key))
                allow_clear(button, lambda key=direction: self.clear_rectangular_edge(key))
                form.addRow(self.translate('Direction ' + direction), mode)
                form.addRow(self.translate('Reference edge'), button)
                key = direction.lower()
                integer('n' + key, self.translate('Total count ' + direction), default_count)
                self.controls['n' + key].setToolTip(self.translate('Total instances on this axis, including the original.'))
                distribution = self.controls['distribution_' + key] = QtWidgets.QComboBox()
                distribution.addItem(self.translate('Spacing'), 'spacing')
                distribution.addItem(self.translate('Extent'), 'extent')
                distribution.setToolTip(self.translate('Spacing is between copies. Extent is the full end-to-end distance.'))
                form.addRow(self.translate('Distribution ' + direction), distribution)
                number('d' + key, self.translate('Spacing ' + direction), 20.)
                symmetric = self.controls['symmetric_' + key] = QtWidgets.QCheckBox(self.translate('Symmetric ' + direction))
                symmetric.setToolTip(self.translate('Keep the original in the middle. An active symmetric direction needs an odd count.'))
                symmetric.toggled.connect(self.request_preview)
                form.addRow(symmetric)
                distribution.currentIndexChanged.connect(lambda index, key=direction: self.change_rectangular_distribution(key))
                mode.currentIndexChanged.connect(lambda index, key=direction: self.change_rectangular_axis(key))
            self.sync_rectangular_axis_rows()
        else:
            integer('count', 'Count', 4)
            number('angle', 'Total angle (°)', 360., -360., 360.)
            self.circular_edge_index = None
            self.target_face_index = manager.selected_face_id
            mode = self.controls['axis'] = QtWidgets.QComboBox()
            for name in ('Z', 'X', 'Y'):
                mode.addItem(name, name)
            mode.addItem(self.translate('Straight edge'), 'edge')
            graph = manager.parametric_graph
            if graph is not None:
                for index, feature in enumerate(graph.features, start=1):
                    if isinstance(graph.results.get(feature.id), cad.Axis):
                        mode.addItem(f'{index}. {feature.name}', {'kind': 'datum_axis', 'feature_id': feature.id})
            self.circular_form = form
            self.circular_edge_button = QtWidgets.QPushButton()
            self.circular_edge_button.clicked.connect(self.toggle_circular_edge)
            allow_clear(self.circular_edge_button, self.clear_circular_edge)
            form.addRow(self.translate('Axis'), mode)
            form.addRow(self.translate('Reference edge'), self.circular_edge_button)
            for axis in 'XYZ':
                number('p' + axis, 'Center ' + axis)
            mode.currentIndexChanged.connect(self.change_circular_axis)
            self.sync_circular_axis_rows()
        layout.addLayout(form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        if self.kind == 'move':
            self.finished.connect(self._clear_move_pick_highlight)
        self.finished.connect(self.clear_preview)
        self.update_preview()
        if self.kind == 'move':
            return  # Move handles are created by update_preview when the target is ready.
        try:
            if self.kind == 'scale':
                self.handle = ParameterHandles(self, 'scale')
            elif self.kind == 'mirror':
                self.handle = create_operation_handles(self, [(self.controls['offset'], 'mirror', False)])
            elif self.kind == 'rectangular':
                self.handle = create_operation_handles(self, [(self.controls['dx'], 'X', False), (self.controls['dy'], 'Y', False)])
            else:
                self.handle = create_operation_handles(self, [(self.controls['angle'], 'pattern', True)])
        except (AttributeError, RuntimeError, ValueError):
            self.handle = None

    def _sync_move_handles(self):
        mode = self.move_mode.currentData()
        ready = (mode in self.MANUAL_MOVE_MODES and not self.picking_geometry
                 and not (self.referenced_move is not None and self.referenced_move.active())
                 and self.move_anchor_pick != 'pivot' and bool(self.move_target_indices()))
        if not ready or mode != self._move_handle_mode:
            if self.handle is not None:
                self.handle.close()
                self.handle = None
            self._move_handle_attempted = False
        self._move_handle_mode = mode if ready else None
        if ready and self.handle is None and not self._move_handle_attempted:
            self._move_handle_attempted = True
            try:
                self.manager._viewport_overlay_renderer()
                if mode == 'rotate':
                    self.handle = ParameterHandles(self, 'rotate')
                elif mode == 'translate':
                    self.handle = MoveAxisHandles(self)
                else:
                    move = MoveAxisHandles(self, screen_grip=True)
                    try:
                        self.handle = CompositeHandles(move, ParameterHandles(self, 'rotate'))
                    except Exception:
                        move.close()
                        raise
            except (AttributeError, RuntimeError, ValueError):
                self.handle = None

    def _initial_move_targets(self):
        if not self._move_bodies:
            return set()
        if len(self._move_bodies) == 1:
            return {0}
        manager = self.manager
        faces = set(manager.selected_face_ids)
        faces.add(manager.selected_face_id)
        indices = {self.move_body_at_face(face) for face in faces}
        # A Browser selection can include initially hidden bodies, edges or
        # vertices that carry no primary face.
        if (manager.project_selection.outlines or manager.selected_edge_indices or manager.selected_vertices):
            indices.update(index for kind, index in manager.project_selection.keys() if kind == 'body')
        indices.discard(None)
        return indices

    def move_body_at_face(self, face):
        topology = self.manager._cached_solid_topology()
        if topology is None or type(face) is not int or not 0 <= face < len(topology[1]):
            return None
        index = int(topology[1][face])
        return index if index >= 0 else None

    def move_target_indices(self):
        if self.scope.currentData() == 'all':
            return tuple(range(len(self._move_bodies)))
        return tuple(sorted(self._move_selected))

    def move_target_shape(self):
        if self.scope.currentData() == 'all':
            return self.manager.current_part
        indices = self.move_target_indices()
        if not indices:
            raise ValueError('Select one or more bodies in the canvas.')
        if self._move_target_cache is None or self._move_target_cache[0] != indices:
            shape = (self._move_bodies[indices[0]] if len(indices) == 1
                     else cad.Part([self._move_bodies[index] for index in indices]))
            self._move_target_cache = indices, shape
        return self._move_target_cache[1]

    def _clear_move_pick_highlight(self, *args):
        if self._move_pick_actor is not None:
            self.manager.highlight_renderer.RemoveActor(self._move_pick_actor)
            self._move_pick_actor = None
        self._move_pick_key = ()

    def sync_move_target_row(self):
        self.body_button.setEnabled(bool(self._move_bodies))
        selected = self.scope.currentData() == 'selected'
        if self.form.isRowVisible(self.body_button) != selected:
            self.form.setRowVisible(self.body_button, selected)
        count = len(self._move_selected)
        if self.picking_geometry and self._move_collecting:
            label = 'Done selecting' if not count else 'Done selecting ({count})'
        elif not count:
            label = 'Select bodies'
        elif count == 1:
            label = 'Body {body} · Change'
        else:
            label = '{count} bodies selected · Change'
        text = self.translate(label).format(
            count=count, body=(self.selected_body if self.selected_body is not None else 0) + 1)
        if self.body_button.text() != text:
            self.body_button.setText(text)
        target = self.move_target_indices() if selected and self.picking_geometry else ()
        if self._move_pick_key != target:
            self._clear_move_pick_highlight()
            if target:
                faces = frozenset().union(*(self.manager.solid_body_face_ids(index) for index in target))
                mesh = self.manager.canonical_body_subset(faces)
                if mesh is not None and mesh.n_cells:
                    self._move_pick_actor = self.manager._highlight_geometry(
                        mesh, self.manager.selection_color, opacity=.43)
                self._move_pick_key = target

    def _clear_move_anchor_actors(self):
        for actor in self.move_anchor_actors:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.move_anchor_actors.clear()

    def _clear_move_pivot_ghost(self):
        if self._move_pivot_ghost is not None:
            actor, opacity, visible = self._move_pivot_ghost
            actor.GetProperty().SetOpacity(opacity)
            actor.SetVisibility(visible)
            self._move_pivot_ghost = None

    def _show_move_pivot_ghost(self, actor):
        if actor is None or actor.GetVisibility():
            return
        opacity = actor.GetProperty().GetOpacity()
        self._move_pivot_ghost = actor, opacity, actor.GetVisibility()
        actor.GetProperty().SetOpacity(min(opacity, .22))
        actor.SetVisibility(True)

    def change_move_mode(self):
        self.move_anchor_pick = None
        self.update_preview()

    def select_move_anchor(self, role):
        if not self.move_target_indices() or self.picking_geometry:
            return
        self.move_anchor_pick = None if self.move_anchor_pick == role else role
        self.update_preview()

    def clear_move_anchor(self, role):
        self.move_anchors[role] = None
        self.move_anchor_pick = role if self.move_target_indices() and not self.picking_geometry else None
        self.update_preview()

    def cancel_geometry_pick(self):
        if self.kind in ('mirror', 'circular', 'rectangular') and self.picking_geometry:
            if self.kind == 'rectangular':
                self.rectangular_edge_pick = None
            self.picking_geometry = False
            self.update_preview()
            return True
        if self.kind == 'move' and self.move_anchor_pick is not None:
            self.move_anchor_pick = None
            self.update_preview()
            return True
        return super().cancel_geometry_pick()

    def _align_mode(self):
        return self.align_geometry.currentData() if self.align_command else None

    def align_uses_edges(self):
        return self._align_mode() in ('edge', 'circle')

    def _align_entity(self):
        return {'face': 'planar face', 'edge': 'straight edge',
                'vertex': 'solid vertex', 'circle': 'circular rim', 'frame': 'coordinate system'}[self._align_mode()]

    def _align_instruction(self, role):
        target = 'selected' if role == 'origin' else 'stationary'
        return f'Select a {self._align_entity()} on a {target} body.'

    def _populate_align_fixed_target(self):
        graph = self.manager.parametric_graph
        mode = self._align_mode()
        features, results = (graph.features, graph.results) if graph is not None else ((), {})
        with (QtCore.QSignalBlocker(self.align_fixed_target), QtCore.QSignalBlocker(self.align_fixed_source)):
            self.align_fixed_target.clear()
            self.align_fixed_source.clear()
            self.align_fixed_source.addItem(self.translate('Choose a named coordinate system'), None)
            label = 'Choose destination frame' if mode == 'frame' else 'Pick geometry on a stationary body'
            self.align_fixed_target.addItem(self.translate(label), None)
            for label, selection in fixed_target_options(mode, features, results):
                self.align_fixed_target.addItem(self.translate(label) if selection['kind'] == 'align_world' else label,
                                                selection)
                if mode == 'frame' and selection['kind'] == 'align_datum':
                    self.align_fixed_source.addItem(label, selection)

    def change_align_fixed_source(self):
        self.move_anchors['origin'] = self.align_fixed_source.currentData()
        self.move_anchor_pick = None
        self.update_preview()

    def change_align_fixed_target(self):
        self.move_anchors['destination'] = self.align_fixed_target.currentData()
        if self.move_anchor_pick == 'destination':
            self.move_anchor_pick = None
        self.update_preview()

    def cycle_align_angle(self):
        self.align_roll = (self.align_roll + 1) % 4
        self.controls['align_roll'].setText(self.translate('Angle: {degrees}°').format(degrees=90 * self.align_roll))
        self.request_preview()

    def change_align_geometry(self):
        self.move_anchor_pick = None
        self.move_anchors.update(origin=None, destination=None)
        self._populate_align_fixed_target()
        flip = self.controls['flip']
        with QtCore.QSignalBlocker(flip):
            flip.setChecked(False)
        self.align_roll = 0
        self.controls['align_roll'].setText(self.translate('Angle: {degrees}°').format(degrees=0))
        flip.setToolTip(self.translate({
            'face': 'Point both face normals in the same direction.',
            'edge': 'Reverse the direction of the destination edge.',
            'circle': 'Point both planar rim normals in the same direction.',
            'vertex': 'Vertices do not have an orientation axis.',
            'frame': 'Flip the destination frame by 180° about its local X axis.',
        }[self._align_mode()]))
        self.update_preview()

    def sync_move_anchor_rows(self):
        mode = self.move_mode.currentData()
        visible_fields = {'free': 'drp', 'translate': 'd', 'rotate': 'rp', 'position': 't'}
        directed = self.referenced_move is not None and self.referenced_move.directed_rotation()
        if directed or self.referenced_move is not None and (self.referenced_move.framed() or self.referenced_move.using_points()):
            visible_fields[mode] = ''
        if self.referenced_move is not None:
            self.referenced_move.sync(mode)
        for prefix in 'drpt':
            visible = prefix in visible_fields.get(mode, '')
            for axis in 'XYZ':
                field = self.controls[prefix + axis]
                if self.form.isRowVisible(field) != visible:
                    self.form.setRowVisible(field, visible)
                field.setEnabled(visible and bool(self._move_bodies))
        roles = (() if mode in self.MANUAL_MOVE_MODES else
                 ('origin', 'destination') if mode in ('points', 'align') else ('origin',))
        if self.referenced_move is not None and self.referenced_move.using_points():
            roles = ()
        self.form.setRowVisible(self.pivot_button, mode in ('free', 'rotate') and not directed)
        self.pivot_button.setEnabled(bool(self.move_target_indices()) and not self.picking_geometry)
        self.pivot_button.setText(self.translate('Cancel pivot pick' if self.move_anchor_pick == 'pivot' else
                                                'Change Pivot…' if self.move_pivot_set else 'Set Pivot…'))
        fixed_destination = mode == 'align' and is_fixed_align_reference(self.move_anchors['destination'])
        if mode == 'align':
            self.form.setRowVisible(self.align_fixed_target, self.align_fixed_target.count() > 1)
            self.form.setRowVisible(self.align_fixed_source, self._align_mode() == 'frame')
        for key, button in self.move_anchor_buttons.items():
            self.form.setRowVisible(button, key in roles and self._align_mode() != 'frame'
                                    and not (key == 'destination' and fixed_destination))
            button.setEnabled(bool(self.move_target_indices()) and not self.picking_geometry)
            if mode == 'align':
                entity = self._align_entity()
                short = {'face': 'Face', 'edge': 'Edge', 'vertex': 'Vertex', 'circle': 'Rim', 'frame': 'Frame'}[self._align_mode()]
                title = (f'Click {entity}…' if self.move_anchor_pick == key else
                         f'{short} selected · Change' if self.move_anchors[key] is not None else f'Select {entity}')
                self.form.labelForField(button).setText(self.translate(
                    f'{"Source" if key == "origin" else "Destination"} {short}'))
            else:
                title = ('Click model vertex…' if self.move_anchor_pick == key else
                         'Vertex selected · Change' if self.move_anchors[key] is not None else 'Select vertex')
            button.setText(self.translate(title))
        if mode == 'align':
            oriented = self._align_mode() != 'vertex'
            for key in ('flip', 'align_roll'):
                self.form.setRowVisible(self.controls[key], oriented)
                self.controls[key].setEnabled(oriented)
        marks = tuple((key, self.move_anchors[key]) for key in roles if type(self.move_anchors[key]) is int)
        if marks != self.move_anchor_markers:
            self._clear_move_anchor_actors()
            vertices = (list(self.manager.current_part.vertices())
                        if not self.align_command or self._align_mode() == 'vertex' else ())
            for key, index in marks:
                color = self.manager.selection_color if key == 'origin' else (0.25, 0.76, 0.43)
                if self.align_uses_edges():
                    self.manager._cache_body_topology()
                    actor = self.manager._highlight_geometry(self.manager._edge_mesh(index), color, width=4)
                elif self._align_mode() == 'face':
                    mesh = self.manager._face_mesh({index})
                    actor = self.manager._highlight_geometry(mesh, color, opacity=.55)
                else:
                    point = list(vertices[index].center())
                    actor = self.manager._highlight_geometry(pv.PolyData(np.asarray([point])), color, size=13)
                self.move_anchor_actors.append(actor)
            self.move_anchor_markers = marks

    def _pick_move_anchor(self):
        role = self.move_anchor_pick
        manager = self.manager
        if role.startswith('precise_'):
            try:
                self.referenced_move.choose_point(role.removeprefix('precise_'))
            except ValueError as exc:
                self.message.setText(self.translate(str(exc)))
                return
            self.move_anchor_pick = None
            self.update_preview()
            return
        if role == 'axis':
            try:
                self.referenced_move.choose_geometry()
            except ValueError as exc:
                self.message.setText(self.translate(str(exc)))
                return
            self.move_anchor_pick = None
            self.update_preview()
            return
        face, _ = manager._get_face_under_mouse()
        try:
            if self.align_uses_edges():
                kind = cad.GeomType.CIRCLE if self._align_mode() == 'circle' else cad.GeomType.LINE
                index = manager._edge_on_face(face, geometry=kind) if face >= 0 else None
                edge = manager.current_part.edges()[index] if index is not None else None
                if self._align_mode() == 'circle':
                    if edge is None or edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
                        raise ValueError('Select a complete circular rim, not an arc or ellipse.')
                elif edge is None or edge.geom_type != cad.GeomType.LINE:
                    raise ValueError('Select a finite straight edge.')
                # The visible face is used for hit-testing, but the persistent
                # edge itself must belong unambiguously to that body.
                owner = self.move_body_at_face(face)
                moving = role == 'origin'
                if owner is None or (owner in self.move_target_indices()) != moving:
                    raise ValueError(self._align_instruction(role))
                self.move_anchors[role] = index
            elif self._align_mode() == 'face':
                geometry = manager.current_part.faces()
                if not 0 <= face < len(geometry) or geometry[face].geom_type != cad.GeomType.PLANE:
                    raise ValueError('Align requires planar faces.')
                owner = self.move_body_at_face(face)
                if owner is None or (owner in self.move_target_indices()) != (role == 'origin'):
                    raise ValueError('Select a planar face on a selected body.' if role == 'origin' else
                                     'Select a planar face on a stationary body.')
                self.move_anchors[role] = face
            else:
                index = self._pick_move_vertex_anchor(face, role)
                if role == 'pivot':
                    self._set_move_pivot(tuple(manager.current_part.vertices()[index].center()))
        except ValueError as exc:
            self.message.setText(self.translate(str(exc)))
            return
        self.move_anchor_pick = None
        if role == 'origin' and self.move_mode.currentData() in ('points', 'align') and self.move_anchors['destination'] is None:
            self.move_anchor_pick = 'destination'
        self.update_preview()

    def _pick_move_vertex_anchor(self, face, role):
        manager = self.manager
        if face < 0 or (point := manager._vertex_on_face(face)) is None:
            raise ValueError('Click an exact model vertex.')
        owner = self.move_body_at_face(face)
        moving = owner in self.move_target_indices()
        if owner is None or role in ('origin', 'pivot') and not moving:
            raise ValueError('Pick a source vertex on a selected body.')
        if role == 'destination' and moving and not self.controls['copy'].isChecked():
            raise ValueError('Pick a destination on a stationary body.' if self.align_command else
                             'Pick a destination on a stationary body, or choose Create Copy.')
        picked_face = manager.current_part.faces()[face]
        candidates = [i for i, vertex in enumerate(manager.current_part.vertices())
                      if np.linalg.norm(np.asarray(tuple(vertex.center())) - point) <= 1e-7
                      and any(vertex.is_same(local) for local in picked_face.vertices())]
        if len(candidates) != 1:
            raise ValueError('The selected vertex is ambiguous.')
        self.move_anchors[role] = candidates[0]
        return candidates[0]

    def _edit_move_offset(self, index):
        self._move_offset_residual[index] = 0.
        self.request_preview()

    def _sync_default_move_pivot(self):
        if (self.move_pivot_set or self.move_mode.currentData() not in self.MANUAL_MOVE_MODES or self.picking_geometry
                or self.referenced_move is not None and self.referenced_move.active()):
            return
        indices = self.move_target_indices()
        if not indices or indices == self._move_pivot_targets:
            return
        bounds = self.move_target_shape().bounding_box()
        center = tuple((bounds.min + bounds.max) / 2)
        try:
            self._set_move_pivot(center)
        except ValueError:
            # Keep the existing valid pivot if its compensated translation
            # would exceed the field limits.
            pass
        else:
            self.move_pivot_set = False
        self._move_pivot_targets = indices

    def move_handle_center(self):
        # The pivot itself is not rotated by the exact preview transform.
        translation, _rotation, pivot, _copy = self._move_values()
        return np.add(pivot, translation)

    def _edit_move_pivot(self, _value):
        fields = tuple(self.controls['p' + axis] for axis in 'XYZ')
        try:
            self._set_move_pivot(tuple(field.value() for field in fields))
        except ValueError as exc:
            for field, value in zip(fields, self._move_pivot):
                with QtCore.QSignalBlocker(field):
                    field.setValue(value)
            self.message.setText(self.translate(str(exc)))
            return
        self.request_preview()

    def _set_move_pivot(self, point):
        translation, rotation, old, _ = self._move_values()
        pivot_fields = tuple(self.controls['p' + axis] for axis in 'XYZ')
        offset_fields = tuple(self.controls['d' + axis] for axis in 'XYZ')
        new = tuple(round(float(value), field.decimals()) for value, field in zip(point, pivot_fields))
        rebased = translation_for_new_pivot(translation, rotation, old, new)
        only_rotation = self.move_mode.currentData() == 'rotate'
        fields, values = (pivot_fields, new) if only_rotation else (pivot_fields + offset_fields, new + rebased)
        if not all(field.minimum() <= value <= field.maximum() for field, value in zip(fields, values)):
            raise ValueError('The selected pivot would exceed the move coordinate range.')
        for field, value in zip(fields, values):
            with QtCore.QSignalBlocker(field):
                field.setValue(value)
        self._move_pivot = new
        # The offset fields show three decimals. Keep the unrounded
        # compensation for preview and history so repeated pivot edits
        # cannot accumulate physical drift.
        if only_rotation:
            self._rotate_pivot_compensation = rebased
        else:
            self._move_offset_residual[:] = [value - field.value() for field, value in zip(offset_fields, rebased)]
        self.move_pivot_set = True

    def set_screen_grip_translation(self, translation):
        if self.move_mode.currentData() != 'free' or self.move_anchor_pick is not None or self.picking_geometry:
            return False
        fields = tuple(self.controls['d' + axis] for axis in 'XYZ')
        target = tuple(float(value) for value in translation)
        if len(target) != len(fields) or not all(field.minimum() <= value <= field.maximum()
                                                for field, value in zip(fields, target)):
            return False  # Never clamp one coordinate and leave the screen plane.
        if target == self._move_values()[0]:
            return False
        for field, value in zip(fields, target):
            with QtCore.QSignalBlocker(field):
                field.setValue(value)
        # Match the exact unsnapped world transform even when all three
        # displayed coordinates were rounded to field precision.
        self._move_offset_residual[:] = [value - field.value() for field, value in zip(fields, target)]
        self.request_preview()
        return True

    def free_move_parameters(self):
        translation, rotation, pivot, copying = self._move_values()
        return {'translation': list(translation), 'rotation': list(rotation),
                'pivot': list(pivot), 'copy': copying}

    def move_anchor_parameters(self, source_id, shape, body_names):
        from UI.model.geometry_references import make_reference
        mode = self.move_mode.currentData()
        if self.referenced_move is not None and self.referenced_move.active():
            return self.referenced_move.arguments(source_id, shape, body_names)
        if mode in self.MANUAL_MOVE_MODES:
            return {}
        def ref(role):
            if is_fixed_align_reference(self.move_anchors[role]):
                return self.move_anchors[role]
            if self._align_mode() in ('vertex', 'circle'):
                return make_spatial_align_anchor(shape, source_id, body_names, self.move_anchors[role],
                                                 self.move_target_indices(), role == 'origin', self._align_mode())
            if self._align_mode() == 'edge':
                return make_align_edge_anchor(shape, source_id, body_names, self.move_anchors[role],
                                              self.move_target_indices(), role == 'origin')
            return make_reference(source_id, shape, 'face' if self.align_command else 'vertex',
                                  self.move_anchors[role], body_names, body_frame=True)
        if self.align_command:
            align_mode = self._align_mode()
            record = {'align_origin': ref('origin'), 'align_destination': ref('destination'),
                      'flip': self.controls['flip'].isChecked()}
            if align_mode in ('vertex', 'circle', 'frame') or is_fixed_align_reference(record['align_destination']):
                record['align_mode'] = align_mode
            if self.align_roll:
                record['align_roll'] = self.align_roll
            return record
        return {'move_origin': ref('origin'),
                **({'move_destination': ref('destination')} if mode == 'points' else
                   {'position': [self.controls['t' + axis].value() for axis in 'XYZ']})}

    def change_move_scope(self):
        if self.scope.currentData() == 'faces':
            # Faces has its own transaction and picker. No Bodies controls or
            # results may be applied under the other command.
            with QtCore.QSignalBlocker(self.scope):
                self.scope.setCurrentIndex(self._body_move_scope_index)
            if self.has_pending_body_move():
                self.message.setText(self.translate('Finish or cancel the current body move before choosing Faces.'))
            elif self.open_faces is not None:
                self.open_faces(self)
            return
        self._body_move_scope_index = self.scope.currentIndex()
        self.move_anchor_pick = None
        self._move_collecting = False
        self.picking_geometry = bool(self._move_bodies) and self.scope.currentData() == 'selected' and not self._move_selected
        self.update_preview()

    def has_pending_body_move(self):
        if (self.controls['copy'].isChecked() or self.move_pivot_set or any(
                item is not None for item in self.move_anchors.values())
                or self.referenced_move is not None and self.referenced_move.active()):
            return True
        for axis in 'XYZ':
            for prefix in 'drt':
                field = self.controls[prefix + axis]
                text = field.prefix() + field.textFromValue(field.value()) + field.suffix()
                if field.value() or (field.isVisible() and field.lineEdit().text() != text):
                    return True
        return any(self._move_offset_residual) or any(self._rotate_pivot_compensation)

    def toggle_move_pick(self):
        if not self._move_bodies:
            return
        self.move_anchor_pick = None
        if self.picking_geometry and self._move_collecting:
            self._move_collecting = False
            self.picking_geometry = not self._move_selected
        else:
            self._move_collecting = True
            self.picking_geometry = True
        self.update_preview()

    def clear_move_target(self):
        self.move_anchor_pick = None
        self.target_face_index = -1
        self.selected_body = None
        self._move_selected.clear()
        self._move_collecting = False
        self.picking_geometry = True
        self.update_preview()

    def pick_instruction(self):
        if self.kind == 'mirror':
            return self.translate('Click a planar mirror face.')
        if self.kind in ('circular', 'rectangular'):
            return self.translate('Click a straight pattern edge.')
        return self.translate('Click bodies to add or remove them; click Done selecting when finished.'
                              if self._move_collecting else 'Click one body, or use Select bodies for multiple.')

    def scene_click(self):
        if self.kind == 'rectangular':
            key = self.rectangular_edge_pick
            if key is None:
                return
            index = self.manager._edge_at_cursor(straight_only=True)
            if index is None:
                self.message.setText(self.translate('Click a straight pattern edge.'))
                return
            self.rectangular_edge_indices[key] = index
            self.rectangular_edge_pick = None
            self.picking_geometry = False
            self.update_preview()
            return
        if self.kind == 'circular':
            if not self.picking_geometry or self.controls['axis'].currentData() != 'edge':
                return
            index = self.manager._edge_at_cursor(straight_only=True)
            if index is None:
                self.message.setText(self.translate('Click a straight pattern edge.'))
                return
            self.circular_edge_index = index
            self.picking_geometry = False
            self.update_preview()
            return
        if self.kind == 'mirror':
            if not self.picking_geometry or self.controls['plane'].currentData() != 'face':
                return
            index, _ = self.manager._get_face_under_mouse()
            faces = self.manager.current_part.faces()
            if not 0 <= index < len(faces) or faces[index].geom_type != cad.GeomType.PLANE:
                self.message.setText(self.translate('Mirror requires a planar face.'))
                return
            self.mirror_face_index = index
            self.picking_geometry = False
            self.update_preview()
            return
        if self.kind != 'move':
            return
        if self.move_anchor_pick is not None:
            self._pick_move_anchor()
            return
        if self.scope.currentData() != 'selected' or not self.picking_geometry:
            return
        face, _ = self.manager._get_face_under_mouse()
        body = self.move_body_at_face(face)
        if body is None:
            return
        if QtWidgets.QApplication.keyboardModifiers() & QtCore.Qt.ControlModifier:
            self._move_collecting = True
        if self._move_collecting:
            if body in self._move_selected:
                self._move_selected.remove(body)
            else:
                self._move_selected.add(body)
        else:
            self._move_selected = {body}
            self.picking_geometry = False
        self.selected_body = min(self._move_selected, default=None)
        self.target_face_index = face if self._move_selected == {body} else -1
        self.update_preview()

    def sync_rectangular_axis_rows(self):
        for key, button in self.rectangular_edge_buttons.items():
            enabled = self.controls['axis' + key].currentData() == 'edge'
            self.rectangular_form.setRowVisible(button, enabled)
            text = ('Click straight edge…' if self.rectangular_edge_pick == key else
                    'Edge selected · Change' if self.rectangular_edge_indices[key] is not None else 'Select straight edge')
            button.setText(self.translate(text))

    def change_rectangular_distribution(self, direction):
        key = direction.lower()
        mode = self.controls['distribution_' + key].currentData()
        field = self.controls['d' + key]
        intervals = max(1, self.controls['n' + key].value() - 1)
        with QtCore.QSignalBlocker(field):
            field.setValue(field.value() * intervals if mode == 'extent' else field.value() / intervals)
        label = self.rectangular_form.labelForField(field)
        label.setText(self.translate(('Extent ' if mode == 'extent' else 'Spacing ') + direction))
        self.request_preview()

    def rectangular_distribution_parameters(self):
        result = {}
        for key in 'xy':
            mode = self.controls['distribution_' + key].currentData()
            result[mode + '_' + key] = self.controls['d' + key].value()
            if self.controls['symmetric_' + key].isChecked():
                result['symmetric_' + key] = True
        return result

    def rectangular_handle_distance_factor(self, direction):
        key = direction.lower()
        return .5 if (self.controls['distribution_' + key].currentData() == 'extent'
                      and self.controls['symmetric_' + key].isChecked()) else 1.

    def change_rectangular_axis(self, key):
        if self.controls['axis' + key].currentData() == 'edge' and self.rectangular_edge_indices[key] is None:
            self.rectangular_edge_pick = key
        elif self.rectangular_edge_pick == key:
            self.rectangular_edge_pick = None
        self.picking_geometry = self.rectangular_edge_pick is not None
        self.update_preview()

    def toggle_rectangular_edge(self, key):
        self.rectangular_edge_pick = None if self.rectangular_edge_pick == key else key
        self.picking_geometry = self.rectangular_edge_pick is not None
        self.update_preview()

    def clear_rectangular_edge(self, key):
        self.rectangular_edge_indices[key] = None
        self.rectangular_edge_pick = key
        self.picking_geometry = True
        self.update_preview()

    def rectangular_direction_parameters(self, shape, source_id=None, names=None):
        from UI.model.geometry_references import make_reference

        directions = {}
        for key, index in self.rectangular_edge_indices.items():
            choice = self.controls['axis' + key].currentData()
            if choice == 'edge':
                if index is None:
                    raise ValueError('Select a straight edge or construction axis.')
                choice = {'kind': 'edge', 'index': index} if source_id is None else {
                    'kind': 'edge', 'reference': make_reference(source_id, shape, 'edge', index, names, body_frame=True)}
            if choice != key:
                directions['direction_' + key.lower()] = choice
        return directions

    def rectangular_directions(self):
        from UI.model.pattern_axis import pattern_direction

        shape = self.manager.current_part
        params = self.rectangular_direction_parameters(shape)
        graph = self.manager.parametric_graph
        return tuple(pattern_direction(params.get('direction_' + key.lower(), key), shape,
                                       results=graph.results if graph else None) for key in 'XY')

    def rectangular_direction_handle_frame(self, direction):
        vector = self.rectangular_directions()['XY'.index(direction)]
        target = self.manager.current_part
        if self.scope.currentData() == 'selected':
            target = target.solids()[self.selected_body]
        return tuple(target.bounding_box().center()), vector

    def sync_circular_axis_rows(self):
        axis = self.controls['axis'].currentData()
        self.circular_form.setRowVisible(self.circular_edge_button, axis == 'edge')
        text = ('Click straight edge…' if self.picking_geometry else
                'Edge selected · Change' if self.circular_edge_index is not None else 'Select straight edge')
        self.circular_edge_button.setText(self.translate(text))
        world = axis in ('X', 'Y', 'Z')
        for component in 'XYZ':
            field = self.controls['p' + component]
            self.circular_form.setRowVisible(field, world)
            field.setEnabled(world)

    def change_circular_axis(self):
        self.picking_geometry = self.controls['axis'].currentData() == 'edge' and self.circular_edge_index is None
        self.update_preview()

    def toggle_circular_edge(self):
        self.picking_geometry = not self.picking_geometry
        self.update_preview()

    def clear_circular_edge(self):
        self.circular_edge_index = None
        self.picking_geometry = True
        self.update_preview()

    def circular_axis_parameters(self, shape, source_id=None, names=None):
        data = self.controls['axis'].currentData()
        if data in ('X', 'Y', 'Z'):
            return {'axis': data, 'center': [self.controls['p' + axis].value() for axis in 'XYZ']}
        if data == 'edge':
            from UI.model.geometry_references import make_reference
            if self.circular_edge_index is None:
                raise ValueError('Select a straight edge or construction axis.')
            data = {'kind': 'edge', 'index': self.circular_edge_index} if source_id is None else {
                'kind': 'edge', 'reference': make_reference(source_id, shape, 'edge', self.circular_edge_index,
                                                             names, body_frame=True)}
        return {'axis_selection': data}

    def circular_geometry(self):
        from UI.model.pattern_axis import pattern_axis

        shape = self.manager.current_part
        params = self.circular_axis_parameters(shape)
        if 'axis' in params:
            return params['axis'], params['center']
        graph = self.manager.parametric_graph
        axis = pattern_axis(params['axis_selection'], shape, results=graph.results if graph else None)
        return axis, tuple(axis.position)

    def circular_axis_handle_frame(self):
        axis, point = self.circular_geometry()
        return None if isinstance(axis, str) else (point, tuple(axis.direction))

    def sync_mirror_face_row(self):
        self.mirror_form.setRowVisible(self.mirror_face_button, self.controls['plane'].currentData() == 'face')
        text = ('Click planar face…' if self.picking_geometry else
                'Face selected · Change' if self.mirror_face_index is not None else 'Select planar face')
        self.mirror_face_button.setText(self.translate(text))

    def change_mirror_plane(self):
        self.picking_geometry = self.controls['plane'].currentData() == 'face' and self.mirror_face_index is None
        self.update_preview()

    def toggle_mirror_face(self):
        self.picking_geometry = not self.picking_geometry
        self.update_preview()

    def clear_mirror_face(self):
        self.mirror_face_index = None
        self.picking_geometry = True
        self.update_preview()

    def mirror_plane_parameters(self, shape, source_id=None, body_names=None):
        data = self.controls['plane'].currentData()
        if data in ('XY', 'XZ', 'YZ'):
            return {'plane': data}
        if data == 'face':
            from UI.model.geometry_references import make_reference
            if self.mirror_face_index is None:
                raise ValueError('Select a planar face or construction plane.')
            data = {'kind': 'face', 'index': self.mirror_face_index} if source_id is None else {
                'kind': 'face', 'reference': make_reference(source_id, shape, 'face', self.mirror_face_index,
                                                             body_names, body_frame=True)}
        return {'mirror_plane': data}

    def mirror_offset_handle_frame(self):
        plane = self.mirror_geometry()
        return None if isinstance(plane, str) else (tuple(plane.origin), tuple(plane.z_dir))

    def operation_handle_available(self):
        return not self.picking_geometry and not (
            self.kind == 'mirror' and self.controls['plane'].currentData() == 'face' and self.mirror_face_index is None
            or self.kind == 'circular' and self.controls['axis'].currentData() == 'edge' and self.circular_edge_index is None
            or self.kind == 'rectangular' and any(self.controls['axis' + key].currentData() == 'edge' and index is None
                                                 for key, index in self.rectangular_edge_indices.items()))

    def mirror_geometry(self):
        from UI.model.mirror_plane import mirror_plane

        shape = self.manager.current_part
        params = self.mirror_plane_parameters(shape)
        graph = self.manager.parametric_graph
        return (params['plane'] if 'plane' in params else
                mirror_plane(params['mirror_plane'], shape, results=graph.results if graph else None))

    def build_shape(self):
        c = self.controls
        value = lambda name: c[name].value()
        point = lambda prefix: tuple(value(prefix + axis) for axis in 'XYZ')
        shape, functions = self.manager.current_part, self.transforms
        if self.kind == 'move':
            translation, rotation, pivot, copying = self._move_values()
            if not copying and not any(translation + rotation):
                raise ValueError('Enter an offset or angle, or choose Create Copy.')
            if (self.move_mode.currentData() not in self.MANUAL_MOVE_MODES
                    or self.referenced_move is not None and self.referenced_move.active()):
                return functions.move_copy_bodies(shape, self.move_target_indices(), translation, rotation, pivot, copying)
            if self.scope.currentData() == 'selected':
                indices = self.move_target_indices()
                # Preserve the old single-body preview ordering on the
                # legacy face-target path used by existing timeline files.
                if len(indices) == 1 and self.move_body_at_face(self.target_face_index) == indices[0]:
                    return functions.apply_to_body(shape, indices[0], lambda body: functions.move_copy(
                        body, translation, rotation, pivot, copying))
                return functions.move_copy_bodies(shape, indices, translation, rotation, pivot, copying)
            return functions.move_copy(shape, translation, rotation, pivot, copying)

        def transform(target):
            if self.kind == 'scale':
                return functions.scale_model(target, self.scale_parameters(), point('p'), c['copy'].isChecked())
            if self.kind == 'mirror':
                return functions.mirror_model(target, self.mirror_geometry(), value('offset'), c['copy'].isChecked())
            if self.kind == 'rectangular':
                distance_x, distance_y, options = functions.rectangular_options(
                    self.rectangular_distribution_parameters(), float)
                return functions.rectangular_pattern(target, value('nx'), value('ny'), distance_x, distance_y,
                                                       *self.rectangular_directions(), **options)
            axis, center = self.circular_geometry()
            return functions.circular_pattern(target, value('count'), value('angle'), axis, center)
        if self.scope.currentData() == 'selected':
            if self.selected_body is None:
                raise ValueError('Select a body in the canvas.')
            return functions.apply_to_body(shape, self.selected_body, transform)
        return transform(shape)

    def scale_parameters(self):
        if self.controls['scale_mode'].currentData() == 'non_uniform':
            return [self.controls['factor' + axis].value() for axis in 'XYZ']
        return self.controls['factor'].value()

    def sync_scale_rows(self):
        non_uniform = self.controls['scale_mode'].currentData() == 'non_uniform'
        self._scale_form.setRowVisible(self.controls['factor'], not non_uniform)
        for axis in 'XYZ':
            self._scale_form.setRowVisible(self.controls['factor' + axis], non_uniform)

    def change_scale_mode(self):
        self.sync_scale_rows()
        if self.handle is not None:
            self.handle.close()
            self.handle = ParameterHandles(self, 'scale_xyz' if isinstance(self.scale_parameters(), list) else 'scale')
        self.request_preview()

    def _move_values(self):
        copying = self.controls['copy'].isChecked()
        mode = self.move_mode.currentData()
        if self.referenced_move is not None and self.referenced_move.active():
            return (*self.referenced_move.values(), copying)
        if mode in self.MANUAL_MOVE_MODES:
            offset = (self._rotate_pivot_compensation if mode == 'rotate' else
                      tuple(self.controls['d' + axis].value() + remainder
                            for axis, remainder in zip('XYZ', self._move_offset_residual)))
            rotation = ((0., 0., 0.) if mode == 'translate' else
                        tuple(self.controls['r' + axis].value() for axis in 'XYZ'))
            return offset, rotation, self._move_pivot, copying
        if mode == 'align':
            align_mode = self._align_mode()
            orientation = {} if align_mode == 'vertex' else {'flip': self.controls['flip'].isChecked(), 'roll': self.align_roll}
            graph = self.manager.parametric_graph
            destination = self.move_anchors['destination']
            if align_mode == 'frame':
                source_frame = self.move_anchors['origin']
                if not source_frame or not destination or source_frame == destination:
                    raise ValueError('Choose two different coordinate systems, with a named source frame.')
                frames = (resolve_fixed_target(reference, 'frame', graph.results if graph is not None else {})
                          for reference in (source_frame, destination))
                return (*align_frames(*frames, **orientation), False)
            if is_fixed_align_reference(destination):
                target = resolve_fixed_target(destination, align_mode, graph.results if graph is not None else {})
                placement = align_to_fixed(self.manager.current_part, self.move_target_indices(),
                                           self.move_anchors['origin'], target, align_mode, **orientation)
            else:
                align = {'face': align_faces, 'edge': align_edges, 'vertex': align_vertices, 'circle': align_circles}[align_mode]
                placement = align(self.manager.current_part, self.move_target_indices(), self.move_anchors['origin'],
                                  destination, **orientation)
            return (*placement, False)
        destination = (self.move_anchors['destination'] if mode == 'points' else
                       tuple(self.controls['t' + axis].value() for axis in 'XYZ'))
        delta = point_translation(self.manager.current_part, self.move_target_indices(),
                                  self.move_anchors['origin'], destination, copy=copying)
        return delta, (0., 0., 0.), (0., 0., 0.), copying

    def request_preview(self, *args):
        if self.kind != 'move':
            return super().request_preview(*args)
        timer = getattr(self, '_preview_timer', None)
        if timer is None:
            timer = self._preview_timer = QtCore.QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(16)
            timer.timeout.connect(self.update_preview)
        self.result_shape = self._move_exact_key = None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        if not timer.isActive():
            timer.start()

    def finish_move_drag(self):
        timer = getattr(self, '_preview_timer', None)
        if timer is not None and timer.isActive():
            timer.stop()
            self.update_preview()

    def flush_preview(self):
        if self.kind != 'move':
            return super().flush_preview()
        self.finish_move_drag()
        indices = self.move_target_indices()
        if self.picking_geometry or self.move_anchor_pick is not None or not indices:
            return False
        try:
            key = indices, self._move_values()
            if self._move_exact_key == key and self.result_shape is not None:
                return True
            self.result_shape = self.build_shape()
        except (ValueError, RuntimeError) as exc:
            self.result_shape = None
            self.message.setText(str(exc))
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        else:
            self._move_exact_key = key
            self.message.clear()
        return True

    def update_preview(self, *args):
        if self.kind != 'move':
            if self.kind == 'mirror':
                self.sync_mirror_face_row()
            elif self.kind == 'circular':
                self.sync_circular_axis_rows()
            elif self.kind == 'rectangular':
                self.sync_rectangular_axis_rows()
            self._update_common_preview()
            if self.kind == 'rectangular' and self.result_shape is None:
                self.message.setText(self.translate(self.message.text()))
                self.manager.plotter.remove_actor('extrude_preview', render=False)
                if (body := self.preview_body()) is not None:
                    body.SetVisibility(self._body_original_visibility)
            self._finish_preview()
            return
        self._clear_move_pivot_ghost()
        self.sync_move_target_row()
        self._sync_default_move_pivot()
        self.sync_move_anchor_rows()
        self._sync_move_handles()
        if not self._move_bodies:
            self.message.setText(self.translate('Create or import a solid body first.'))
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            return
        indices = self.move_target_indices()
        problem = None
        try:
            values = self._move_values()
        except ValueError as exc:
            problem, values = str(exc), ((0., 0., 0.),) * 3 + (False,)
        translation, rotation, pivot, copying = values
        if self.picking_geometry or self.move_anchor_pick is not None or problem or self._move_exact_key != (indices, values):
            self.result_shape = self._move_exact_key = None
        changed = any(translation + rotation)
        body = self.preview_body()
        if body is not None and not hasattr(self, '_body_original_visibility'):
            self._body_original_visibility = bool(body.GetVisibility())
        if body is not None and self._move_display.source is not body:
            body.SetVisibility(self._body_original_visibility)
        pivot_pick = self.move_anchor_pick == 'pivot'
        ready = bool(indices) and not self.picking_geometry and (self.move_anchor_pick is None or pivot_pick) and problem is None
        if not ready or not changed:
            self._move_display.close()
            detail = (self.pick_instruction() if not indices or self.picking_geometry else
                      'Click a source vertex on a selected body.' if self.move_anchor_pick == 'origin' else
                      'Click a destination vertex.' if self.move_anchor_pick == 'destination' else
                      'Select the requested axis geometry on a visible body.' if self.move_anchor_pick == 'axis' else
                      'Click exact point geometry…' if (self.move_anchor_pick or '').startswith('precise_') else
                      problem or ('' if copying else 'Enter an offset or angle, or choose Create Copy.'
                                  if self.move_mode.currentData() in self.MANUAL_MOVE_MODES else 'The source and destination coincide.'))
            if self.align_command and indices and not self.picking_geometry:
                if self.move_anchor_pick in ('origin', 'destination'):
                    detail = self._align_instruction(self.move_anchor_pick)
                elif problem is None:
                    detail = 'The selected references are already aligned.'
            self.message.setText(self.translate(detail))
        else:
            try:
                displayed = self._move_display.update(body, indices, translation, rotation, pivot, copying)
            except (ValueError, RuntimeError):
                self._move_display.close()
                displayed = False
            self.message.setText('' if displayed else 'Preview unavailable. Apply to build the exact result.')
        if pivot_pick and ready:
            self._show_move_pivot_ghost(body)
            self.message.setText(self.translate('Pick a vertex on the original shape to set the pivot.'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(ready and (changed or copying) and not pivot_pick)
        self._finish_preview()

    def clear_preview(self, *args):
        if self._move_display is not None:
            self._clear_move_pivot_ghost()
            self._move_display.close()
            self._clear_move_anchor_actors()
        super().clear_preview(*args)


class SolidFeatureDialog(ExtrudeDialog):
    """Preview solid modifications on the selected geometry."""
    def __init__(self, manager, kind, parent=None, *, edge_indices=None):
        from UI.model import surface_operations
        QtWidgets.QDialog.__init__(self, parent)
        self.manager, self.kind, self.operations = manager, kind, surface_operations
        self.result_shape = None
        self.handle = None
        self.face_index = manager.selected_face_id
        self.face_indices = set(getattr(manager, 'selected_face_ids', ()))
        if self.face_index >= 0:
            self.face_indices.add(self.face_index)
        self.selected_body = manager.selected_body_index()
        self.edge_indices = sorted(manager.selected_edge_indices if edge_indices is None else edge_indices)
        self._original_edge_highlights = []
        if kind == 'fillet_selected':
            from UI.model.edge_treatment_chain import EdgeTreatmentChains

            self._fillet_chains = EdgeTreatmentChains(manager.current_part)
            self.fillet_sets = [FilletSet(self.edge_indices)]
            self.active_fillet_set = 0
            self._original_edge_highlights = [(actor, actor.GetVisibility())
                                              for actor in manager.edge_selection_actors]
            for actor, _ in self._original_edge_highlights:
                actor.SetVisibility(False)
        self.setWindowTitle({'fillet': 'Fillet all edges', 'chamfer': 'Chamfer all edges',
                             'fillet_selected': 'Fillet', 'chamfer_selected': 'Chamfer selected edges',
                             'shell': 'Shell', 'offset': 'Offset solid', 'hole': 'Hole'}[kind])
        self.setMinimumWidth(300)
        layout = QtWidgets.QVBoxLayout(self)
        if kind in ('fillet_selected', 'hole'):
            layout.setContentsMargins(8, 7, 8, 7)
            layout.setSpacing(5)
        if kind in ('fillet', 'chamfer'):
            note = 'This operation applies to every edge of the model.'
        elif kind == 'chamfer_selected':
            note = f'Applies to {len(self.edge_indices)} selected edge(s).'
        elif kind == 'offset':
            note = 'Select a face to target one body in a multi-body model.'
        else:
            note = ''
        if note:
            label = QtWidgets.QLabel(note)
            label.setWordWrap(True)
            layout.addWidget(label)
        form = compact_form() if kind in ('fillet_selected', 'hole') else QtWidgets.QFormLayout()
        self.form = form
        self.controls = {}
        self.scope = None
        self.picking_geometry = kind == 'fillet_selected' or kind in ('shell', 'hole') and self.face_index < 0
        self.picking_centers = False
        self.picking_depth = False
        self.depth_target = None
        self.center_sketch = None
        self.center_names = []
        self.hole_rim_indices = []
        self.hole_mode = 'point'
        self.hole_offsets = {'point': (0., 0.), 'sketch': (0., 0.), 'plane': (0., 0.), 'rims': (0., 0.)}
        self.hole_reference_edges = [None, None]
        self.picking_reference = None
        if kind == 'offset':
            self.scope = QtWidgets.QComboBox()
            self.scope.addItem('All bodies', 'all')
            if self.selected_body is not None:
                self.scope.addItem('Selected body', 'selected')
                self.scope.setCurrentIndex(1)
            self.scope.currentIndexChanged.connect(self.request_preview)
            form.addRow('Target', self.scope)
        hole_variables = (manager.parametric_graph.values_for()
                          if kind == 'hole' and manager.parametric_graph is not None else {})
        def number(key, title, default, minimum=-1000000., maximum=1000000.):
            field = self.number(default, minimum, maximum)
            field.variables = hole_variables
            self.controls[key] = field
            field.valueChanged.connect(self.request_preview)
            form.addRow(title, field)
        def choice(key, title, items):
            field = QtWidgets.QComboBox()
            for label, value in items:
                field.addItem(label, value)
            field.currentIndexChanged.connect(self.request_preview)
            self.controls[key] = field
            form.addRow(title, field)
        if kind == 'shell':
            self.openings=SelectionInput('opening faces',self.toggle_face_pick,self.clear_shell_openings)
            self.face_button=self.openings.button
            form.addRow('Opening faces',self.openings)
        if kind == 'fillet_selected':
            from UI.main.full_round_controls import FullRoundControls
            from UI.main.rule_fillet_controls import RuleFilletControls

            self.fillet_type = QtWidgets.QComboBox()
            self.fillet_type.addItem('Fillet', 'edge')
            self.fillet_type.addItem('Rule Fillet', 'rule')
            self.fillet_type.addItem('Full Round Fillet', 'full_round')
            form.addRow('Type', self.fillet_type)
            self.fillet_set_list = FilletSetList(self)
            self.fillet_set_list.selection_changed.connect(self.select_fillet_set)
            self.fillet_set_list.added.connect(self.add_fillet_set)
            self.fillet_set_list.removed.connect(self.remove_fillet_set)
            layout.addWidget(self.fillet_set_list)
            self.edge_input = SelectionInput('edges', self.toggle_edge_pick, self.clear_edge_pick)
            self.edge_button = self.edge_input.button
            self.edge_input.setToolTip('Click to edit the active set. Hold Ctrl (Command on Mac) to edit it during preview.')
            allow_clear(self.edge_button, self.clear_edge_pick)
            form.addRow('Edges', self.edge_input)
            self.fillet_pick_type = QtWidgets.QComboBox()
            self.fillet_pick_type.addItem('Edges', 'edges')
            self.fillet_pick_type.addItem('Face Boundaries', 'faces')
            self.fillet_pick_type.addItem('Feature Edges', 'features')
            self.fillet_pick_type.currentIndexChanged.connect(self._change_fillet_pick_type)
            form.addRow('Pick', self.fillet_pick_type)
            self.fillet_feature = QtWidgets.QComboBox()
            self.fillet_feature.setAccessibleName('Source Operation')
            self.fillet_feature_choice_group = QtWidgets.QWidget()
            feature_row = QtWidgets.QHBoxLayout(self.fillet_feature_choice_group)
            feature_row.setContentsMargins(0, 0, 0, 0)
            feature_row.addWidget(self.fillet_feature, 1)
            self.fillet_feature_pick = QtWidgets.QToolButton()
            self.fillet_feature_pick.setText('Select')
            self.fillet_feature_pick.setToolTip('Toggle reviewed edges created by this operation that still exist.')
            self.fillet_feature_pick.clicked.connect(self._toggle_fillet_feature)
            feature_row.addWidget(self.fillet_feature_pick)
            form.addRow('Source Operation', self.fillet_feature_choice_group)
            self.fillet_tangent = QtWidgets.QCheckBox('Tangent Chain')
            self.fillet_tangent.setChecked(True)
            self.fillet_tangent.setToolTip('Include the full native tangent contour from selected edges.')
            self.fillet_tangent.toggled.connect(self.update_preview)
            form.addRow('', self.fillet_tangent)
            self.rule_fillet = RuleFilletControls(self, form)
            number('rule_radius', 'Radius', 1., 0.)
            self.rule_fillet.changed.connect(self.update_preview)
            self.full_round = FullRoundControls(self, form)
            self.full_round.changed.connect(self.update_preview)
            self.fillet_type.currentIndexChanged.connect(self.change_fillet_type)
        if kind in ('fillet', 'fillet_selected'):
            if kind == 'fillet_selected':
                variable = QtWidgets.QCheckBox(self)
                variable.hide()
                self.controls['variable'] = variable
                self.radius_type = QtWidgets.QComboBox()
                self.radius_type.addItem('Constant', 'constant')
                self.radius_type.addItem('Variable', 'variable')
                self.radius_type.addItem('Chord Length', 'chord')
                self.radius_type.addItem('Asymmetric', 'asymmetric')

                def change_radius_type():
                    with QtCore.QSignalBlocker(variable):
                        variable.setChecked(self.radius_type.currentData() == 'variable')
                    self.update_preview()

                def change_variable(value):
                    self.radius_type.setCurrentIndex(int(value))

                self.radius_type.currentIndexChanged.connect(change_radius_type)
                variable.toggled.connect(change_variable)
                form.addRow('Radius Type', self.radius_type)
                self.fillet_continuity = QtWidgets.QComboBox()
                self.fillet_continuity.addItem('Tangent (G1)', 'g1')
                self.fillet_continuity.addItem('Curvature (G2)', 'g2')
                self.fillet_continuity.currentIndexChanged.connect(self.update_preview)
                form.addRow('Continuity', self.fillet_continuity)
                from UI.main.corner_transition_controls import CornerTransitionControls

                variables = manager.parametric_graph.values_for() if manager.parametric_graph is not None else {}
                self.corner_transition = CornerTransitionControls(
                    self, form, variables=variables, unit=manager.document_units)
                self.corner_transition.changed.connect(self.request_preview)
                self.fillet_weight = QtWidgets.QDoubleSpinBox()
                self.fillet_weight.setRange(.25, 2.)
                self.fillet_weight.setSingleStep(.05)
                self.fillet_weight.setValue(1.)
                self.fillet_weight.setKeyboardTracking(False)
                self.fillet_weight.valueChanged.connect(self.request_preview)
                form.addRow('Tangency Weight', self.fillet_weight)
            number('value', 'Radius', 1., 0.)
            if kind == 'fillet_selected':
                number('end_radius', 'End Radius', .5, 0.)
                self.fillet_flip = QtWidgets.QCheckBox('Flip Sides')
                self.fillet_flip.toggled.connect(self.request_preview)
                form.addRow('', self.fillet_flip)
        elif kind in ('chamfer', 'chamfer_selected'):
            number('value', 'Distance', 1., 0.)
        elif kind == 'shell':
            choice('direction', 'Direction', [('Inside', 'inside'), ('Outside', 'outside'), ('Both', 'both')])
            number('value', 'Thickness', 1., 0.)
            number('outside', 'Outside thickness', 1., 0.)
        elif kind == 'offset':
            number('value', 'Offset', 1.)
        else:
            from UI.main.hole_controls import HoleCutControls, plane_choices

            placement_modes = [('At Point', 'point')]
            if manager.parametric_graph is not None:
                placement_modes.extend((('From Sketch', 'sketch'), ('On Plane', 'plane'),
                                        ('From Circular Openings', 'rims')))
            choice('placement', 'Placement', placement_modes)
            self.controls['placement'].currentIndexChanged.connect(self.change_hole_placement)
            self.placement_input = SelectionInput('placement face and point', self.toggle_face_pick,
                                                  self.clear_hole_placement)
            self.face_button = self.placement_input.button
            form.addRow('Face / Point', self.placement_input)
            choice('hole_sketch_base', 'Placement Base', [('Planar face', 'face'), ('Sketch plane', 'sketch')])
            self.controls['hole_sketch_base'].currentIndexChanged.connect(self.change_hole_placement)
            planes = [('Select a plane', None), *plane_choices(manager)]
            choice('hole_start_plane', 'Placement Plane', planes)
            self.center_input = SelectionInput('sketch points', self.toggle_center_pick, self.clear_sketch_centers)
            self.centers_button = self.center_input.button
            form.addRow('Sketch Points', self.center_input)
            self.reference_inputs = []
            for index in range(2):
                label = f'Reference {index + 1}'
                control = SelectionInput(label.lower(), self._hole_ref_callback(index, clear=False),
                                         self._hole_ref_callback(index, clear=True))
                self.reference_inputs.append(control)
                form.addRow(label, control)
                number(f'reference_{index + 1}', f'Distance {index + 1}', 0.)
            self.hole_other_branch = QtWidgets.QCheckBox('Other Intersection')
            self.hole_other_branch.toggled.connect(self.request_preview)
            form.addRow(self.hole_other_branch)
            number('offset_u', 'Position U', 0.)
            number('offset_v', 'Position V', 0.)
            form.addRow(operation_heading('Shape Settings'))
            choice('extent', 'Extents', [('Distance', 'distance'), ('To', 'to'), ('All', 'all')])
            self.controls['extent'].currentIndexChanged.connect(self.change_hole_depth)
            self.depth_input = SelectionInput('end face', self.toggle_depth_pick, self.clear_hole_depth_target)
            self.depth_button = self.depth_input.button
            form.addRow('End Face', self.depth_input)
            choice('hole_depth_plane', 'Or End Plane', planes)
            self.controls['hole_depth_plane'].currentIndexChanged.connect(self.change_hole_limit_plane)
            finite_end = QtWidgets.QCheckBox('Respect End Face Boundary')
            finite_end.toggled.connect(self.request_preview)
            self.controls[FINITE_HOLE_END] = finite_end
            form.addRow(finite_end)
            number(HOLE_END_CLEARANCE, 'End Clearance', 0., 0.)
            self.controls[HOLE_END_CLEARANCE].setToolTip('Leave this much stock before the selected end, along the drill axis.')
            choice('hole_kind', 'Hole Type', [('Simple', 'simple'), ('Counterbore', 'counterbore'),
                                             ('Countersink', 'countersink')])
            flip = QtWidgets.QCheckBox('Flip direction')
            flip.toggled.connect(self.request_preview)
            self.controls['flip'] = flip
            form.addRow(flip)
            from UI.model.hole_clearance import CLEARANCE_DIAMETERS, CLEARANCE_FITS
            from UI.model.metric_threads import METRIC_THREADS
            from UI.model.thread_library import UNIFIED_THREADS
            from UI.model.taper_pipe_threads import NPT_THREADS

            choice('hole_tap_type', 'Hole Tap Type',
                   [('Simple', 'simple'), ('Clearance', 'clearance'), ('Tapped', 'tapped'),
                    ('Taper Tapped (NPT)', 'taper')])
            self.clearance_standard = QtWidgets.QLabel('ISO 273')
            form.addRow('Standard', self.clearance_standard)
            choice('clearance_size', 'Fastener Size', [(size, size) for size in CLEARANCE_DIAMETERS])
            choice('clearance_fit', 'Fit', [(fit.title(), fit) for fit in CLEARANCE_FITS])
            from UI.main.unified_hole_class_controls import UNIFIED_SERIES_LABEL, ThreadProfileSelector
            choice('tap_standard', 'Thread Standard', [('ISO Metric', 'iso_metric'),
                                                       (UNIFIED_SERIES_LABEL, 'unified_inch')])
            self.thread_class_profile = ThreadProfileSelector(form, self.request_preview)
            choice('designation', 'Thread', [(preset.label, name) for name, preset in METRIC_THREADS.items()])
            choice('inch_designation', 'Thread', [(preset.label, name) for name, preset in UNIFIED_THREADS.items()])
            choice('tolerance', 'Thread class', [('6H', '6H'), ('6G', '6G')])
            choice('inch_tolerance', 'Thread class', [('Basic profile', None)])
            self.controls['inch_tolerance'].setObjectName('holeUnifiedClass')
            self._unified_class_translate = str
            self.tap_profile = QtWidgets.QLabel()
            self.tap_profile.setObjectName('holeUnifiedClassReference')
            self.tap_profile.setWordWrap(True)
            form.addRow(self.tap_profile)
            choice('taper_size', 'NPT Size', [(f'{key} – {tap.per_inch}', key) for key, tap in NPT_THREADS.items()])
            self.taper_description = QtWidgets.QLabel()
            self.taper_description.setWordWrap(True)
            self.taper_description.setProperty('role', 'muted')
            form.addRow('Thread', self.taper_description)
            custom_taper = QtWidgets.QCheckBox('Set thread length')
            custom_taper.toggled.connect(self.request_preview)
            self.controls['custom_taper_length'] = custom_taper
            form.addRow(custom_taper)
            number('taper_length', 'Thread Length', NPT_THREADS['1/8'].default_length, 0.)
            taper_modeled=QtWidgets.QCheckBox('Modeled taper thread')
            taper_modeled.setToolTip('Create nominal helical geometry for a Simple NPT tap, limited to 12 turns; not gauge-certified.')
            taper_modeled.toggled.connect(self.request_preview)
            self.controls['modeled_taper']=taper_modeled
            form.addRow(taper_modeled)
            for key, default in (('clearance_size', 'M6'), ('clearance_fit', 'medium'), ('designation', 'M6x1'),
                                 ('inch_designation', '1/4-20 UNC')):
                field = self.controls[key]
                with QtCore.QSignalBlocker(field):
                    field.setCurrentIndex(field.findData(default))
            drill = OperationType(*[(label, tool_icon(f'hole_point_{value}')) for label, value in HOLE_DRILL_POINTS])
            drill.setAccessibleName('Drill Point')
            drill.changed.connect(self.request_preview)
            self.controls['drill_point'] = drill
            form.addRow('Drill Point', drill)
            number('depth', 'Depth', 5., 0.)
            number('diameter', 'Diameter', 2., 0.)
            self.clearance_value = QtWidgets.QLabel()
            self.clearance_value.setAccessibleName('Clearance Diameter')
            form.addRow('Diameter', self.clearance_value)
            number('tip_angle', 'Tip Angle', DEFAULT_HOLE_TIP_ANGLE, .001, 179.999)
            number('head_diameter', 'Head diameter', 4., 0.)
            number('head_depth', 'Head depth', 1., 0.)
            number('head_angle', 'Countersink angle', 90., 0., 180.)
            self.controls['tip_angle'].setSuffix('°')
            self.tip_depth = QtWidgets.QLabel()
            self.tip_depth.setProperty('role', 'muted')
            self.tip_depth.setToolTip('Measures from the placement face to the tip, along the hole axis.')
            form.addRow('Total Depth', self.tip_depth)
            for key, label, default in [('modeled', 'Modeled thread', False), ('left', 'Left hand thread', False)]:
                field = QtWidgets.QCheckBox(label)
                field.setChecked(default)
                field.toggled.connect(self.request_preview)
                self.controls[key] = field
                form.addRow(field)
            custom_span = QtWidgets.QCheckBox('Limit cylindrical thread length')
            custom_span.toggled.connect(self.request_preview)
            self.controls['custom_tap_span'] = custom_span
            form.addRow(custom_span)
            number('tap_start', 'Thread Start Offset', 0., 0.)
            number('tap_length', 'Thread Length', 3., 0.)
            self.hole_cut = HoleCutControls(self, form)
        self.add_result_preview_control(form)
        layout.addLayout(form)
        if kind == 'fillet_selected':
            self.radius_points = RadiusPoints(self.number(.75, 0., 1000000.), self)
            self.radius_points.changed.connect(self.request_preview)
            layout.addWidget(self.radius_points)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self.clear_preview)
        self.update_preview()
        if kind == 'hole':
            specs = [(self.controls['diameter'], 'radial', False), (self.controls['depth'], 'Z', False)]
        else:
            specs = [(self.controls['value'], 'Z', False)]
        try:
            self.handle = create_operation_handles(self, specs)
        except (AttributeError, RuntimeError, ValueError):
            self.handle = None

    def _save_active_fillet_set(self):
        group = self.fillet_sets[self.active_fillet_set]
        group.radius = self.controls['value'].value()
        group.end_radius = self.controls['end_radius'].value()
        group.variable = self.controls['variable'].isChecked()
        group.chord = self.radius_type.currentData() == 'chord'
        group.tangent = self.fillet_tangent.isChecked()
        group.asymmetric = self.radius_type.currentData() == 'asymmetric'
        group.flip = self.fillet_flip.isChecked()
        group.curvature = self._using_curvature_fillet()
        group.weight = self.fillet_weight.value()

    def _fillet_chain(self, group, index):
        return self._fillet_chains.chain(index) if group.tangent and not (group.asymmetric or group.curvature) else (index,)

    def _fillet_selection(self, group, *, strict=False):
        selected = set()
        for index in group.edges:
            try:
                selected.update(self._fillet_chain(group, index))
            except ValueError:
                if strict:
                    raise
                selected.add(index)
        return tuple(sorted(selected))

    def fillet_values(self):
        self._save_active_fillet_set()
        # A variable radius law attaches to its original seed's orientation,
        # not to every member of an OCC contour. A constant applies to the
        # whole reviewed contour; with chain off require exact picked scope.
        return [(tuple(group.edges) if group.variable else self._fillet_selection(group, strict=True),
                 group.radius, group.end_radius if group.variable else None,
                 tuple(group.points) if group.variable else (), group.chord,
                 not group.variable or not group.tangent,
                 group.variable and len(group.edges) == 1 and self._radius_curve_kind(group.edges[0]),
                 group.chord and self._chord_curve_kind(self._fillet_selection(group)))
                for group in self.fillet_sets]

    def _radius_curve_kind(self,index):
        edges=self.manager.current_part.edges()
        if not 0<=index<len(edges):return False
        kind=edges[index].geom_type
        if kind==cad.GeomType.CIRCLE:return True
        if kind==cad.GeomType.ELLIPSE:return 'ellipse'
        if kind in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE):
            adaptor=edges[index].geom_adaptor()
            curve=adaptor.Bezier() if kind==cad.GeomType.BEZIER else adaptor.BSpline()
            return 'rational' if curve.IsRational() else 'polynomial'
        return False

    def _chord_curve_kind(self,indices):
        edges=self.manager.current_part.edges()
        native=any(isinstance(self._radius_curve_kind(i),str) or
                   self._edge_is_circular(i) and not edges[i].is_closed for i in indices)
        circular=any(self._edge_is_circular(i) and edges[i].is_closed for i in indices)
        if native and circular:
            raise ValueError('Use separate chord groups for circular and native spline rims.')
        return 'native' if native else circular

    def _edge_is_circular(self, index):
        edges = self.manager.current_part.edges()
        return 0 <= index < len(edges) and edges[index].geom_type == cad.GeomType.CIRCLE

    def select_fillet_set(self, index, *, save=True):
        if save:
            self._save_active_fillet_set()
        self.active_fillet_set = index
        group = self.fillet_sets[index]
        self.edge_indices = group.edges
        value, end = self.controls['value'], self.controls['end_radius']
        variable = self.controls['variable']
        with (QtCore.QSignalBlocker(value), QtCore.QSignalBlocker(end),
              QtCore.QSignalBlocker(variable), QtCore.QSignalBlocker(self.radius_type),
              QtCore.QSignalBlocker(self.fillet_tangent), QtCore.QSignalBlocker(self.fillet_flip),
              QtCore.QSignalBlocker(self.fillet_continuity), QtCore.QSignalBlocker(self.fillet_weight)):
            value.load_parameter(group.radius, {})
            end.load_parameter(group.end_radius, {})
            variable.setChecked(group.variable)
            self.radius_type.setCurrentIndex(3 if group.asymmetric else 2 if group.chord else int(group.variable))
            self.fillet_tangent.setChecked(group.tangent)
            self.fillet_flip.setChecked(group.flip)
            self.fillet_continuity.setCurrentIndex(int(group.curvature))
            self.fillet_weight.setValue(group.weight)
        self.picking_geometry = True
        self.update_preview()

    def add_fillet_set(self):
        # Keep the already-empty row active instead of collecting unusable selections.
        empty = next((i for i, group in enumerate(self.fillet_sets) if not group.edges), None)
        if empty is None:
            empty = len(self.fillet_sets)
            self.fillet_sets.append(FilletSet())
        self.select_fillet_set(empty)

    def remove_fillet_set(self):
        if len(self.fillet_sets) < 2:
            return
        index = self.active_fillet_set
        del self.fillet_sets[index]
        self.select_fillet_set(min(index, len(self.fillet_sets) - 1), save=False)

    def set_document_units(self, unit):
        super().set_document_units(unit)
        if self.kind == 'fillet_selected':
            self.corner_transition.set_document_units(unit)
            self.controls['rule_radius'].set_length_unit(unit)
            self.radius_points.radius.set_length_unit(unit)
            self._show_fillet_sets()
            self.radius_points.refresh(self.radius_points._selected())

        elif self.kind == 'hole':
            self.update_clearance_diameter(unit)
            self.update_taper_description(unit)
            if self.angled_drill_point():
                self.update_total_hole_depth(unit)

    def _fillet_endpoints(self):
        if len(self.edge_indices) != 1:
            return None
        shape, index = self.manager.current_part, self.edge_indices[0]
        cache = getattr(self, '_radius_point_edge_cache', None)
        if cache is None or cache[0] is not shape or cache[1] != index:
            try:
                kind=self._radius_curve_kind(index)
                ends = radius_point_endpoints(shape,index,circular=kind is True,native=kind if isinstance(kind,str) else None)
            except (ValueError, RuntimeError, IndexError):
                ends = None
            cache = self._radius_point_edge_cache = shape, index, ends
        return cache[2]

    def _clear_radius_point_labels(self):
        for suffix in ('points', 'labels'):
            self.manager.plotter.remove_actor(f'fillet_radius_points-{suffix}', render=False)

    def _show_radius_points(self, group, endpoints):
        self.radius_points.setProperty('defaultRadius', (group.radius + group.end_radius) / 2)
        self.radius_points.bind(group.points, endpoints is not None, visible=group.variable)
        plotter = self.manager.plotter
        self._clear_radius_point_labels()
        if endpoints is None or not group.variable or not group.points:
            return
        start, end = map(np.asarray, endpoints)
        percentages = [0., *(point[0] for point in group.points), 100.]
        if self._radius_curve_kind(self.edge_indices[0]):
            positions = arc_station_positions(self.manager.current_part, self.edge_indices[0], start, end, percentages)
        else:
            positions = [start + (end - start) * p / 100 for p in percentages]
        plotter.add_point_labels(np.asarray(positions),
                                 [f'{position:g}%' for position in percentages], name='fillet_radius_points',
                                 font_size=12, point_size=7, pickable=False, always_visible=True,
                                 reset_camera=False, render=False)

    def _show_fillet_sets(self):
        field = self.controls['value']
        self.fillet_set_list.show_sets(self.fillet_sets, self.active_fillet_set,
                                       lambda value: f'{value / field.length_scale:.4g}{field.suffix()}',
                                       lambda group: len(self._fillet_selection(group)))

    def uses_rule_fillet(self):
        return self.fillet_type.currentData() == 'rule'

    def uses_full_round(self):
        return self.fillet_type.currentData() == 'full_round'

    def change_fillet_type(self):
        self.picking_geometry = True
        self.update_preview()

    def _fillet_editing_edges(self):
        modifiers = QtWidgets.QApplication.keyboardModifiers()
        return (self.picking_geometry or self.manager.control_modifier_active()
                or bool(modifiers & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier)))

    def _fillet_other_set(self, index):
        return next((i for i, group in enumerate(self.fillet_sets)
                     if i != self.active_fillet_set and index in self._fillet_selection(group)), None)

    def _change_fillet_pick_type(self):
        self.picking_geometry = True
        if self._picking_fillet_features() and not self.fillet_feature.count():
            from UI.model.fillet_feature_selection import fillet_feature_choices

            for feature_id, title in fillet_feature_choices(self.manager.parametric_graph):
                self.fillet_feature.addItem(title, feature_id)
        self.update_preview()

    def _picking_fillet_features(self):
        return (self.fillet_pick_type.currentData() == 'features'
                and self.radius_type.currentData() != 'variable' and not self._using_profile_fillet())

    def _toggle_fillet_feature(self):
        from UI.model.fillet_feature_selection import surviving_operation_edges

        if not self._picking_fillet_features() or not (feature_id := self.fillet_feature.currentData()):
            return
        try:
            candidates = surviving_operation_edges(self.manager.parametric_graph, feature_id, self.manager.current_part)
            edges = self._eligible_fillet_seeds(candidates)
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self._toggle_fillet_seeds(edges)

    def _using_asymmetric_fillet(self):
        return self.radius_type.currentData() == 'asymmetric'

    def _using_curvature_fillet(self):
        return self.radius_type.currentData() == 'constant' and self.fillet_continuity.currentData() == 'g2'

    def _using_profile_fillet(self):
        return self._using_asymmetric_fillet() or self._using_curvature_fillet()

    def _profile_fillet_candidates(self):
        from UI.model.chamfer_operations import chamfer_reference_faces
        from UI.model.rotational_profile_fillet import reference_faces

        shape = self.manager.current_part
        cached = getattr(self, '_profile_candidates_cache', None)
        if cached is None or cached[0] is not shape:
            straight = {index: (False, faces) for index, faces in chamfer_reference_faces(shape).items()}
            straight.update(reference_faces(shape))
            cached = shape, straight
            self._profile_candidates_cache = cached
        return cached[1]

    def _profile_fillet_mode(self, index):
        return self._profile_fillet_candidates().get(index, (False, ()))[0]

    def profiled_fillet_selection(self):
        self._save_active_fillet_set()
        active = self.fillet_sets[self.active_fillet_set]
        if len(self.fillet_sets) != 1 or len(active.edges) != 1:
            raise ValueError('This fillet mode needs one edge in one selection set.')
        index, = active.edges
        mode, sides = self._profile_fillet_candidates().get(index, (False, ()))
        if not sides or (mode and active.side not in sides):
            raise ValueError('Pick a straight planar edge or a supported round rim from its first face.')
        face = active.side if active.side in sides else sides[0]
        return index, face, active.radius, active.end_radius, active.flip, active.weight

    def _asymmetric_fillet_hit(self):
        face, _ = self.manager._get_face_under_mouse()
        if face < 0:
            return None
        index = self.manager._edge_on_face(face)
        if index is None:
            return None
        _, sides = self._profile_fillet_candidates().get(index, (False, ()))
        return (index, face) if face in sides else None

    def _picking_fillet_faces(self):
        return (self.fillet_pick_type.currentData() == 'faces'
                and self.radius_type.currentData() != 'variable' and not self._using_profile_fillet())

    def _fillet_face_edges(self, index):
        from UI.model.rule_fillet import rule_fillet_edges

        candidates = rule_fillet_edges(self.manager.current_part, 'all', (index,))
        return self._eligible_fillet_seeds(candidates)

    def _eligible_fillet_seeds(self, candidates):
        usable = []
        for edge in candidates:
            try:
                self._fillet_chains.chain(edge)
            except ValueError:
                continue
            usable.append(edge)
        if not usable:
            raise ValueError('This selection has no supported fillet edges.')
        return tuple(usable)

    def _toggle_fillet_seeds(self, indices):
        group = self.fillet_sets[self.active_fillet_set]
        self._save_active_fillet_set()
        try:
            target = {member for i in indices for member in self._fillet_chain(group, i)}
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        other = next((found for member in sorted(target) if (found := self._fillet_other_set(member)) is not None), None)
        if other is not None:
            self.message.setText(f'That edge or tangent chain is already in selection set {other + 1}.')
            return
        selected = set(self._fillet_selection(group))
        if target <= selected:
            for seed in tuple(group.edges):
                try:
                    chain = self._fillet_chain(group, seed)
                except ValueError:
                    chain = (seed,)
                if target.intersection(chain):
                    group.edges.remove(seed)
            if not group.edges:
                self.picking_geometry = True
        else:
            for index in indices:
                if index not in selected:
                    group.edges.append(index)
                    selected.update(self._fillet_chain(group, index))
            group.edges.sort()
        self.update_preview()

    def fillet_scene_hover(self):
        manager = self.manager
        target = None
        if self._fillet_editing_edges():
            if self.uses_rule_fillet() and not self.rule_fillet.uses_faces:
                pass
            elif self.uses_rule_fillet() or self.uses_full_round() or self._picking_fillet_faces():
                index, _ = manager._get_face_under_mouse()
                if index >= 0:
                    target = 'face', index
            elif self._using_profile_fillet():
                if (pick := self._asymmetric_fillet_hit()) is not None:
                    target = 'edge', pick[0]
            elif not self._picking_fillet_features():
                index = manager._edge_at_cursor()
                if index is not None:
                    try:
                        contour = self._fillet_chain(self.fillet_sets[self.active_fillet_set], index)
                    except ValueError:
                        contour = (index,)
                    if all(self._fillet_other_set(member) is None for member in contour):
                        target = ('edge_chain', contour) if len(contour) > 1 else ('edge', index)
        if target != manager.hover_target:
            manager.preview_scene_target(target)
            manager.hover_target = target

    def hole_scene_hover(self):
        manager = self.manager
        target = None
        if self.picking_reference is not None and self.face_index >= 0:
            index = manager._edge_on_face(self.face_index, eligible=is_hole_reference_edge)
            if index is not None:
                target = 'edge', index
        elif self.picking_centers and self.hole_mode == 'rims':
            index = self._hole_rim_under_cursor()
            if index is not None:
                target = 'edge', index
        elif self.picking_depth:
            index, _ = manager._get_face_under_mouse()
            if index >= 0 and (self.hole_uses_plane() or index != self.face_index):
                face = manager.current_part.faces()[index]
                if face.geom_type == cad.GeomType.PLANE or is_round_limit_face(face):
                    target = 'face', index
        if target != manager.hover_target:
            manager.preview_scene_target(target)
            manager.hover_target = target

    def toggle_edge_pick(self):
        self.picking_geometry = not self.picking_geometry or not self.edge_indices
        self.update_preview()

    def clear_edge_pick(self):
        self.edge_indices.clear()
        self.picking_geometry = True
        self.update_preview()

    def clear_preview(self, *args):
        if self.kind == 'hole':
            self.manager.clear_scene_hover(render=False)
            self.manager.plotter.remove_actor('hole_centers', render=False)
            self.manager.plotter.remove_actor('hole_reference_edges', render=False)
            self.manager.plotter.remove_actor('hole_reference_dimensions', render=False)
            self.manager.plotter.remove_actor('hole_rim_edges', render=False)
        if self.kind == 'fillet_selected':
            self.manager.clear_scene_hover(render=False)
            self.manager.plotter.remove_actor('fillet_input_edges', render=False)
            self._clear_radius_point_labels()
            body = self.preview_body()
            if body is not None and hasattr(self, '_body_original_opacity'):
                body.GetProperty().SetOpacity(self._body_original_opacity)
            for actor, was_visible in self._original_edge_highlights:
                actor.SetVisibility(was_visible)
            self._original_edge_highlights.clear()
        super().clear_preview(*args)

    def clear_shell_openings(self):
        self.face_indices.clear()
        self.face_index=-1
        self.selected_body=None
        self.picking_geometry=True
        self.update_preview()

    def toggle_face_pick(self):
        was_placing = self.picking_geometry and not self.picking_depth and self.picking_reference is None
        self.picking_reference = None
        self.picking_centers = False
        self.picking_depth = False
        self.picking_geometry = not was_placing
        self.update_preview()

    def change_hole_placement(self, *_):
        self.picking_reference = None
        self.hole_offsets[self.hole_mode] = tuple(self.hole_field_value(key, True) for key in ('offset_u', 'offset_v'))
        previous = self.hole_mode
        self.hole_mode = self.controls['placement'].currentData()
        if previous != 'rims' and self.hole_mode == 'rims':
            self._pre_rim_cut_mode = self.hole_cut.mode.currentData()
        elif previous == 'rims' and self.hole_mode != 'rims':
            with QtCore.QSignalBlocker(self.hole_cut.mode):
                self.hole_cut.mode.setCurrentIndex(self.hole_cut.mode.findData(self._pre_rim_cut_mode))
        self._set_hole_offsets(*self.hole_offsets[self.hole_mode])
        self.picking_depth = False
        self.picking_geometry = not self.hole_uses_plane() and self.face_index < 0
        self.picking_centers = ((self.hole_mode == 'sketch' and (self.face_index >= 0 or self.hole_uses_plane())
                                 and not self.center_names)
                                or self.hole_mode == 'rims' and self.face_index >= 0 and not self.hole_rim_indices)
        self.update_preview()

    def hole_uses_plane(self):
        return (self.hole_mode == 'plane'
                or self.hole_mode == 'sketch' and self.controls['hole_sketch_base'].currentData() == 'sketch')

    def hole_placement_parameter(self):
        if self.hole_mode == 'plane':
            selection = self.controls['hole_start_plane'].currentData()
        elif self.hole_uses_plane() and self.center_sketch:
            selection = {'kind': 'sketch_plane', 'feature_id': self.center_sketch}
        else:
            selection = None
        if self.hole_uses_plane() and selection is None:
            raise ValueError('Select a placement plane or visible sketch points for Hole.')
        return selection

    def hole_placement_geometry(self):
        from UI.model.hole_operation import hole_placement_plane

        selection = self.hole_placement_parameter()
        if selection is None:
            if self.face_index < 0:
                raise ValueError('Select a placement face.')
            return self.manager.current_part.faces()[self.face_index]
        return hole_placement_plane(selection, self.manager.parametric_graph.results)

    def hole_placement_frame(self):
        return self.operations._hole_placement_frame(self.hole_placement_geometry())

    def update_hole_visibility(self, hidden_ids):
        if self.hole_cut.set_hidden(hidden_ids):
            self.request_preview()

    def _set_hole_offsets(self, u, v):
        first, second = self.controls['offset_u'], self.controls['offset_v']
        with QtCore.QSignalBlocker(first), QtCore.QSignalBlocker(second):
            first.load_parameter(u, first.variables)
            second.load_parameter(v, second.variables)

    def clear_hole_placement(self):
        self.picking_reference = None
        self.reset_hole_branch()
        self.hole_reference_edges = [None, None]
        self.face_indices.clear()
        self.face_index = -1
        self.selected_body = None
        self.center_sketch = None
        self.center_names.clear()
        self.hole_rim_indices.clear()
        self._set_hole_offsets(0., 0.)
        self.hole_offsets = {'point': (0., 0.), 'sketch': (0., 0.), 'plane': (0., 0.), 'rims': (0., 0.)}
        self.depth_target = None
        depth_plane = self.controls['hole_depth_plane']
        with QtCore.QSignalBlocker(depth_plane):
            depth_plane.setCurrentIndex(0)
        self.picking_centers = self.picking_depth = False
        self.picking_geometry = True
        self.update_preview()

    def clear_sketch_centers(self):
        if self.hole_mode == 'rims':
            self.hole_rim_indices.clear()
        else:
            self.center_sketch = None
            self.center_names.clear()
        self.picking_centers = self.face_index >= 0 or self.hole_uses_plane()
        self.picking_geometry = not self.picking_centers
        self.picking_depth = False
        self.update_preview()

    def toggle_center_pick(self):
        self.picking_reference = None
        self.picking_centers = not self.picking_centers
        self.picking_depth = False
        self.picking_geometry = False
        self.update_preview()

    def _hole_ref_callback(self, index, *, clear):
        def pick():
            if clear:
                self.clear_hole_reference(index)
            else:
                self.toggle_hole_reference(index)
        return pick

    def toggle_hole_reference(self, index):
        if self.hole_mode != 'point' or self.face_index < 0:
            return
        self.picking_reference = None if self.picking_reference == index else index
        self.picking_centers = self.picking_depth = False
        self.picking_geometry = self.picking_reference is not None
        self.update_preview()

    def hole_reference_dimensions(self, *, save_expressions=False):
        if self.hole_mode != 'point':
            return []
        return [(edge, self.hole_field_value(f'reference_{i + 1}', save_expressions))
                for i, edge in enumerate(self.hole_reference_edges) if edge is not None]

    def _hole_resolved_offsets(self):
        offsets = self.controls['offset_u'].value(), self.controls['offset_v'].value()
        if not (dimensions := self.hole_reference_dimensions()):
            return offsets
        part = self.manager.current_part
        face = part.faces()[self.face_index]
        edges = part.edges()
        records = [(edges[edge], distance) for edge, distance in dimensions]
        return hole_reference_offsets(face, offsets, records,
                                      branch=self.hole_selected_branch(face, offsets, [edge for edge, _ in records]))

    def hole_selected_branch(self, face, offsets, edges):
        branch = hole_reference_branch(face, offsets, edges)
        return -branch if branch is not None and self.hole_other_branch.isChecked() else branch

    def reset_hole_branch(self):
        with QtCore.QSignalBlocker(self.hole_other_branch):
            self.hole_other_branch.setChecked(False)

    def clear_hole_reference(self, index):
        try:
            self._set_hole_offsets(*self._hole_resolved_offsets())
        except ValueError:
            # Allow clearing a bad dimension to recover the last free position.
            pass
        self.reset_hole_branch()
        self.hole_reference_edges[index] = None
        if index == 0 and self.hole_reference_edges[1] is not None:
            self.hole_reference_edges[:] = [self.hole_reference_edges[1], None]
            retained = self.controls['reference_2']
            parameter = self.hole_field_value('reference_2', True)
            with QtCore.QSignalBlocker(self.controls['reference_1']):
                self.controls['reference_1'].load_parameter(parameter, retained.variables)
        self.picking_reference = None
        self.picking_geometry = False
        self.update_preview()

    def pick_hole_reference(self):
        index = self.picking_reference
        edge = self.manager._edge_on_face(self.face_index, eligible=is_hole_reference_edge)
        if edge is None:
            self.message.setText('Click a straight edge, circular edge or arc of the placement face.')
            return
        other = self.hole_reference_edges[1 - index]
        if edge == other:
            self.message.setText('Choose a different boundary edge.')
            return
        part = self.manager.current_part
        face, edges = part.faces()[self.face_index], part.edges()
        try:
            position = self._hole_resolved_offsets()
            distance = hole_reference_distance(face, edges[edge], position)
            pair = [(edges[edge], distance)]
            if other is not None:
                pair.append((edges[other], self.controls[f'reference_{2 - index}'].value()))
            hole_reference_offsets(face, position, pair)
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self._set_hole_offsets(*position)
        self.reset_hole_branch()
        self.hole_reference_edges[index] = edge
        field = self.controls[f'reference_{index + 1}']
        with QtCore.QSignalBlocker(field):
            field.load_parameter(distance, field.variables)
        self.picking_reference = None
        self.picking_geometry = False
        self.update_preview()

    def cancel_geometry_pick(self):
        self.picking_reference = None
        return super().cancel_geometry_pick()

    def pick_instruction(self):
        if self.kind == 'fillet_selected':
            if self._using_profile_fillet() and not (self.uses_rule_fillet() or self.uses_full_round()):
                return 'Pick one straight edge from the first of its two planar faces.'
            if self.uses_full_round():
                return 'Select a planar band or ring and the two faces that meet it.'
            if self.uses_rule_fillet() and not self.rule_fillet.uses_faces:
                return 'Add operations to derive their surviving faces.'
            if self.uses_rule_fillet() or self._picking_fillet_faces():
                return 'Select faces to include their eligible edges.'
            if self._picking_fillet_features():
                return 'Select an operation and click Select to include its surviving edges.'
            return 'Select edges to fillet.'
        if self.picking_reference is not None:
            return 'Click a straight edge, circular edge or arc of the placement face.'
        if self.picking_depth:
            return 'Click a planar or supported round face to stop the hole.'
        if self.kind == 'shell':
            return 'Click opening faces from one body. Click Done to preview.'
        if self.hole_mode == 'rims':
            return 'Select complete round openings on one planar face.'
        if self.hole_mode == 'sketch':
            return ('Click a visible named point in the sketch.' if self.hole_uses_plane()
                    else 'Click the planar face that supports the visible sketch points.')
        return 'Click the hole center on a planar face.'

    def scene_click(self):
        if self.kind == 'fillet_selected':
            if not self._fillet_editing_edges():
                return
            if self.uses_rule_fillet() or self.uses_full_round():
                if self.uses_rule_fillet() and not self.rule_fillet.uses_faces:
                    return
                index, _ = self.manager._get_face_under_mouse()
                if index >= 0:
                    (self.full_round if self.uses_full_round() else self.rule_fillet).pick(index)
                return
            if self._using_profile_fillet():
                if (pick := self._asymmetric_fillet_hit()) is not None:
                    index, face = pick
                    group = self.fillet_sets[self.active_fillet_set]
                    if index in group.edges and group.side == face:
                        group.edges.clear()
                        group.side = None
                        self.picking_geometry = True
                    else:
                        group.edges[:] = [index]
                        group.side = face
                    self.update_preview()
                return
            if self._picking_fillet_faces():
                index, _ = self.manager._get_face_under_mouse()
                if index >= 0:
                    try:
                        indices = self._fillet_face_edges(index)
                    except ValueError as exc:
                        self.message.setText(str(exc))
                    else:
                        self._toggle_fillet_seeds(indices)
            elif not self._picking_fillet_features():
                index = self.manager._edge_at_cursor()
                if index is not None:
                    self._toggle_fillet_seeds((index,))
            return
        if self.picking_reference is not None:
            self.pick_hole_reference()
            return
        if self.picking_depth:
            index, _ = self.manager._get_face_under_mouse()
            shape = self.manager.current_part
            if index >= 0 and (self.hole_uses_plane() or index != self.face_index):
                face = shape.faces()[index]
                if face.geom_type != cad.GeomType.PLANE and not is_round_limit_face(face):
                    self.message.setText('Click a planar or supported round face to stop the hole.')
                    return
                self.depth_target = self.manager.operation_geometry_selection('face', index)
                combo = self.controls['hole_depth_plane']
                with QtCore.QSignalBlocker(combo):
                    combo.setCurrentIndex(0)
                self.picking_depth = self.picking_geometry = False
                self.update_preview()
            return
        if self.picking_centers:
            if self.hole_mode == 'rims':
                self.pick_hole_rim()
            else:
                self.pick_sketch_center()
        elif self.picking_geometry:
            index, _ = self.manager._get_face_under_mouse()
            if index < 0:
                return
            if self.kind == 'hole':
                self.pick_hole_placement(index)
                return
            from UI.model.transforms import body_index_for_face
            body = body_index_for_face(self.manager.current_part, index)
            if self.selected_body != body:
                self.face_indices.clear()
            if index in self.face_indices:
                self.face_indices.remove(index)
            else:
                self.face_indices.add(index)
            self.face_index = index if index in self.face_indices else min(self.face_indices, default=-1)
            self.selected_body = body
            self.update_preview()

    def pick_hole_placement(self, index):
        from UI.model.transforms import body_index_for_face

        shape = self.manager.current_part
        face = shape.faces()[index]
        if face.geom_type != cad.GeomType.PLANE:
            self.message.setText('Click a planar face for Hole.')
            return
        if self.hole_mode == 'point':
            try:
                offsets = self.operations.hole_face_offsets(face, self.manager.cell_picker.GetPickPosition())
            except ValueError as exc:
                self.message.setText(str(exc))
                return
            self._set_hole_offsets(*offsets)
            self.reset_hole_branch()
            self.hole_reference_edges = [None, None]
        if index != self.face_index:
            self.hole_reference_edges = [None, None]
            self.center_sketch = None
            self.center_names.clear()
            self.hole_rim_indices.clear()
            self.depth_target = None
            depth_plane = self.controls['hole_depth_plane']
            with QtCore.QSignalBlocker(depth_plane):
                depth_plane.setCurrentIndex(0)
            self.hole_offsets = {'point': (0., 0.), 'sketch': (0., 0.), 'plane': (0., 0.), 'rims': (0., 0.)}
            if self.hole_mode == 'sketch':
                self._set_hole_offsets(0., 0.)
        self.face_index = index
        self.face_indices = {index}
        self.selected_body = body_index_for_face(shape, index)
        self.picking_geometry = False
        self.picking_centers = (self.hole_mode == 'sketch' and not self.center_names
                                or self.hole_mode == 'rims' and not self.hole_rim_indices)
        self.update_preview()

    def _hole_rim_under_cursor(self):
        if self.face_index < 0:
            return None
        part = self.manager.current_part
        face = part.faces()[self.face_index]
        rims = inner_circular_rims(face)
        if not rims:
            return None
        return self.manager._edge_on_face(self.face_index,
                                          eligible=lambda edge: any(edge.is_same(rim) for rim in rims))

    def pick_hole_rim(self):
        index = self._hole_rim_under_cursor()
        if index is None:
            self.message.setText('Select complete round openings on one planar face.')
            return
        if index in self.hole_rim_indices:
            self.hole_rim_indices.remove(index)
        elif len(self.hole_rim_indices) < MAX_HOLE_RIMS:
            self.hole_rim_indices.append(index)
        else:
            self.message.setText('Select between one and 32 circular openings.')
            return
        self.update_preview()

    def pick_sketch_center(self):
        manager = self.manager
        auto_plane = self.hole_uses_plane()
        face = None
        if not auto_plane:
            if self.face_index < 0:
                self.message.setText('Select a placement face first.')
                return
            face = list(manager.current_part.faces())[self.face_index]
            if face.geom_type != cad.GeomType.PLANE:
                self.message.setText('Select a planar placement face.')
                return
            normal = face.normal_at()
        renderer = manager.plotter.renderer
        x, y = manager.plotter.iren.get_event_position()
        candidates = []
        for sketch_id, actors in manager.sketch_spatial_by_feature.items():
            if not any(actor.GetVisibility() for actor in actors):
                continue
            sketch = manager.parametric_graph.results.get(sketch_id)
            state = getattr(sketch, 'constraint_status', None)
            if state is None:
                continue
            for name, point in state.points.items():
                world = sketch.plane.from_local_coords((*point, 0))
                if face is not None and (abs((world - face.center()).dot(normal)) > 1e-6 or not face.is_inside(world)):
                    continue
                renderer.SetWorldPoint(*world, 1.)
                renderer.WorldToDisplay()
                sx, sy, depth = renderer.GetDisplayPoint()
                distance = (x - sx)**2 + (y - sy)**2
                if 0 <= depth <= 1 and distance <= 14**2:
                    candidates.append((distance, sketch_id, name))
        if not candidates:
            self.message.setText('Click a visible named sketch point.' if auto_plane
                                 else 'Click a visible named sketch point on the selected face.')
            return
        _, sketch_id, name = min(candidates)
        if sketch_id != self.center_sketch:
            self.center_names.clear()
            self.center_sketch = sketch_id
        modifiers = QtWidgets.QApplication.keyboardModifiers()
        if manager.control_modifier_active() or modifiers & (QtCore.Qt.ControlModifier | QtCore.Qt.MetaModifier):
            if name in self.center_names:
                self.center_names.remove(name)
            else:
                self.center_names.append(name)
        else:
            self.center_names[:] = [name]
        self.update_preview()

    def shell_values(self):
        direction = self.controls['direction'].currentData()
        thickness = self.controls['value'].value()
        return (thickness if direction == 'outside' else -thickness,
                self.controls['outside'].value() if direction == 'both' else 0.)

    def change_hole_depth(self, *_):
        if self.picking_depth and self.controls['extent'].currentData() != 'to':
            self.picking_depth = self.picking_geometry = False
        self.request_preview()

    def change_hole_limit_plane(self, *_):
        self.depth_target = self.controls['hole_depth_plane'].currentData()
        self.picking_reference = None
        self.picking_depth = self.picking_geometry = self.picking_centers = False
        self.request_preview()

    def clear_hole_depth_target(self):
        self.picking_reference = None
        self.depth_target = None
        combo = self.controls['hole_depth_plane']
        with QtCore.QSignalBlocker(combo):
            combo.setCurrentIndex(0)
        self.picking_centers = False
        self.picking_depth = self.picking_geometry = True
        self.update_preview()

    def toggle_depth_pick(self):
        self.picking_reference = None
        self.picking_centers = False
        self.picking_depth = not self.picking_depth
        self.picking_geometry = self.picking_depth
        self.update_preview()

    def hole_thread_designation(self):
        c = self.controls
        key = 'inch_designation' if c['tap_standard'].currentData() == 'unified_inch' else 'designation'
        return c[key].currentData() if c['hole_tap_type'].currentData() == 'tapped' else None

    def _refresh_inch_tolerance(self, designation, translate=None):
        from UI.main.unified_hole_class_controls import refresh_hole_class

        if translate is not None:
            self._unified_class_translate = translate
        standard = self.controls['tap_standard'].currentData()
        if standard == 'iso_metric':
            designation = self.hole_thread_designation()
        if designation is None:
            self.tap_profile.clear()
            return None
        field = self.controls['inch_tolerance' if standard == 'unified_inch' else 'tolerance']
        recipe = self.thread_class_profile.refresh(standard, self.controls['modeled'].isChecked(),
                                                   field.currentData(), designation=designation)
        return refresh_hole_class(field, standard, designation, recipe, self.tap_profile, self._unified_class_translate)

    def hole_clearance(self):
        c = self.controls
        if c['hole_tap_type'].currentData() != 'clearance':
            return None
        return {'standard': 'iso273', 'size': c['clearance_size'].currentData(),
                'fit': c['clearance_fit'].currentData()}

    def hole_taper_tap(self):
        c = self.controls
        if c['hole_tap_type'].currentData() != 'taper':
            return None
        return {'standard': 'npt', 'size': c['taper_size'].currentData()}

    def update_taper_description(self, unit, translate=str):
        from UI.model.taper_pipe_threads import taper_pipe_thread

        if selection := self.hole_taper_tap():
            tap = taper_pipe_thread(selection)
            norm = LENGTH_UNITS[unit]
            mode='Modeled nominal' if self.controls['modeled_taper'].isChecked() else 'Cosmetic'
            template=translate('{mode} · Ø{diameter} {unit} at entry · Default length {length} {unit}')
            self.taper_description.setText(template.format(mode=translate(mode),
                diameter=f'{2*tap.minor_radius()/norm:.5g}',unit=unit,length=f'{tap.default_length/norm:.5g}'))

    def update_clearance_diameter(self, unit):
        from UI.model.hole_clearance import clearance_diameter

        selection = self.hole_clearance()
        if selection:
            diameter = clearance_diameter(selection)
            self.clearance_value.setText(f'{diameter / LENGTH_UNITS[unit]:.5g} {unit}')

    def effective_hole_diameter(self):
        from UI.model.hole_clearance import clearance_diameter

        selection = self.hole_clearance()
        return clearance_diameter(selection) if selection else self.controls['diameter'].value()

    def angled_drill_point(self):
        c = self.controls
        return (c['drill_point'].group.checkedId() == 1
                and c['extent'].currentData() == 'distance' and self.hole_taper_tap() is None
                and hole_drill_point_available(designation=self.hole_thread_designation()))

    def update_total_hole_depth(self, unit):
        c = self.controls
        total = c['depth'].value() + hole_tip_length(self.effective_hole_diameter(), c['tip_angle'].value())
        self.tip_depth.setText(f'{total / LENGTH_UNITS[unit]:.4f} {unit}')

    def hole_field_value(self, key, save_expressions):
        field = self.controls[key]
        expression = field.stored_expression() if save_expressions else None
        return expression if expression is not None else field.value()

    def hole_parameters(self, *, save_expressions=False):
        c = self.controls

        def value(key):
            return self.hole_field_value(key, save_expressions)
        sketch_mode = self.hole_mode == 'sketch'
        if self.hole_mode == 'rims' and not self.hole_rim_indices:
            raise ValueError('Select complete round openings on one planar face.')
        if sketch_mode and not self.center_names:
            raise ValueError('Select at least one visible sketch point on the placement face.')
        extent = c['extent'].currentData()
        kind = c['hole_kind'].currentData()
        params = dict(diameter=value('diameter') if c['diameter'].isEnabled() else c['diameter'].value(),
                      depth=value('depth') if extent == 'distance' else c['depth'].value(),
                      offset_u=value('offset_u'), offset_v=value('offset_v'),
                      through_all=extent == 'all', flip=c['flip'].isChecked(), hole_kind=kind,
                      head_diameter=value('head_diameter') if kind != 'simple' else c['head_diameter'].value(),
                      head_depth=value('head_depth') if kind == 'counterbore' else c['head_depth'].value(),
                      head_angle=value('head_angle') if kind == 'countersink' else c['head_angle'].value(),
                      centers={'sketch_id': self.center_sketch, 'points': list(self.center_names)} if sketch_mode else None)
        if extent == 'to':
            if self.depth_target is None:
                raise ValueError('Select an end face or construction plane.')
            params['depth_target'] = self.depth_target
            if is_round_limit_selection(self.depth_target, self.manager.current_part):
                params[ROUND_HOLE_LIMIT] = True
            else:
                if self.depth_target.get('kind') == 'face' and c[FINITE_HOLE_END].isChecked():
                    params[FINITE_HOLE_END] = True
                clearance = value(HOLE_END_CLEARANCE)
                if clearance != 0.:
                    params[HOLE_END_CLEARANCE] = clearance
        if self.angled_drill_point():
            params.update(drill_point='angle', tip_angle=value('tip_angle'))
        if clearance := self.hole_clearance():
            params['clearance'] = clearance
        if designation := self.hole_thread_designation():
            standard = c['tap_standard'].currentData()
            tolerance = self._refresh_inch_tolerance(designation)
            if tolerance and self.thread_class_profile.currentData():
                params['thread_class_profile'] = self.thread_class_profile.currentData()
            params.update(designation=designation, tolerance=tolerance,
                          modeled=c['modeled'].isChecked(), left=c['left'].isChecked())
            if standard != 'iso_metric':
                params['tap_standard'] = standard
            if extent == 'distance' and c['custom_tap_span'].isChecked():
                params['tap_span'] = {'start': value('tap_start'), 'length': value('tap_length')}
        if taper_tap := self.hole_taper_tap():
            params['taper_tap'] = taper_tap
            params['left'] = c['left'].isChecked()
            if c['modeled_taper'].isChecked():
                params['modeled_taper']=True
            if c['custom_taper_length'].isChecked():
                params['taper_length'] = value('taper_length')
        return params

    def build_shape(self):
        c, op, shape = self.controls, self.operations, self.manager.current_part
        if self.kind == 'hole':
            self.hole_cut.reviewed = self.hole_cut.origins = ()
            self.hole_cut.summary.clear()
        if self.kind == 'fillet':
            return op.fillet_all(shape, c['value'].value())
        if self.kind == 'chamfer':
            return op.chamfer_all(shape, c['value'].value())
        if self.kind == 'fillet_selected':
            if self.uses_full_round():
                from UI.model.full_round_fillet import preview_full_round_sets

                groups = tuple(tuple(group) for group in self.full_round.sets)
                cached = getattr(self, '_full_round_cache', None)
                if cached is not None and cached[0] is shape and cached[1] == groups:
                    return cached[2]
                result, use_cap = preview_full_round_sets(shape, groups)
                self._full_round_cache = shape, groups, result, use_cap
                return result
            if self.corner_transition.active and not (self.uses_rule_fillet() or self.uses_full_round()):
                from UI.model.trihedral_corner import setback_edge_groups

                groups = tuple(self.fillet_values())
                if self._using_profile_fillet() or any(group.asymmetric or group.curvature for group in self.fillet_sets):
                    raise ValueError('Setback corner currently requires constant radii.')
                key = groups, self.corner_transition.setback()
                cached = getattr(self, '_setback_shape_cache', None)
                if cached is not None and cached[0] is shape and cached[1] == key:
                    return cached[2]
                result = setback_edge_groups(shape, *key)
                self._setback_shape_cache = shape, key, result
                return result
            strict_rule = self.uses_rule_fillet() and (self.rule_fillet.edge_type != 'both' or self.rule_fillet.uses_operations)
            if not self.uses_rule_fillet() and self._using_profile_fillet():
                from UI.model.asymmetric_fillet import asymmetric_fillet, curvature_fillet
                from UI.model.rotational_profile_fillet import rotational_profile_fillet

                edge, face, first, second, flip, weight = self.profiled_fillet_selection()
                curvature = self._using_curvature_fillet()
                values = (first, weight) if curvature else (second, first) if flip else (first, second)
                mode = self._profile_fillet_mode(edge)
                key = (curvature, mode, edge, face, values)
                cached = getattr(self, '_profile_fillet_cache', None)
                if cached is not None and cached[0] is shape and cached[1] == key:
                    return cached[2]
                if mode:
                    result = rotational_profile_fillet(shape, edge, face, *values, mode, curvature=curvature)
                else:
                    operation = curvature_fillet if curvature else asymmetric_fillet
                    result = operation(shape, edge, face, *values)
                self._profile_fillet_cache = shape, key, result
                return result
            if self.uses_rule_fillet():
                groups = ((self.rule_fillet.edges(), c['rule_radius'].value(), None, ()),)
            else:
                groups = tuple(self.fillet_values())
            cache = getattr(self, '_fillet_shape_cache', None)
            if cache is not None and cache[0] is shape and cache[1:3] == (groups, strict_rule):
                return cache[3]
            result = op.fillet_edge_groups(shape, groups, strict_scope=strict_rule)
            self._fillet_shape_cache = shape, groups, strict_rule, result
            return result
        if self.kind == 'chamfer_selected':
            return op.chamfer_edges(shape, self.edge_indices, c['value'].value())
        def hole_geometry(target, face_indices):
            args = self.hole_parameters()
            args['offset_u'], args['offset_v'] = self._hole_resolved_offsets()
            graph = self.manager.parametric_graph
            results = graph.results if graph is not None else {}
            centers = args.pop('centers')
            args['locations'] = op.hole_locations(results, centers) if centers else None
            if self.hole_mode == 'rims':
                args['rim_edges'] = rim_edges_by_index(shape, self.hole_rim_indices)
            args['kind'] = args.pop('hole_kind')
            if depth_target := args.pop('depth_target', None):
                source_id = graph.latest_solid_id if graph else None
                args['target'] = resolve_hole_limit(depth_target, shape, source_id,
                                                    graph.body_names.get(source_id) if graph else None, results,
                                                    exact_round=args.pop(ROUND_HOLE_LIMIT, False))
            scope = self.hole_cut.indices(shape, independent=self.hole_uses_plane())
            if scope is not None:
                result = op._build_holes(shape, self.hole_placement_geometry(), **args, scoped_indices=scope)
                self.hole_cut.capture(result)
                return result.shape
            if not face_indices:
                raise ValueError('Select a placement face.')
            return op.hole_at_face_center(target, face_indices[0], **args)

        def apply_feature(target, face_indices):
            if self.kind == 'shell':
                if not face_indices:
                    raise ValueError('Select one or more opening faces.')
                return op.shell_faces(target, face_indices, *self.shell_values())
            if self.kind == 'offset':
                return op.offset_solid(target, c['value'].value())
            return hole_geometry(target, face_indices)
        indices = sorted(self.face_indices) if self.kind == 'shell' else ([self.face_index] if self.face_index >= 0 else [])
        target_one = (self.kind == 'shell'
                      or self.kind == 'hole' and not self.hole_uses_plane()
                      and self.hole_cut.mode.currentData() == 'placement'
                      or self.scope is not None and self.scope.currentData() == 'selected')
        body_index = self.selected_body
        if self.kind == 'hole' and target_one and indices:
            from UI.model.transforms import body_index_for_face

            body_index = body_index_for_face(shape, indices[0])
            if body_index is None:
                raise ValueError('Choose a placement face on one unique body.')
            if body_index < len(self.hole_cut.names) and self.hole_cut.names[body_index] in self.hole_cut.hidden:
                raise ValueError('Show the Hole placement body or review the visible objects to cut.')
        if target_one and body_index is not None:
            from UI.model.transforms import apply_to_body
            faces = list(shape.faces())
            count = 0

            def apply_selected(target):
                nonlocal count
                local_faces = list(target.faces())
                result = apply_feature(target, [next((i for i, face in enumerate(local_faces)
                                                       if face.is_same(faces[index])), -1) for index in indices])
                count = len(result.solids())
                return result

            result = apply_to_body(shape, body_index, apply_selected)
            if self.kind == 'hole' and self.hole_cut.names:
                before = len(self.hole_cut.names)
                self.hole_cut.origins = (*range(body_index), *([body_index] * count), *range(body_index + 1, before))
            return result
        return apply_feature(shape, indices)

    def preview_mesh(self, shape):
        if self.kind == 'hole':
            return super().preview_mesh(self.hole_cut.visible_output(shape))
        if self.kind != 'fillet_selected':
            return super().preview_mesh(shape)
        cache = getattr(self, '_fillet_mesh_cache', None)
        if cache is None or cache[0] is not shape:
            cache = self._fillet_mesh_cache = shape, super().preview_mesh(shape)
        return cache[1]

    def operation_handle_available(self):
        if self.kind == 'fillet_selected' and (self.uses_rule_fillet() or self.uses_full_round()):
            return False
        if self.kind != 'hole':
            return True
        return (self.result_shape is not None
                and not (self.picking_geometry or self.picking_centers or self.picking_depth))

    def hole_center_points(self):
        center, _, u, v = self.hole_placement_frame()
        positions = [center]
        if self.hole_mode == 'sketch':
            source = {'sketch_id': self.center_sketch, 'points': self.center_names}
            positions = self.operations.hole_locations(self.manager.parametric_graph.results, source)
        offset_u, offset_v = self._hole_resolved_offsets()
        if self.hole_mode == 'rims':
            part = self.manager.current_part
            positions = [point for point, _ in hole_rim_anchors(
                part.faces()[self.face_index], rim_edges_by_index(part, self.hole_rim_indices))]
        shift = u * offset_u + v * offset_v
        return np.asarray([np.asarray(tuple(point)) + shift for point in positions])

    def _show_hole_centers(self):
        plotter = self.manager.plotter
        plotter.remove_actor('hole_centers', render=False)
        plotter.remove_actor('hole_reference_edges', render=False)
        plotter.remove_actor('hole_reference_dimensions', render=False)
        plotter.remove_actor('hole_rim_edges', render=False)
        if self.hole_mode == 'rims' and self.hole_rim_indices:
            self.manager._cache_body_topology()
            mesh = pv.merge([self.manager._edge_mesh(i) for i in self.hole_rim_indices], merge_points=False)
            plotter.add_mesh(mesh, name='hole_rim_edges', color='#e4a644', line_width=3,
                             pickable=False, reset_camera=False, render=False)
        dimensions = self.hole_reference_dimensions()
        if dimensions:
            self.manager._cache_body_topology()
            mesh = pv.merge([self.manager._edge_mesh(index) for index, _ in dimensions], merge_points=False)
            plotter.add_mesh(mesh, name='hole_reference_edges', color='#e4a644', line_width=3,
                             pickable=False, reset_camera=False, render=False)
        if self.result_shape is None:
            return
        if dimensions:
            part = self.manager.current_part
            face, edges = part.faces()[self.face_index], part.edges()
            offsets = self._hole_resolved_offsets()
            witnesses = [pv.Line(*segment) for index, _ in dimensions
                         if (segment := hole_reference_witness(face, edges[index], offsets)) is not None]
            if witnesses:
                actor = plotter.add_mesh(pv.merge(witnesses, merge_points=False), name='hole_reference_dimensions',
                                         color='#82e2fb', line_width=2, pickable=False,
                                         reset_camera=False, render=False)
                actor.UseBoundsOff()
        plotter.add_mesh(pv.PolyData(self.hole_center_points()), name='hole_centers', color=self.manager.selection_color, point_size=10,
                         render_points_as_spheres=True, pickable=False, reset_camera=False, render=False)

    def update_preview(self, *args):
        if self.kind == 'hole':
            if self.picking_reference is None and not self.picking_depth and not self.picking_centers:
                self.manager.clear_scene_hover(render=False)
            extent = self.controls['extent'].currentData()
            threaded = self.hole_thread_designation() is not None
            clearance = self.hole_clearance() is not None
            tapered = self.hole_taper_tap() is not None
            self.update_clearance_diameter(self.manager.document_units)
            self.update_taper_description(self.manager.document_units)
            self.controls['depth'].setEnabled(extent == 'distance')
            self.form.setRowVisible(self.controls['depth'], extent == 'distance')
            point_available = extent == 'distance' and not threaded and not tapered
            angled = self.angled_drill_point()
            self.form.setRowVisible(self.controls['drill_point'], point_available)
            self.form.setRowVisible(self.controls['tip_angle'], angled)
            self.form.setRowVisible(self.tip_depth, angled)
            depth = self.controls['depth']
            depth.setToolTip('Depth to the full-diameter shoulder, not to the tip.' if angled else '')
            if angled:
                self.update_total_hole_depth(self.manager.document_units)
            self.form.setRowVisible(self.depth_input, extent == 'to')
            self.form.setRowVisible(self.controls['hole_depth_plane'], extent == 'to')
            depth_face = self.depth_target is not None and self.depth_target.get('kind') == 'face'
            label = ('Round end selected' if is_round_limit_selection(self.depth_target, self.manager.current_part)
                     else 'End face selected' if depth_face else 'Select')
            self.depth_input.set_selection(label, depth_face, picking=self.picking_depth)
            planar = (extent == 'to' and self.depth_target is not None
                      and not is_round_limit_selection(self.depth_target, self.manager.current_part))
            self.form.setRowVisible(self.controls[FINITE_HOLE_END], planar and depth_face)
            self.form.setRowVisible(self.controls[HOLE_END_CLEARANCE], planar)
            self.controls[FINITE_HOLE_END].setEnabled(planar and depth_face)
            self.controls[HOLE_END_CLEARANCE].setEnabled(planar)
            usable_face = self.face_index >= 0
            sketch_mode = self.hole_mode == 'sketch'
            rim_mode = self.hole_mode == 'rims'
            if rim_mode:
                with QtCore.QSignalBlocker(self.hole_cut.mode):
                    self.hole_cut.mode.setCurrentIndex(self.hole_cut.mode.findData('placement'))
            independent = self.hole_uses_plane()
            self.hole_cut.sync(self.form, independent=independent, placement_only=rim_mode)
            self.form.setRowVisible(self.controls['hole_sketch_base'], sketch_mode)
            self.form.setRowVisible(self.controls['hole_start_plane'], self.hole_mode == 'plane')
            self.form.setRowVisible(self.placement_input, not independent)
            self.form.labelForField(self.placement_input).setText('Placement Face' if sketch_mode else 'Face / Point')
            self.placement_input.set_selection(('Face selected' if sketch_mode else 'Center placed')
                                               if usable_face else 'Select', usable_face,
                                               picking=self.picking_geometry and not self.picking_depth
                                               and self.picking_reference is None)
            show_references = self.hole_mode == 'point' and self.manager.parametric_graph is not None
            part = self.manager.current_part
            reference_edges = part.edges() if part is not None and any(
                index is not None for index in self.hole_reference_edges) else ()
            for index, control in enumerate(self.reference_inputs):
                selected = self.hole_reference_edges[index] is not None
                self.form.setRowVisible(control, show_references)
                control.setEnabled(usable_face and show_references
                                   and (index == 0 or self.hole_reference_edges[0] is not None))
                edge_index = self.hole_reference_edges[index]
                circular = (selected and 0 <= edge_index < len(reference_edges)
                            and is_circular_hole_edge(reference_edges[edge_index]))
                label = 'Circular edge selected' if circular else 'Edge selected' if selected else 'Select'
                control.set_selection(label, selected, picking=self.picking_reference == index)
                distance = self.controls[f'reference_{index + 1}']
                distance.setToolTip('Radial distance from the circular edge toward face material.' if circular else '')
                self.form.setRowVisible(distance, show_references and selected)
                distance.setEnabled(show_references and selected)
            branch_available = (show_references and len(self.hole_reference_dimensions()) == 2
                                and any(is_circular_hole_edge(reference_edges[i]) for i in self.hole_reference_edges
                                        if i is not None and 0 <= i < len(reference_edges)))
            self.form.setRowVisible(self.hole_other_branch, branch_available)
            self.hole_other_branch.setEnabled(branch_available)
            free = not rim_mode and len(self.hole_reference_dimensions()) < 2
            for key in ('offset_u', 'offset_v'):
                self.form.setRowVisible(self.controls[key], free)
                self.controls[key].setEnabled(free)
            self.controls['diameter'].setEnabled(not threaded and not clearance and not tapered)
            self.form.setRowVisible(self.controls['diameter'], not threaded and not clearance and not tapered)
            self.form.setRowVisible(self.controls['taper_size'], tapered)
            self.form.setRowVisible(self.controls['modeled_taper'],tapered)
            self.form.setRowVisible(self.controls['custom_taper_length'], tapered)
            self.form.setRowVisible(self.controls['taper_length'],
                                    tapered and self.controls['custom_taper_length'].isChecked())
            self.form.setRowVisible(self.taper_description, tapered)
            self.controls['extent'].setToolTip('NPT is available for Distance holes.' if tapered else '')
            for key in ('clearance_size', 'clearance_fit'):
                self.form.setRowVisible(self.controls[key], clearance)
            self.form.setRowVisible(self.clearance_standard, clearance)
            self.form.setRowVisible(self.clearance_value, clearance)
            inch = threaded and self.controls['tap_standard'].currentData() == 'unified_inch'
            for key in ('tap_standard', 'modeled'):
                self.form.setRowVisible(self.controls[key], threaded)
            for key in ('designation', 'tolerance'):
                self.form.setRowVisible(self.controls[key], threaded and not inch)
            self.form.setRowVisible(self.controls['inch_designation'], inch)
            self.form.setRowVisible(self.controls['inch_tolerance'], inch)
            self.form.setRowVisible(self.thread_class_profile, threaded)
            self._refresh_inch_tolerance(self.hole_thread_designation())
            self.form.setRowVisible(self.tap_profile, threaded and bool(self.tap_profile.text()))
            self.form.setRowVisible(self.controls['left'], threaded or tapered)
            can_limit = threaded and extent == 'distance'
            self.form.setRowVisible(self.controls['custom_tap_span'], can_limit)
            active_limit = can_limit and self.controls['custom_tap_span'].isChecked()
            for key in ('tap_start', 'tap_length'):
                self.form.setRowVisible(self.controls[key], active_limit)
            mode = self.controls['hole_kind'].currentData()
            self.form.setRowVisible(self.controls['head_diameter'], mode != 'simple')
            self.form.setRowVisible(self.controls['head_depth'], mode == 'counterbore')
            self.form.setRowVisible(self.controls['head_angle'], mode == 'countersink')
            self.form.setRowVisible(self.center_input, sketch_mode or rim_mode)
            self.form.labelForField(self.center_input).setText('Circular Openings' if rim_mode else 'Sketch Points')
            self.center_input.setEnabled((usable_face or independent) and (sketch_mode or rim_mode))
            selected_centers = self.hole_rim_indices if rim_mode else self.center_names
            label = f'{len(selected_centers)} selected' if selected_centers else 'Select'
            self.center_input.set_selection(label, bool(selected_centers), picking=self.picking_centers)
            for key, axis in (('offset_u', 'U'), ('offset_v', 'V')):
                self.form.labelForField(self.controls[key]).setText(f'Offset {axis}' if sketch_mode else f'Position {axis}')
        elif self.kind == 'shell':
            self.form.setRowVisible(self.controls['outside'], self.controls['direction'].currentData() == 'both')
        elif self.kind == 'fillet_selected':
            self.manager.clear_scene_hover(render=False)
            rule = self.uses_rule_fillet()
            full_round = self.uses_full_round()
            face_mode = rule or full_round
            self.corner_transition.sync(available=not face_mode)
            self.rule_fillet.update_fields(rule)
            self.full_round.update_fields(full_round)
            self.fillet_set_list.setVisible(not face_mode)
            for field in (self.edge_input, self.fillet_pick_type, self.fillet_tangent, self.radius_type, self.controls['value']):
                self.form.setRowVisible(field, not face_mode)
            self.form.setRowVisible(self.controls['rule_radius'], rule)
            self._save_active_fillet_set()
            self._show_fillet_sets()
            group = self.fillet_sets[self.active_fillet_set]
            variable = group.variable and not face_mode
            asymmetric = group.asymmetric and not face_mode
            curvature = group.curvature and not face_mode
            profiled = asymmetric or curvature
            self.fillet_pick_type.setEnabled(not (variable or profiled))
            self.form.setRowVisible(self.fillet_tangent, not (face_mode or profiled))
            self.form.setRowVisible(self.fillet_flip, asymmetric)
            self.form.setRowVisible(self.fillet_continuity, not face_mode and self.radius_type.currentData() == 'constant')
            self.form.setRowVisible(self.fillet_weight, curvature)
            feature_mode = not face_mode and self._picking_fillet_features()
            self.form.setRowVisible(self.fillet_feature_choice_group, feature_mode)
            self.fillet_feature_pick.setEnabled(bool(self.fillet_feature.count()))
            self.form.labelForField(self.edge_input).setText(
                'Edge from First Face' if profiled else 'Face Edges' if self._picking_fillet_faces()
                else 'Feature Edges' if feature_mode else 'Edges')
            if face_mode:
                self.radius_points.hide()
                self._clear_radius_point_labels()
            else:
                self._show_radius_points(group, self._fillet_endpoints() if variable else None)
            start = self.form.labelForField(self.controls['value'])
            start.setText('Setback 1' if asymmetric else 'Setback' if curvature else 'Chord Length' if group.chord
                          else 'Start Radius' if variable else 'Radius')
            end_field = self.controls['end_radius']
            self.form.labelForField(end_field).setText('Setback 2' if asymmetric else 'End Radius')
            end_field.setEnabled(variable or asymmetric)
            self.form.setRowVisible(end_field, variable or asymmetric)
            displayed = () if face_mode else self._fillet_selection(group)
            label = f'{len(displayed)} selected' if displayed else 'Select'
            self.edge_input.set_selection(label, bool(displayed), picking=self.picking_geometry)
            self.manager.plotter.remove_actor('extrude_preview', render=False)
            self.manager.plotter.remove_actor('fillet_input_edges', render=False)
            body = self.preview_body()
            if body is not None and hasattr(self, '_body_original_opacity'):
                body.GetProperty().SetOpacity(self._body_original_opacity)
                body.SetVisibility(self._body_original_visibility)
            edge_indices = displayed
            if rule:
                try:
                    edge_indices = self.rule_fillet.edges()
                except ValueError:
                    edge_indices = ()
            if self.picking_geometry and edge_indices:
                self.manager._cache_body_topology()
                edges = [self.manager._edge_mesh(index) for index in edge_indices]
                self.manager.plotter.add_mesh(pv.merge(edges, merge_points=False), name='fillet_input_edges',
                                              color=self.manager.selection_color, line_width=4, pickable=False,
                                              reset_camera=False, render=False)
        if self.kind == 'shell':
            label = f'{len(self.face_indices)} selected' if self.face_indices else 'Select in scene'
            self.openings.set_selection(f'Done · {label}' if self.picking_geometry else label,
                                        bool(self.face_indices),picking=self.picking_geometry)
        # Keep the canonical edge picker available even when ordinary
        # clicks are locked in preview; Ctrl/Command can still edit the set.
        self._update_common_preview(live_geometry=self.kind == 'fillet_selected', discard_stale=True)
        if self.kind == 'hole':
            self._show_hole_centers()
        if self.picking_centers:
            if self.hole_mode == 'rims' and (self.result_shape is not None or not self.hole_rim_indices):
                self.message.setText('Click an opening to add or remove it.')
            elif self.hole_mode == 'sketch' and (self.result_shape is not None or not self.center_names):
                self.message.setText('Click a visible sketch point. Hold Ctrl to add or remove more.')
        self._finish_preview()
