"""Native rotation and a real pivot vertex for independently owned solids."""
from dataclasses import replace

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.component_position_preview import ComponentPositionHandles, position_pivot
from UI.main.component_position_set import PositionSetDialog
from UI.model.component_placement import RIGID_POSITION_SET_KIND
from UI.model.component_motion_coordinates import coordinates_in_frame, motion_in_root
from UI.model.referenced_move import move_frame, move_frame_options
from UI.model.component_rigid_motion import MAX_COORD, MAX_ANGLE, ZERO, same_world_placement


class RigidPositionSetDialog(PositionSetDialog):
    kind = RIGID_POSITION_SET_KIND

    def __init__(self, *args, editing=False, coordinate_graph, **kwargs):
        self.picking = False
        self.coordinate_graph = coordinate_graph
        self.space_choice = None
        self._entered_angles = {}
        super().__init__(*args, editing=editing, **kwargs)
        self.setWindowTitle(self.tr_text('Edit Captured Positions' if editing else 'Position and Rotate Components'))
        self.setProperty('anchorUnderCube', True)
        self.summary.headerItem().setText(1, self.tr_text('Offset / Rotation'))
        self.apply_all.setText(self.tr_text('Apply Motion to All'))
        self.apply_all.setToolTip(self.tr_text('Use the same offsets and angles in the selected axes, but keep each pivot.'))

    def add_pose_controls(self, layout):
        tr = self.tr_text
        self.manipulator = QtWidgets.QComboBox()
        self.manipulator.addItem(tr('Translation Handles'), False)
        self.manipulator.addItem(tr('Rotation Rings'), True)
        layout.addWidget(self.manipulator)
        self.manipulator.currentIndexChanged.connect(self.mount_handles)
        form = QtWidgets.QFormLayout()
        self.coordinates = QtWidgets.QComboBox()
        self.coordinates.setObjectName('positionSetCoordinateSpace')
        self.coordinates.addItem(tr('Project coordinates'), None)
        self.coordinates.addItem(tr('Each component’s own axes'), 'own_component')
        for label, frame in move_frame_options(self.coordinate_graph):
            if isinstance(frame, str):
                self.coordinates.addItem(label, frame)
        form.addRow(tr('Coordinate Space'), self.coordinates)
        self.coordinates.currentIndexChanged.connect(self.change_space)
        layout.addLayout(form)
        self.angle_fields = self.vector_group(layout, 'Angles in selected axes', 'Angle', '°', MAX_ANGLE)
        self.pivot_fields = self.vector_group(layout, 'Pivot in selected coordinates', 'Pivot', ' ' + self.units,
                                              MAX_COORD / self.factor)
        self.keep_pose = QtWidgets.QCheckBox(tr('Keep Pose When Changing Pivot'))
        self.keep_pose.setChecked(True)
        layout.addWidget(self.keep_pose)
        presets = QtWidgets.QHBoxLayout()
        for title, callback in (('Body Bounds Center', self.pivot_at_center), ('Root Origin', self.pivot_at_origin)):
            button = QtWidgets.QPushButton(tr(title))
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            presets.addWidget(button)
        layout.addLayout(presets)
        self.pick_pivot = QtWidgets.QPushButton(tr('Pick Pivot Vertex'))
        self.pick_pivot.setCheckable(True)
        self.pick_pivot.setAutoDefault(False)
        self.pick_pivot.clicked.connect(self.toggle_pick)
        layout.addWidget(self.pick_pivot)

    def vector_group(self, layout, title, name, suffix, limit):
        group = QtWidgets.QGroupBox(self.tr_text(title))
        form = QtWidgets.QFormLayout(group)
        fields = []
        for axis in 'XYZ':
            field = QtWidgets.QDoubleSpinBox()
            field.setRange(-limit, limit)
            field.setDecimals(6)
            field.setKeyboardTracking(False)
            field.setSuffix(suffix)
            field.setObjectName('positionSet' + name + axis)
            form.addRow(axis, field)
            fields.append(field)
        layout.addWidget(group)
        return fields

    def all_fields(self):
        return (*self.fields, *self.angle_fields, *self.pivot_fields)

    def frame_for(self, index, choice):
        if choice is None:
            return None
        graph = self.coordinate_graph
        source = self.plan.source
        if choice == 'own_component':
            choice = {'component': self.plan.members[index].creation_id}
        return move_frame(choice, source, graph.body_names[source], graph.results, graph.features)

    def preferred_basis(self):
        frame = self.frame_for(self._active, self.space_choice)
        return None if frame is None else np.asarray([tuple(axis) for axis in (frame.x_dir, frame.y_dir, frame.z_dir)])

    def coordinates_for(self, index):
        motion = self.staged[index]
        values = coordinates_in_frame(motion, self.frame_for(index, self.space_choice))
        entered = self._entered_angles.get(index)
        if entered is not None and entered[:2] == (self.space_choice, motion.rotation):
            return replace(values, angles=entered[2])
        return values

    def change_space(self, _index):
        choice = self.coordinates.currentData()
        if choice == self.space_choice:
            return
        try:
            for index, (initial, value) in enumerate(zip(self.initial, self.staged, strict=True)):
                frame = self.frame_for(index, choice)
                for pose in (initial, value):
                    self.check_input_ranges(coordinates_in_frame(pose, frame))
        except ValueError as exc:
            with QtCore.QSignalBlocker(self.coordinates):
                self.coordinates.setCurrentIndex(self.coordinates.findData(self.space_choice))
            self.status.setText(self.tr_text(str(exc)))
            return
        self.space_choice = choice
        self._entered_angles.clear()
        self._load_active()
        self.finish_move_drag()

    def check_input_ranges(self, values):
        for fields, vector, factor in ((self.fields, values.offset, self.factor),
                                       (self.angle_fields, values.angles, 1.),
                                       (self.pivot_fields, values.pivot, self.factor)):
            for field, component in zip(fields, vector, strict=True):
                value = component / factor
                if not field.minimum() - 1e-8 <= value <= field.maximum() + 1e-8:
                    raise ValueError('This pose cannot be shown in the selected coordinate system without clipping values.')

    def translation_values(self, value):
        return coordinates_in_frame(value, self.frame_for(self._active, self.space_choice)).offset

    def pose_text(self, value):
        return self.format_offset(value.translation) + ' / ' + ', '.join(f'{n:.6g}°' for n in value.rotation)

    def changed_positions(self, offsets):
        return tuple(not same_world_placement(old.location(), new.location())
                     for old, new in zip(self.initial, offsets, strict=True))

    def has_effective_motion(self, offsets):
        return any(not value.is_stationary() for value in offsets)

    def _load_active(self):
        super()._load_active()
        pose = self.coordinates_for(self._active)
        for fields, values, scale in ((self.angle_fields, pose.angles, 1.),
                                      (self.pivot_fields, pose.pivot, self.factor)):
            for field, value in zip(fields, values, strict=True):
                with QtCore.QSignalBlocker(field):
                    field.setValue(value / scale)

    def _edit_current(self, *_):
        current = self.staged[self._active]
        field = self.sender()
        frame = self.frame_for(self._active, self.space_choice)
        coords = self.coordinates_for(self._active)
        for key, fields, scale in (('offset', self.fields, self.factor), ('angles', self.angle_fields, 1.),
                                   ('pivot', self.pivot_fields, self.factor)):
            if field not in fields:
                continue
            values = list(getattr(coords, key))
            values[fields.index(field)] = field.value() * scale
            try:
                if key == 'pivot':
                    point = tuple(frame.from_local_coords(tuple(values))) if frame is not None else values
                    self.set_pivot(point)
                else:
                    authored = replace(coords, **{key: tuple(values)})
                    adjusted = motion_in_root(authored, frame)
                    if key == 'offset':
                        # Changing a vector must not perturb the rotation or pivot.
                        adjusted = replace(adjusted, rotation=current.rotation, pivot=current.pivot)
                    else:
                        adjusted = replace(adjusted, translation=current.translation, pivot=current.pivot)
                    self.check_input_ranges(coordinates_in_frame(adjusted, frame))
                    self._entered_angles[self._active] = (self.space_choice, adjusted.rotation, authored.angles)
                    self.stage_pose(adjusted, moving_field=field)
            except ValueError as exc:
                self._load_active()
                self.finish_move_drag()
                self.status.setText(self.tr_text(str(exc)))
            return

    def stage_pose(self, value, *, moving_field=None):
        frame = self.frame_for(self._active, self.space_choice)
        self.check_input_ranges(coordinates_in_frame(value, frame))
        self.staged[self._active] = value
        # While an arrow or ring is being dragged its widget owns the displayed
        # value. Keeping it avoids switching to an equivalent Euler branch.
        if moving_field is None:
            self._load_active()
        self.queue_preview()

    def revert_selected(self):
        self._entered_angles.pop(self._active, None)
        super().revert_selected()

    def revert_everything(self):
        self._entered_angles.clear()
        super().revert_everything()

    def apply_to_all(self):
        active = self.coordinates_for(self._active)
        all_poses = []
        try:
            for index, value in enumerate(self.staged):
                if index == self._active:
                    all_poses.append(value)
                    continue
                frame = self.frame_for(index, self.space_choice)
                old = coordinates_in_frame(value, frame)
                next_value = motion_in_root(replace(old, offset=active.offset, angles=active.angles), frame)
                next_value = replace(next_value, pivot=value.pivot)
                self.check_input_ranges(coordinates_in_frame(next_value, frame))
                all_poses.append(next_value)
        except ValueError as exc:
            self.status.setText(self.tr_text(str(exc)))
            return
        self.staged[:] = all_poses
        for index, value in enumerate(all_poses):
            self._entered_angles[index] = (self.space_choice, value.rotation, active.angles)
        self.finish_move_drag()

    def position_handle_center(self):
        return np.asarray(self.staged[self._active].world_pivot())

    def mount_handles(self, *_):
        if self.picking or not self.preview.available():
            return
        if self.handles is not None:
            self.handles.close()
        rotating = bool(self.manipulator.currentData())
        self.handles = ComponentPositionHandles(self, rotate=rotating)
        self.help_text.setText(self.tr_text('Drag rings or enter angles around the selected pivot.' if rotating else
                                            'Drag axes or planes in the selected coordinate system.'))
        self.refresh()

    def set_pivot(self, point):
        try:
            revised = self.staged[self._active].with_pivot(point, preserve_pose=self.keep_pose.isChecked())
            frame = self.frame_for(self._active, self.space_choice)
            self.check_input_ranges(coordinates_in_frame(revised, frame))
            self.staged[self._active] = revised
        except ValueError as exc:
            self._load_active()
            self.status.setText(self.tr_text(str(exc)))
            return
        self._load_active()
        self.finish_move_drag()

    def pivot_at_center(self):
        source = self.preview.graph.results[self.plan.source]
        self.set_pivot(tuple(map(float, position_pivot(source, self.plan.members[self._active].indices))))

    def pivot_at_origin(self):
        self.set_pivot(ZERO)

    def toggle_pick(self, enabled):
        self.picking = enabled
        self._redraw.stop()
        if enabled:
            if self.handles is not None:
                self.handles.close()
                self.handles = None
            self.overlaps.clear(render=False)
            self.preview.restore()
            self.refresh()
        else:
            self.pick_pivot.setChecked(False)
            self.refresh()
            self.mount_handles()

    def refresh(self):
        if self.picking:
            self.capture.setEnabled(False)
            self.status.setText(self.tr_text('Click a vertex on the selected component in its saved position.'))
            self.overlaps.refresh()
            return
        super().refresh()

    def scene_click(self):
        if not self.picking or not self.preview.available():
            return False
        manager = self.preview.manager
        face, _ = manager._get_face_under_mouse(self.preview.source)
        topology = manager._cached_solid_topology()
        owners = topology[1] if topology is not None else ()
        point = (manager._vertex_on_face(face) if 0 <= face < len(owners)
                 and owners[face] in self.plan.members[self._active].indices else None)
        if point is None:
            self.status.setText(self.tr_text('Click a visible vertex on the selected component.'))
            return False
        source_point = cad.Vertex(*point).moved(self.initial[self._active].location().inverse()).center()
        self.toggle_pick(False)
        self.set_pivot(tuple(source_point))
        return True
