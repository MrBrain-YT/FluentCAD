"""Screen-pickable drawing axes and planes for the inline 3D sketch tool."""
from dataclasses import dataclass
import math

import numpy as np
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper


PLANE_AXES = {'XY': (0, 1, 2), 'XZ': (0, 2, 1), 'YZ': (1, 2, 0)}
_AXES = 'XYZ'
_AXIS_COLORS = ('#d46460', '#53ac74', '#627ee4')
_PLANE_COLORS = {'XY': '#627ee4', 'XZ': '#53ac74', 'YZ': '#d46460'}
_SELECTED = '#e6ab57'
_HOVER = '#fbe8b6'
_HANDLE_SIZE = 67.
_AXIS_HIT_RADIUS = 9.
_MIN_VISIBLE_AXIS = 23.
_MIN_VISIBLE_PLANE = 95.


@dataclass(frozen=True)
class SpatialHandle:
    kind: str
    value: str | int


def manipulator_vertices(origin, axes, size):
    """Use one world-space geometry definition for display and picking."""
    anchor = np.asarray(origin, dtype=float)
    axes = np.asarray(axes, dtype=float)
    if (anchor.shape != (3,) or axes.shape != (3, 3) or not np.isfinite(anchor).all()
            or not np.isfinite(axes).all() or not math.isfinite(size) or size <= 0):
        raise ValueError('The 3D sketch manipulator frame is unavailable.')
    vectors = size * axes
    axes_geometry = {SpatialHandle('axis', i): np.stack((anchor, anchor + vector))
                     for i, vector in enumerate(vectors)}
    planes_geometry = {SpatialHandle('plane', name): np.asarray(
        [anchor + u * vectors[i] + v * vectors[j] for u, v in
         ((.25, .25), (.53, .25), (.53, .53), (.25, .53))])
        for name, (i, j, _) in PLANE_AXES.items()}
    return {**axes_geometry, **planes_geometry}


def _cross(a, b):
    return float(a[0] * b[1] - a[1] * b[0])


def _polygon_area(polygon):
    return abs(sum(_cross(a, b) for a, b in zip(polygon, np.roll(polygon, -1, axis=0), strict=True))) / 2.


def _pick_depth(pointer, polygon):
    # Display depth is affine over each rasterized triangle. The patch can
    # lean across another one, so comparing their center depths is wrong.
    origin = polygon[0]
    for index in range(1, len(polygon) - 1):
        a, b = polygon[index:index + 2] - origin
        denominator = _cross(a, b)
        if abs(denominator) < 1e-10:
            continue
        ray = pointer - origin[:2]
        u = _cross(ray, b) / denominator
        v = _cross(a, ray) / denominator
        if u >= -1e-8 and v >= -1e-8 and u + v <= 1. + 1e-8:
            return float(origin[2] + u * a[2] + v * b[2])
    return None


def _visible_projection(vertices, project):
    projected = [project(vertex) for vertex in vertices]
    if any(point is None for point in projected):
        return None
    data = np.asarray(projected, dtype=float)
    if (data.shape != (len(vertices), 3) or not np.isfinite(data).all()
            or np.any(data[:, 2] < 0.) or np.any(data[:, 2] > 1.)):
        return None
    return data


def _rank_spatial_snap(screen, candidates, *, ratio):
    if not math.isfinite(ratio) or ratio <= 0.:
        return None
    valid = np.isfinite(screen).all(axis=1) & (screen[:,2] >= 0.) & (screen[:,2] <= 1.)
    if not valid[0]:
        return None
    distances = np.linalg.norm(screen[1:,:2]-screen[0,:2],axis=1)
    eligible = np.flatnonzero(valid[1:] & (distances <= 11.*ratio))
    if not len(eligible):
        return None
    nearest = int(eligible[np.argmin(distances[eligible])])
    tied = eligible[distances[eligible]-distances[nearest] <= .75*ratio]
    if np.any(np.linalg.norm(candidates[tied]-candidates[nearest],axis=1) > 1.e-6):
        return None
    return nearest


def pick_spatial_handle(vertices, pointer, project, *, ratio=1., allow_axes=True):
    """Select an endpoint disc or a visibly projected convex plane patch.

    Invisible, clipped and nearly edge-on handles cannot consume a drawing
    click. At overlaps prefer endpoint hits, then the frontmost plane patch.
    """
    pointer = np.asarray(pointer, dtype=float)
    if pointer.shape != (2,) or not np.isfinite(pointer).all() or not math.isfinite(ratio) or ratio <= 0:
        return None
    candidates = []
    for handle, path in vertices.items():
        if handle.kind == 'axis' and not allow_axes:
            continue
        screen = _visible_projection(path, project)
        if screen is None:
            continue
        positions = screen[:, :2]
        if handle.kind == 'axis':
            start, end = positions
            if np.linalg.norm(end - start) < _MIN_VISIBLE_AXIS * ratio:
                continue
            distance = float(np.linalg.norm(pointer - end))
            if distance <= _AXIS_HIT_RADIUS * ratio:
                candidates.append((0, distance, float(screen[-1, 2]), handle))
        elif _polygon_area(positions) >= _MIN_VISIBLE_PLANE * ratio**2:
            depth = _pick_depth(pointer, screen)
            if depth is not None:
                distance = float(np.linalg.norm(pointer - positions.mean(axis=0)))
                candidates.append((1, depth, distance, handle))
    return min(candidates, key=lambda row: row[:3])[-1] if candidates else None


def _projected_plane_area(name, vertices, project):
    path = vertices.get(SpatialHandle('plane', name))
    if path is None:
        return 0.
    projected = _visible_projection(path, project)
    return 0. if projected is None else _polygon_area(projected[:, :2])


def drawing_plane_for_axis(axis, current, vertices, project, *, ratio=1.):
    """Keep the current well-exposed workplane, or choose the strongest one."""
    areas = {name: _projected_plane_area(name, vertices, project)
             for name, indices in PLANE_AXES.items() if axis in indices[:2]}
    minimum = _MIN_VISIBLE_PLANE * ratio**2
    if areas.get(current, 0.) >= minimum:
        return current
    best = max(areas, key=areas.get, default=None)
    return best if best is not None and areas[best] >= minimum else None


class SpatialSketchManipulator:
    """A stable VTK overlay whose picks never use the CAD model picker."""
    def __init__(self, plotter, *, overlay_renderer=None):
        self.plotter = plotter
        self.renderer = plotter.renderer
        self.overlay = self.renderer if overlay_renderer is None else overlay_renderer
        self.actors = {}
        self.vertices = {}
        self.anchor = self.axes = None
        self.plane = self.locked = self.hovered = None
        self.axes_interactive = True
        self.snap_marker = None
        self.stamp = None
        self.observer = self.renderer.AddObserver('StartEvent', self._before_render)

    @property
    def ratio(self):
        return max(1., float(getattr(self.plotter, 'devicePixelRatioF', lambda: 1.)()))

    def project(self, world):
        self.renderer.SetWorldPoint(*world, 1.)
        self.renderer.WorldToDisplay()
        return self.renderer.GetDisplayPoint()

    def _world_size(self):
        camera = self.renderer.GetActiveCamera()
        height = self.renderer.GetSize()[1]
        if height <= 0:
            return None
        if camera.GetParallelProjection():
            vertical_span = 2. * camera.GetParallelScale()
        else:
            depth = float(np.dot(np.asarray(self.anchor) - camera.GetPosition(), camera.GetDirectionOfProjection()))
            if depth <= 1e-8:
                return None
            vertical_span = 2. * depth * math.tan(math.radians(camera.GetViewAngle() / 2.))
            if camera.GetUseHorizontalViewAngle():
                vertical_span *= height / max(1, self.renderer.GetSize()[0])
        size = vertical_span * _HANDLE_SIZE * self.ratio / height
        return float(size) if math.isfinite(size) and size > 1e-9 else None

    def _before_render(self, *_):
        if self.anchor is not None:
            self._sync_geometry()

    def configure(self, anchor, axes, plane, locked, *, axes_interactive=True):
        self.anchor = np.asarray(anchor, dtype=float).copy()
        self.axes = np.asarray(axes, dtype=float).copy()
        self.plane, self.locked = plane, locked
        self.axes_interactive = bool(axes_interactive)
        self._sync_geometry()
        self._style()

    def _sync_geometry(self):
        if self.anchor is None:
            return
        if self.overlay is not self.renderer:
            self.overlay.SetActiveCamera(self.renderer.GetActiveCamera())
            self.overlay.SetViewport(self.renderer.GetViewport())
        size = self._world_size()
        if size is None:
            self.vertices = {}
            self.stamp = None
            for _, actor in self.actors.values():
                actor.VisibilityOff()
            return
        stamp = tuple(self.anchor), tuple(self.axes.flat), size
        if stamp == self.stamp:
            return
        self.stamp = stamp
        self.vertices = manipulator_vertices(self.anchor, self.axes, size)
        for key, path in self.vertices.items():
            if key in self.actors:
                mesh, actor = self.actors[key]
                mesh.points = path
                actor.VisibilityOn()
                continue
            if key.kind == 'axis':
                mesh = pv.lines_from_points(path)
            else:
                mesh = pv.PolyData(path, faces=np.asarray([4, 0, 1, 2, 3], dtype=np.int64))
            mapper = vtkPolyDataMapper()
            mapper.SetInputData(mesh)
            mapper.ScalarVisibilityOff()
            actor = vtkActor()
            actor.SetMapper(mapper)
            actor.GetProperty().LightingOff()
            actor.PickableOff()
            actor.UseBoundsOff()
            self.overlay.AddActor(actor)
            self.actors[key] = mesh, actor
        self._style()

    def _style(self):
        plane_axes = PLANE_AXES.get(self.plane, ())[:2]
        for key, (mesh, actor) in self.actors.items():
            prop = actor.GetProperty()
            hover = key == self.hovered
            if key.kind == 'axis':
                chosen = key.value == self.locked
                color = _HOVER if hover else _AXIS_COLORS[key.value]
                prop.SetLineWidth(4. if hover or chosen else 3. if key.value in plane_axes else 2.)
                prop.SetOpacity(1. if key.value in plane_axes or hover else .72)
                prop.SetPointSize((12. if hover or chosen else 9.) * self.ratio)
                prop.SetRenderPointsAsSpheres(True)
                if self.axes_interactive != bool(mesh.n_verts):
                    mesh.verts = np.asarray([1, 1] if self.axes_interactive else [], dtype=np.int64)
            else:
                chosen = key.value == self.plane
                color = _HOVER if hover else _SELECTED if chosen else _PLANE_COLORS[key.value]
                prop.SetOpacity(.9 if hover else .62 if chosen else .43)
                prop.EdgeVisibilityOn()
                prop.SetEdgeColor(*pv.Color(color).float_rgb)
            prop.SetColor(*pv.Color(color).float_rgb)

    def set_hover(self, handle):
        if handle == self.hovered:
            return False
        self.hovered = handle
        self._style()
        return True

    def hit(self, cursor, *, allow_axes=True):
        self._sync_geometry()
        return pick_spatial_handle(self.vertices, cursor, self.project, ratio=self.ratio, allow_axes=allow_axes)

    def mark_snap(self, point=None):
        if point is None:
            if self.snap_marker is not None:
                self.snap_marker[1].VisibilityOff()
            return
        if self.snap_marker is None:
            mesh = pv.PolyData(np.asarray([point],dtype=float))
            mapper = vtkPolyDataMapper()
            mapper.SetInputData(mesh)
            mapper.ScalarVisibilityOff()
            actor = vtkActor()
            actor.SetMapper(mapper)
            actor.PickableOff()
            actor.UseBoundsOff()
            actor.GetProperty().LightingOff()
            actor.GetProperty().SetRenderPointsAsSpheres(True)
            actor.GetProperty().SetColor(*pv.Color('#ffd166').float_rgb)
            self.overlay.AddActor(actor)
            self.snap_marker = mesh,actor
        mesh,actor = self.snap_marker
        mesh.points = np.asarray([point],dtype=float)
        actor.GetProperty().SetPointSize(12.*self.ratio)
        actor.VisibilityOn()

    def snap(self, pointer, candidates):
        # Transform all points in one batch; mouse movement must stay cheap
        # even when the active sketch has many thousands of spatial points.
        candidates = np.asarray(candidates,dtype=float).reshape(-1,3)
        points = np.vstack((pointer,candidates))
        renderer = self.renderer
        width,height = renderer.GetSize()
        if min(width,height) <= 0:
            return None
        camera = renderer.GetActiveCamera()
        projection = camera.GetCompositeProjectionTransformMatrix(renderer.GetTiledAspectRatio(),0.,1.)
        matrix = np.array([[projection.GetElement(i,j) for j in range(4)] for i in range(4)])
        clip = points@matrix[:,:3].T+matrix[:,3]
        screen = np.full((len(points),3),np.nan)
        valid = np.isfinite(clip).all(axis=1) & (clip[:,3] > 1.e-10)
        screen[valid] = clip[valid,:3]/clip[valid,3,None]
        size = np.asarray([width,height])
        origin = np.asarray(renderer.GetOrigin())
        screen[:,:2] = (screen[:,:2]+1.)*size*.5+origin
        inside = ((screen[:,:2] >= origin) & (screen[:,:2] < origin+size)).all(axis=1)
        # The constrained pointer can be just outside the viewport while
        # the mouse itself still lies inside it. Only visible points snap.
        screen[1:][~inside[1:]] = np.nan
        return _rank_spatial_snap(screen,candidates,ratio=self.ratio)

    def plane_visible(self, plane):
        self._sync_geometry()
        return _projected_plane_area(plane, self.vertices, self.project) >= _MIN_VISIBLE_PLANE * self.ratio**2

    def axis_plane(self, axis):
        return drawing_plane_for_axis(axis, self.plane, self.vertices, self.project, ratio=self.ratio)

    def close(self):
        self.renderer.RemoveObserver(self.observer)
        for _, actor in self.actors.values():
            self.overlay.RemoveActor(actor)
        self.actors.clear()
        if self.snap_marker is not None:
            self.overlay.RemoveActor(self.snap_marker[1])
            self.snap_marker = None
        self.vertices.clear()
        self.anchor = self.axes = self.stamp = None


def handle_hint(handle):
    if handle.kind == 'axis':
        return 'Click to toggle the axis lock.', _AXES[handle.value]
    return 'Click to set the 3D drawing plane.', handle.value
