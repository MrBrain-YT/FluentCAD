"""Plane-attached image underlay, photo preview and two-point calibration."""

from dataclasses import replace
from io import BytesIO

import numpy as np
from PIL import Image
import pyvista as pv
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.canvas_placement_grips import CanvasPlacementGrips
from UI.model.canvas_image import (
    CanvasImage, MAX_WIDTH_MM, ORIGIN_PLANES, calibrated_canvas, canvas_corners, canvas_on_face,
)


ACTOR_NAME = 'reference_canvas_image'


class CanvasPreview(QtWidgets.QWidget):
    picked = QtCore.Signal()

    def __init__(self, image, parent=None):
        super().__init__(parent)
        self.image = QtGui.QImage.fromData(image.png, 'PNG')
        self.points = []
        self.setMinimumSize(260, 175)
        self.setCursor(QtCore.Qt.CrossCursor)
        self.setToolTip('Click two points with a known distance between them')

    def image_rect(self):
        size = self.image.size()
        size.scale(self.size(), QtCore.Qt.KeepAspectRatio)
        return QtCore.QRectF((self.width() - size.width()) * .5, (self.height() - size.height()) * .5,
                             size.width(), size.height())

    def mousePressEvent(self, event):
        rect = self.image_rect()
        point = event.position()
        if event.button() != QtCore.Qt.LeftButton or not rect.contains(point):
            return super().mousePressEvent(event)
        if len(self.points) == 2:
            self.points.clear()
        self.points.append(((point.x() - rect.x()) * self.image.width() / rect.width(),
                            (point.y() - rect.y()) * self.image.height() / rect.height()))
        self.update()
        self.picked.emit()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = self.image_rect()
        painter.fillRect(self.rect(), self.palette().base())
        painter.drawImage(rect, self.image)
        points = [QtCore.QPointF(rect.x() + x * rect.width() / self.image.width(),
                                rect.y() + y * rect.height() / self.image.height()) for x, y in self.points]
        painter.setPen(QtGui.QPen(QtGui.QColor('#007aff'), 2))
        if len(points) == 2:
            painter.drawLine(*points)
        painter.setBrush(QtGui.QColor('#fff'))
        for point in points:
            painter.drawEllipse(point, 5., 5.)


class CanvasDialog(QtWidgets.QDialog):
    draft_changed = QtCore.Signal()

    def __init__(self, image, choices, parent=None, *, editing=False, selected_face=None):
        super().__init__(parent)
        self.image = image
        self.removed = False
        self.selected_face = selected_face
        self.setWindowTitle('Canvas Settings' if editing else 'Insert Canvas')
        self.resize(540, 540)
        layout = QtWidgets.QVBoxLayout(self)
        title = QtWidgets.QLabel(image.name)
        title.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(title)
        self.preview = CanvasPreview(image)
        layout.addWidget(self.preview, 1)
        layout.addWidget(QtWidgets.QLabel('Calibrate: click two points in the image and enter their real distance.'))
        calibration = QtWidgets.QHBoxLayout()
        self.distance = self.length(1.)
        self.distance.setAccessibleName('Known distance')
        calibration.addWidget(self.distance)
        self.calibrate = QtWidgets.QPushButton('Calibrate')
        self.calibrate.setEnabled(False)
        self.preview.picked.connect(lambda: self.calibrate.setEnabled(len(self.preview.points) == 2))
        self.calibrate.clicked.connect(self.apply_calibration)
        calibration.addWidget(self.calibrate)
        layout.addLayout(calibration)
        form = QtWidgets.QFormLayout()
        self.anchor = QtWidgets.QComboBox()
        for label, value in choices:
            self.anchor.addItem(label, value)
        index = next((row for row in range(self.anchor.count()) if self.anchor.itemData(row) == image.anchor), -1)
        if index < 0:
            self.anchor.addItem('Unavailable reference plane', image.anchor)
            index = self.anchor.count() - 1
        if selected_face is not None:
            self.anchor.addItem('Use the currently selected planar face', ('selected_face', selected_face.anchor[1]))
        self.anchor.setCurrentIndex(index)
        form.addRow('Placement plane', self.anchor)
        self.width = self.length(image.width_mm)
        form.addRow('Image width', self.width)
        self.aspect = QtWidgets.QCheckBox('Lock original aspect ratio')
        self.aspect.setChecked(image.height_override_mm is None)
        form.addRow(self.aspect)
        self.height = self.length(image.height_mm)
        form.addRow('Image height', self.height)
        self.rotation = QtWidgets.QDoubleSpinBox()
        self.rotation.setRange(-360., 360.)
        self.rotation.setDecimals(3)
        self.rotation.setSuffix('°')
        self.rotation.setValue(image.rotation_deg)
        form.addRow('Rotation', self.rotation)
        self.mirror_x, self.mirror_y = (QtWidgets.QCheckBox(value) for value in ('Horizontal Flip', 'Vertical Flip'))
        self.mirror_x.setChecked(image.flip_horizontal)
        self.mirror_y.setChecked(image.flip_vertical)
        form.addRow(self.mirror_x)
        form.addRow(self.mirror_y)
        self.x = self.length(image.x_mm, signed=True)
        self.y = self.length(image.y_mm, signed=True)
        form.addRow('Left edge offset', self.x)
        form.addRow('Bottom edge offset', self.y)
        self.opacity = QtWidgets.QDoubleSpinBox()
        self.opacity.setRange(0., 100.)
        self.opacity.setSuffix(' %')
        self.opacity.setValue(image.opacity * 100.)
        form.addRow('Opacity', self.opacity)
        self.visible = QtWidgets.QCheckBox('Show in viewport')
        self.visible.setChecked(image.visible)
        form.addRow(self.visible)
        layout.addLayout(form)
        self.error = QtWidgets.QLabel()
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        if editing:
            remove = self.buttons.addButton('Remove Canvas…', QtWidgets.QDialogButtonBox.DestructiveRole)
            remove.clicked.connect(self.confirm_remove)
        layout.addWidget(self.buttons)
        self.anchor.currentIndexChanged.connect(self.anchor_changed)
        self.aspect.toggled.connect(self.sync_aspect)
        self.width.valueChanged.connect(self.sync_aspect)
        for field in (self.width, self.height, self.rotation, self.x, self.y, self.opacity):
            field.valueChanged.connect(self.draft_changed)
        for toggle in (self.aspect, self.mirror_x, self.mirror_y, self.visible):
            toggle.toggled.connect(self.draft_changed)
        self.sync_aspect()

    def sync_aspect(self, *_):
        self.height.setEnabled(not self.aspect.isChecked())
        if self.aspect.isChecked():
            with QtCore.QSignalBlocker(self.height):
                self.height.setValue(self.width.value() * self.image.pixel_size[1] / self.image.pixel_size[0])

    def anchor_changed(self, *_):
        if self.anchor.currentData()[0] == 'selected_face':
            with QtCore.QSignalBlocker(self.x), QtCore.QSignalBlocker(self.y):
                # The new support starts centered in its own local frame.
                # Later field edits are still applied in that frame.
                theta = np.radians(self.rotation.value())
                cos, sin = np.cos(theta), np.sin(theta)
                width, height = .5 * self.width.value(), .5 * self.height.value()
                self.x.setValue(-cos * width + sin * height)
                self.y.setValue(-sin * width - cos * height)
        self.draft_changed.emit()

    @staticmethod
    def length(value, *, signed=False):
        box = QtWidgets.QDoubleSpinBox()
        box.setDecimals(6)
        box.setRange(-MAX_WIDTH_MM if signed else .0001, MAX_WIDTH_MM)
        box.setSuffix(' mm')
        box.setValue(value)
        return box

    def apply_calibration(self):
        try:
            if len(self.preview.points) == 2:
                result = calibrated_canvas(self.result_image(), *self.preview.points, self.distance.value())
                fields = (self.width, self.height, self.x, self.y)
                blockers = [QtCore.QSignalBlocker(field) for field in fields]
                self.width.setValue(result.width_mm)
                self.height.setValue(result.height_mm)
                self.x.setValue(result.x_mm)
                self.y.setValue(result.y_mm)
                del blockers
                self.draft_changed.emit()
            self.error.clear()
        except ValueError as exc:
            self.error.setText(str(exc))

    def confirm_remove(self):
        if QtWidgets.QMessageBox.question(self, 'Remove Canvas', 'Remove the embedded reference image?',
                                          QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                                          QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes:
            self.removed = True
            self.accept()

    def result_image(self):
        if self.removed:
            return None
        anchor = tuple(self.anchor.currentData())
        reference = self.image.face_reference if anchor[0] == 'face' else None
        if anchor[0] == 'selected_face':
            anchor, reference = self.selected_face.anchor, self.selected_face.face_reference
        return replace(self.image, anchor=anchor, face_reference=reference, width_mm=self.width.value(),
                       x_mm=self.x.value(), y_mm=self.y.value(), opacity=self.opacity.value() * .01,
                       visible=self.visible.isChecked(), rotation_deg=self.rotation.value(),
                       height_override_mm=None if self.aspect.isChecked() else self.height.value(),
                       flip_horizontal=self.mirror_x.isChecked(), flip_vertical=self.mirror_y.isChecked())


class CanvasController:
    def __init__(self, owner):
        self.owner = owner
        self.image = None
        self.calibration = None
        self._resolved_anchor = None
        self._edit_session = self._draft = None
        self._actor = self._mesh = self._png = self._state = self._plane = None

    def _choices(self, image=None):
        available = [(f'{axis} at origin', ('origin', axis)) for axis in ORIGIN_PLANES]
        graph = self.owner.action_manager.parametric_graph
        if graph is not None:
            for index, feature in enumerate(graph.features, 1):
                if feature.kind in ('datum_plane', 'planar_sketch', 'rectangle_sketch') and feature.id in graph.results:
                    available.append((f'{index}. {feature.name}', ('feature', feature.id)))
        if image is not None and image.anchor[0] == 'face':
            available.insert(0, ('Selected planar face', image.anchor))
        return available

    def _available(self):
        manager = self.owner.action_manager
        return not (manager.interaction_locked or manager.sketch_editing or manager.pending_sketch
                    or manager.selecting_sketch_plane or manager.profile_selection_callback is not None
                    or manager.operation_scene_click is not None or manager.operation_scene_hover is not None
                    or manager.operation_scene_release is not None
                    or getattr(self.owner, 'timeline_preview', None) is not None)

    def insert(self):
        if not self._available():
            self.owner.report_status('Finish the active sketch or operation first.')
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self.owner.window, 'Insert Canvas', '',
                                                        'Images (*.png *.jpg *.jpeg *.webp)')
        if path:
            try:
                image = CanvasImage.from_path(path)
                choices = self._choices()
                selected = self.owner.model_browser.selected_object_keys()
                anchored = False
                if len(selected) == 1:
                    kind, identity = selected[0]
                    anchor = ('origin' if kind == 'origin' else 'feature', identity)
                    if anchor in {value for _, value in choices}:
                        image = replace(image, anchor=anchor)
                        anchored = True
                manager = self.owner.action_manager
                face_ids = set(manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else ()))
                if not anchored and len(face_ids) == 1 and manager.parametric_graph is not None:
                    graph = manager.parametric_graph
                    image = canvas_on_face(image, graph, graph.latest_solid_id, next(iter(face_ids)))
                if self.image is not None and QtWidgets.QMessageBox.question(
                    self.owner.window, 'Replace Canvas', 'Replace this project’s reference image?',
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
                    return
                self._edit(image)
            except (ValueError, OSError, RuntimeError) as exc:
                QtWidgets.QMessageBox.warning(self.owner.window, 'Insert Canvas', str(exc))

    def settings(self):
        if self.image is None:
            self.owner.report_status('Insert a reference image first.')
        elif self._available():
            self._edit(self.image, editing=True)

    def calibrate_in_viewport(self):
        if self.image is None or not self.image.visible or self.image.opacity <= 0.:
            self.owner.report_status('Show a reference image before calibrating it.')
            return False
        if not self._available() or self.calibration is not None:
            self.owner.report_status('Finish the active sketch or operation first.')
            return False
        from UI.main.canvas_calibration import CanvasCalibration

        dialog = CanvasCalibration(self)
        try:
            dialog.begin()
        except (ValueError, RuntimeError) as exc:
            dialog.deleteLater()
            self.owner.report_status(str(exc))
            return False
        self.calibration = dialog
        return True

    def _edit(self, image, *, editing=False):
        owner, manager = self.owner, self.owner.action_manager
        graph, committed, plotter = manager.parametric_graph, self.image, owner.plotter
        selected_face = None
        ids = manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else set())
        if editing and len(ids) == 1 and graph is not None:
            try:
                face = canvas_on_face(image, graph, graph.latest_solid_id, next(iter(ids)))
                if face.face_reference != image.face_reference:
                    selected_face = face
            except (ValueError, RuntimeError):
                pass  # The existing support is not replaced by an invalid selection.
        dialog = CanvasDialog(image, self._choices(image), owner.window, editing=editing, selected_face=selected_face)
        panel = getattr(owner, 'panel_inputs', None)
        grips = CanvasPlacementGrips(dialog, plotter) if panel is not None else None

        def current():
            return (self.image is committed and manager.parametric_graph is graph and owner.plotter is plotter)

        def review():
            if not current():
                dialog.reject()
                return
            try:
                self._draft = dialog.result_image()
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)
            except ValueError as exc:
                self._draft = None
                dialog.error.setText(str(exc))
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
            self.refresh()
            if grips is not None:
                grips.refresh(self._draft, self._anchor_plane(self._draft, graph))
            plotter.render()

        applied = False
        try:
            if panel is not None:
                self._edit_session = current
                manager.interaction_locked = True
                manager.operation_scene_click = grips.click
                manager.operation_scene_hover = grips.move
                manager.operation_scene_release = grips.release
                dialog.draft_changed.connect(review)
                review()
            result = panel.exec_dialog(dialog) if panel is not None else dialog.exec()
            if result == QtWidgets.QDialog.Accepted and current():
                candidate = dialog.result_image()
                self._edit_session = self._draft = None
                self.restore(candidate)
                applied = True
        finally:
            if panel is not None:
                self._edit_session = self._draft = None
                grips.close()
                if manager.operation_scene_click == grips.click:
                    manager.operation_scene_click = None
                    manager.operation_scene_hover = None
                    manager.operation_scene_release = None
                    manager.interaction_locked = False
                self.refresh()
                plotter.render()
            dialog.deleteLater()
        if applied:
            has_meshes = bool(getattr(getattr(owner, 'mesh_scene', None), 'meshes', ()))
            if not editing and manager.current_part is None and not has_meshes:
                self.fit()
            if (documents := getattr(owner, 'documents', None)) is not None:
                documents.refresh()

    def restore(self, image, *, render=True):
        self.image = image
        return self.refresh(render=render)

    def _remove(self):
        if self._actor is None:
            return False
        self.owner.plotter.remove_actor(ACTOR_NAME, reset_camera=False, render=False)
        self._actor = self._mesh = self._png = self._state = self._plane = None
        return True

    def _anchor_plane(self, image, graph):
        if image is None:
            self._resolved_anchor = None
            return None
        if image.anchor[0] != 'face':
            self._resolved_anchor = None
            return image.plane(graph)
        shape = graph.results.get(image.anchor[1]) if graph is not None else None
        if self._resolved_anchor is not None:
            reference, linked_shape, plane = self._resolved_anchor
            if image.face_reference == reference and shape is linked_shape:
                return plane
        plane = image.plane(graph)
        self._resolved_anchor = image.face_reference, shape, plane
        return plane

    def refresh(self, *, render=False):
        image = self._draft if self._edit_session and self._edit_session() and self._draft is not None else self.image
        plotter = self.owner.plotter
        graph = self.owner.action_manager.parametric_graph
        plane = self._anchor_plane(image, graph)
        changed = False
        if image is None:
            changed = self._remove()
        elif plane is None or not image.visible or image.opacity <= 0:
            if self._actor is not None and self._actor.GetVisibility():
                self._actor.SetVisibility(False)
                changed = True
        else:
            state = (plane, image.width_mm, image.height_mm, image.x_mm, image.y_mm, image.opacity,
                     image.rotation_deg, image.flip_horizontal, image.flip_vertical, image.anchor[0])
            if self._actor is None or self._png is not image.png:
                self._remove()
                with Image.open(BytesIO(image.png), formats=('PNG',)) as pixels:
                    texture = pv.numpy_to_texture(np.asarray(pixels.convert('RGBA')))
                texture.interpolate = True
                self._mesh = pv.PolyData(np.zeros((4, 3)), [4, 0, 1, 2, 3])
                self._mesh.active_texture_coordinates = np.array([[0., 0.], [1., 0.], [1., 1.], [0., 1.]])
                self._actor = plotter.add_mesh(self._mesh, texture=texture, name=ACTOR_NAME, lighting=False,
                                               pickable=False, reset_camera=False, render=False)
                self._actor.SetUseBounds(False)
                self._png = image.png
                changed = True
            if self._state != state:
                # A face-attached image goes just outside the supporting
                # solid so the opaque face does not hide it. Plane underlays
                # stay behind their coplanar sketch strokes.
                separation = .00015 if image.anchor[0] == 'face' else -.0001
                self._mesh.points = np.asarray(canvas_corners(image, plane)) + np.asarray(plane.normal) * separation
                uv = np.array([[0., 0.], [1., 0.], [1., 1.], [0., 1.]])
                for index, reflected in enumerate((image.flip_horizontal, image.flip_vertical)):
                    if reflected:
                        uv[:, index] = 1. - uv[:, index]
                self._mesh.active_texture_coordinates = uv
                self._actor.GetProperty().SetOpacity(image.opacity)
                self._state = state
                changed = True
            if not self._actor.GetVisibility():
                self._actor.SetVisibility(True)
                changed = True
            self._plane = plane
        if render and changed:
            plotter.render()
        return changed

    def fit(self):
        if self._actor is None or not self._actor.GetVisibility() or not self._available():
            return
        plane = self._plane
        plotter = self.owner.plotter
        plotter.view_vector(np.array(plane.normal), viewup=np.cross(plane.normal, plane.x_axis),
                            bounds=self._mesh.bounds)
