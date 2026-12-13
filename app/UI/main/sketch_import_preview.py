"""CAD viewport placement shared by the SVG and DXF panels."""
from dataclasses import replace
import math

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.move_plane_handle import pointer_on_plane
from UI.model.document_units import LENGTH_UNITS
from UI.model.sketch_constraint_badges import ConstraintBadges
from UI.model.sketch_import_placement import (
    ImportPlacement, PLACEMENT_LIMIT, import_plane, local_import_preview,
)


class VectorPlacementFields:
    def __init__(self, form, units='mm', translate=None):
        text = translate or (lambda value: value)
        self.mm = LENGTH_UNITS[units]
        self.scale = QtWidgets.QDoubleSpinBox()
        self.scale.setDecimals(6)
        self.scale.setRange(.000001, 10_000.)
        self.scale.setSingleStep(.1)
        self.scale.setValue(1.)
        form.addRow(text('Scale factor'), self.scale)
        self.x, self.y = (QtWidgets.QDoubleSpinBox() for _ in range(2))
        for label, field in (('Offset X', self.x), ('Offset Y', self.y)):
            field.setDecimals(6 if units != 'mm' else 5)
            field.setRange(-PLACEMENT_LIMIT / self.mm, PLACEMENT_LIMIT / self.mm)
            field.setSuffix(f' {units}')
            form.addRow(text(label), field)
        self.rotation = QtWidgets.QDoubleSpinBox()
        self.rotation.setDecimals(3)
        self.rotation.setRange(-360., 360.)
        self.rotation.setSuffix('°')
        form.addRow(text('Rotation'), self.rotation)
        self.flip_x = QtWidgets.QCheckBox(text('Horizontal Flip'))
        self.flip_y = QtWidgets.QCheckBox(text('Vertical Flip'))
        form.addRow(self.flip_x)
        form.addRow(self.flip_y)

    @property
    def fields(self):
        return self.scale, self.x, self.y, self.rotation

    def placement(self):
        return ImportPlacement(self.scale.value(), self.x.value() * self.mm,
                               self.y.value() * self.mm, self.rotation.value(),
                               self.flip_x.isChecked(), self.flip_y.isChecked())

    def write(self, placement):
        values = placement.scale, placement.x / self.mm, placement.y / self.mm, placement.rotation
        blockers = [QtCore.QSignalBlocker(field) for field in self.fields]
        for field, value in zip(self.fields, values, strict=True):
            field.setValue(value)
        del blockers


def vector_import_busy(manager):
    return any((manager.sketch_editing, manager.pending_sketch, manager.selecting_sketch_plane,
                manager.interaction_locked, manager.profile_selection_callback is not None,
                manager.operation_scene_click is not None, manager.operation_scene_hover is not None,
                manager.operation_scene_release is not None))


class VectorImportPreview:
    def __init__(self, owner, dialog, graph, selection, key, read_source, *, translate=None):
        text = translate or (lambda value: value)
        self.manager, self.dialog, self.graph = owner.action_manager, dialog, graph
        self.plotter = self.manager.plotter
        self.selection, self.key, self.read_source = selection, key, read_source
        self.fields = dialog.placement
        self.accept = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.note = QtWidgets.QLabel()
        self.note.setTextFormat(QtCore.Qt.PlainText)
        self.note.setWordWrap(True)
        self.pick = QtWidgets.QPushButton(text('Pick Origin in Canvas'))
        self.pick.setCheckable(True)
        self.visible = QtWidgets.QCheckBox(text('Preview in Canvas'))
        self.visible.setChecked(True)
        self.text = text
        self.active = False
        self.source_key = self.plane_key = None
        self.source = self.geometry = self.plane = self.candidate = None
        self.actors = []
        self.drawn_geometry = None
        self.display_meshes = []
        self.badges = ConstraintBadges(self.plotter)
        self.drag = None
        self.hover = None
        self.radius = 1.
        self.timer = QtCore.QTimer(dialog)
        self.timer.setSingleShot(True)
        self.timer.setInterval(28)
        self.timer.timeout.connect(self.refresh)
        for field in self.fields.fields:
            field.valueChanged.connect(self.queue)
        for toggle in (self.fields.flip_x, self.fields.flip_y):
            toggle.toggled.connect(self.queue)
        dialog.plane.currentIndexChanged.connect(self.change_plane)
        self.visible.toggled.connect(self.toggle_preview)
        self.pick.toggled.connect(self.pick_mode)
        # Keep import options together and leave OK/Cancel last in the panel.
        layout = dialog.layout()
        if isinstance(layout, QtWidgets.QFormLayout):
            row, _ = layout.getWidgetPosition(dialog.buttons)
            for widget in (self.visible, self.pick, self.note):
                layout.insertRow(row, widget)
                row += 1
        else:
            row = layout.indexOf(dialog.buttons)
            for widget in (self.visible, self.pick, self.note):
                layout.insertWidget(row, widget)
                row += 1

    def begin(self):
        manager = self.manager
        if vector_import_busy(manager):
            raise ValueError('Finish the active operation before placing imported geometry.')
        manager.interaction_locked = True
        manager.operation_scene_click = self.click
        manager.operation_scene_hover = self.move
        manager.operation_scene_release = self.release
        self.active = True
        self.refresh()

    def queue(self, *_):
        if self.active:
            self.accept.setEnabled(False)
            self.candidate = None
            self.timer.start()

    def change_plane(self, *_):
        self.drag = None
        self.queue()

    def toggle_preview(self, visible):
        if not visible:
            self.pick.setChecked(False)
            self.drag = None
        self.refresh()

    def pick_mode(self, picking):
        self.drag = None
        if picking:
            self.note.setText(self.text('Click the origin location on the selected plane.'))
        self.refresh()

    def _ensure_current(self):
        if self.manager.parametric_graph is not self.graph or self.manager.plotter is not self.plotter:
            raise ValueError('The model or viewport changed while placing imported geometry.')

    def refresh(self):
        if not self.active:
            return
        self.timer.stop()
        try:
            self._ensure_current()
            key = self.key()
            if key != self.source_key or self.source is None:
                source = self.read_source(key)
                previews = [local_import_preview(params) for _, params in source]
                meshes = [mesh for mesh, _ in previews if mesh is not None]
                mesh = ((meshes[0].append_polydata(*meshes[1:]) if len(meshes) > 1 else meshes[0])
                        if meshes else None)
                points = np.concatenate([points for _, points in previews])
                self.source_key, self.source, self.geometry = key, source, (mesh, points)
                vectors = np.concatenate((mesh.points[:, :2], points)) if mesh is not None else points
                self.radius = max(1., float(np.max(np.linalg.norm(vectors, axis=1), initial=0.)))
            selection = self.selection()
            if self.plane is None or selection != self.plane_key:
                self.plane = import_plane(self.graph, selection)
                self.plane_key = selection
            placement = self.fields.placement()
            self.candidate = tuple((name, placement.apply(params)) for name, params in self.source)
            self.accept.setEnabled(True)
            self.pick.setEnabled(self.visible.isChecked())
            if not self.pick.isChecked():
                note = self.text('Drag the origin, scale handle or rotation handle. Nothing changes until OK.')
                if len(self.source) > 1:
                    note += '\n' + self.text('Sketches to create: {count}').format(count=len(self.source))
                self.note.setText(note)
            self.draw(placement)
        except (ValueError, RuntimeError, OSError, OverflowError) as exc:
            self.candidate = self.plane = None
            self.accept.setEnabled(False)
            self.pick.setEnabled(False)
            self.note.setText(str(exc))
            self.clear()
            self.plotter.render()

    def approved(self):
        self.refresh()
        if self.candidate is None:
            raise ValueError(self.note.text())
        return self.candidate

    def _mesh(self, mesh, **options):
        actor = self.plotter.add_mesh(mesh, reset_camera=False, render=False,
                                      pickable=False, lighting=False, **options)
        actor.UseBoundsOff()
        self.actors.append(actor)
        self.display_meshes.append(mesh)

    def _world_preview(self, points, placement):
        coordinates = placement.world(points, self.plane)
        if not self.plane_key[0] and not isinstance(self.plane_key[1], str):
            coordinates += np.asarray(tuple(self.plane.z_dir)) * .00015
        return coordinates

    def draw(self, placement):
        if not self.visible.isChecked():
            self.clear()
            self.plotter.render()
            return
        mesh, points = self.geometry
        if self.drawn_geometry is not self.geometry:
            self.clear()
            if mesh is not None:
                preview = mesh.copy(deep=True)
                preview.points = self._world_preview(mesh.points[:, :2], placement)
                self._mesh(preview, color='#48cdbb', line_width=2.5, style='wireframe')
            if len(points):
                self._mesh(pv.PolyData(self._world_preview(points, placement)),
                           color='#48cdbb', point_size=8., style='points')
            self.drawn_geometry = self.geometry
        else:
            # Dragging updates positions without asking VTK to recreate
            # mappers or rebuilding CAD curves/source connectivity.
            sources = [mesh.points[:, :2]] if mesh is not None else []
            if len(points):
                sources.append(points)
            for preview, source in zip(self.display_meshes, sources, strict=True):
                preview.points = self._world_preview(source, placement)
        if self.pick.isChecked():
            self.badges.close()
        else:
            self.draw_handles(placement)
        self.plotter.render()

    def draw_handles(self, placement):
        # Orthogonal local offsets separate size and angle without changing the
        # source geometry's own anchor or the exact sketch plane.
        r = self.radius
        handles = {'origin': ((0., 0.), 'move_plane'), 'scale': ((r, 0.), 'pattern_distance'),
                   'rotation': ((0., r), 'pattern_sweep')}
        for mode, (point, symbol) in handles.items():
            position = placement.world([point], self.plane)[0]
            selected = self.drag is not None and self.drag[0] == mode
            if mode in self.badges.labels:
                self.badges.labels[mode][1].SetValue(*position)
                self.badges.style(mode, selected=selected)
            else:
                self.badges.add(mode, tuple(position), symbol, 0, selected)
        if self.hover is not None and self.drag is None:
            self.badges.style(self.hover, hover=True)

    def _location(self):
        point = pointer_on_plane(self.plotter.renderer, self.plotter.iren.get_event_position(),
                                 tuple(self.plane.origin), tuple(self.plane.z_dir))
        if point is None:
            self.note.setText(self.text('Rotate the view to face the selected plane, then try again.'))
            return None
        return np.asarray(tuple(self.plane.to_local_coords(tuple(point)))[:2])

    def click(self):
        if not self.active or self.plane is None or not self.visible.isChecked():
            return False
        mode = 'pick' if self.pick.isChecked() else self.badges.hit(self.plotter.iren.get_event_position())
        if mode is None or (point := self._location()) is None:
            return False
        placement = self.fields.placement()
        if mode == 'pick':
            if np.max(np.abs(point)) > PLACEMENT_LIMIT:
                self.note.setText(self.text('The picked location is outside the supported coordinate range.'))
                return False
            self.fields.write(replace(placement, x=float(point[0]), y=float(point[1])))
            self.pick.setChecked(False)
            return True
        self.drag = mode, point, placement
        self.badges.style(mode, selected=True)
        self.plotter.render()
        return True

    def _drag_motion(self):
        mode, start, placement = self.drag
        if self.plane is None or (point := self._location()) is None:
            return
        center = np.array((placement.x, placement.y))
        if mode == 'origin':
            x, y = center + point - start
            updated = replace(placement, x=float(x), y=float(y))
        elif mode == 'scale':
            baseline = float(np.linalg.norm(start - center))
            if baseline <= 1e-8:
                return
            ratio = float(np.linalg.norm(point - center)) / baseline
            updated = replace(placement, scale=max(1e-6, min(10_000., placement.scale * ratio)))
        else:
            a, b = start - center, point - center
            if min(np.linalg.norm(a), np.linalg.norm(b)) <= 1e-8:
                return
            delta = math.degrees(math.atan2(float(a[0] * b[1] - a[1] * b[0]), float(a @ b)))
            angle = (placement.rotation + delta + 180.) % 360. - 180.
            updated = replace(placement, rotation=angle)
        self.fields.write(updated)
        if not self.timer.isActive():
            self.queue()

    def move(self):
        if self.drag is not None:
            self._drag_motion()
        elif self.active and self.visible.isChecked() and not self.pick.isChecked():
            hover = self.badges.hit(self.plotter.iren.get_event_position())
            if hover != self.hover:
                self.badges.style(self.hover)
                self.badges.style(hover, hover=True)
                self.hover = hover
                self.plotter.render()

    def release(self):
        if self.drag is None:
            return
        self._drag_motion()
        self.drag = None
        self.refresh()

    def clear(self):
        for actor in self.actors:
            self.plotter.remove_actor(actor, render=False)
        self.actors.clear()
        self.display_meshes.clear()
        self.drawn_geometry = None
        self.badges.close()

    def close(self):
        self.timer.stop()
        self.clear()
        if self.active:
            self.active = False
            manager = self.manager
            if manager.operation_scene_click == self.click:
                manager.operation_scene_click = None
                manager.operation_scene_hover = None
                manager.operation_scene_release = None
                manager.interaction_locked = False
            self.plotter.render()
