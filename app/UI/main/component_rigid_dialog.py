"""Native rotation and a real pivot vertex for independently owned solids."""
from dataclasses import replace

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.component_position_preview import ComponentPositionHandles, position_pivot
from UI.main.component_position_set import PositionSetDialog
from UI.model.component_placement import RIGID_POSITION_SET_KIND
from UI.model.component_rigid_motion import MAX_COORD, MAX_ANGLE, ZERO, same_world_placement


class RigidPositionSetDialog(PositionSetDialog):
    kind = RIGID_POSITION_SET_KIND

    def __init__(self, *args, editing=False, **kwargs):
        self.picking = False
        super().__init__(*args, editing=editing, **kwargs)
        self.setWindowTitle(self.tr_text('Edit Captured Positions' if editing else 'Position and Rotate Components'))
        self.summary.headerItem().setText(1, self.tr_text('Offset / Rotation'))
        self.apply_all.setText(self.tr_text('Apply Motion to All'))
        self.apply_all.setToolTip(self.tr_text('Use the same offsets and angles, but keep each pivot.'))

    def add_pose_controls(self, layout):
        tr = self.tr_text
        self.manipulator = QtWidgets.QComboBox()
        self.manipulator.addItem(tr('Translation Handles'), False)
        self.manipulator.addItem(tr('Rotation Rings'), True)
        layout.addWidget(self.manipulator)
        self.manipulator.currentIndexChanged.connect(self.mount_handles)
        self.angle_fields = self.vector_group(layout, 'Angles (root axes)', 'Angle', '°', MAX_ANGLE)
        self.pivot_fields = self.vector_group(layout, 'Pivot (root coordinates)', 'Pivot', ' ' + self.units,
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

    def translation_values(self, value):
        return value.translation

    def pose_text(self, value):
        return self.format_offset(value.translation) + ' / ' + ', '.join(f'{n:.6g}°' for n in value.rotation)

    def changed_positions(self, offsets):
        return tuple(not same_world_placement(old.location(), new.location())
                     for old, new in zip(self.initial, offsets, strict=True))

    def has_effective_motion(self, offsets):
        return any(not value.is_stationary() for value in offsets)

    def _load_active(self):
        super()._load_active()
        pose = self.staged[self._active]
        for fields, values, scale in ((self.angle_fields, pose.rotation, 1.),
                                      (self.pivot_fields, pose.pivot, self.factor)):
            for field, value in zip(fields, values, strict=True):
                with QtCore.QSignalBlocker(field):
                    field.setValue(value / scale)

    def _edit_current(self, *_):
        current = self.staged[self._active]
        field = self.sender()
        for key, fields, scale, limit in (('translation', self.fields, self.factor, MAX_COORD),
                                         ('rotation', self.angle_fields, 1., MAX_ANGLE),
                                         ('pivot', self.pivot_fields, self.factor, MAX_COORD)):
            if field not in fields:
                continue
            values = list(getattr(current, key))
            values[fields.index(field)] = max(-limit, min(limit, field.value() * scale))
            if key == 'pivot':
                self.set_pivot(values)
            else:
                self.staged[self._active] = replace(current, **{key: values})
                self.queue_preview()
            return

    def apply_to_all(self):
        active = self.staged[self._active]
        self.staged[:] = [replace(value, translation=active.translation, rotation=active.rotation)
                          for value in self.staged]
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
                                            'Drag the root axes or planes. Switch to rotation rings to turn the component.'))
        self.refresh()

    def set_pivot(self, point):
        try:
            self.staged[self._active] = self.staged[self._active].with_pivot(
                point, preserve_pose=self.keep_pose.isChecked())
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
