"""Screen-pickable drawing axes and planes for the inline 3D sketch tool."""
from dataclasses import dataclass
import math

import numpy as np
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

from UI.main.spatial_axis_captions import SpatialAxisCaptions, SpatialPlaneCaption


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


def _in_viewport(point, viewport):
    if viewport is None:
        return True
    lower_x, lower_y, upper_x, upper_y = viewport
    x, y = point[:2]
    return lower_x <= x < upper_x and lower_y <= y < upper_y


def _clip_convex_polygon(polygon, signed_distance):
    """Clip an ordered convex polygon to one affine half-space."""
    if len(polygon) == 0:
        return polygon
    distances = signed_distance(polygon)
    clipped = []
    previous, previous_distance = polygon[-1], distances[-1]
    for current, distance in zip(polygon, distances, strict=True):
        if (previous_distance >= 0.) != (distance >= 0.):
            fraction = previous_distance / (previous_distance - distance)
            clipped.append(previous + fraction * (current - previous))
        if distance >= 0.:
            clipped.append(current)
        previous, previous_distance = current, distance
    return np.asarray(clipped, dtype=float).reshape(-1, polygon.shape[1])


def _clip_screen_polygon(polygon, viewport):
    """Clip rasterized patch to renderer pixel bounds; carry depths affinely."""
    clipped = np.asarray(polygon, dtype=float)
    if viewport is not None:
        left, bottom, right, top = viewport
        for axis, border, sign in ((0, left, 1.), (1, bottom, 1.), (0, right, -1.), (1, top, -1.)):
            clipped = _clip_convex_polygon(clipped, lambda points: (points[:, axis] - border) * sign)
    return clipped


def _eye_depth(points, camera_position, forward, interval):
    position = np.asarray(camera_position, dtype=float)
    direction = np.asarray(forward, dtype=float)
    near, far = interval
    if not (np.isfinite(points).all() and np.isfinite(position).all() and np.isfinite(direction).all()
            and 0. < near < far < np.inf and abs(float(np.dot(direction, direction)) - 1.) <= 1.e-6):
        return None
    return (points - position) @ direction


def _clip_world_plane_depth(polygon, camera_position, forward, interval):
    points = np.asarray(polygon, dtype=float).reshape(-1, 3)
    depths = _eye_depth(points, camera_position, forward, interval)
    if depths is None:
        return np.empty((0, 3))
    # Eye-depth is affine in world space even for a perspective camera.
    # Clip before projecting so an edge that crosses the eye cannot reflect.
    vertices = np.column_stack((points, depths))
    near, far = interval
    for boundary, sign in ((near, 1.), (far, -1.)):
        vertices = _clip_convex_polygon(vertices, lambda rows: (rows[:, 3] - boundary) * sign)
    return vertices[:, :3]


def _clip_world_axis_start(segment, camera_position, forward, interval):
    points = np.asarray(segment, dtype=float)
    if points.shape != (2, 3):
        return None
    depths = _eye_depth(points, camera_position, forward, interval)
    if depths is None:
        return None
    start, tip = points
    depth_start, depth_tip = depths
    near, far = interval
    if not near <= depth_tip <= far:
        return None
    if depth_start < near or depth_start > far:
        boundary = near if depth_start < near else far
        fraction = (boundary - depth_start) / (depth_tip - depth_start)
        start = start + fraction * (tip - start)
    return np.stack((start, tip))


def _visible_screen_shaft_length(start, tip, viewport):
    if viewport is None:
        return float(np.linalg.norm(tip - start))
    lower = np.asarray(viewport[:2], dtype=float)
    upper = np.asarray(viewport[2:], dtype=float)
    if not ((tip >= lower) & (tip < upper)).all():
        return 0.
    fractions = [0.]
    for origin, target, lo, hi in zip(start, tip, lower, upper, strict=True):
        if origin < lo:
            fractions.append((lo - origin) / (target - origin))
        elif origin > hi:
            fractions.append((hi - origin) / (target - origin))
    return float((1. - max(fractions)) * np.linalg.norm(tip - start))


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


def _visible_projection(vertices, project, *, tolerance=0.):
    projected = [project(vertex) for vertex in vertices]
    if any(point is None for point in projected):
        return None
    data = np.asarray(projected, dtype=float)
    if (data.shape != (len(vertices), 3) or not np.isfinite(data).all()
            or np.any(data[:, 2] < -tolerance) or np.any(data[:, 2] > 1. + tolerance)):
        return None
    if tolerance:
        data[:, 2] = np.clip(data[:, 2], 0., 1.)
    return data


def _visible_axis_projection(path, project, clip_axis):
    if clip_axis is None:
        return _visible_projection(path, project)
    clipped = clip_axis(path)
    if clipped is None:
        return None
    return _visible_projection(clipped, project, tolerance=1.e-10)


def _pickable_axis_screen(path, project, clip_axis, viewport, ratio):
    screen = _visible_axis_projection(path, project, clip_axis)
    if screen is None or _visible_screen_shaft_length(*screen[:, :2], viewport) < _MIN_VISIBLE_AXIS * ratio:
        return None
    return screen


def _visible_plane_projection(path, project, clip_depth):
    if clip_depth is None:
        return _visible_projection(path, project)
    clipped = clip_depth(path)
    if len(clipped) < 3:
        return None
    # Round-off is tolerated only for vertices already clipped by eye-depth.
    return _visible_projection(clipped, project, tolerance=1.e-10)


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


def pick_spatial_handle(vertices, pointer, project, *, ratio=1., allow_axes=True, viewport=None,
                        clip_depth=None, clip_axis=None):
    """Select an endpoint disc or a visibly projected convex plane patch.

    Invisible, clipped and nearly edge-on handles cannot consume a drawing
    click. At overlaps prefer endpoint hits, then the frontmost plane patch.
    """
    pointer = np.asarray(pointer, dtype=float)
    if pointer.shape != (2,) or not np.isfinite(pointer).all() or not math.isfinite(ratio) or ratio <= 0:
        return None
    if not _in_viewport(pointer, viewport):
        return None
    candidates = []
    for handle, path in vertices.items():
        if handle.kind == 'axis' and not allow_axes:
            continue
        screen = (_pickable_axis_screen(path, project, clip_axis, viewport, ratio) if handle.kind == 'axis' else
                  _visible_plane_projection(path, project, clip_depth))
        if screen is None:
            continue
        positions = screen[:, :2]
        if handle.kind == 'axis':
            end = positions[-1]
            distance = float(np.linalg.norm(pointer - end))
            if distance <= _AXIS_HIT_RADIUS * ratio:
                candidates.append((0, distance, float(screen[-1, 2]), handle))
        elif _polygon_area(_clip_screen_polygon(screen, viewport)[:, :2]) >= _MIN_VISIBLE_PLANE * ratio**2:
            depth = _pick_depth(pointer, screen)
            if depth is not None:
                distance = float(np.linalg.norm(pointer - positions.mean(axis=0)))
                candidates.append((1, depth, distance, handle))
    return min(candidates, key=lambda row: row[:3])[-1] if candidates else None


def _projected_plane_area(name, vertices, project, viewport=None, clip_depth=None):
    path = vertices.get(SpatialHandle('plane', name))
    if path is None:
        return 0.
    projected = _visible_plane_projection(path, project, clip_depth)
    return 0. if projected is None else _polygon_area(_clip_screen_polygon(projected, viewport)[:, :2])


def drawing_plane_for_axis(axis, current, vertices, project, *, ratio=1., viewport=None, clip_depth=None):
    """Keep the current well-exposed workplane, or choose the strongest one."""
    areas = {name: _projected_plane_area(name, vertices, project, viewport, clip_depth)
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
        self.axis_captions = SpatialAxisCaptions(self.overlay)
        self.plane_caption = SpatialPlaneCaption(self.overlay)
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
            self._sync_captions()

    def configure(self, anchor, axes, plane, locked, *, axes_interactive=True):
        self.anchor = np.asarray(anchor, dtype=float).copy()
        self.axes = np.asarray(axes, dtype=float).copy()
        self.plane, self.locked = plane, locked
        self.axes_interactive = bool(axes_interactive)
        self._sync_geometry()
        self._style()
        self._sync_captions()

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

    def _sync_captions(self):
        eligible = []
        bounds, ratio = self._viewport_bounds(), self.ratio
        colors = [pv.Color(value).float_rgb for value in _AXIS_COLORS]
        if self.axes_interactive:
            for axis in range(3):
                handle = SpatialHandle('axis', axis)
                path = self.vertices.get(handle)
                if path is None:
                    continue
                screen = _pickable_axis_screen(path, self.project, self._clip_axis_depth, bounds, ratio)
                if screen is None:
                    continue
                hover = handle == self.hovered
                locked = axis == self.locked
                colors[axis] = pv.Color(_HOVER if hover else _SELECTED if locked else _AXIS_COLORS[axis]).float_rgb
                eligible.append((axis, screen[0, :2], screen[1, :2], 2 if locked else int(hover)))
        self.axis_captions.sync(eligible, bounds, colors, ratio)
        hovered = self.hovered is not None and self.hovered.kind == 'plane'
        name = self.hovered.value if hovered else self.plane
        path = self.vertices.get(SpatialHandle('plane', name))
        screen = None if path is None else _visible_plane_projection(path, self.project, self._clip_plane_depth)
        if screen is None:
            self.plane_caption.hide()
            return
        polygon = _clip_screen_polygon(screen, bounds)[:, :2]
        if _polygon_area(polygon) < _MIN_VISIBLE_PLANE * ratio**2:
            self.plane_caption.hide()
            return
        blockers = self.axis_captions.occupied_bounds(ratio)
        radius = (_AXIS_HIT_RADIUS + 2.) * ratio
        blockers.extend((tip - radius, tip + radius) for _, _, tip, _ in eligible)
        color = pv.Color('#fff3cf' if hovered else '#f7e0b5').float_rgb
        self.plane_caption.sync(name, polygon, blockers, ratio, color)

    def set_hover(self, handle):
        if handle == self.hovered:
            return False
        self.hovered = handle
        self._style()
        self._sync_captions()
        return True

    def _viewport_bounds(self):
        x, y = self.renderer.GetOrigin()
        width, height = self.renderer.GetSize()
        return x, y, x + width, y + height

    def _clip_plane_depth(self, path):
        camera = self.renderer.GetActiveCamera()
        return _clip_world_plane_depth(path, camera.GetPosition(), camera.GetDirectionOfProjection(),
                                       camera.GetClippingRange())

    def _clip_axis_depth(self, path):
        camera = self.renderer.GetActiveCamera()
        return _clip_world_axis_start(path, camera.GetPosition(), camera.GetDirectionOfProjection(),
                                      camera.GetClippingRange())

    def hit(self, cursor, *, allow_axes=True):
        self._sync_geometry()
        return pick_spatial_handle(self.vertices, cursor, self.project, ratio=self.ratio, allow_axes=allow_axes,
                                   viewport=self._viewport_bounds(), clip_depth=self._clip_plane_depth,
                                   clip_axis=self._clip_axis_depth)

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
        return _projected_plane_area(plane, self.vertices, self.project, self._viewport_bounds(),
                                     self._clip_plane_depth) >= (
            _MIN_VISIBLE_PLANE * self.ratio**2)

    def axis_plane(self, axis):
        return drawing_plane_for_axis(axis, self.plane, self.vertices, self.project, ratio=self.ratio,
                                      viewport=self._viewport_bounds(), clip_depth=self._clip_plane_depth)

    def close(self):
        self.renderer.RemoveObserver(self.observer)
        self.axis_captions.close()
        self.plane_caption.close()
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
