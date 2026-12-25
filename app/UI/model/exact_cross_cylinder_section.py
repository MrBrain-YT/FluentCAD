"""Native ellipse branches of intersecting equal-radius cylinders."""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.exact_coaxial_round_section import _interior_on_both, valid_ordered_circle_roles
from UI.model.round_surface_support import support_of

CROSS_CYLINDER_SECTION = 'intersection_exact_perpendicular_cylinders'
CROSS_CYLINDER_ARCHIVE = 590
OBLIQUE_CROSS_CYLINDER_SECTION = 'intersection_exact_oblique_cylinders'
OBLIQUE_CROSS_CYLINDER_ARCHIVE = 614
CROSS_CYLINDER_MODES = (CROSS_CYLINDER_SECTION, OBLIQUE_CROSS_CYLINDER_SECTION)
_MIN = 2.e-6
_LIMIT = 16
_BRANCHES = ('difference', 'sum')


@dataclass(frozen=True)
class CrossCylinderArc:
    branch: str
    order: int
    edge: cad.Edge

    @property
    def role(self):
        return f'{self.branch}:{self.order}'


def valid_cross_cylinder_roles(roles):
    return valid_ordered_circle_roles(roles, _BRANCHES)


def _intersecting_axes(a, b):
    if abs(a.axis.dot(b.axis)) > 1e-10:
        raise ValueError('The cylinder axes must meet at a right angle.')
    radius = a.base_radius
    if abs(radius-b.base_radius) > max(1e-9, radius*1e-10):
        raise ValueError('This exact elliptical section requires equal cylinder radii.')
    delta = b.center-a.center
    first = a.center+a.axis*delta.dot(a.axis)
    second = b.center-b.axis*delta.dot(b.axis)
    if (first-second).length > max(1e-8, radius*1e-9):
        raise ValueError('The perpendicular cylinder axes do not intersect.')
    return first, radius


def _oblique_axes(a, b):
    cosine = a.axis.dot(b.axis)
    denominator = 1. - cosine*cosine
    if denominator < math.sin(math.radians(15.))**2:
        raise ValueError('The crossing cylinder axes must be at least 15° from parallel.')
    radius = a.base_radius
    if abs(radius-b.base_radius) > max(1e-9, radius*1e-10):
        raise ValueError('This exact elliptical section requires equal cylinder radii.')
    delta = b.center-a.center
    ka, kb = delta.dot(a.axis), delta.dot(b.axis)
    first = a.center+a.axis*((ka-cosine*kb)/denominator)
    second = b.center+b.axis*((cosine*ka-kb)/denominator)
    if (first-second).length > max(1e-8, radius*1e-9):
        raise ValueError('The crossing cylinder axes do not intersect.')
    return first, radius


def _clip_ellipse(edge, face, tol):
    curve, support = (BRepBuilderAPI_Copy(item.wrapped, True, False) for item in (edge, face))
    if not curve.IsDone() or not support.IsDone():
        raise ValueError('Could not isolate the bounded cylindrical ellipse section.')
    common = BRepAlgoAPI_Common(curve.Shape(), support.Shape())
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('The native ellipse could not be clipped against a cylinder trim.')
    result = cad.Compound(common.Shape())
    pieces = tuple(result.edges())
    if len(pieces) > _LIMIT or any(
            not edge.is_valid or edge.geom_type != cad.GeomType.ELLIPSE or edge.length <= _MIN for edge in pieces):
        raise ValueError('The crossing retains too many or non-native elliptical pieces.')
    if any(all(v.distance_to(piece) > tol for piece in pieces) for v in result.vertices()):
        raise ValueError('The cylindrical ellipse has an isolated trim contact.')
    return pieces


def _ellipse_angle(point, plane, a, b):
    delta = point-plane.origin
    return math.atan2(delta.dot(plane.y_dir)/b, delta.dot(plane.x_dir)/a) % math.tau


def _native_window(piece, plane, a, b, tol):
    adaptor = BRepAdaptor_Curve(piece.wrapped)
    native = adaptor.Ellipse()
    frame = native.Position()
    if ((cad.Vector(frame.Location().Coord()) - plane.origin).length > tol
            or abs(native.MajorRadius()-a) > tol or abs(native.MinorRadius()-b) > tol
            or abs(cad.Vector(frame.XDirection().Coord()).dot(plane.x_dir)) < 1.-1e-9
            or abs(cad.Vector(frame.Direction().Coord()).dot(plane.z_dir)) < 1.-1e-9):
        raise ValueError('A clipped branch did not retain the certified cylinder ellipse.')
    p = piece.position_at(0.)
    forward = (p-plane.origin).cross(piece.tangent_at(0.)).dot(plane.z_dir) > 0
    start = _ellipse_angle(p if forward else piece.position_at(1.), plane, a, b)
    span = adaptor.LastParameter() - adaptor.FirstParameter()
    if not math.isfinite(span) or not 1e-10 < span < math.tau:
        raise ValueError('The clipped cylindrical ellipse has an invalid native span.')
    return start, start+span


def _verify_branch(pieces, plane, a, b, singular, faces, tol):
    ranked = []
    for piece in pieces:
        if any(vertex.distance_to(piece) <= tol for vertex in singular):
            raise ValueError('A section reaches the shared cylinder tangency; trim away the singular contact first.')
        start, end = _native_window(piece, plane, a, b, tol)
        expected = cad.Edge.make_ellipse(a, b, plane=plane, start_angle=math.degrees(start), end_angle=math.degrees(end))
        if (not expected.is_valid or not math.isclose(piece.length, expected.length, abs_tol=tol, rel_tol=1e-8)
                or not _interior_on_both(faces, expected, tol)):
            raise ValueError('The certified elliptical branch leaves one of the selected cylinder trims.')
        ranked.append((start, end, expected))
    ranked.sort(key=lambda piece: piece[0])
    windows = sorted((a + turn, b + turn) for a, b, _ in ranked for turn in (0., math.tau))
    if any(left[1] > right[0] + tol / a for left, right in zip(windows, windows[1:])):
        raise ValueError('The clipped elliptical branches overlap ambiguously.')
    return [edge for _, _, edge in ranked]


def exact_cross_cylinder_sections(first, second):
    """Review legacy perpendicular crossings with the original certificate."""
    return _cross_cylinder_sections(first, second, oblique=False)


def exact_oblique_cross_cylinder_sections(first, second):
    """Review exact bisector-plane ellipses of intersecting equal-radius cylinders."""
    return _cross_cylinder_sections(first, second, oblique=True)


def _cross_cylinder_sections(first, second, *, oblique):
    faces = first, second
    if any(not isinstance(face, cad.Face) or not face.is_valid or face.geom_type != cad.GeomType.CYLINDER
           or len(face.edges()) > 96 for face in faces):
        raise ValueError('Choose two finite native cylindrical faces for an exact elliptical section.')
    models = a, b = tuple(support_of(face) for face in faces)
    center, radius = (_oblique_axes if oblique else _intersecting_axes)(a, b)
    tol = max(_MIN, *(support.tolerance for support in models))
    if radius <= 10.*tol or radius > 100_000.:
        raise ValueError('The common cylinder radius is outside the supported ellipse range.')
    transverse = a.axis.cross(b.axis).normalized()
    singular = tuple(cad.Vertex(*(center + transverse*sign*radius)) for sign in (-1, 1))
    result = []
    for branch, sign in zip(_BRANCHES, (1, -1), strict=True):
        along = (a.axis+sign*b.axis).normalized()
        # At a common axis origin, equality of both radial distances means
        # (p·axisA)^2 == (p·axisB)^2. Each bisector plane retains one
        # transverse radius and stretches the other by this projection.
        major = radius / along.cross(a.axis).length if oblique else radius * math.sqrt(2.)
        if oblique and major > 100_000.:
            raise ValueError('The common cylinder radius is outside the supported ellipse range.')
        plane = cad.Plane(center, x_dir=along, z_dir=along.cross(transverse))
        whole = cad.Edge.make_ellipse(major, radius, plane=plane)
        pieces = tuple(edge for part in _clip_ellipse(whole, first, tol) for edge in _clip_ellipse(part, second, tol))
        if len(pieces) > _LIMIT:
            raise ValueError('The crossing retains too many or non-native elliptical pieces.')
        for index, edge in enumerate(_verify_branch(pieces, plane, major, radius, singular, faces, tol), 1):
            result.append(CrossCylinderArc(branch, index, edge))
    if not 1 <= len(result) <= _LIMIT:
        raise ValueError('The finite cylinders have no supported elliptical crossing arcs.')
    return tuple(result)
