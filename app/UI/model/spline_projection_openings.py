"""Conservative domain certificates for directed projections near native trim holes."""
from dataclasses import dataclass
import math

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.Bnd import Bnd_Box2d
from OCP.BndLib import BndLib_Add2dCurve
from OCP.GeomAbs import GeomAbs_BezierCurve, GeomAbs_BSplineCurve, GeomAbs_Circle, GeomAbs_Ellipse, GeomAbs_Line

from UI.model.parametric_surface_extension import _support, _uv_scale
from UI.model.restore_spline_domain import native_spline_outer
from UI.model.surface_body import SurfaceBody

_BOUNDABLE = (GeomAbs_Line, GeomAbs_Circle, GeomAbs_Ellipse, GeomAbs_BezierCurve, GeomAbs_BSplineCurve)
_MAX_TRIMS = 128
_MAX_CURVE_POLES = 64
_DOMAIN_ERROR = 'Could not certify every native opening on the directed spline chart.'
_BOUNDARY_ERROR = 'The complete directed curve is not certified clear of a spline face opening.'


@dataclass(frozen=True)
class OpeningBounds:
    """An enclosing UV box, not a reconstruction of the actual hole."""
    low: tuple[float, float]
    high: tuple[float, float]

    def separates(self, points):
        return any(all(point[dim] < self.low[dim] for point in points)
                   or all(point[dim] > self.high[dim] for point in points) for dim in (0, 1))


@dataclass(frozen=True)
class EllipticOpening:
    """Full native UV circle or ellipse, with a conservative clearance pad."""
    bounds: OpeningBounds
    center: tuple[float, float]
    axes: tuple[tuple[float, float], tuple[float, float]]
    radii: tuple[float, float]
    padding: float

    def separates(self, points):
        if self.bounds.separates(points):
            return True
        normalized = tuple(tuple(((u - self.center[0]) * x + (v - self.center[1]) * y) / radius
                                 for (x, y), radius in zip(self.axes, self.radii, strict=True))
                           for u, v in points)
        limit = 1. + self.padding / min(self.radii)
        # A supporting direction with one strict lower bound on every
        # normalized control point separates the positive rational span
        # from the UV disk. Try points and chords of its control hull;
        # every candidate is checked against the entire original hull.
        for x, y in normalized:
            if _disk_supports(normalized, x, y, limit):
                return True
        for i, (x, y) in enumerate(normalized):
            for u, v in normalized[i + 1:]:
                if (_disk_supports(normalized, v - y, x - u, limit)
                        or _disk_supports(normalized, y - v, u - x, limit)):
                    return True
        return False


def _disk_supports(points, x, y, limit):
    length = math.hypot(x, y)
    if not math.isfinite(length) or length <= 1.e-12:
        return False
    x, y = x / length, y / length
    return all(u * x + v * y > limit for u, v in points)


def _native_closed_ellipse(adaptor, bounds, padding):
    if adaptor.GetType() not in (GeomAbs_Circle, GeomAbs_Ellipse):
        return None
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    if abs(last - first - math.tau) > 1.e-9 or adaptor.Value(first).Distance(adaptor.Value(last)) > padding:
        return None
    return native_ellipse_geometry(adaptor,bounds,padding)


def native_ellipse_geometry(adaptor, bounds, padding):
    # The supporting conic alone says nothing about which arc is present.
    curve_type = adaptor.GetType()
    if curve_type not in (GeomAbs_Circle, GeomAbs_Ellipse):
        return None
    conic = adaptor.Circle() if curve_type == GeomAbs_Circle else adaptor.Ellipse()
    radii = ((conic.Radius(),) * 2 if curve_type == GeomAbs_Circle
             else (conic.MajorRadius(), conic.MinorRadius()))
    if any(not math.isfinite(radius) or radius <= 16. * padding for radius in radii):
        return None
    axes = tuple(axis.Direction().Coord() for axis in (conic.XAxis(), conic.YAxis()))
    center = conic.Location().Coord()
    if (not all(math.isfinite(value) for pair in (*axes, center) for value in pair)
            or abs(sum(x * y for x, y in zip(*axes, strict=True))) > 1.e-10):
        return None
    return EllipticOpening(bounds, center, axes, radii, padding)


@dataclass(frozen=True)
class ConvexOpening:
    """Hole bounded by proven straight UV edges with inward unit normals."""
    bounds: OpeningBounds
    planes: tuple[tuple[float, float, float, float], ...]
    padding: float

    def separates(self, points):
        return self.bounds.separates(points) or any(
            all((u - x) * nx + (v - y) * ny < -self.padding for u, v in points)
            for x, y, nx, ny in self.planes)


@dataclass(frozen=True)
class ConcaveOpening:
    """Union of strictly certified convex triangles in the native UV chart."""
    bounds: OpeningBounds
    triangles: tuple[tuple[tuple[float, float, float, float], ...], ...]
    padding: float

    def separates(self, points):
        if self.bounds.separates(points):
            return True
        return all(any(all((u - x) * nx + (v - y) * ny < -self.padding for u, v in points)
                       for x, y, nx, ny in triangle) for triangle in self.triangles)


def _oriented_uv_polygon(adaptors, tolerance):
    segments = [(obj.Value(obj.FirstParameter()).Coord(), obj.Value(obj.LastParameter()).Coord()) for obj in adaptors]
    if any(not all(math.isfinite(value) for value in (*a, *b)) or math.dist(a, b) <= 16. * tolerance
           for a, b in segments):
        return None
    first, end = segments.pop(0)
    vertices = [first]
    while segments:
        options = [(i, fwd) for i, segment in enumerate(segments) for fwd in (True, False)
                   if math.dist(end, segment[0] if fwd else segment[1]) <= tolerance]
        if len(options) != 1:
            return None
        index, forward = options[0]
        u, v = segments.pop(index)
        start, following = (u, v) if forward else (v, u)
        vertices.append(tuple((a + b) * .5 for a, b in zip(end, start, strict=True)))
        end = following
    if math.dist(end, first) > tolerance:
        return None
    vertices[0] = tuple((a + b) * .5 for a, b in zip(end, first, strict=True))
    return tuple(vertices)


def _straight_native_pcurve(adaptor, padding):
    """Certify a spline pcurve as one native straight UV segment.

    Exact surface/solid trims can store a straight pcurve as several
    positive-weight rational spans. Their complete control hulls must
    agree with one directed chord; checking samples is insufficient.
    """
    if adaptor.GetType() == GeomAbs_Line:
        return True
    if adaptor.GetType() not in (GeomAbs_BezierCurve, GeomAbs_BSplineCurve):
        return False
    from OCP.Geom2dConvert import Geom2dConvert_BSplineCurveToBezierCurve

    first,last = adaptor.FirstParameter(),adaptor.LastParameter()
    a,b = adaptor.Value(first).Coord(),adaptor.Value(last).Coord()
    if not all(map(math.isfinite, (*a,*b,first,last))) or first >= last:
        return False
    length = math.dist(a,b)
    if length <= max(padding,1.e-8):
        return False
    dx,dy = (b[0]-a[0])/length,(b[1]-a[1])/length
    tolerance = min(padding/64., 1.e-9)
    if adaptor.GetType() == GeomAbs_BezierCurve:
        curve = adaptor.Bezier().Copy()
        curve.Segment(first,last)
        pieces = (curve,)
    else:
        curve = adaptor.BSpline().Copy()
        curve.Segment(first,last)
        converter = Geom2dConvert_BSplineCurveToBezierCurve(curve)
        if not 1 <= converter.NbArcs() <= 16:
            return False
        pieces = tuple(converter.Arc(i) for i in range(1,converter.NbArcs()+1))
    previous = 0.
    for piece in pieces:
        if not 2 <= piece.NbPoles() <= 13:
            return False
        stations = []
        for index in range(1,piece.NbPoles()+1):
            weight = piece.Weight(index)
            u,v = piece.Pole(index).Coord()
            relative = u-a[0],v-a[1]
            station = relative[0]*dx+relative[1]*dy
            normal = relative[0]*dy-relative[1]*dx
            if (not all(map(math.isfinite,(station,normal,weight))) or weight <= 0.
                    or abs(normal) > tolerance or not -tolerance <= station <= length+tolerance):
                return False
            stations.append(station)
        if (abs(stations[0]-previous) > tolerance or stations[-1]-stations[0] <= tolerance
                or any(q < p for p,q in zip(stations,stations[1:]))):
            return False
        previous = stations[-1]
    return abs(previous-length) <= tolerance


def _native_convex_polygon(adaptors, bounds, padding, *, allow_straight_splines=False):
    if not 3 <= len(adaptors) <= 16:
        return None
    try:
        if any(obj.GetType() != GeomAbs_Line
               and (not allow_straight_splines or not _straight_native_pcurve(obj,padding)) for obj in adaptors):
            return None
    except (ValueError, RuntimeError):
        return None
    vertices = _oriented_uv_polygon(adaptors, padding * .125)
    if vertices is None:
        return None

    def plane(origin, endpoint):
        x, y = origin
        u, v = endpoint
        length = math.hypot(u - x, v - y)
        return x, y, (y - v) / length, (u - x) / length

    # Endpoints shown cyclically in any orientation. Every other
    # vertex must lie strictly to the same side of each edge; this
    # rejects concave, self-crossing and weakly convex ambiguous wires.
    for ordered in (vertices, vertices[::-1]):
        planes = tuple(plane(a, b) for a, b in zip(ordered, (*ordered[1:], ordered[0]), strict=True))
        if any(not all((u - x) * nx + (v - y) * ny > padding
                       for j, (u, v) in enumerate(ordered) if j not in (i, (i + 1) % len(ordered)))
               for i, (x, y, nx, ny) in enumerate(planes)):
            continue
        return ConvexOpening(bounds, planes, padding)
    from UI.model.concave_spline_hole import certified_concave_triangles

    triangles = certified_concave_triangles(vertices, padding)
    return ConcaveOpening(bounds, triangles, padding) if triangles else None


def _bounded_parametric_trim(edge, face, box, padding):
    if BRep_Tool.Degenerated_s(edge.wrapped) or BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped):
        raise ValueError(_DOMAIN_ERROR)
    adaptor = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
    curve_type = adaptor.GetType()
    first, last = adaptor.FirstParameter(), adaptor.LastParameter()
    if curve_type not in _BOUNDABLE or not math.isfinite(first) or not math.isfinite(last) or last <= first:
        raise ValueError(_DOMAIN_ERROR)
    if curve_type in (GeomAbs_BezierCurve, GeomAbs_BSplineCurve):
        curve = adaptor.Bezier() if curve_type == GeomAbs_BezierCurve else adaptor.BSpline()
        if not 2 <= curve.NbPoles() <= _MAX_CURVE_POLES or any(
                not math.isfinite(curve.Weight(i)) or curve.Weight(i) <= 0. for i in range(1, curve.NbPoles() + 1)):
            raise ValueError(_DOMAIN_ERROR)
    # This kernel routine uses exact extrema for the listed planar
    # analytic types and enclosing pole bounds for positive-weight
    # splines. Do not pass an unsupported curve that it would sample.
    BndLib_Add2dCurve.Add_s(adaptor, first, last, padding, box)
    return adaptor


def native_opening_wires(face, support):
    """Return bounded native pcurve loops, not tessellated wire outlines."""
    padding = 8. * _uv_scale(support.domain)
    trim = tuple(zip(support.trim[::2], support.trim[1::2], strict=True))
    wires = []
    count = 0
    for hole in face.inner_wires():
        edges = tuple(hole.edges())
        count += len(edges)
        if not hole.is_closed or not edges or count > _MAX_TRIMS:
            raise ValueError(_DOMAIN_ERROR)
        box = Bnd_Box2d()
        adaptors = tuple(_bounded_parametric_trim(edge, face, box, padding) for edge in edges)
        if box.IsVoid() or box.IsWhole():
            raise ValueError(_DOMAIN_ERROR)
        u0, v0, u1, v1 = box.Get()
        limits = ((u0, u1), (v0, v1))
        if any(not (math.isfinite(a) and math.isfinite(b) and lo < a < b < hi)
               for (a, b), (lo, hi) in zip(limits, trim, strict=True)):
            raise ValueError(_DOMAIN_ERROR)
        wires.append((OpeningBounds((u0, v0), (u1, v1)), adaptors))
    if not wires:
        raise ValueError(_DOMAIN_ERROR)
    return padding, tuple(wires)


def opened_spline_support(face):
    opened = SurfaceBody(face)
    support = _support(native_spline_outer(opened), generated=False)
    padding, wires = native_opening_wires(face, support)
    shapes = []
    for bounds, adaptors in wires:
        ellipse = _native_closed_ellipse(adaptors[0], bounds, padding) if len(adaptors) == 1 else None
        polygon = _native_convex_polygon(adaptors, bounds, padding) if ellipse is None else None
        shapes.append(ellipse or polygon or bounds)
    return support, tuple(shapes)


def certify_opening_clearance(span, coordinates, boxes, split, depth=0):
    """Prove that the entire rational span stays outside every certified opening.

    Fully closed native conic trims use a UV disk test. Simple linear
    trims use supporting lines or certified triangles; all other holes
    use enclosing boxes. A midpoint can
    never accept a span that has unsafe control hulls.
    """
    points = tuple(coordinates(point) for point in span.poles)
    pending = tuple(box for box in boxes if not box.separates(points))
    if not pending:
        yield span
        return
    if depth >= 16 or any(not box.separates((point,)) for point in (points[0], points[-1]) for box in pending):
        raise ValueError(_BOUNDARY_ERROR)
    for part in split(span, .5):
        yield from certify_opening_clearance(part, coordinates, pending, split, depth + 1)
