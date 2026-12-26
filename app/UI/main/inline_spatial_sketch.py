"""Canvas drawing and precise input for 3D curves in the current sketch."""
from copy import deepcopy
from uuid import uuid4

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.model.inline_spatial_geometry import (CURVE_MINIMUM, MAX_SPATIAL_COORDINATE, MAX_SPATIAL_POINTS, MAX_SPATIAL_CURVES,
                                              choose_coordinate_link_mode, spatial_curve_edges)
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import FeatureGraph, resolve_parameters
from UI.model.spatial_axis_frame import drawing_frame_along_axis, rotate_drawing_frame
from UI.model.spatial_datum_point import (
    SpatialDatumAxisWitness, SpatialDatumPlaneWitness, SpatialDatumPointWitness, earlier_spatial_plane_datums,
)
from UI.main.spatial_coordinate_field import SpatialCoordinateField
from UI.main.spatial_work_plane_tilt import SpatialWorkPlaneTilt
from UI.main.spatial_face_orientation import SpatialReferencePicker, orientation_sources
from UI.main.spatial_sketch_manipulator import PLANE_AXES, SpatialHandle, SpatialSketchManipulator, handle_hint


ORIENTATION_KIND = QtCore.Qt.UserRole + 1
WORK_PLANE_DATUM_KIND = QtCore.Qt.ItemDataRole.UserRole + 1
_PLANE_DATUM_WITNESSES = {
    'datum_point': SpatialDatumPointWitness, 'datum_axis': SpatialDatumAxisWitness,
    'datum_plane': SpatialDatumPlaneWitness,
}
_NAMED_PLANE_WITNESSES = tuple(_PLANE_DATUM_WITNESSES.values())
_PLANE_DATUM_CAPTIONS = {'datum_axis': 'Axis origin: {datum}', 'datum_plane': 'Plane along normal: {datum}'}
_PLANE_DATUM_UNAVAILABLE = {'datum_axis': 'Unavailable axis origin', 'datum_plane': 'Unavailable construction plane'}
_PLANE_DATUM_ACTIONS = {'datum_axis': 'Use Axis Origin', 'datum_plane': 'Meet Plane Along Normal'}
AXIS_KEYS = {QtCore.Qt.Key_X: 0, QtCore.Qt.Key_Y: 1, QtCore.Qt.Key_Z: 2}
RUSSIAN_AXIS_KEYS = {'Ч': 0, 'Н': 1, 'Я': 2}
PLANE_BY_NORMAL = {axes[2]: plane for plane, axes in PLANE_AXES.items()}
CANVAS_KEY_HINT = ('In the viewport, X / Y / Z locks the next point to an axis. '
                   'Shift + X / Y / Z chooses the plane perpendicular to that axis.')


CURVE_TITLES = {'line': 'Line', 'arc': '3-point arc', 'fit_spline': 'Fit-point spline'}


class InlineSpatialSketch(QtWidgets.QWidget):
    """The Sketch Palette's 3D drawing options share the sketch's draft graph."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.manager = owner.action_manager
        self.kind = self.identity = None
        self.points = []
        self.coordinate_links = {}
        self.pending_preview = None
        self.manipulator = None
        self._display_record_ids = ()
        self._axis_selection = None
        self._model_reference = None
        self.work_plane_offset = 0.
        self.work_plane_witness = None
        self.work_frame_rotation = None
        self.reference_picker = SpatialReferencePicker(owner)
        self.checkbox = QtWidgets.QCheckBox('3D Sketch')
        self.checkbox.setToolTip('Draw spatial curves in this sketch without finishing it')
        self.checkbox.toggled.connect(self.toggle)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.checkbox)
        self.controls = QtWidgets.QWidget()
        outer.addWidget(self.controls)
        form = QtWidgets.QFormLayout(self.controls)
        form.setContentsMargins(0, 1, 0, 3)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        self.plane = QtWidgets.QComboBox()
        self.plane.setAccessibleName('3D drawing plane')
        self.plane.addItems(PLANE_AXES)
        self.plane.currentTextChanged.connect(self.change_plane)
        plane_controls = QtWidgets.QHBoxLayout()
        plane_controls.addWidget(self.plane, 1)
        self.look_plane = QtWidgets.QPushButton('Look at Plane')
        self.look_plane.setObjectName('lookAtSpatialSketchPlane')
        self.look_plane.setToolTip('Align the view with the current 3D drawing plane without moving sketch geometry.')
        self.look_plane.clicked.connect(self.look_at_plane)
        form.addRow('Drawing plane', plane_controls)
        offset_row = QtWidgets.QHBoxLayout()
        self.next_plane_offset = SpatialCoordinateField('Offset')
        self.next_plane_offset.setObjectName('spatialNextPlaneOffset')
        self.next_plane_offset.setAccessibleName('Next work plane offset')
        self.next_plane_offset.setToolTip(
            'Offset the next canvas point along the positive work-plane normal. Typed XYZ is unchanged.')
        self.next_plane_offset.returnPressed.connect(self.apply_work_plane_offset)
        self.apply_plane_offset = QtWidgets.QPushButton('Set Offset')
        self.apply_plane_offset.clicked.connect(self.apply_work_plane_offset)
        self.reset_plane_offset = QtWidgets.QPushButton('Reset Offset')
        self.reset_plane_offset.clicked.connect(self.clear_work_plane_offset)
        offset_row.addWidget(self.next_plane_offset, 1)
        offset_row.addWidget(self.apply_plane_offset)
        offset_row.addWidget(self.reset_plane_offset)
        form.addRow('Next work plane offset', offset_row)
        self.pick_offset_vertex = QtWidgets.QPushButton('Work Plane Through Vertex')
        self.pick_offset_vertex.setObjectName('pickSpatialWorkPlaneVertex')
        self.pick_offset_vertex.setCheckable(True)
        self.pick_offset_vertex.setToolTip(
            'Pass the next work plane through a visible vertex without changing its orientation or adding a point.')
        self.pick_offset_vertex.toggled.connect(lambda checked: self.toggle_orientation_pick('vertex', checked))
        form.addRow(self.pick_offset_vertex)
        self.pick_arc_tangent = QtWidgets.QPushButton('Align to Arc Tangent')
        self.pick_arc_tangent.setObjectName('pickSpatialArcTangent')
        self.pick_arc_tangent.setCheckable(True)
        self.pick_arc_tangent.setToolTip(
            'Use the exact tangent at the halfway point of a visible open arc as a drawing axis.')
        self.pick_arc_tangent.toggled.connect(lambda checked: self.toggle_orientation_pick('edge_tangent', checked))
        form.addRow(self.pick_arc_tangent)
        self.pick_vertex_axis = QtWidgets.QPushButton('Align Through Two Vertices')
        self.pick_vertex_axis.setObjectName('pickSpatialVertexAxis')
        self.pick_vertex_axis.setCheckable(True)
        self.pick_vertex_axis.setToolTip(
            'Set a temporary drawing axis from two visible model vertices without creating a construction axis.')
        self.pick_vertex_axis.toggled.connect(lambda checked: self.toggle_orientation_pick('two_vertices', checked))
        form.addRow(self.pick_vertex_axis)
        self.pick_offset_midpoint = QtWidgets.QPushButton('Work Plane Through Edge Midpoint')
        self.pick_offset_midpoint.setObjectName('pickSpatialWorkPlaneEdgeMidpoint')
        self.pick_offset_midpoint.setCheckable(True)
        self.pick_offset_midpoint.setToolTip(
            'Pass the next work plane through the halfway point of a visible open edge without changing its orientation.')
        self.pick_offset_midpoint.toggled.connect(lambda checked: self.toggle_orientation_pick('edge_midpoint', checked))
        form.addRow(self.pick_offset_midpoint)
        self.work_plane_point_controls = QtWidgets.QWidget()
        point_row = QtWidgets.QHBoxLayout(self.work_plane_point_controls)
        point_row.setContentsMargins(0, 0, 0, 0)
        self.work_plane_point = QtWidgets.QComboBox()
        self.work_plane_point.setObjectName('spatialWorkPlaneDatumPoint')
        self.work_plane_point.setAccessibleName(self._translate('Construction point for the next work plane'))
        self.work_plane_point.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.work_plane_point.setMinimumContentsLength(12)
        self.work_plane_point.setToolTip(self._translate(
            'Choose an earlier named construction point. Applying it does not change the angle or move the view.'))
        self.apply_work_plane_point = QtWidgets.QPushButton(self._translate('Use Point'))
        self.apply_work_plane_point.setObjectName('applySpatialWorkPlaneDatumPoint')
        self.apply_work_plane_point.clicked.connect(self.pin_datum_work_plane)
        self.work_plane_point.currentIndexChanged.connect(self._sync_datum_point_button)
        point_row.addWidget(self.work_plane_point, 1)
        point_row.addWidget(self.apply_work_plane_point)
        form.addRow(self.work_plane_point_controls)
        self.work_plane_point_controls.hide()
        self.work_plane_tilt = SpatialWorkPlaneTilt(self._translate)
        self.work_plane_tilt.setEnabled(False)
        self.work_plane_tilt.submitted.connect(self.apply_work_frame_rotation)
        self.work_plane_tilt.cleared.connect(self.clear_work_frame_rotation)
        form.addRow(self.work_plane_tilt)
        self.orientation = QtWidgets.QComboBox()
        self.orientation.setObjectName('spatialDrawingOrientation')
        self.orientation.setAccessibleName('Drawing orientation')
        self.orientation.setToolTip('Use an earlier construction plane, axis or model face for canvas direction, not for typed XYZ.')
        self.orientation.addItem('Sketch axes',None)
        self.orientation.currentIndexChanged.connect(self.change_orientation)
        form.addRow('Drawing orientation', self.orientation)
        reference_row = QtWidgets.QHBoxLayout()
        self.pick_face = QtWidgets.QPushButton('Pick Planar Face')
        self.pick_face.setObjectName('pickSpatialOrientationFace')
        self.pick_face.setCheckable(True)
        self.pick_face.setToolTip('Use a flat face from an earlier visible solid or surface. Picking does not draw a point.')
        self.pick_face.toggled.connect(lambda checked: self.toggle_orientation_pick('face', checked))
        reference_row.addWidget(self.pick_face)
        self.pick_edge = QtWidgets.QPushButton('Pick Straight Edge')
        self.pick_edge.setObjectName('pickSpatialOrientationEdge')
        self.pick_edge.setCheckable(True)
        self.pick_edge.setToolTip('Use the direction of a straight edge on a visible flat face. Typed XYZ is unchanged.')
        self.pick_edge.toggled.connect(lambda checked: self.toggle_orientation_pick('edge', checked))
        reference_row.addWidget(self.pick_edge)
        form.addRow(reference_row)
        self.start_on_reference = QtWidgets.QCheckBox('Start on reference plane')
        self.start_on_reference.setObjectName('spatialStartOnReferencePlane')
        self.start_on_reference.setToolTip(
            'Put the first canvas point on the selected plane. Typed XYZ still uses the sketch origin.')
        self.start_on_reference.setEnabled(False)
        self.start_on_reference.toggled.connect(lambda _checked: self.change_plane(self.plane.currentText()))
        form.addRow(self.start_on_reference)
        view_controls = QtWidgets.QHBoxLayout()
        view_controls.addWidget(self.look_plane)
        self.look_3d = QtWidgets.QPushButton('3D View')
        self.look_3d.setToolTip('Inspect this sketch from an isometric direction')
        self.look_3d.clicked.connect(self.inspect_view)
        view_controls.addWidget(self.look_3d)
        form.addRow(view_controls)
        self.axis_lock = QtWidgets.QComboBox()
        self.axis_lock.setAccessibleName('Scene axis lock')
        self.axis_lock.setToolTip(CANVAS_KEY_HINT)
        for label, index in (('Free in plane', -1), ('X', 0), ('Y', 1), ('Z', 2)):
            self.axis_lock.addItem(label, index)
        self.axis_lock.currentIndexChanged.connect(self._axis_lock_changed)
        form.addRow('Scene axis lock', self.axis_lock)
        self.types = QtWidgets.QComboBox()
        self.types.setAccessibleName('3D curve type')
        for key, title in CURVE_TITLES.items():
            self.types.addItem(title, key)
        self.draw = QtWidgets.QPushButton('Start 3D curve')
        self.draw.clicked.connect(lambda: self.owner.start_inline_spatial(self.types.currentData()))
        form.addRow(self.types, self.draw)
        self.coordinates = []
        self.coordinate_units = QtWidgets.QLabel()
        self.coordinate_units.setObjectName('spatialCoordinateUnits')
        self.coordinate_units.setWordWrap(True)
        form.addRow(self.coordinate_units)
        for label in ('X', 'Y', 'Z'):
            field = SpatialCoordinateField(label)
            field.returnPressed.connect(self._coordinate_returned)
            self.coordinates.append(field)
            form.addRow(label, field)
        self.live_coordinates = QtWidgets.QCheckBox('Link XYZ to parameters')
        self.live_coordinates.setObjectName('linkSpatialCoordinates')
        self.live_coordinates.setToolTip(
            'Keep expressions that use user parameters. Other coordinates remain fixed.')
        form.addRow(self.live_coordinates)
        self.refresh_coordinate_units()
        self.add = QtWidgets.QPushButton('Add point')
        self.add.clicked.connect(self.add_typed_point)
        self.done = QtWidgets.QPushButton('Finish curve')
        self.done.clicked.connect(self.finish)
        form.addRow(self.add, self.done)
        self.curves = QtWidgets.QComboBox()
        self.curves.setAccessibleName('3D curves in this sketch')
        self.remove = QtWidgets.QPushButton('Remove curve')
        self.remove.clicked.connect(self.remove_selected)
        form.addRow(self.curves, self.remove)
        self.point_index = QtWidgets.QComboBox()
        self.point_index.setAccessibleName('Point to edit in the 3D curve')
        self.update_point = QtWidgets.QPushButton('Set point')
        self.update_point.clicked.connect(self.edit_selected_point)
        self.curves.currentIndexChanged.connect(self.sync_points)
        self.point_index.currentIndexChanged.connect(self.load_point)
        form.addRow(self.point_index, self.update_point)
        self.controls.hide()
        self._sync_axis_lock()

    @property
    def enabled(self):
        return self.checkbox.isChecked()

    @property
    def active(self):
        return self.kind is not None

    def toggle(self, enabled):
        if not enabled:
            self.stop()
        self.controls.setVisible(enabled)
        self.refresh()

    def reset(self):
        self.stop()
        self._model_reference = None
        self._refresh_orientations()
        with QtCore.QSignalBlocker(self.checkbox):
            self.checkbox.setChecked(False)
        with QtCore.QSignalBlocker(self.plane), QtCore.QSignalBlocker(self.orientation):
            self.plane.setCurrentIndex(0)
            self.orientation.setCurrentIndex(0)
        self.change_orientation()
        for field in self.coordinates:
            field.setValue(0.)
        self.live_coordinates.setChecked(False)
        self.controls.hide()

    def _feature(self):
        graph = self.manager.history_edit_graph
        return next((f for f in graph.features if f.id == self.manager.history_edit_id), None) if graph else None

    def _records(self):
        feature = self._feature()
        return feature.parameters.get('inline_spatial_curves', []) if feature is not None else []

    def _replace_records(self, records):
        feature = self._feature()
        if feature is None:
            raise ValueError('The sketch is no longer being edited.')
        graph = self.manager.history_edit_graph
        params = deepcopy(feature.parameters)
        if records:
            params['inline_spatial_curves'] = records
        else:
            params.pop('inline_spatial_curves', None)
        staged = FeatureGraph.from_data(graph.to_data(), previous=graph)
        staged.edit(feature.id, parameters=params)
        self.manager.history_edit_graph = staged
        self.manager.render_history_sketch()
        self.refresh()

    def _selected_record(self):
        identity = self.curves.currentData()
        return next((record for record in self._records() if record['id'] == identity), None)

    def sync_points(self):
        record = self._selected_record()
        pending = self.point_index.currentIndex()
        with QtCore.QSignalBlocker(self.point_index):
            self.point_index.clear()
            if record is not None:
                self.point_index.addItems([f'Point {i + 1}' for i in range(len(record['points']))])
                if 0 <= pending < self.point_index.count():
                    self.point_index.setCurrentIndex(pending)
        self.load_point()
        for field in (self.point_index, self.update_point):
            field.setEnabled(record is not None and not self.active)
        self.live_coordinates.setEnabled(self.active or record is not None)
        for field in self.coordinates:
            field.setEnabled(self.active or record is not None)

    def load_point(self):
        if self.active or (record := self._selected_record()) is None:
            return
        index = self.point_index.currentIndex()
        if 0 <= index < len(record['points']):
            point = record['points'][index]
            self.live_coordinates.setChecked(any(isinstance(value,str) for value in point))
            for field,value in zip(self.coordinates,point,strict=True):
                if isinstance(value,str):
                    field.setText(value)
                else:
                    field.setValue(value)

    def _translate(self, text):
        return getattr(getattr(self.owner, 'shell_language', None), 'text', str)(text)

    def refresh_coordinate_units(self):
        unit = getattr(self.manager, 'document_units', 'mm')
        if not isinstance(unit,str) or unit not in LENGTH_UNITS:
            unit = 'mm'
        for field in (self.next_plane_offset, *self.coordinates):
            field.change_unit(unit)
        self.coordinate_units.setText(self._translate('XYZ in {unit} unless a unit is specified.').format(unit=unit))
        self.coordinate_units.setToolTip(self._translate(
            'You can enter arithmetic or a project parameter. The calculated coordinate is stored.'))

    def _orientation_options(self):
        graph = self.manager.history_edit_graph
        sketch_id = self.manager.history_edit_id
        if not isinstance(graph,FeatureGraph) or not isinstance(sketch_id,str):
            return ()
        sketch = graph.feature_step(sketch_id)
        if sketch is None:
            return ()
        options = []
        for index, feature in enumerate(graph.features, 1):
            if feature.id == sketch_id:
                return tuple(options)
            if feature.suppressed:
                continue
            geometry = graph.results.get(feature.id)
            if feature.id != sketch.input_id and feature.kind == 'datum_plane' and isinstance(geometry, cad.Plane):
                options.append((feature.id, f'{index}. {feature.name}', 'plane'))
            elif feature.kind == 'datum_axis' and isinstance(geometry, cad.Axis):
                label = self._translate('Axis: {name}').format(name=feature.name)
                options.append((feature.id, f'{index}. {label}', 'axis'))
        return ()

    def _refresh_orientations(self):
        rows = [(None, self._translate('Sketch axes'), None), *self._orientation_options()]
        stale_reference = False
        if (reference := self._model_reference) is not None:
            on_edge = reference.kind in ('edge', 'edge_tangent')
            vertex_pair = reference.kind == 'two_vertices'
            if vertex_pair:
                caption = self._translate('Axis through two model vertices')
            else:
                graph = self.manager.history_edit_graph
                name = graph.feature_name(reference.source_id) if isinstance(graph, FeatureGraph) else None
                label = ('Arc tangent {index}: {source}' if reference.kind == 'edge_tangent'
                         else 'Edge {index}: {source}' if on_edge else 'Face {index}: {source}')
                index = reference.edge_index if on_edge else reference.face_index
                caption = self._translate(label).format(index=index + 1, source=name or self._translate('Unavailable reference'))
            try:
                reference.resolve(self.owner)
            except ValueError:
                stale_reference = self.orientation.currentData() == reference.key
                caption = self._translate('Unavailable vertex pair. Pick another orientation.' if vertex_pair
                                          else 'Unavailable edge. Pick another orientation.' if on_edge
                                          else 'Unavailable face. Pick another orientation.')
            rows.append((reference.key, caption, reference.kind))
        chosen = self.orientation.currentData()
        stale_axis = (self.active and self.orientation.currentData(ORIENTATION_KIND) == 'axis'
                      and all(item[0] != chosen for item in rows))
        if stale_axis:
            # During a live gesture never silently switch a missing axis to
            # sketch coordinates. Keep the invalid choice visible and let
            # the user explicitly choose a new frame.
            rows.append((chosen, self._translate('Unavailable axis. Choose another orientation.'), 'axis'))
        current = [(self.orientation.itemData(i), self.orientation.itemText(i),
                    self.orientation.itemData(i, ORIENTATION_KIND)) for i in range(self.orientation.count())]
        if current == rows:
            if self.active and stale_reference and self.manipulator is not None:
                self.change_plane(self.plane.currentText())
            if self.active and self.orientation.currentData(ORIENTATION_KIND) == 'axis':
                try:
                    self._orientation_reference()
                except ValueError:
                    self.change_plane(self.plane.currentText())
            return
        with QtCore.QSignalBlocker(self.orientation):
            self.orientation.clear()
            for row, (key, name, kind) in enumerate(rows):
                self.orientation.addItem(name, key)
                self.orientation.setItemData(row, kind, ORIENTATION_KIND)
                if stale_axis and key == chosen:
                    self.orientation.model().item(row).setEnabled(False)
            self.orientation.setCurrentIndex(max(0, self.orientation.findData(chosen)))
        self.orientation.setEnabled(len(rows) > 1)
        if stale_axis or stale_reference:
            self.change_plane(self.plane.currentText())
        elif chosen is not None and self.orientation.currentData() != chosen:
            self.change_orientation()

    @staticmethod
    def _axis_pose(identity, axis):
        return identity, tuple(axis.position), tuple(axis.direction)

    def _orientation_reference(self, *, selecting=False):
        identity = self.orientation.currentData()
        if identity is None:
            return None
        kind = self.orientation.currentData(ORIENTATION_KIND)
        if kind in ('face', 'edge', 'edge_tangent', 'two_vertices'):
            if self._model_reference is None or self._model_reference.key != identity:
                raise ValueError('The reference edge changed. Pick it again before drawing in the viewport.'
                                 if kind in ('edge', 'edge_tangent')
                                 else 'The reference face changed. Pick it again before drawing in the viewport.')
            return self._model_reference.resolve(self.owner)
        graph = self.manager.history_edit_graph
        geometry = graph.results.get(identity) if isinstance(graph, FeatureGraph) else None
        expected = {'plane': cad.Plane, 'axis': cad.Axis}.get(kind)
        if (expected is None or not isinstance(geometry, expected)
                or not graph.feature_precedes(identity, self.manager.history_edit_id)):
            raise ValueError('The drawing orientation is no longer available. Choose Sketch axes or another frame.')
        if kind == 'axis' and not selecting and self._axis_selection != self._axis_pose(identity, geometry):
            raise ValueError('The construction axis changed. Reselect it before drawing in the viewport.')
        return geometry

    def _working_axes(self, sketch_axes):
        axes = self._reference_axes(sketch_axes)
        if self.work_frame_rotation is not None:
            return rotate_drawing_frame(axes, *self.work_frame_rotation)
        return axes

    def _reference_axes(self, sketch_axes):
        if (reference := self._orientation_reference()) is None:
            return sketch_axes
        if isinstance(reference, cad.Axis):
            return drawing_frame_along_axis(tuple(reference.direction), sketch_axes)
        axes = np.array((tuple(reference.x_dir), tuple(reference.y_dir), tuple(reference.z_dir)), dtype=float)
        if not np.isfinite(axes).all() or not np.allclose(axes @ axes.T, np.eye(3), rtol=0., atol=1.e-9):
            raise ValueError('The drawing orientation is no longer available. Choose Sketch axes or another frame.')
        return axes

    def change_orientation(self, *_):
        self.cancel_orientation_pick()
        self._axis_selection = None
        kind = self.orientation.currentData(ORIENTATION_KIND)
        axis = kind == 'axis'
        if axis:
            try:
                reference = self._orientation_reference(selecting=True)
                self._axis_selection = self._axis_pose(self.orientation.currentData(), reference)
            except ValueError:
                pass  # The canvas cannot draw while the active orientation is invalid.
        with QtCore.QSignalBlocker(self.axis_lock), QtCore.QSignalBlocker(self.start_on_reference):
            self.axis_lock.setCurrentIndex(0)
            self.start_on_reference.setChecked(False)
            labels = {
                'axis': ('Start in a plane through the axis origin',
                         'Put the first canvas point in a plane through the axis origin. Typed XYZ is unchanged.'),
                'edge': ('Start in a plane through the edge midpoint',
                         'Use a plane through the middle of the selected edge. Typed XYZ is unchanged.'),
                'edge_tangent': ('Start in a plane through the arc midpoint',
                                 'Use a plane through the tangent point. Typed XYZ is unchanged.'),
                'two_vertices': ('Start in a plane through the first vertex',
                                 'Use a plane through the first selected vertex. Typed XYZ is unchanged.'),
            }
            name, hint = labels.get(kind, ('Start on reference plane',
                'Put the first canvas point on the selected plane. Typed XYZ still uses the sketch origin.'))
            self.start_on_reference.setText(self._translate(name))
            self.start_on_reference.setToolTip(self._translate(hint))
        self.change_plane(self.plane.currentText())

    def _sync_datum_point_button(self, *_):
        identity = self.work_plane_point.currentData()
        kind = self.work_plane_point.currentData(WORK_PLANE_DATUM_KIND)
        index = self.work_plane_point.currentIndex()
        enabled = index >= 0 and self.work_plane_point.model().item(index).isEnabled()
        self.apply_work_plane_point.setText(self._translate(_PLANE_DATUM_ACTIONS.get(kind, 'Use Point')))
        self.apply_work_plane_point.setEnabled(self.active and isinstance(identity, str) and enabled)

    def _refresh_datum_points(self):
        graph, sketch = self.manager.history_edit_graph, self.manager.history_edit_id
        rows = earlier_spatial_plane_datums(graph, sketch, include_planes=True)
        witness = self.work_plane_witness
        stale = None
        if isinstance(witness, _NAMED_PLANE_WITNESSES):
            key = witness.source_id, witness.kind
            if all(row[:2] != key for row in rows):
                stale = key
        has_reference = (any(kind != 'datum_point' for _, kind, _ in rows)
                         or stale is not None and stale[1] != 'datum_point')
        selector = self.work_plane_point
        selector.setAccessibleName(self._translate('Construction reference for the next work plane' if has_reference
                                                   else 'Construction point for the next work plane'))
        selector.setToolTip(self._translate(
            'Choose a point, axis origin, or the station where the current normal meets an earlier plane. The view and plane angles stay fixed.'
            if has_reference else
            'Choose an earlier named construction point. Applying it does not change the angle or move the view.'))
        chosen = selector.currentData(), selector.currentData(WORK_PLANE_DATUM_KIND)
        options = [(None, None, self._translate('Choose construction reference' if has_reference else 'Choose construction point'))]
        options.extend((identity, kind, self._translate(_PLANE_DATUM_CAPTIONS[kind]).format(datum=caption)
                        if kind in _PLANE_DATUM_CAPTIONS else caption) for identity, kind, caption in rows)
        if stale is not None:
            options.append((*stale, self._translate(_PLANE_DATUM_UNAVAILABLE.get(stale[1], 'Unavailable construction point'))))
        existing = [(selector.itemData(i), selector.itemData(i, WORK_PLANE_DATUM_KIND),
                     selector.itemText(i)) for i in range(selector.count())]
        if existing != options:
            with QtCore.QSignalBlocker(selector):
                selector.clear()
                selected = 0
                for index, (identity, kind, caption) in enumerate(options):
                    selector.addItem(caption, identity)
                    selector.setItemData(index, kind, WORK_PLANE_DATUM_KIND)
                    if (identity, kind) == chosen:
                        selected = index
                selector.setCurrentIndex(selected)
        for index, (identity, kind, _) in enumerate(options):
            selector.model().item(index).setEnabled((identity, kind) != stale)
        self.work_plane_point_controls.setVisible(bool(rows) or stale is not None)
        selector.setEnabled(self.active and bool(rows))
        self._sync_datum_point_button()

    def refresh(self):
        if not self.enabled:
            return
        self.refresh_coordinate_units()
        self._refresh_orientations()
        self._refresh_datum_points()
        if isinstance(self.work_plane_witness, _NAMED_PLANE_WITNESSES):
            old_offset = self.work_plane_offset
            old_invalid = bool(self.next_plane_offset.property('invalid'))
            self._sync_witness_plane_offset(preserve_unchanged=True)
            invalid = bool(self.next_plane_offset.property('invalid'))
            if (self.work_plane_offset != old_offset or invalid != old_invalid
                    or self.manipulator is None and not invalid):
                self.change_plane(self.plane.currentText())
        elif self.work_plane_witness is not None and self.manipulator is not None:
            try:
                self.work_plane_witness.resolve(self.owner)
            except ValueError:
                self.change_plane(self.plane.currentText())
        records = self._records()
        keys = tuple((item['id'], item['kind']) for item in records)
        if self._display_record_ids != keys:
            old = self.curves.currentData()
            with QtCore.QSignalBlocker(self.curves):
                self.curves.clear()
                for index, (identity, kind) in enumerate(keys, 1):
                    self.curves.addItem(f'{index}. {CURVE_TITLES[kind]}', identity)
                if (index := self.curves.findData(old)) >= 0:
                    self.curves.setCurrentIndex(index)
            self._display_record_ids = keys
            self.sync_points()
        self._sync_axis_lock()
        pickable = self.reference_picker.active or self.active and bool(orientation_sources(self.owner))
        self.pick_face.setEnabled(pickable)
        self.pick_edge.setEnabled(pickable)
        self.pick_offset_vertex.setEnabled(pickable)
        self.pick_offset_midpoint.setEnabled(pickable)
        self.pick_arc_tangent.setEnabled(pickable)
        self.pick_vertex_axis.setEnabled(pickable)
        self.draw.setEnabled(not self.active and len(records) < MAX_SPATIAL_CURVES)
        self.add.setEnabled(self.active)
        self.next_plane_offset.setEnabled(self.active)
        self.apply_plane_offset.setEnabled(self.active)
        self.reset_plane_offset.setEnabled(self.active)
        self.work_plane_tilt.setEnabled(self.active)
        self.done.setEnabled(self.active and (self.kind == 'line' or len(self.points) >= CURVE_MINIMUM[self.kind]))
        self.remove.setEnabled(bool(records) and not self.active)
        self.curves.setEnabled(bool(records) and not self.active)
        for field in (self.point_index, self.update_point):
            field.setEnabled(bool(records) and not self.active)
        self.live_coordinates.setEnabled(self.active or bool(records))
        for field in self.coordinates:
            field.setEnabled(self.active or bool(records))

    def start(self, kind):
        if not self.manager.sketch_editing or kind not in CURVE_MINIMUM:
            return False
        manager = self.manager
        if manager.history_edit_id is None:
            manager.promote_current_sketch(allow_empty=True)
        elif manager.get_current_sketch_data()['sketch_func']:
            manager.flush_history_tools()
        if len(self._records()) >= MAX_SPATIAL_CURVES:
            raise ValueError('This sketch already contains 100 embedded 3D curves.')
        self.kind, self.identity, self.points = kind, uuid4().hex, []
        self.coordinate_links = {}
        self._reset_work_plane_offset()
        self._reset_work_frame_rotation()
        self.live_coordinates.setChecked(False)
        manager.inline_spatial_session = self
        manager.clear_scene_hover(render=False)
        self.refresh()
        self.change_plane(self.plane.currentText())
        manager.status_callback(f'{CURVE_TITLES[kind]}: pick a point or enter X, Y and Z in the Sketch Palette.')
        return True

    def basis(self):
        manager = self.manager
        return (np.asarray(manager.active_center, dtype=float),
                np.array((manager.u_axis, manager.v_axis, manager.active_normal), dtype=float))

    @property
    def anchor(self):
        return np.asarray(self.points[-1], dtype=float) if self.points else np.zeros(3)

    def _working_anchor(self, origin, axes):
        if (not self.points and self.start_on_reference.isChecked()
                and (reference := self._orientation_reference()) is not None):
            position = reference.position if isinstance(reference, cad.Axis) else reference.origin
            center = np.asarray(tuple(position), dtype=float)
            if not np.isfinite(center).all():
                raise ValueError('The chosen work plane has no finite origin.')
            return center
        return origin+self.anchor@axes

    def _offset_anchor(self, origin, sketch_axes, working_axes):
        normal = working_axes[PLANE_AXES[self.plane.currentText()][2]]
        base = self._working_anchor(origin, sketch_axes)
        distance = self._witness_plane_offset(self.work_plane_witness, base, normal)
        return base + distance * normal

    def _witness_plane_offset(self, reference, base, normal):
        if reference is None:
            return self.work_plane_offset
        distance = (reference.signed_offset(self.owner, base, normal) if isinstance(reference, SpatialDatumPlaneWitness)
                    else float(np.dot(reference.resolve(self.owner) - base, normal)))
        if not np.isfinite(distance) or abs(distance) > MAX_SPATIAL_COORDINATE:
            raise ValueError('The coordinate is outside the supported 3D sketch range.')
        return distance

    def _sync_witness_plane_offset(self, *, preserve_unchanged=False):
        if self.work_plane_witness is None:
            return
        origin, sketch_axes = self.basis()
        try:
            axes = self._working_axes(sketch_axes)
            normal = axes[PLANE_AXES[self.plane.currentText()][2]]
            base = self._working_anchor(origin, sketch_axes)
            distance = self._witness_plane_offset(self.work_plane_witness, base, normal)
        except ValueError:
            self.next_plane_offset.setProperty('invalid', True)
            return
        if (preserve_unchanged and distance == self.work_plane_offset
                and not self.next_plane_offset.property('invalid')):
            return
        self.work_plane_offset = distance
        self.next_plane_offset.setProperty('invalid', False)
        self.next_plane_offset.setValue(distance)

    def _reset_work_plane_offset(self):
        changed = self.work_plane_offset != 0. or self.work_plane_witness is not None
        self.work_plane_offset = 0.
        self.work_plane_witness = None
        self.next_plane_offset.setValue(0.)
        self.next_plane_offset.setProperty('invalid', False)
        return changed

    def clear_work_plane_offset(self):
        changed = self._reset_work_plane_offset()
        if changed and self.active:
            self.change_plane(self.plane.currentText())

    def apply_work_plane_offset(self):
        if not self.active or not self.manager.sketch_editing:
            return False
        self.refresh_coordinate_units()
        graph = self.manager.history_edit_graph
        try:
            origin, sketch_axes = self.basis()
            self._working_axes(sketch_axes)
            self._working_anchor(origin, sketch_axes)
        except ValueError as exc:
            self.manager.status_callback(self._translate(str(exc)))
            return False
        try:
            variables = resolve_parameters(graph.parameters, quantities=True) if graph is not None else {}
            offset = self.next_plane_offset.resolve(variables)
        except ValueError as exc:
            self.next_plane_offset.setProperty('invalid', True)
            self.manager.status_callback(self._translate(str(exc)))
            self.next_plane_offset.setFocus()
            self.next_plane_offset.selectAll()
            return False
        self._commit_work_plane_offset(offset)
        return True

    def _commit_work_plane_offset(self, offset, *, witness=None):
        self.next_plane_offset.setProperty('invalid', False)
        if offset != self.work_plane_offset or witness is not self.work_plane_witness:
            self.work_plane_offset = offset
            self.work_plane_witness = witness
            self.change_plane(self.plane.currentText())
        self.owner.plotter.setFocus()
        self.manager.status_callback(self._translate('Next work-plane offset set. Pick a point in the viewport.'))

    def _reset_work_frame_rotation(self):
        changed = self.work_frame_rotation is not None
        self.work_frame_rotation = None
        self.work_plane_tilt.clear()
        return changed

    def clear_work_frame_rotation(self):
        if self._reset_work_frame_rotation() and self.active:
            self.change_plane(self.plane.currentText())

    def apply_work_frame_rotation(self):
        if not self.active or not self.manager.sketch_editing:
            return False
        graph = self.manager.history_edit_graph
        origin, sketch_axes = self.basis()
        try:
            axes = self._reference_axes(sketch_axes)
            self._working_anchor(origin, sketch_axes)
        except ValueError as exc:
            self.manager.status_callback(self._translate(str(exc)))
            return False
        try:
            variables = resolve_parameters(graph.parameters, quantities=True) if graph is not None else {}
            hinge, angle = self.work_plane_tilt.resolve(variables)
            proposed = rotate_drawing_frame(axes, hinge, angle)
        except ValueError as exc:
            self.work_plane_tilt.invalidate()
            self.manager.status_callback(self._translate(str(exc)))
            return False
        try:
            # Reject a stale witness before committing a different orientation.
            self._offset_anchor(origin, sketch_axes, proposed)
        except ValueError as exc:
            self.manager.status_callback(self._translate(str(exc)))
            return False
        self.work_plane_tilt.angle.setProperty('invalid', False)
        revised = (hinge, angle) if abs(angle) not in (0., 360.) else None
        if revised != self.work_frame_rotation:
            self.work_frame_rotation = revised
            self.change_plane(self.plane.currentText())
        self.owner.plotter.setFocus()
        self.manager.status_callback(self._translate('Next work-plane angle set. Pick a point in the viewport.'))
        return True

    def _grid_origin(self, origin, center, normal):
        reference = self._orientation_reference()
        if reference is None:
            base = origin
        else:
            location = reference.position if isinstance(reference, cad.Axis) else reference.origin
            base = np.asarray(tuple(location), dtype=float)
        # Keep the selected frame's lattice phase while moving the whole grid
        # along its normal to the current (possibly last-point) working plane.
        return base + np.dot(center - base, normal) * normal

    def working_grid_frame(self):
        origin, sketch_axes = self.basis()
        axes = self._working_axes(sketch_axes)
        center = self._offset_anchor(origin, sketch_axes, axes)
        u, v, normal = PLANE_AXES[self.plane.currentText()]
        return self._grid_origin(origin, center, axes[normal]), axes[u], axes[v]

    def _orient(self, direction, up, *, working_axes):
        manager = self.manager
        origin, axes = self.basis()
        center = self._offset_anchor(origin, axes, working_axes)
        camera = manager.plotter.camera
        distance = max(float(camera.GetDistance()), 1.)
        camera.focal_point = center
        camera.position = center + direction * distance
        camera.up = up
        manager.plotter.reset_camera_clipping_range()
        self._show_anchor(render=False)
        self._update_preview(None)
        manager.plotter.render()

    @property
    def can_lock_axis(self):
        return self.active and bool(self.points)

    def _sync_axis_lock(self):
        axes = PLANE_AXES[self.plane.currentText()][:2]
        available = self.can_lock_axis
        for index in range(1, self.axis_lock.count()):
            self.axis_lock.model().item(index).setEnabled(available and index - 1 in axes)
        if not available or self.axis_lock.currentData() not in (-1, *axes):
            with QtCore.QSignalBlocker(self.axis_lock):
                self.axis_lock.setCurrentIndex(0)
        self.axis_lock.setEnabled(available)
        can_start = False
        if not self.points:
            try:
                can_start = self._orientation_reference() is not None
            except ValueError:
                pass
        self.start_on_reference.setEnabled(can_start)

    def _axis_lock_changed(self):
        if self.active:
            self._update_preview(None)
            self._show_anchor()

    def change_plane(self, name):
        self._sync_axis_lock()
        if not self.active or not self.enabled or not self.manager.sketch_editing:
            return
        self._sync_witness_plane_offset()
        if self.manipulator is not None:
            self.manipulator.set_hover(None)
        self._update_preview(None)
        self._show_anchor()

    def look_at_plane(self):
        if not self.enabled or not self.manager.sketch_editing:
            return
        _, sketch_axes = self.basis()
        try:
            axes = self._working_axes(sketch_axes)
            i, j, _ = PLANE_AXES[self.plane.currentText()]
            self._orient(np.cross(axes[i], axes[j]), axes[j], working_axes=axes)
        except ValueError as exc:
            self.manager.status_callback(self._translate(str(exc)))

    def inspect_view(self):
        if not self.enabled or not self.manager.sketch_editing:
            return
        _, sketch_axes = self.basis()
        try:
            axes = self._working_axes(sketch_axes)
            direction = np.sum(axes, axis=0)
            self._orient(direction / np.linalg.norm(direction), axes[2], working_axes=axes)
        except ValueError as exc:
            self.manager.status_callback(self._translate(str(exc)))

    def _point_at_cursor(self):
        manager = self.manager
        if self.manipulator is not None:
            self.manipulator.mark_snap()
        origin, sketch_axes = self.basis()
        axes = self._working_axes(sketch_axes)
        _, _, normal = PLANE_AXES[self.plane.currentText()]
        center = self._offset_anchor(origin, sketch_axes, axes)
        transformed = (axes is not sketch_axes or bool(self.work_plane_offset)
                       or self.work_plane_witness is not None)
        anchor = axes @ (center - origin) if transformed else self.anchor
        world = manager._screen_to_drawing_plane(center,axes[normal])
        point = axes @ (world - origin)
        point[normal] = anchor[normal]
        locked = self.axis_lock.currentData()
        varying = (locked,) if locked in PLANE_AXES[self.plane.currentText()][:2] else tuple(
            index for index in range(3) if index != normal)
        fixed = [index for index in range(3) if index not in varying]
        point[fixed] = anchor[fixed]
        if manager.snap_to_points and self.manipulator is not None:
            sketch = manager.history_edit_graph.results[manager.history_edit_id]
            candidates = list(sketch.inline_spatial_points)
            candidates.extend(manager._history_snap_points())
            if candidates:
                local = (np.asarray(candidates) - origin) @ axes.T
                admissible = local[np.all(np.abs(local[:, fixed] - anchor[fixed]) <= 1e-6, axis=1)]
                if len(admissible):
                    # In a perspective view equal world distances project to
                    # different visual distances. Snap relative to the cursor
                    # already constrained to this plane and optional axis.
                    nearest = self.manipulator.snap(origin+point@axes,origin+admissible@axes)
                    if nearest is not None:
                        point[list(varying)] = admissible[nearest,list(varying)]
                        self.manipulator.mark_snap(origin+point@axes)
                        return point if axes is sketch_axes else sketch_axes@(point@axes)
        if manager.snap_to_grid:
            step = manager.grid_step
            if not np.isfinite(step) or step <= 0.:
                raise ValueError('Grid spacing must be positive and finite.')
            lattice = axes @ (self._grid_origin(origin, center, axes[normal]) - origin)
            for index in varying:
                point[index] = lattice[index] + round((point[index] - lattice[index]) / step) * step
        return point if axes is sketch_axes else sketch_axes@(point@axes)

    def _update_preview(self, pointer):
        if pointer is None and self.manipulator is not None:
            self.manipulator.mark_snap()
        coordinates = self.points if pointer is None else [*self.points, pointer]
        if len(coordinates) < 2:
            if self.pending_preview is not None:
                self.pending_preview[1].SetVisibility(False)
            return
        origin, axes = self.basis()
        vertices = np.asarray(coordinates) @ axes + origin
        if self.kind == 'arc' and len(vertices) == 3:
            try:
                edge, = spatial_curve_edges('arc', vertices)
                vertices = np.asarray([tuple(edge.position_at(t)) for t in np.linspace(0, 1, 25)])
            except ValueError:
                vertices = vertices[[0, 2, 1]]
        if self.pending_preview is None:
            mesh = pv.lines_from_points(vertices)
            actor = self.manager.plotter.add_mesh(mesh, color='#289d92', line_width=2, opacity=.8,
                                                  reset_camera=False, render=False, pickable=False)
            self.pending_preview = mesh, actor
        else:
            mesh, actor = self.pending_preview
            mesh.points = vertices
            mesh.lines = pv.lines_from_points(vertices).lines
            actor.SetVisibility(True)

    def _show_anchor(self, *, render=True):
        if self.active:
            if self.manipulator is None:
                self.manipulator = SpatialSketchManipulator(
                    self.manager.plotter, overlay_renderer=self.manager._viewport_overlay_renderer())
            origin, sketch_axes = self.basis()
            try:
                axes = self._working_axes(sketch_axes)
                center = self._offset_anchor(origin, sketch_axes, axes)
            except ValueError as exc:
                self.manipulator.close()
                self.manipulator = None
                self.manager.status_callback(self._translate(str(exc)))
            else:
                self.manipulator.configure(center,axes,self.plane.currentText(),self.axis_lock.currentData(),
                                           axes_interactive=self.can_lock_axis)
        elif self.manipulator is not None:
            self.manipulator.close()
            self.manipulator = None
        redraw = getattr(self.manager, 'redraw_grid', None)
        if redraw is not None:
            redraw(render=False)
        if render:
            self.manager.plotter.render()

    def _handle_at_cursor(self):
        if self.manipulator is None or not self.active:
            return None
        return self.manipulator.hit(self.manager.plotter.iren.get_event_position(),
                                    allow_axes=self.can_lock_axis)

    def canvas_key_event(self, event):
        """Keep work-frame shortcuts in the drawing viewport, never in XYZ editors."""
        axis = AXIS_KEYS.get(event.key())
        if axis is None:
            axis = RUSSIAN_AXIS_KEYS.get(event.text().upper())
        modifiers = event.modifiers()
        if (axis is None or modifiers not in (QtCore.Qt.NoModifier, QtCore.Qt.ShiftModifier)
                or not self.active or self.reference_picker.active or self.manipulator is None
                or getattr(self.manager, 'viewport_navigation_mode', None)
                or QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton):
            return False
        # Reserve the key before a global ribbon shortcut or the VTK
        # interactor can use it. Auto-repeat must not toggle the lock.
        event.accept()
        if event.type() != QtCore.QEvent.KeyPress or event.isAutoRepeat():
            return True
        if modifiers == QtCore.Qt.ShiftModifier:
            plane = PLANE_BY_NORMAL[axis]
            if self.manipulator.plane_visible(plane):
                self._choose_handle(SpatialHandle('plane', plane))
            else:
                self.manager.status_callback(self._translate(
                    'Rotate the view to expose this 3D drawing plane.'))
        elif self.can_lock_axis:
            self._choose_handle(SpatialHandle('axis', axis))
        else:
            self.manager.status_callback(self._translate('Place the first 3D point before locking an axis.'))
        return True

    def _choose_handle(self, handle):
        if handle.kind == 'plane':
            plane, locked = handle.value, -1
        elif self.axis_lock.currentData() == handle.value:
            # Release the existing lock even after orbiting to an edge-on view.
            plane, locked = self.plane.currentText(), -1
        else:
            plane = self.manipulator.axis_plane(handle.value)
            if plane is None:
                self.manager.status_callback(self._translate('Rotate the view to expose a drawing plane for this axis.'))
                return False
            locked = handle.value
        # The palette may deliberately look at a plane. Choosing a canvas
        # manipulator target instead preserves the user's current 3D view.
        with QtCore.QSignalBlocker(self.plane), QtCore.QSignalBlocker(self.axis_lock):
            self.plane.setCurrentText(plane)
            self._sync_axis_lock()
            self.axis_lock.setCurrentIndex(self.axis_lock.findData(locked))
        self.manipulator.set_hover(None)
        self._update_preview(None)
        self._show_anchor()
        translate = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
        status = ('3D drawing plane: {plane}. Axis lock: {axis}.' if locked >= 0 else
                  '3D drawing plane: {plane}.')
        self.manager.status_callback(translate(status).format(plane=plane, axis='XYZ'[locked] if locked >= 0 else ''))
        return True

    def toggle_orientation_pick(self, mode, requested):
        if not requested:
            if self.reference_picker.mode == mode:
                self.cancel_orientation_pick()
            return
        if not self.active or not self.enabled or not self.manager.sketch_editing:
            self.cancel_orientation_pick()
            return
        for button, option in ((self.pick_face, 'face'), (self.pick_edge, 'edge'),
                               (self.pick_offset_vertex, 'vertex'), (self.pick_offset_midpoint, 'edge_midpoint'),
                               (self.pick_arc_tangent, 'edge_tangent'), (self.pick_vertex_axis, 'two_vertices')):
            with QtCore.QSignalBlocker(button):
                button.setChecked(mode == option)
        try:
            self._update_preview(None)
            self.reference_picker.begin(mode)
        except (ValueError, RuntimeError) as error:
            self.cancel_orientation_pick()
            self.manager.status_callback(self._translate(str(error)))
            return
        prompt = {
            'edge': 'Pick near the middle of a visible straight edge. Esc cancels the edge pick.',
            'face': 'Pick a visible flat model face. Esc cancels the face pick.',
            'vertex': 'Pick a visible model vertex to set the next work plane. Esc cancels the pick.',
            'edge_midpoint': 'Pick the midpoint of a visible open line, arc, or elliptical edge. Esc cancels the pick.',
            'edge_tangent': 'Pick near the midpoint of a visible open arc. Esc cancels the tangent pick.',
            'two_vertices': 'Pick the first visible model vertex for the drawing axis. Esc cancels.',
        }[mode]
        self.manager.status_callback(self._translate(prompt))
        self.owner.plotter.setFocus()

    def cancel_orientation_pick(self):
        closed = self.reference_picker.close()
        for button in (self.pick_face, self.pick_edge, self.pick_offset_vertex, self.pick_offset_midpoint, self.pick_arc_tangent, self.pick_vertex_axis):
            with QtCore.QSignalBlocker(button):
                button.setChecked(False)
        return closed

    def _pin_work_plane_witness(self, reference):
        origin, sketch_axes = self.basis()
        working = self._working_axes(sketch_axes)
        normal = PLANE_AXES[self.plane.currentText()][2]
        base = self._working_anchor(origin, sketch_axes)
        distance = self._witness_plane_offset(reference, base, working[normal])
        self.cancel_orientation_pick()
        self.refresh_coordinate_units()
        self.next_plane_offset.setValue(distance)
        self._commit_work_plane_offset(distance, witness=reference)
        return True

    def pin_datum_work_plane(self):
        source = self.work_plane_point.currentData()
        kind = self.work_plane_point.currentData(WORK_PLANE_DATUM_KIND)
        witness = _PLANE_DATUM_WITNESSES.get(kind)
        sketch = self.manager.history_edit_id
        if (not self.active or not self.manager.sketch_editing or witness is None
                or not isinstance(source, str) or not isinstance(sketch, str)):
            return False
        try:
            return self._pin_work_plane_witness(witness(sketch, source))
        except ValueError as exc:
            self.manager.status_callback(self._translate(str(exc)))
            return False

    def _select_model_reference(self):
        mode = self.reference_picker.mode
        reference = self.reference_picker.choose()
        if reference is None:
            self.manager.status_callback(self._translate('Pick a distinct second model vertex. Esc cancels.'))
            return True
        if mode in ('vertex', 'edge_midpoint'):
            return self._pin_work_plane_witness(reference)
        self.cancel_orientation_pick()
        self._model_reference = reference
        self._refresh_orientations()
        row = self.orientation.findData(reference.key)
        with QtCore.QSignalBlocker(self.plane):
            self.plane.setCurrentText('XY')
        if row == self.orientation.currentIndex():
            self.change_orientation()
        else:
            self.orientation.setCurrentIndex(row)
        if not self.points:
            self.start_on_reference.setChecked(True)
        done = ('Vertex axis selected. Pick a point or enter XYZ.' if reference.kind == 'two_vertices'
                else 'Arc tangent selected. Pick a point or enter XYZ.' if reference.kind == 'edge_tangent'
                else 'Model edge selected. Pick a point or enter XYZ.' if reference.kind == 'edge'
                else 'Model face selected. Pick a point or enter XYZ.')
        self.manager.status_callback(self._translate(done))
        return True

    def hover(self):
        if self.reference_picker.active:
            try:
                self.reference_picker.hover()
            except (ValueError, RuntimeError) as error:
                self.cancel_orientation_pick()
                self.manager.status_callback(self._translate(str(error)))
            return
        target = self._handle_at_cursor()
        if self.manipulator is not None and self.manipulator.set_hover(target):
            if target is not None:
                message, label = handle_hint(target)
                translate = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
                self.manager.status_callback(f'{label}: {translate(message)}')
            else:
                self.manager.status_callback('Pick the next 3D point or enter its coordinates.')
        if target is not None:
            self._update_preview(None)
        else:
            try:
                self._update_preview(self._point_at_cursor())
            except ValueError:
                self._update_preview(None)
        self.manager.plotter.render()

    def clear_cursor_preview(self):
        self.reference_picker.clear_hover()
        if self.manipulator is not None:
            self.manipulator.set_hover(None)
        self._update_preview(None)
        self.manager.plotter.render()

    def click(self):
        try:
            if self.reference_picker.active:
                return self._select_model_reference()
            if (target := self._handle_at_cursor()) is not None:
                return self._choose_handle(target)
            return self.add_point(self._point_at_cursor())
        except (ValueError, RuntimeError) as exc:
            if not self.reference_picker.active and any(button.isChecked() for button in
                    (self.pick_face, self.pick_edge, self.pick_offset_vertex, self.pick_offset_midpoint, self.pick_arc_tangent, self.pick_vertex_axis)):
                self.cancel_orientation_pick()
            message = str(exc)
            if message == 'View is parallel to the sketch plane.':
                self._update_preview(None)
                message = 'Rotate the view, use Look at Plane, or enter XYZ to continue the 3D curve.'
            translate = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            self.manager.status_callback(translate(message))
            return False

    def _typed_coordinates(self):
        self.refresh_coordinate_units()
        graph = self.manager.history_edit_graph
        variables = resolve_parameters(graph.parameters, quantities=True) if graph is not None else {}
        values, entry = [], []
        linked = self.live_coordinates.isChecked()
        for field in self.coordinates:
            try:
                value = field.resolve(variables)
                expression = field.authored_link() if linked else None
                values.append(value)
                entry.append(expression if expression is not None else value)
            except ValueError as exc:
                field.setFocus()
                field.selectAll()
                message = self._translate('Check coordinate {axis}: {reason}').format(
                    axis=field.axis,reason=self._translate(str(exc)))
                raise ValueError(message) from exc
        return tuple(values), entry

    def _coordinate_returned(self):
        if self.active:
            self.add_typed_point()
        else:
            self.edit_selected_point()

    def add_typed_point(self):
        if not self.active:
            return False
        try:
            self.cancel_orientation_pick()
            point, entry = self._typed_coordinates()
            # Preserve the ordinary point-placement path for fixed coordinates.
            added = self.add_point(point,entry=entry) if any(isinstance(v,str) for v in entry) else self.add_point(point)
        except (ValueError, RuntimeError) as exc:
            self.manager.status_callback(str(exc))
            return False
        if added:
            self.owner.plotter.setFocus()
        return added

    def add_point(self, point, *, entry=None):
        if not self.active:
            return False
        if len(self.points) >= MAX_SPATIAL_POINTS:
            raise ValueError('Finish this curve before adding more 3D points.')
        point = [float(v) for v in point]
        if self.points and np.linalg.norm(np.asarray(point) - self.anchor) <= 1e-7:
            raise ValueError('Pick a point different from the last 3D point.')
        pending = [*self.points, point]
        authored = dict(self.coordinate_links)
        if entry is not None:
            authored[len(self.points)] = entry
        if (self.kind == 'line' and len(pending) >= 2) or (self.kind == 'arc' and len(pending) == 3):
            self._save_curve(pending,authored)
        self.coordinate_links = authored
        self.points = pending
        self._reset_work_plane_offset()
        self._reset_work_frame_rotation()
        if self.kind == 'arc' and len(self.points) == 3:
            self.stop()
            self.manager.status_callback('3D arc added to the current sketch.')
            return True
        self._update_preview(None)
        if self.kind == 'line' and self.pending_preview is not None:
            self.pending_preview[1].SetVisibility(False)
        self._show_anchor()
        self.refresh()
        if self.kind == 'arc':
            message = 'Pick the second endpoint of the 3D arc.' if len(self.points) == 1 else 'Pick a point on the 3D arc.'
            self.manager.status_callback(message)
        return True

    def _save_curve(self, points, authored):
        records = deepcopy(self._records())
        entry = {'id': self.identity, 'kind': self.kind,
                 'points': [authored.get(i,point) for i,point in enumerate(points)]}
        choose_coordinate_link_mode(entry)
        old = next((i for i, record in enumerate(records) if record['id'] == self.identity), None)
        if old is None:
            records.append(entry)
        else:
            records[old] = entry
        self._replace_records(records)

    def finish(self):
        if not self.active:
            return True
        if self.kind != 'line':
            if len(self.points) < CURVE_MINIMUM[self.kind]:
                self.manager.status_callback('Add at least three points or press Esc to cancel the unfinished 3D curve.')
                return False
            try:
                self._save_curve(self.points,self.coordinate_links)
            except (ValueError, RuntimeError) as exc:
                self.manager.status_callback(str(exc))
                return False
        self.stop()
        self.manager.status_callback('3D curve finished. Finish Sketch to apply.')
        return True

    def stop(self):
        self.cancel_orientation_pick()
        if not self.active:
            return False
        self.kind = self.identity = None
        self.points = []
        self.coordinate_links.clear()
        self._reset_work_plane_offset()
        self._reset_work_frame_rotation()
        self.manager.inline_spatial_session = None
        if self.pending_preview is not None:
            self.manager.plotter.remove_actor(self.pending_preview[1], render=False)
            self.pending_preview = None
        self._show_anchor()
        self.refresh()
        self.sync_points()
        return True

    def remove_selected(self):
        identity = self.curves.currentData()
        if identity is None or self.active:
            return
        try:
            self._replace_records([record for record in self._records() if record['id'] != identity])
        except (ValueError, RuntimeError) as exc:
            self.manager.status_callback(str(exc))

    def edit_selected_point(self):
        record = self._selected_record()
        index = self.point_index.currentIndex()
        if record is None or self.active or not 0 <= index < len(record['points']):
            return
        try:
            _, entry = self._typed_coordinates()
            records = deepcopy(self._records())
            editable = next(row for row in records if row['id'] == record['id'])
            editable['points'][index] = entry
            choose_coordinate_link_mode(editable)
            self._replace_records(records)
        except (ValueError, RuntimeError) as exc:
            self.manager.status_callback(str(exc))
            return False
        self.sync_points()
        return True
