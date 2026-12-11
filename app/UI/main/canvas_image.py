"""Plane-attached image underlay, photo preview and two-point calibration."""

from dataclasses import replace
from io import BytesIO

import numpy as np
from PIL import Image
import pyvista as pv
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.canvas_image import CanvasImage, MAX_WIDTH_MM, ORIGIN_PLANES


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
    def __init__(self, image, choices, parent=None, *, editing=False):
        super().__init__(parent)
        self.image = image
        self.removed = False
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
        if (index := self.anchor.findData(image.anchor)) < 0:
            self.anchor.addItem('Unavailable reference plane', image.anchor)
            index = self.anchor.count() - 1
        self.anchor.setCurrentIndex(index)
        form.addRow('Placement plane', self.anchor)
        self.width = self.length(image.width_mm)
        form.addRow('Image width', self.width)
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
                self.width.setValue(self.image.calibrated_width(*self.preview.points, self.distance.value()))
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
        return replace(self.image, anchor=tuple(self.anchor.currentData()), width_mm=self.width.value(),
                       x_mm=self.x.value(), y_mm=self.y.value(), opacity=self.opacity.value() * .01,
                       visible=self.visible.isChecked())


class CanvasController:
    def __init__(self, owner):
        self.owner = owner
        self.image = None
        self._actor = self._mesh = self._png = self._state = self._plane = None

    def _choices(self):
        available = [(f'{axis} at origin', ('origin', axis)) for axis in ORIGIN_PLANES]
        graph = self.owner.action_manager.parametric_graph
        if graph is not None:
            for index, feature in enumerate(graph.features, 1):
                if feature.kind in ('datum_plane', 'planar_sketch', 'rectangle_sketch') and feature.id in graph.results:
                    available.append((f'{index}. {feature.name}', ('feature', feature.id)))
        return available

    def _available(self):
        manager = self.owner.action_manager
        return not (manager.interaction_locked or manager.sketch_editing or manager.pending_sketch
                    or manager.selecting_sketch_plane or manager.profile_selection_callback is not None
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
                if len(selected) == 1:
                    kind, identity = selected[0]
                    anchor = ('origin' if kind == 'origin' else 'feature', identity)
                    if anchor in {value for _, value in choices}:
                        image = replace(image, anchor=anchor)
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

    def _edit(self, image, *, editing=False):
        dialog = CanvasDialog(image, self._choices(), self.owner.window, editing=editing)
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            self.restore(dialog.result_image())
            has_meshes = bool(getattr(getattr(self.owner, 'mesh_scene', None), 'meshes', ()))
            if not editing and self.owner.action_manager.current_part is None and not has_meshes:
                self.fit()
            if (documents := getattr(self.owner, 'documents', None)) is not None:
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

    def refresh(self, *, render=False):
        image = self.image
        plotter = self.owner.plotter
        graph = self.owner.action_manager.parametric_graph
        plane = image.plane(graph) if image is not None else None
        changed = False
        if image is None:
            changed = self._remove()
        elif plane is None or not image.visible or image.opacity <= 0:
            if self._actor is not None and self._actor.GetVisibility():
                self._actor.SetVisibility(False)
                changed = True
        else:
            basis = np.array((plane.x_axis, np.cross(plane.normal, plane.x_axis)))
            state = (plane, image.width_mm, image.height_mm, image.x_mm, image.y_mm, image.opacity)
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
                # Keep the quad behind coplanar sketch stroke geometry.
                origin = np.asarray(plane.origin) - np.asarray(plane.normal) * .0001
                x, y, w, h = image.x_mm, image.y_mm, image.width_mm, image.height_mm
                self._mesh.points = origin + np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]]) @ basis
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
