"""Under-ViewCube controls for rigid Move with exact geometry references."""

from PySide6 import QtWidgets
import build123d as cad

from UI.main.scene_pick_field import allow_clear
from UI.main.move_point_controls import MovePointControls
from UI.main.move_axis_cue import MoveAxisCue
from UI.model.component_spatial_pattern import spatial_axis_reference
from UI.model.geometry_references import make_reference
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import resolve_parameters
from UI.model.referenced_move import REFERENCED_MOVE, move_frame_options, referenced_move_values, resolve_move_axis


GEOMETRY_LABELS = {'line': 'Straight model edge', 'circle': 'Circular model edge', 'cylinder': 'Cylindrical model face'}


def move_variables(graph):
    return graph.values_for() | resolve_parameters(graph.parameters, quantities=True)


def populate_move_axes(combo, graph, tr):
    for letter in 'XYZ':
        combo.addItem(tr('Project {axis}').format(axis=letter), {'kind': 'world', 'axis': letter})
    for kind, label in GEOMETRY_LABELS.items():
        combo.addItem(tr(label), kind)
    for step in graph.features:
        if isinstance(graph.results.get(step.id), cad.Axis):
            combo.addItem(step.name, {'kind': 'datum', 'source': step.id})
    for label, frame in move_frame_options(graph):
        for letter in 'XYZ':
            kind, identity = ('component_axis', frame['component']) if isinstance(frame, dict) else ('frame', frame)
            prefix = tr('Component: {name}').format(name=label) if isinstance(frame, dict) else label
            combo.addItem(f'{prefix} · {letter}', {'kind': kind, 'source': identity, 'axis': letter})


def vertex_move_reference(shape, source, names, index):
    reference = make_reference(source, shape, 'vertex', index, names, body_frame=True)
    reference['track_survivors'] = False
    return reference


class ReferencedMoveControls:
    """Keep authoring references separate from the legacy Euler/pivot fields."""

    def __init__(self, dialog, form):
        self.dialog = dialog
        self.manager = dialog.manager
        self.graph = self.manager.parametric_graph
        self.part = self.manager.current_part
        self.axis_cue = MoveAxisCue(self.manager)
        self.edge_or_face = None
        self.highlight = None
        self._highlight_key = None
        self.variables = move_variables(self.graph) if self.graph is not None else {}
        tr = dialog.translate
        self.axis = QtWidgets.QComboBox()
        self.axis.setObjectName('moveRotationAxis')
        self.axis.addItem(tr('Euler angles'), None)
        form.addRow(tr('Rotation support'), self.axis)
        self.frame = QtWidgets.QComboBox()
        self.frame.setObjectName('moveCoordinateSpace')
        self.frame.addItem(tr('Project coordinates'), None)
        form.addRow(tr('Coordinate Space'), self.frame)
        if self.graph is not None:
            populate_move_axes(self.axis, self.graph, tr)
            for label, frame in move_frame_options(self.graph):
                prefix = tr('Component: {name}').format(name=label) if isinstance(frame, dict) else label
                self.frame.addItem(prefix, frame)
        self.pick = QtWidgets.QPushButton()
        self.pick.setObjectName('moveRotationAxisPick')
        allow_clear(self.pick, self.clear_pick)
        form.addRow(tr('Axis geometry'), self.pick)
        self.angle = dialog.number(0., -360., 360.)
        self.angle.setObjectName('moveDirectedAngle')
        self.angle.setSuffix('°')
        self.angle.variables = self.variables
        form.addRow(tr('Rotation angle'), self.angle)
        self.reverse = QtWidgets.QCheckBox(tr('Reverse axis'))
        self.reverse.setObjectName('moveReverseAxis')
        form.addRow(self.reverse)
        self.xyz = []
        for letter in 'XYZ':
            field = dialog.number(0., -1e6, 1e6)
            field.setDecimals(6)
            field.setObjectName('moveLocal' + letter)
            field.set_length_unit(getattr(self.manager, 'document_units', 'mm'))
            field.variables = self.variables
            form.addRow(tr('Local {axis}').format(axis=letter), field)
            field.valueChanged.connect(dialog.request_preview)
            self.xyz.append(field)
        self.precise = QtWidgets.QCheckBox(tr('Use centers and construction points'))
        self.precise.setObjectName('moveUsePrecisePoints')
        form.addRow(self.precise)
        self.points = MovePointControls(form, self.graph, tr, request=self.change_point,
                                        select=self.select_point, clear=self.clear_point)
        self.form = form
        self.precise.toggled.connect(self.change_precision)
        self.axis.currentIndexChanged.connect(self.change_axis)
        self.frame.currentIndexChanged.connect(dialog.request_preview)
        self.angle.valueChanged.connect(dialog.request_preview)
        self.reverse.toggled.connect(dialog.request_preview)
        self.pick.clicked.connect(lambda: dialog.select_move_anchor('axis'))
        dialog.finished.connect(self.cleanup)

    def using_points(self):
        return self.precise.isChecked() and self.dialog.move_mode.currentData() in ('points', 'position')

    def change_precision(self, _enabled):
        self.dialog.move_anchor_pick = None
        self.dialog.update_preview()

    def change_point(self, role):
        self.points.saved[role] = None
        if self.dialog.move_anchor_pick == 'precise_' + role:
            self.dialog.move_anchor_pick = None
        self.dialog.update_preview()

    def select_point(self, role):
        if self.points.needs_pick(role):
            self.dialog.select_move_anchor('precise_' + role)

    def clear_point(self, role):
        self.points.saved[role] = None
        if self.dialog.move_anchor_pick == 'precise_' + role:
            self.dialog.update_preview()
        else:
            self.select_point(role)

    def choose_point(self, role):
        graph, source, names = self.current_source()
        self.points.pick(self.manager, graph.latest_solid, source, names, role,
                         self.dialog.move_target_indices(), copying=self.dialog.controls['copy'].isChecked())

    def geometry(self):
        choice = self.axis.currentData()
        return choice if isinstance(choice, str) else None

    def change_axis(self, _index):
        self.edge_or_face = None
        if self.dialog.move_anchor_pick == 'axis':
            self.dialog.move_anchor_pick = None
        self.dialog.update_preview()

    def clear_pick(self):
        self.edge_or_face = None
        if self.dialog.move_anchor_pick == 'axis':
            self.dialog.update_preview()
        else:
            self.dialog.select_move_anchor('axis')

    def choose_geometry(self):
        kind = self.geometry()
        if kind == 'line':
            index = self.manager._edge_at_cursor(straight_only=True)
        else:
            face, _ = self.manager._get_face_under_mouse()
            if kind == 'circle':
                index = self.manager._edge_on_face(face, geometry=cad.GeomType.CIRCLE) if face >= 0 else None
            else:
                index = face if face >= 0 else None
        if index is None:
            raise ValueError('Select the requested axis geometry on a visible body.')
        graph, source, names = self.current_source()
        if kind == 'circle':
            edges = graph.latest_solid.edges()
            if not 0 <= index < len(edges) or not edges[index].is_closed:
                raise ValueError('Select a complete circular rim.')
        # Validate before replacing a previous correct selection.
        spatial_axis_reference(graph.latest_solid, source, names, kind, index)
        self.edge_or_face = index

    def current_source(self):
        graph = self.graph
        if (graph is None or self.manager.parametric_graph is not graph
                or self.manager.current_part is not self.part or graph.latest_solid is not self.part or self.part is None):
            raise ValueError('The model changed. Reopen Move/Copy.')
        source = graph.latest_solid_id
        return graph, source, graph.body_names[source]

    def directed_rotation(self):
        return self.dialog.move_mode.currentData() == 'rotate' and self.axis.currentData() is not None

    def framed(self):
        return self.dialog.move_mode.currentData() in ('translate', 'position') and self.frame.currentData() is not None

    def active(self):
        return self.directed_rotation() or self.framed() or self.using_points()

    @staticmethod
    def field_parameter(field):
        return field.stored_expression() or field.value()

    def arguments(self, source, shape, names):
        if not self.active():
            return {}
        graph, expected_source, _ = self.current_source()
        if source != expected_source or shape is not graph.latest_solid:
            raise ValueError('The model changed. Reopen Move/Copy.')
        dialog = self.dialog
        if self.directed_rotation():
            axis = self.axis.currentData()
            if isinstance(axis, str):
                if self.edge_or_face is None:
                    raise ValueError('Select the requested axis geometry on a visible body.')
                axis = spatial_axis_reference(shape, source, names, axis, self.edge_or_face)
            recipe = {'mode': 'axis', 'axis': axis, 'angle': self.field_parameter(self.angle), 'reverse': self.reverse.isChecked()}
        else:
            mode = dialog.move_mode.currentData()
            if mode == 'points':
                recipe = {'mode': mode, 'origin': self.points.argument('source'),
                          'destination': self.points.argument('destination')}
            else:
                recipe = {'mode': mode, 'frame': self.frame.currentData(),
                          'values': [self.field_parameter(field) for field in self.xyz]}
                if mode == 'position':
                    if self.using_points():
                        recipe['origin'] = self.points.argument('source')
                    else:
                        index = dialog.move_anchors['origin']
                        if type(index) is not int:
                            raise ValueError('Select a source vertex.')
                        recipe['origin'] = vertex_move_reference(shape, source, names, index)
        return {REFERENCED_MOVE: recipe}

    def values(self):
        graph, source, names = self.current_source()
        arguments = self.arguments(source, graph.latest_solid, names)
        return referenced_move_values(arguments[REFERENCED_MOVE], graph.latest_solid, source, names,
                                      self.dialog.move_target_indices(), graph.results, graph.features,
                                      lambda value, unit: evaluate_expression(str(value), self.variables, expected=unit),
                                      copying=self.dialog.controls['copy'].isChecked())

    def sync(self, mode):
        directed = self.directed_rotation()
        geometry = directed and self.geometry()
        for widget, visible in ((self.axis, mode == 'rotate' and self.axis.count() > 1),
                                (self.frame, mode in ('translate', 'position') and self.frame.count() > 1),
                                (self.angle, directed), (self.reverse, directed), (self.pick, bool(geometry))):
            self.form.setRowVisible(widget, visible)
            widget.setEnabled(visible)
        typed = self.framed() or self.using_points() and mode == 'position'
        for field in self.xyz:
            self.form.setRowVisible(field, typed)
            field.setEnabled(typed)
        precise = mode in ('position', 'points') and self.graph is not None
        self.form.setRowVisible(self.precise, precise)
        self.precise.setEnabled(precise)
        picking_role = self.dialog.move_anchor_pick or ''
        available = bool(self.dialog.move_target_indices()) and not self.dialog.picking_geometry
        self.points.sync(active=self.using_points(), destination=mode == 'points',
                         picking=picking_role.removeprefix('precise_'), available=available)
        if self.using_points():
            try:
                graph, source, names = self.current_source()
                self.points.show(self.manager, graph.latest_solid, source, names,
                                 roles=('source', 'destination') if mode == 'points' else ('source',))
            except ValueError:
                self.points.clear(self.manager)
        else:
            self.points.clear(self.manager)
        picking = self.dialog.move_anchor_pick == 'axis'
        self.pick.setEnabled(bool(geometry) and bool(self.dialog.move_target_indices()) and not self.dialog.picking_geometry)
        text = ('Click axis geometry…' if picking else
                'Axis geometry selected · Change' if self.edge_or_face is not None else 'Select axis geometry')
        self.pick.setText(self.dialog.translate(text))
        try:
            if not directed or picking:
                self.axis_cue.clear()
            else:
                graph, source, names = self.current_source()
                recipe = self.arguments(source, graph.latest_solid, names)[REFERENCED_MOVE]
                axis = resolve_move_axis(recipe['axis'], graph.latest_solid, source, names, graph.results, graph.features)
                self.axis_cue.show(axis, graph.latest_solid, recipe['reverse'])
        except (ValueError, RuntimeError):
            self.axis_cue.clear()
        key = ((geometry, self.edge_or_face, id(self.manager.current_part))
               if geometry and self.edge_or_face is not None else None)
        if key == self._highlight_key:
            return
        self.clear_highlight()
        if key is not None:
            try:
                self.current_source()
                if geometry == 'cylinder':
                    mesh = self.manager._face_mesh({self.edge_or_face})
                    self.highlight = self.manager._highlight_geometry(mesh, (.95, .63, .18), opacity=.45)
                else:
                    self.manager._cache_body_topology()
                    mesh = self.manager._edge_mesh(self.edge_or_face)
                    self.highlight = self.manager._highlight_geometry(mesh, (.95, .63, .18), width=4)
            except (ValueError, RuntimeError, AttributeError, IndexError):
                return
            self._highlight_key = key

    def clear_highlight(self, *_):
        if self.highlight is not None:
            self.manager.highlight_renderer.RemoveActor(self.highlight)
            self.highlight = None
        self._highlight_key = None

    def cleanup(self, *_):
        self.axis_cue.clear()
        self.clear_highlight()
        self.points.clear(self.manager)
