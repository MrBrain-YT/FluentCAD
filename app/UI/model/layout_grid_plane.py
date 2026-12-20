"""Finite intersections between a layout-grid plane and one viewport frustum."""
from dataclasses import dataclass
from math import hypot, isfinite

from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, to_world

PLANE_FIELD = 'plane'
ORIGIN_PLANES = ('xy', 'xz', 'yz')
MAX_PLANE_ID_LENGTH = 128
# frustum vertices are ordered bottom-left, bottom-right, top-right,
# top-left on the near plane, then the same sequence on the far plane.
FRUSTUM_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
                 (0, 4), (1, 5), (2, 6), (3, 7))
# Fixed directions: the visible u/v coordinates never swap as a camera orbits.
_BASIS = {
    'xy': ((1., 0., 0.), (0., 1., 0.)),
    'xz': ((1., 0., 0.), (0., 0., 1.)),
    'yz': ((0., 1., 0.), (0., 0., 1.)),
}


def validate_grid_plane(plane):
    if (not isinstance(plane, dict) or set(plane) not in ({'kind'}, {'kind', 'feature_id'})
            or not isinstance(plane.get('kind'), str)):
        raise ValueError('Invalid layout grid plane.')
    kind = plane['kind']
    if kind in (*ORIGIN_PLANES, 'auto') and set(plane) == {'kind'}:
        return {'kind': kind}
    if kind == 'datum' and set(plane) == {'kind', 'feature_id'}:
        identity = plane['feature_id']
        if (isinstance(identity, str) and 1 <= len(identity) <= MAX_PLANE_ID_LENGTH
                and all(char.isascii() and (char.isalnum() or char in '-_') for char in identity)):
            return {'kind': kind, 'feature_id': identity}
    raise ValueError('Invalid layout grid plane.')


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right, strict=True))


def _cross(a, b):
    return a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0]


def _difference(left, right):
    return tuple(a - b for a, b in zip(left, right, strict=True))


@dataclass(frozen=True)
class GridFrame:
    origin: tuple
    u: tuple
    v: tuple

    @property
    def normal(self):
        return _cross(self.u, self.v)

    def coordinates(self, point):
        relative = _difference(point, self.origin)
        return _dot(relative, self.u), _dot(relative, self.v)

    def depth(self, point):
        return _dot(_difference(point, self.origin), self.normal)

    def point(self, x, y):
        return tuple(start + x*u + y*v for start, u, v in zip(self.origin, self.u, self.v, strict=True))


def origin_grid_frame(kind, camera_direction=None, orientation=DEFAULT_MODELING_ORIENTATION):
    if kind in _BASIS:
        return GridFrame((0., 0., 0.), *_BASIS[kind])
    if kind != 'auto' or camera_direction is None:
        raise ValueError('Invalid automatic layout grid plane.')
    frames = tuple(GridFrame((0., 0., 0.), *(to_world(axis, orientation) for axis in _BASIS[key]))
                   for key in ORIGIN_PLANES)
    normal_length = hypot(*camera_direction)
    if not isfinite(normal_length) or normal_length <= 1.e-10:
        return frames[0]
    scores = tuple(abs(_dot(camera_direction, frame.normal)) / normal_length for frame in frames)
    # At ordinary oblique angles keep the grid on the modeling ground. A
    # near-cardinal view gets its matching plane. This avoids arbitrary
    # switches between side planes near an isometric corner.
    index = max(range(len(frames)), key=scores.__getitem__)
    return frames[index] if scores[index] >= .9985 else frames[0]


def grid_plane_bounds(frame, vertices):
    """Return a UV rectangle covering the visible intersection polygon only."""
    vertices = tuple(vertices)
    if (len(vertices) != 8 or any(len(vertex) != 3 or
            not all(isfinite(x) and abs(x) <= 1.e12 for x in vertex) for vertex in vertices)):
        return None
    depth = [frame.depth(point) for point in vertices]
    points = []
    for i, j in FRUSTUM_EDGES:
        a, b = depth[i], depth[j]
        if a == 0.:
            points.append(vertices[i])
        if b == 0.:
            points.append(vertices[j])
        if a < 0. < b or b < 0. < a:
            factor = a / (a - b)
            points.append(tuple(x + (y - x) * factor for x, y in zip(vertices[i], vertices[j], strict=True)))
    if len(points) < 3:
        return None
    values = tuple(frame.coordinates(point) for point in points)
    us, vs = zip(*values, strict=True)
    lo, hi, bottom, top = min(us), max(us), min(vs), max(vs)
    # A rotated line also has nonzero U and V spans. Test intersection
    # rank, not only the dimensions of the bounding rectangle.
    if min(hi - lo, top - bottom) <= 1.e-8:
        return None
    anchor = values[0]
    vectors = tuple(_difference(point, anchor) for point in values[1:])
    axis = max(vectors, key=lambda span: hypot(*span))
    if max(abs(axis[0]*v - axis[1]*u) for u, v in vectors) <= 1.e-12 * (hi-lo) * (top-bottom):
        return None
    center = (lo + (hi - lo) / 2., bottom + (top - bottom) / 2.)
    return center, ((hi - lo) / 2., (top - bottom) / 2.)
