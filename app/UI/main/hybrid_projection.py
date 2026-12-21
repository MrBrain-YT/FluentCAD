"""Use an orthographic camera for standard faces, perspective when orbiting."""
import weakref

from PySide6 import QtCore
from shiboken6 import isValid

from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, from_world
from UI.model.view_projection import is_standard_face_view, project_camera


class HybridProjection(QtCore.QObject):
    def __init__(self, owner, transition, changed, allowed):
        super().__init__(owner.window)
        self.camera = transition.camera
        self.transition = transition
        self.renderer = owner.plotter.renderer
        self.changed = changed
        self.allowed = allowed
        self.enabled = False
        self.applying = False
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        ref = weakref.ref(self)

        def changed_camera(*_):
            if (controller := ref()) is not None and isValid(controller):
                controller.queue()

        camera = self.camera
        observer = camera.AddObserver('ModifiedEvent', changed_camera)
        self.destroyed.connect(lambda: camera.RemoveObserver(observer))
        transition.animation.finished.connect(self.queue)

    def set_enabled(self, enabled, *, update=True):
        self.enabled = bool(enabled)
        if not self.enabled:
            self.timer.stop()
        elif update:
            self.refresh()

    def queue(self):
        if self.enabled and not self.applying and not self.timer.isActive():
            # A CAD navigation gesture commonly sets position, focal point
            # and up independently. Wait until all three form one pose.
            self.timer.start(0)

    def refresh(self):
        transition = self.transition
        camera = self.camera
        if (not self.enabled or self.applying or not self.allowed()
                or transition.animation.state() != QtCore.QAbstractAnimation.Stopped):
            return False
        # The slightly wider exit band avoids flickering while unaligned
        # input touches the edge of a mathematically exact face orientation.
        current = bool(camera.GetParallelProjection())
        orientation = getattr(transition.manager, 'modeling_orientation', DEFAULT_MODELING_ORIENTATION)
        front = getattr(transition.manager, 'cube_front', 0)
        direction = from_world(camera.GetDirectionOfProjection(), orientation, front)
        use_parallel = is_standard_face_view(direction, tolerance=.24 if current else .12)
        if current == use_parallel:
            return False
        width, height = self.renderer.GetSize()
        try:
            after = project_camera(transition.snapshot(), use_parallel, aspect=max(width, 1) / max(height, 1),
                                   horizontal_angle=bool(camera.GetUseHorizontalViewAngle()))
        except ValueError:
            return False
        self.applying = True
        try:
            # Projection changes never need to stop or reconstruct an
            # orientation animation. The pose has already landed; keep its
            # focal point and up vector, changing only scale or distance.
            camera.SetParallelScale(after['scale'])
            camera.SetPosition(*after['position'])
            camera.SetParallelProjection(after['parallel'])
            transition.manager.refresh_camera_clipping()
            self.changed()
            transition.plotter.render()
        finally:
            self.applying = False
        return True
