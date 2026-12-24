"""Native circular sections where two coaxial meridian laws cross."""
from dataclasses import dataclass, replace
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_ON

from UI.model.round_surface_support import axial_bounds, ROUND_SUPPORT_TYPES, support_of

COAXIAL_ROUND_SECTION = 'intersection_exact_coaxial_round'
COAXIAL_ROUND_ARCHIVE = 588
_MIN = 2.e-6
_MAX = 100_000.
_MAX_COMPONENTS = 16
_ROOTS = ('single', 'lower', 'upper')


@dataclass(frozen=True)
class CircularSection:
    root: str
    order: int
    edge: cad.Edge

    @property
    def role(self):
        return f'{self.root}:{self.order}'


def valid_circular_section_roles(roles):
    return valid_ordered_circle_roles(roles, _ROOTS) and (
        not roles[0].startswith('single:') or all(role.startswith('single:') for role in roles))


def valid_ordered_circle_roles(roles, allowed):
    if not isinstance(roles, list) or not 1 <= len(roles) <= _MAX_COMPONENTS or any(
            not isinstance(role, str) or ':' not in role for role in roles):
        return False
    counts = [sum(role.startswith(root + ':') for role in roles) for root in allowed]
    return roles == [f'{root}:{i}' for root, count in zip(allowed, counts, strict=True)
                     for i in range(1, count + 1)]


def _radius_squared_coefficients(model, point, direction, width):
    at = model.station(point)
    step = model.axis.dot(direction) * width
    if model.kind == cad.GeomType.SPHERE:
        return -step*step, -2.*at*step, (model.base_radius-at)*(model.base_radius+at)
    rad = model.radius(at)
    slope = step*model.slope
    return slope*slope, 2.*rad*slope, rad*rad


def _meridian_roots(first, second, low, high, tolerance):
    middle, scale = (high+low)/2., (high-low)/2.
    point = first.point(middle)
    a, b, c = (x-y for x, y in zip(_radius_squared_coefficients(first, point, first.axis, scale),
                                  _radius_squared_coefficients(second, point, first.axis, scale), strict=True))
    magnitude = max(abs(a), abs(b), abs(c))
    if magnitude <= tolerance**2:
        raise ValueError('Coincident round meridian laws do not define a unique crossing section.')
    a, b, c = a/magnitude, b/magnitude, c/magnitude
    if abs(a) <= 5.e-14:
        if abs(b) <= 5.e-14:
            raise ValueError('The coaxial round meridians do not cross.')
        roots = (('single', -c/b),)
    else:
        discriminant = b*b-4.*a*c
        if discriminant <= 2.e-13 * max(b*b, abs(4.*a*c), 1.e-14):
            raise ValueError('The coaxial round meridians are disjoint or tangent.')
        root = math.sqrt(discriminant)
        q = -.5 * (b + math.copysign(root, b))
        values = sorted((q/a, c/q))
        roots = tuple(zip(('lower', 'upper'), values, strict=True))
    result = []
    for role, relative in roots:
        if not math.isfinite(relative) or not -1. <= relative <= 1.:
            continue
        z = middle + relative*scale
        if min(z-low, high-z) <= 4.*tolerance:
            raise ValueError('A circular section coincides with a finite axial end.')
        r1 = first.radius(z)
        r2 = second.radius(second.station(first.point(z)))
        if min(r1, r2) <= 4.*tolerance or abs(r1-r2) > tolerance:
            raise ValueError('The crossing section is degenerate or outside an original round support.')
        result.append((role, z, r1))
    if not result:
        raise ValueError('The coaxial round meridians have no crossing inside their common finite span.')
    if len(result) > 1 and result[-1][1]-result[0][1] <= 8.*tolerance:
        raise ValueError('The circular sections are too close to distinguish.')
    return result


def _clip_circle(edge, face, tol):
    curve, support = (BRepBuilderAPI_Copy(item.wrapped, True, False) for item in (edge, face))
    if not curve.IsDone() or not support.IsDone():
        raise ValueError('Could not isolate the bounded circular section inputs.')
    common = BRepAlgoAPI_Common(curve.Shape(), support.Shape())
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not trim the exact crossing circle to its original round face.')
    clipped = cad.Compound(common.Shape())
    edges = tuple(clipped.edges())
    if len(edges) > _MAX_COMPONENTS or any(edge.geom_type != cad.GeomType.CIRCLE or not edge.is_valid for edge in edges):
        raise ValueError('The round section must keep only valid native circles or arcs.')
    if any(all(vertex.distance_to(piece) > tol for piece in edges) for vertex in clipped.vertices()):
        raise ValueError('A crossing circle contacts a trim at an isolated tangent point.')
    return edges


def _common_axis(first, second, tolerance):
    a_sphere = first.kind == cad.GeomType.SPHERE
    b_sphere = second.kind == cad.GeomType.SPHERE
    if a_sphere and b_sphere:
        between = second.center - first.center
        if between.length <= tolerance:
            raise ValueError('Concentric spheres have no unique transverse crossing circle.')
        axis = between.normalized()
        reference = first.x_axis
        projected = reference - axis * reference.dot(axis)
        if projected.length <= 1e-8:
            reference = first.axis.cross(first.x_axis)
            projected = reference - axis * reference.dot(axis)
        x_axis = projected.normalized()
    else:
        reference = second if a_sphere else first
        axis, x_axis = reference.axis, reference.x_axis

    # A sphere's native V axis is a chart convention, not a physical
    # restriction. Its actual angular and loop trims are still clipped on
    # the original face after constructing analytic crossing circles.
    a = replace(first, axis=axis, x_axis=x_axis) if a_sphere else first
    b = replace(second, axis=axis, x_axis=x_axis) if b_sphere else second
    if a.axis.cross(b.axis).length > 1e-10 or (a.center-b.center).cross(a.axis).length > tolerance:
        raise ValueError('Exact round circles require a common axis on both native supports.')
    return a, b


def _phase(point, plane):
    offset = point-plane.origin
    return math.atan2(offset.dot(plane.y_dir), offset.dot(plane.x_dir)) % math.tau


def _arc_angle_windows(clipped, whole, plane, radius, tol):
    windows = []
    for edge in clipped:
        raw = BRepAdaptor_Curve(edge.wrapped).Circle()
        if ((cad.Vector(raw.Location().Coord()) - plane.origin).length > tol
                or abs(raw.Radius()-radius) > tol or edge.length <= _MIN
                or abs(cad.Vector(raw.Position().Direction().Coord()).dot(plane.z_dir)) < 1.-1e-9):
            raise ValueError('A trimmed section left its certified coaxial circle.')
        if edge.is_closed:
            if len(clipped) == 1 and math.isclose(edge.length, whole.length, abs_tol=tol):
                return [(0., math.tau)]
            raise ValueError('The clipped closed section ambiguously overlaps another circular piece.')
        p = edge.position_at(0.)
        forward = (p-plane.origin).cross(edge.tangent_at(0.)).dot(plane.z_dir) > 0
        start = _phase(p if forward else edge.position_at(1.), plane)
        span = edge.length/radius
        if not 0. < span < math.tau:
            raise ValueError('A clipped circle arc has an invalid native span.')
        if start+span <= math.tau:
            windows.append((start, start+span))
        else:
            windows.extend(((start, math.tau), (0., start+span-math.tau)))
    result = []
    angular = min(1e-6, tol/radius)
    for a, b in sorted(windows):
        if b-a <= 1e-12:
            continue
        if not result or a > result[-1][1]:
            result.append((a, b))
        elif a >= result[-1][1] - angular and b > result[-1][1]:
            result[-1] = (result[-1][0], b)
        else:
            raise ValueError('Circular trim intervals overlap ambiguously.')
    if len(result) > 1 and result[0][0] == 0. and result[-1][1] == math.tau:
        result = [*result[1:-1], (result[-1][0], result[0][1]+math.tau)]
    return result


def _interior_on_both(faces, edge, tolerance):
    # A midpoint on a periodic seam can be classified ON. Other verified
    # interior samples on the same native arc disambiguate that case.
    for face in faces:
        states = [BRepClass_FaceClassifier(face.wrapped, edge.position_at(t).to_pnt(), tolerance).State()
                  for t in (.23, .53, .79)]
        if TopAbs_IN not in states or any(state not in (TopAbs_IN, TopAbs_ON) for state in states):
            return False
    return True


def clip_certified_circles(first, second, axial_frame, crossings, tol):
    faces = first, second
    result = []
    for root, station, radius in crossings:
        plane = axial_frame.plane(station)
        whole = cad.Edge.make_circle(radius, plane=plane)
        pieces = tuple(edge for part in _clip_circle(whole, first, tol) for edge in _clip_circle(part, second, tol))
        if len(pieces) > _MAX_COMPONENTS:
            raise ValueError('The coaxial section contains too many circular pieces.')
        for i, (start, end) in enumerate(_arc_angle_windows(pieces, whole, plane, radius, tol), 1):
            edge = (whole if math.isclose(end-start, math.tau, abs_tol=tol/radius) else
                    cad.Edge.make_circle(radius, plane=plane, start_angle=math.degrees(start), end_angle=math.degrees(end)))
            if not edge.is_valid or edge.length <= _MIN or not _interior_on_both(faces, edge, tol):
                raise ValueError('The crossing circle overlaps a trim boundary or leaves a selected round face.')
            result.append(CircularSection(root, i, edge))
    if not 1 <= len(result) <= _MAX_COMPONENTS:
        raise ValueError('The finite trims have no supported coaxial circular sections.')
    return tuple(result)


def exact_coaxial_round_sections(first, second):
    faces = first, second
    if any(not isinstance(face, cad.Face) or not face.is_valid or face.geom_type not in ROUND_SUPPORT_TYPES
           or len(face.edges()) > 96 for face in faces):
        raise ValueError('Choose two finite native cylindrical, conical or spherical faces.')
    a, b = tuple(support_of(face) for face in faces)
    tol = max(a.tolerance, b.tolerance, _MIN)
    a, b = _common_axis(a, b, tol)
    extents = [axial_bounds(a, face) for face in faces]
    low, high = max(span[0] for span in extents), min(span[1] for span in extents)
    if max(abs(low), abs(high), a.base_radius, b.base_radius) > _MAX or high-low <= _MIN:
        raise ValueError('The round supports have no bounded common axial span.')
    return clip_certified_circles(first, second, a, _meridian_roots(a, b, low, high, tol), tol)
