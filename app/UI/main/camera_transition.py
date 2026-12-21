"""Interpolate the CAD camera and rotate it with the navigation trackball."""
from dataclasses import dataclass
import weakref

import numpy as np
from PySide6 import QtCore
from scipy.spatial.transform import Rotation, Slerp
import vtk

from UI.model.view_projection import is_standard_face_view
from UI.model.modeling_orientation import (
    DEFAULT_MODELING_ORIENTATION, from_world, to_world, view_isometric, view_up_for_direction,
)


def _orientation(outward, up):
    outward = np.array(outward, dtype=float, copy=True)
    outward /= np.linalg.norm(outward)
    right = np.cross(up, outward)
    right /= np.linalg.norm(right)
    return Rotation.from_matrix(np.column_stack((right, np.cross(outward, right), outward)))


@dataclass
class _Pose:
    orientation: Rotation
    center: np.ndarray
    distance: float
    scale: float

    @classmethod
    def read(cls, camera):
        return cls(_orientation(-np.asarray(camera.GetDirectionOfProjection()), camera.GetViewUp()),
                   np.asarray(camera.GetFocalPoint()), camera.GetDistance(), camera.GetParallelScale())

    def apply(self, camera):
        _, up, outward = self.orientation.as_matrix().T
        camera.SetFocalPoint(*self.center)
        camera.SetPosition(*(self.center + self.distance * outward))
        camera.SetViewUp(*up)
        camera.SetParallelScale(self.scale)


class CameraTransition(QtCore.QObject):
    def __init__(self, parent, plotter, manager, *, allow_sketch_navigation=None):
        super().__init__(parent)
        self.plotter, self.manager = plotter, manager
        self.allow_sketch_navigation = allow_sketch_navigation
        self.camera = plotter.camera
        self._applying = False
        self.animations_enabled = True
        self.home_pose = None
        self.home_fit = False
        self.animation = QtCore.QVariantAnimation(self)
        self.animation.setDuration(280)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.setEasingCurve(QtCore.QEasingCurve.InOutCubic)
        self.animation.valueChanged.connect(self._advance)

        transition_ref = weakref.ref(self)

        def camera_changed(_camera, _event):
            transition = transition_ref()
            if transition is not None and not transition._applying:
                transition.stop()

        camera = self.camera
        observer = camera.AddObserver('ModifiedEvent', camera_changed)
        self.destroyed.connect(lambda: camera.RemoveObserver(observer))

    def stop(self):
        self.animation.stop()

    def _can_rotate(self):
        if not self.manager.sketch_editing:
            return True
        # The viewport opts in only when the actual drawing tool owns the
        # canvas; callers outside that context retain the original guard.
        return (not getattr(self.manager, 'interaction_locked', False)
                and self.allow_sketch_navigation is not None
                and self.allow_sketch_navigation())

    def orient(self, direction):
        if not self._can_rotate():
            return
        start = _Pose.read(self.camera)
        up = view_up_for_direction(direction, getattr(self.manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION),
                                   getattr(self.manager, 'cube_front', 0))
        target = _Pose(_orientation(direction, up), start.center, start.distance, start.scale)
        self._start(start, target)

    def step_face(self, screen_side):
        """Fold the current view by 90° over the corresponding screen edge."""
        if screen_side not in ('left', 'right', 'up', 'down') or not self._can_rotate():
            return False
        orientation = getattr(self.manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION)
        front = getattr(self.manager, 'cube_front', 0)
        direction = from_world(self.camera.GetDirectionOfProjection(), orientation, front)
        if not is_standard_face_view(direction):
            return False
        start = _Pose.read(self.camera)
        right, _up, outward = start.orientation.as_matrix().T
        local_outward = np.asarray(from_world(outward, orientation, front))
        local_right = np.asarray(from_world(right, orientation, front))
        axes = np.identity(3)
        face = axes[int(np.argmax(np.abs(local_outward)))].copy()
        face *= np.sign(np.dot(face, local_outward))
        # Even with a rolled camera, choose the neighboring face in cube
        # space and preserve the original world-space camera roll.
        sideways = local_right - np.dot(local_right, face) * face
        next_right = axes[int(np.argmax(np.abs(sideways)))].copy()
        next_right *= np.sign(np.dot(next_right, sideways))
        next_up = np.cross(face, next_right)
        neighbor = {'left': -next_right, 'right': next_right, 'up': next_up, 'down': -next_up}[screen_side]
        next_face = np.asarray(to_world(neighbor, orientation, front))
        axis = np.cross(outward, next_face)
        length = np.linalg.norm(axis)
        angle = np.arctan2(length, np.dot(outward, next_face))
        target = _Pose(Rotation.from_rotvec(axis * angle / length) * start.orientation,
                       start.center, start.distance, start.scale)
        self._start(start, target)
        return True

    def roll(self, direction):
        if not self._can_rotate():
            return
        start = _Pose.read(self.camera)
        rotation = Rotation.from_euler('z', -90 * direction, degrees=True)
        target = _Pose(start.orientation * rotation, start.center, start.distance, start.scale)
        self._start(start, target)

    def home(self):
        if not self._can_rotate():
            return
        if self.home_pose is not None:
            pose = self._fit_home_pose() if self.home_fit else self.home_pose
            self.restore(pose, animated=True)
            return
        self.stop()
        start = _Pose.read(self.camera)
        saved = vtk.vtkCamera()
        saved.DeepCopy(self.camera)
        camera_set = self.plotter.renderer.camera_set
        self._applying = True
        try:
            view_isometric(self.plotter, getattr(self.manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION),
                           front=getattr(self.manager, 'cube_front', 0), render=False)
            target = _Pose.read(self.camera)
        finally:
            self.camera.DeepCopy(saved)
            self.plotter.renderer.camera_set = camera_set
            self._applying = False
        self._start(start, target)

    def _fit_home_pose(self):
        """Fit visible props without rendering or changing the starting pose."""
        self.stop()
        renderer = self.plotter.renderer
        bounds = renderer.ComputeVisiblePropBounds()
        if not all(np.isfinite(bounds)) or any(bounds[i] > bounds[i + 1] for i in (0, 2, 4)):
            return self.home_pose
        camera = self.camera
        before = vtk.vtkCamera()
        before.DeepCopy(camera)
        self._applying = True
        try:
            home = self.home_pose
            camera.SetPosition(*home['position'])
            camera.SetFocalPoint(*home['focal'])
            camera.SetViewUp(*home['up'])
            camera.SetParallelProjection(home['parallel'])
            camera.SetParallelScale(home['scale'])
            camera.SetViewAngle(home['angle'])
            renderer.ResetCamera(*bounds)
            return self.snapshot()
        finally:
            camera.DeepCopy(before)
            self._applying = False

    def _start(self, start, target):
        self.stop()
        # During sketching, use a single camera update, never a camera
        # animation that could move the drawing plane under the next click.
        if self.manager.sketch_editing or not self.animations_enabled:
            self._apply(target)
            return
        self.start_pose, self.target_pose = start, target
        self.interpolate = Slerp([0., 1.], Rotation.concatenate((start.orientation, target.orientation)))
        self.animation.start()

    def snapshot(self):
        camera = self.camera
        return {'position': list(camera.GetPosition()), 'focal': list(camera.GetFocalPoint()),
                'up': list(camera.GetViewUp()), 'parallel': bool(camera.GetParallelProjection()),
                'scale': camera.GetParallelScale(), 'angle': camera.GetViewAngle()}

    def restore(self, record, *, animated=False):
        if animated and not self._can_rotate():
            return
        self.stop()
        start = _Pose.read(self.camera)
        position, focal, up = (np.array(record[key], dtype=float) for key in ('position', 'focal', 'up'))
        delta = position - focal
        target = _Pose(_orientation(delta, up), focal, np.linalg.norm(delta), record['scale'])
        if not (animated and self.manager.sketch_editing):
            self.camera.SetParallelProjection(record['parallel'])
            self.camera.SetViewAngle(record['angle'])
        if animated:
            self._start(start, target)
        else:
            self._apply(target)

    def _advance(self, amount):
        if self.manager.sketch_editing:
            self.stop()
            return
        start, target = self.start_pose, self.target_pose
        pose = _Pose(self.interpolate(amount), start.center + amount * (target.center - start.center),
                     start.distance + amount * (target.distance - start.distance),
                     start.scale + amount * (target.scale - start.scale))
        self._apply(pose)

    def drag(self, before, after):
        if not self._can_rotate():
            return
        self.stop()
        axis = np.cross(before, after)
        length = np.linalg.norm(axis)
        if length < 1e-10:
            return
        angle = np.arctan2(length, np.dot(before, after))
        pose = _Pose.read(self.camera)
        pose.orientation *= Rotation.from_rotvec(-axis * angle / length)
        self._apply(pose)

    def _apply(self, pose):
        self._applying = True
        try:
            pose.apply(self.camera)
            # PyVista treats an unset camera as fresh and can replace an
            # explicit restored pose the next time plotter.camera is read.
            self.plotter.renderer.camera_set = True
            self.manager.refresh_camera_clipping()
            self.plotter.render()
        finally:
            self._applying = False
