"""Camera-aware display footprint for a mathematical datum plane or axis."""
from dataclasses import dataclass
from itertools import product
from weakref import WeakKeyDictionary, ref

import numpy as np


DISPLAY_EXTENT = 'display_extent'
_EXTENTS = frozenset(('default', 'extended'))
_DISPLAY_KINDS = frozenset(('datum_plane', 'datum_axis'))
_FRUSTUM = np.asarray(list(product((-1., 1.), repeat=3)))
_SEGMENTS = tuple((index, index ^ (1 << bit)) for bit in range(3)
                  for index in range(8) if not index & (1 << bit))


def datum_display_mode(feature):
    value = feature.parameters.get(DISPLAY_EXTENT, 'default')
    if DISPLAY_EXTENT in feature.parameters and (
            feature.kind not in _DISPLAY_KINDS or feature.parameters.get('method') == 'user_coordinate_system'
            or not isinstance(value, str) or value not in _EXTENTS):
        raise ValueError('Construction Resize must be Default or Extended for a plane or axis.')
    return value


def construction_parameters(feature):
    return {key: value for key, value in feature.parameters.items() if key != DISPLAY_EXTENT}


def same_construction_geometry(new, old):
    if new == old:
        return True
    return (new.kind in _DISPLAY_KINDS and new.kind == old.kind and new.id == old.id
            and new.input_id == old.input_id and new.name == old.name and new.suppressed == old.suppressed
            and construction_parameters(new) == construction_parameters(old))


@dataclass(frozen=True)
class ExtentFrame:
    origin: tuple
    along: tuple
    across: tuple | None = None

    @classmethod
    def from_datum(cls, geometry):
        if hasattr(geometry, 'x_dir') and hasattr(geometry, 'y_dir'):
            return cls(tuple(geometry.origin), tuple(geometry.x_dir), tuple(geometry.y_dir))
        return cls(tuple(geometry.position), tuple(geometry.direction))

    def standard(self):
        if self.across is None:
            return np.asarray(self.origin) + np.array([[-10.], [10.]]) * np.asarray(self.along)
        return self.quad(((-10., -10.), (10., 10.)))

    def quad(self, bounds):
        a, b = bounds
        return np.asarray(self.origin) + np.asarray(((a[0], a[1]), (b[0], a[1]), (b[0], b[1]), (a[0], b[1]))) @ np.asarray(
            (self.along, self.across))


def _clipped_axis(matrix, frame):
    # Clip an infinite world line against the six homogeneous clip
    # inequalities. This works for perspective too, without approximation.
    origin = matrix @ np.r_[frame.origin, 1.]
    vector = matrix @ np.r_[frame.along, 0.]
    lo, hi = -np.inf, np.inf
    for axis in range(3):
        for sign in (-1., 1.):
            a = origin[3] + sign * origin[axis]
            b = vector[3] + sign * vector[axis]
            if abs(b) <= 1e-14:
                if a < -1e-12:
                    return None
            elif b > 0.:
                lo = max(lo, -a / b)
            else:
                hi = min(hi, -a / b)
    if lo > hi or not all(np.isfinite((lo, hi))):
        return None
    return np.asarray(frame.origin) + np.asarray([[lo], [hi]]) * np.asarray(frame.along)


def _plane_frustum_section(matrix, frame, xy_bounds=None):
    points = _FRUSTUM.copy()
    if xy_bounds is not None:
        min_x, min_y, max_x, max_y = xy_bounds
        points[:, 0] = np.where(points[:, 0] < 0., min_x, max_x)
        points[:, 1] = np.where(points[:, 1] < 0., min_y, max_y)
    clip_points = np.c_[points, np.ones(8)]
    try:
        homogeneous = np.linalg.solve(matrix, clip_points.T).T
    except np.linalg.LinAlgError:
        return None
    weights = homogeneous[:, 3:4]
    if np.min(np.abs(weights)) < 1e-15:
        return None
    vertices = homogeneous[:, :3] / weights - np.asarray(frame.origin)
    u, v = np.asarray(frame.along), np.asarray(frame.across)
    distances = vertices @ np.cross(u, v)
    projected = vertices @ np.asarray((u, v)).T
    points = []
    tolerance = max(1e-10, 1e-12 * float(np.abs(distances).max()))
    for i, j in _SEGMENTS:
        a, b = distances[i], distances[j]
        if abs(a) <= tolerance:
            points.append(projected[i])
        if abs(b) <= tolerance:
            points.append(projected[j])
        if (a > tolerance and b < -tolerance) or (a < -tolerance and b > tolerance):
            points.append(projected[i] + a / (a - b) * (projected[j] - projected[i]))
    if len(points) < 3 or not np.isfinite(points).all():
        return None
    return np.asarray(points, dtype=float)


def _ordered_boundary(section, tolerance=1.e-9):
    points = []
    for uv in sorted(tuple(point) for point in section):
        if not any(np.linalg.norm(np.asarray(uv) - other) <= tolerance for other in points):
            points.append(np.asarray(uv, dtype=float))
    if len(points) < 3:
        return None

    def half(sequence):
        boundary = []
        for point in sequence:
            while len(boundary) >= 2:
                a = boundary[-1] - boundary[-2]
                b = point - boundary[-1]
                if a[0] * b[1] - a[1] * b[0] > tolerance:
                    break
                boundary.pop()
            boundary.append(point)
        return boundary[:-1]

    result = half(points) + half(reversed(points))
    return np.asarray(result, dtype=float) if len(result) >= 3 else None


def _section_rectangle(points, frame):
    lo, hi = np.min(points, axis=0), np.max(points, axis=0)
    if not np.isfinite((lo, hi)).all() or np.min(hi - lo) < 1e-9:
        return None
    return frame.quad((lo, hi))


def _clipped_plane(matrix, frame):
    points = _plane_frustum_section(matrix, frame)
    return None if points is None else _section_rectangle(points, frame)


def _display_polygon_and_anchor_rectangle(renderer, frame):
    if frame.across is None:
        axis = extended_datum_points(renderer, frame)
        return axis, axis
    standard = frame.standard()
    if min(renderer.GetSize()) <= 0:
        return standard, standard
    local = _plane_frustum_section(_frustum_matrix(renderer), frame)
    if local is not None:
        rectangle = _section_rectangle(local, frame)
        boundary = _ordered_boundary(local)
        if rectangle is not None and boundary is not None:
            exact = np.asarray(frame.origin) + boundary @ np.asarray((frame.along, frame.across))
            return exact, rectangle
    # Retain the source actor and label callback, but do not manufacture
    # a pickable face where the exact visible section has no area.
    return np.empty((0, 3), dtype=float), standard


def _frustum_matrix(renderer):
    camera = renderer.GetActiveCamera()
    projection = camera.GetCompositeProjectionTransformMatrix(renderer.GetTiledAspectRatio(), -1., 1.)
    return np.asarray([[projection.GetElement(i, j) for j in range(4)] for i in range(4)])


def extended_datum_points(renderer, frame):
    width, height = renderer.GetSize()
    if min(width, height) <= 0:
        return frame.standard()
    matrix = _frustum_matrix(renderer)
    points = _clipped_axis(matrix, frame) if frame.across is None else _clipped_plane(matrix, frame)
    # A finite fallback still stays on the exact datum, and a datum outside
    # the frustum remains naturally clipped rather than placed on a fake plane.
    return points if points is not None else frame.standard()


def extended_datum_label_anchor(renderer, frame, preferred, pixels):
    """Keep the text inside its own rendered pane, always on the exact plane."""
    if frame.across is None:
        return None
    width, height = renderer.GetSize()
    left, right, bottom, top = pixels
    if (not np.isfinite(pixels).all() or min(pixels) < 0.
            or width <= left + right or height <= bottom + top):
        return None
    matrix = _frustum_matrix(renderer)
    bounds = (-1. + 2. * left / width, -1. + 2. * bottom / height,
              1. - 2. * right / width, 1. - 2. * top / height)
    if preferred is not None:
        clip = matrix @ np.r_[preferred, 1.]
        if np.isfinite(clip).all() and clip[3] > 1.e-12:
            x, y, z = clip[:3] / clip[3]
            if bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3] and -1. <= z <= 1.:
                return tuple(preferred)
    points = _plane_frustum_section(matrix, frame, bounds)
    if points is None or np.linalg.matrix_rank(points - points[0], tol=1.e-9) < 2:
        return None
    # Positive weights place the label within the actual section, not at a
    # corner of the local-axis bounding rectangle used for the drawn quad.
    center = np.asarray(frame.origin) + np.mean(points, axis=0) @ np.asarray((frame.along, frame.across))
    return tuple(center)


class _ExtendedDatum:
    def __init__(self, actor, renderer, frame, on_points=None):
        import pyvista as pv

        self.actor, self.renderer, self.frame = ref(actor), ref(renderer), frame
        self.on_points = on_points
        self.stamp = None
        points = frame.standard()
        self.mesh = (pv.Line(*points) if frame.across is None else pv.PolyData(points, [4, 0, 1, 2, 3]))
        mapper = actor.GetMapper().NewInstance()
        mapper.ShallowCopy(actor.GetMapper())
        mapper.SetInputDataObject(0, self.mesh)
        actor.SetMapper(mapper)
        actor.UseBoundsOff()
        self.observer = renderer.AddObserver('StartEvent', self._sync)
        self._sync(renderer, '')

    def _sync(self, renderer, _event):
        actor = self.actor()
        if actor is None or not actor.GetVisibility():
            return
        camera = renderer.GetActiveCamera()
        stamp = (camera.GetMTime(), renderer.GetSize(), renderer.GetViewport(),
                 renderer.GetTiledAspectRatio())
        if self.stamp != stamp:
            self.stamp = stamp
            points, anchor_rectangle = _display_polygon_and_anchor_rectangle(renderer, self.frame)
            topology_changed = len(points) != self.mesh.n_points
            if not np.array_equal(self.mesh.points, points):
                self.mesh.points = points
            if self.frame.across is not None and topology_changed:
                self.mesh.faces = np.asarray([len(points), *range(len(points))] if len(points) else [],
                                             dtype=np.int64)
            if self.on_points is not None:
                self.on_points(anchor_rectangle)

    def close(self):
        if (renderer := self.renderer()) is not None:
            renderer.RemoveObserver(self.observer)
        self.on_points = None


_EXTENDED_ACTORS = WeakKeyDictionary()


def extended_datum_frame(actor):
    item = _EXTENDED_ACTORS.get(actor)
    return item.frame if item is not None else None


def extend_datum_actor(actor, renderer, frame, on_points=None):
    if actor not in _EXTENDED_ACTORS:
        _EXTENDED_ACTORS[actor] = _ExtendedDatum(actor, renderer, frame, on_points)


def forget_datum_actor(actor):
    item = _EXTENDED_ACTORS.pop(actor, None) if actor is not None else None
    if item is not None:
        item.close()
