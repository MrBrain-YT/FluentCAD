"""Exact straight intersection branches of two parallel cylindrical faces."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_ON

from UI.model.round_surface_support import axial_bounds, support_of

CYLINDER_RAIL_SECTION = 'intersection_exact_cylinder_rails'
CYLINDER_RAIL_ARCHIVE = 587
_MIN_SPAN = 2.e-6
_MAX_EDGES = 16
_MAX_STATION = 100_000.


@dataclass(frozen=True)
class CylinderRail:
    side: str
    order: int
    edge: cad.Edge

    @property
    def role(self):
        return f'{self.side}:{self.order}'


def valid_rail_roles(roles):
    if not isinstance(roles, list) or not 1 <= len(roles) <= _MAX_EDGES or any(
            not isinstance(role, str) or ':' not in role for role in roles):
        return False
    counts = [sum(role.startswith(side + ':') for role in roles) for side in ('negative', 'positive')]
    return roles == [f'{side}:{i}' for side, count in zip(('negative', 'positive'), counts, strict=True)
                     for i in range(1, count + 1)]


def _analytic_generators(a, b, tol):
    axial = (b.center - a.center).dot(a.axis)
    span = b.center - a.center - a.axis * axial
    width = span.length
    ra, rb = a.base_radius, b.base_radius
    if (width <= tol or width <= abs(ra-rb) + tol or width >= ra+rb - tol):
        raise ValueError('The round supports must cross transversely at two distinct generators.')
    x = (width*width + (ra-rb)*(ra+rb)) / (2.*width)
    y = math.sqrt(max(0., (ra-x)*(ra+x)))
    if y <= tol:
        raise ValueError('Tangent cylinders do not define two stable intersection generators.')
    direction = span / width
    transverse = a.axis.cross(direction)
    foot = a.center + direction * x
    return (('negative', foot - transverse * y), ('positive', foot + transverse * y))


def _native_clip(edge, face, tol):
    # Work on isolated topology because Boolean tolerances may change even
    # when the call is nominally read-only.
    first, second = (BRepBuilderAPI_Copy(shape.wrapped, True, False) for shape in (edge, face))
    if not first.IsDone() or not second.IsDone():
        raise ValueError('Could not isolate the finite cylinder rail boundaries.')
    common = BRepAlgoAPI_Common(first.Shape(), second.Shape())
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not clip the generator to the trimmed cylinder.')
    cut = cad.Compound(common.Shape())
    pieces = tuple(cut.edges())
    if any(not piece.is_valid or piece.geom_type != cad.GeomType.LINE or piece.length <= _MIN_SPAN for piece in pieces):
        raise ValueError('A cylindrical generator must keep only nondegenerate native straight segments.')
    if any(all(vertex.distance_to(piece) > tol for piece in pieces) for vertex in cut.vertices()):
        raise ValueError('The trimmed intersection includes an isolated tangent point.')
    if len(pieces) > _MAX_EDGES:
        raise ValueError('The finite section contains too many separate rail segments.')
    return pieces


def _is_interior(face, support, point, tol):
    state = BRepClass_FaceClassifier(face.wrapped, point.to_pnt(), tol).State()
    if state == TopAbs_IN:
        return True
    if state != TopAbs_ON:
        return False
    # A periodic seam is not a physical boundary. Test nearby points on
    # either side of the same generator, without displacing the rail.
    center = support.point(support.station(point))
    radial = point - center
    lateral = support.axis.cross(radial)
    angle = max(1e-6, 12.*tol / support.base_radius)
    for sign in (-1, 1):
        near = center + radial * math.cos(angle) + lateral * (sign * math.sin(angle))
        if BRepClass_FaceClassifier(face.wrapped, near.to_pnt(), tol).State() != TopAbs_IN:
            return False
    return True


def _certify_segments(pieces, foot, axis, low, high, faces, supports, tol, *, inside=_is_interior):
    ranges = []
    for piece in pieces:
        ends = tuple(piece.position_at(t) for t in (0., 1.))
        stations = sorted((point - foot).dot(axis) for point in ends)
        if (stations[0] < low - tol or stations[1] > high + tol
                or stations[1] - stations[0] <= _MIN_SPAN
                or any((point-foot).cross(axis).length > tol for point in ends)):
            raise ValueError('A clipped rail did not stay on its certified straight generator.')
        middle = foot + axis * (sum(stations) / 2.)
        if not all(inside(face, support, middle, tol) for face, support in zip(faces, supports, strict=True)):
            raise ValueError('The rail coincides with a trim boundary or leaves a selected cylinder.')
        ranges.append(tuple(stations))

    # A kernel may split a line at an artificial periodic seam vertex.
    # Join only numerically coincident adjacent intervals, never a trim gap.
    ordered = []
    for a, b in sorted(ranges):
        if not ordered or a > ordered[-1][1]:
            ordered.append((a, b))
        elif a > ordered[-1][1] - tol / 8. and b > ordered[-1][1]:
            ordered[-1] = (ordered[-1][0], b)
        else:
            raise ValueError('The clipped rail intervals overlap ambiguously.')
    return tuple(cad.Edge.make_line(foot + axis * a, foot + axis * b) for a, b in ordered)


def exact_cylinder_rails(first, second):
    """Keep ordered exact generators clipped to both finite trims, including holes."""
    faces = first, second
    if any(not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.CYLINDER or not face.is_valid
           or len(face.edges()) > 96 for face in faces):
        raise ValueError('Choose two finite native cylindrical faces for exact rails.')
    a, b = supports = tuple(support_of(face) for face in faces)
    tol = max(a.tolerance, b.tolerance, _MIN_SPAN)
    if a.axis.cross(b.axis).length > 1e-10:
        raise ValueError('Exact cylindrical rails require parallel cylinder axes.')
    starts = [axial_bounds(a, face) for face in faces]
    low, high = max(bounds[0] for bounds in starts), min(bounds[1] for bounds in starts)
    if max(abs(low), abs(high), a.base_radius, b.base_radius) > _MAX_STATION or high-low <= _MIN_SPAN:
        raise ValueError('The finite cylinders have no supported common axial span.')
    result = []
    for side, foot in _analytic_generators(a, b, tol):
        line = cad.Edge.make_line(foot + a.axis*low, foot + a.axis*high)
        pieces = tuple(item for part in _native_clip(line, first, tol) for item in _native_clip(part, second, tol))
        if len(pieces) > _MAX_EDGES:
            raise ValueError('The finite section contains too many separate rail segments.')
        edges = _certify_segments(pieces, foot, a.axis, low, high, faces, supports, tol)
        result.extend(CylinderRail(side, index, edge) for index, edge in enumerate(edges, 1))
    if not 1 <= len(result) <= _MAX_EDGES:
        raise ValueError('The two trims have no supported set of exact intersection rails.')
    return tuple(result)
