"""Two-point calibration picked directly on a reference image in the CAD viewport."""
from math import dist

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.canvas_image import MAX_WIDTH_MM, calibrated_canvas, canvas_pixel_at, canvas_world_position


class CanvasCalibration(QtWidgets.QDialog):
    def __init__(self, controller):
        owner = controller.owner
        super().__init__(owner.window)
        self.controller = controller
        self.manager = owner.action_manager
        self.plotter = owner.plotter
        self.image = controller.image
        self.graph = self.manager.parametric_graph
        self.plane = self.image.plane(self.graph)
        self.points = []
        self.actors = []
        self.candidate = None
        self.setWindowTitle('Calibrate Canvas')
        self.setWindowFlag(QtCore.Qt.Tool, True)
        self.setModal(False)
        layout = QtWidgets.QVBoxLayout(self)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        form = QtWidgets.QFormLayout()
        self.distance = ExpressionSpinBox()
        self.distance.setRange(.0001, MAX_WIDTH_MM)
        self.distance.setDecimals(6)
        self.distance.set_length_unit(self.manager.document_units)
        self.distance.setValue(1.)
        self.distance.setKeyboardTracking(False)
        self.distance.valueChanged.connect(self.refresh)
        form.addRow('Known distance', self.distance)
        layout.addLayout(form)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.apply_button = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.apply_button.setText('Apply Calibration')
        reset = buttons.addButton('Pick Again', QtWidgets.QDialogButtonBox.ResetRole)
        reset.clicked.connect(self.reset_points)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(self._finish)
        self.refresh()

    def begin(self):
        manager = self.manager
        if self.plane is None or manager.interaction_locked or manager.operation_scene_click is not None:
            raise ValueError('Finish the active operation before calibrating the image.')
        manager.clear_scene_hover()
        manager.interaction_locked = True
        manager.operation_scene_click = self.pick
        if isinstance(self.plotter, QtCore.QObject):
            self.plotter.installEventFilter(self)
        self.show()
        if hasattr(self.plotter, 'setFocus'):
            self.plotter.setFocus()

    def eventFilter(self, watched, event):
        if watched is self.plotter and event.type() == QtCore.QEvent.KeyPress and event.key() == QtCore.Qt.Key_Escape:
            self.reject()
            return True
        return False

    def _current(self):
        return (self.controller.image is self.image and self.manager.parametric_graph is self.graph
                and self.controller.owner.plotter is self.plotter)

    def pick(self):
        if not self._current():
            self.message.setText('The reference image or model changed. Reopen calibration.')
            return False
        try:
            world = self.manager._screen_to_drawing_plane(self.plane.origin, self.plane.normal)
            pixel = canvas_pixel_at(self.image, self.plane, world)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return False
        if len(self.points) == 2:
            self.points.clear()
        if self.points and dist(self.points[0], pixel) < 1.:
            self.message.setText('Pick two distinct calibration points.')
            return False
        self.points.append(pixel)
        self.refresh()
        return True

    def reset_points(self):
        self.points.clear()
        self.refresh()

    def _clear(self):
        while self.actors:
            self.plotter.remove_actor(self.actors.pop(), render=False)

    def _mesh(self, mesh, **options):
        actor = self.plotter.add_mesh(mesh, pickable=False, reset_camera=False, render=False, **options)
        actor.SetUseBounds(False)
        self.actors.append(actor)

    def refresh(self):
        self._clear()
        self.candidate = None
        if not self._current():
            self.apply_button.setEnabled(False)
            return
        vertices = [canvas_world_position(self.image, self.plane, pixel) for pixel in self.points]
        if vertices:
            self._mesh(pv.PolyData(np.asarray(vertices)), color='#e8a43d', point_size=14.)
        if len(vertices) != 2:
            self.message.setText('Click the first point on the image.' if not vertices else
                                 'Click the second point on the image.')
        else:
            self._mesh(pv.Line(*vertices), color='#e8a43d', line_width=3.)
            try:
                image = calibrated_canvas(self.image, *self.points, self.distance.value())
                w, h = image.pixel_size
                pixels = ((0., 0.), (w, 0.), (w, h), (0., h), (0., 0.))
                wire = pv.lines_from_points(np.asarray([canvas_world_position(image, self.plane, point)
                                                       for point in pixels]))
                self._mesh(wire, color='#48cdbb', line_width=2.)
                self.candidate = image
            except ValueError as exc:
                self.message.setText(str(exc))
            else:
                self.message.setText('The teal frame previews the new image size. The first point stays fixed.')
        self.apply_button.setEnabled(self.candidate is not None)
        self.plotter.render()

    def accept(self):
        if not self.distance.hasAcceptableInput():
            self.message.setText('Enter a valid known distance.')
            return
        self.distance.interpretText()
        self.refresh()
        if self.candidate is not None and self._current():
            super().accept()

    def _finish(self, result):
        self._clear()
        if self.manager.operation_scene_click == self.pick:
            self.manager.operation_scene_click = None
            self.manager.interaction_locked = False
        if isinstance(self.plotter, QtCore.QObject):
            self.plotter.removeEventFilter(self)
        if self.controller.calibration is self:
            self.controller.calibration = None
        if result == QtWidgets.QDialog.Accepted and self.candidate is not None and self._current():
            self.controller.restore(self.candidate, render=False)
            if (documents := getattr(self.controller.owner, 'documents', None)) is not None:
                documents.refresh()
            self.controller.owner.report_status('Canvas calibrated. The first reference point stayed fixed.')
        self.plotter.render()
        self.deleteLater()
