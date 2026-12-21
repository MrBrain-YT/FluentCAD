"""Extend a trimmed tensor-product face on its exact existing B-rep support."""

from dataclasses import dataclass
from math import hypot, isclose, isfinite

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.Geom import Geom_BezierSurface, Geom_BSplineSurface, Geom_RectangularTrimmedSurface
from OCP.GeomAbs import GeomAbs_Line
from OCP.GeomAdaptor import GeomAdaptor_Curve
from OCP.Standard import Standard_Failure
from OCP.TopLoc import TopLoc_Location


EXTEND_PARAMETRIC_SURFACE_KIND = 'extend_parametric_surface'
TRIM_PARAMETRIC_SURFACE_KIND = 'trim_parametric_surface'
PARAMETRIC_SURFACE_EXTEND_VERSION = 315
_SIDES = ('u_min', 'u_max', 'v_min', 'v_max')
_UV_EPS = 2.e-9
_LENGTH_EPS = 1.e-7
_DOMAIN_ERROR = 'Choose a rectangular trim on a finite nonperiodic spline surface.'
_LIMIT_ERROR = 'The requested extension exceeds the unused original surface support.'


@dataclass(frozen=True)
class SurfaceExtent:
    side: str
    edge: cad.Edge
    available_mm: float


@dataclass(frozen=True)
class _Support:
    face: cad.Face
    geometry: object
    location: object
    domain: tuple
    trim: tuple
    edges: dict


def _bounds(raw):
    values = tuple(raw)
    if (len(values) != 4 or not all(isfinite(x) and abs(x) <= 1.e8 for x in values)
            or not values[1] > values[0] + _UV_EPS or not values[3] > values[2] + _UV_EPS):
        raise ValueError(_DOMAIN_ERROR)
    return values


def _uv_scale(domain):
    return min(1000., max(1., domain[1] - domain[0], domain[3] - domain[2])) * _UV_EPS


def _trim_edges(face, trim, tol):
    edges = tuple(face.edges())
    if not face.outer_wire().is_closed or face.inner_wires() or len(edges) != 4:
        raise ValueError(_DOMAIN_ERROR)
    sides = {}
    u0, u1, v0, v1 = trim
    for edge in edges:
        pcurve = BRepAdaptor_Curve2d(edge.wrapped, face.wrapped)
        if pcurve.GetType() != GeomAbs_Line:
            raise ValueError('Each spline extension edge must be a complete native iso-parameter segment.')
        a, b = pcurve.Value(pcurve.FirstParameter()), pcurve.Value(pcurve.LastParameter())
        u, v = tuple(sorted((a.X(), b.X()))), tuple(sorted((a.Y(), b.Y())))
        if abs(u[1] - u[0]) <= tol and max(abs(v[0] - v0), abs(v[1] - v1)) <= tol:
            candidates = [i for i in (0, 1) if abs(u[0] - trim[i]) <= tol]
        elif abs(v[1] - v[0]) <= tol and max(abs(u[0] - u0), abs(u[1] - u1)) <= tol:
            candidates = [i for i in (2, 3) if abs(v[0] - trim[i]) <= tol]
        else:
            candidates = []
        if len(candidates) != 1 or candidates[0] in sides:
            raise ValueError('The spline trim does not identify four distinct native extension edges.')
        sides[candidates[0]] = edge
    return {_SIDES[i]: sides[i] for i in range(4)}


def _support(body):
    from UI.model.surface_body import SurfaceBody

    if not isinstance(body, SurfaceBody) or not body.face.is_valid:
        raise ValueError(_DOMAIN_ERROR)
    face = body.face
    location = TopLoc_Location()
    geometry = BRep_Tool.Surface_s(face.wrapped, location)
    # A rectangular wrapper intentionally bounds its mathematical surface.
    # Its basis is the existing untrimmed support, not a fitted substitute.
    if isinstance(geometry, Geom_RectangularTrimmedSurface):
        geometry = geometry.BasisSurface()
    if (not isinstance(geometry, (Geom_BezierSurface, Geom_BSplineSurface))
            or geometry.IsUPeriodic() or geometry.IsVPeriodic()
            or geometry.IsUClosed() or geometry.IsVClosed()
            or abs(location.Transformation().ScaleFactor() - 1.) > 1.e-9):
        raise ValueError(_DOMAIN_ERROR)
    domain = _bounds(geometry.Bounds())
    trim = _bounds(BRepTools.UVBounds_s(face.wrapped))
    tol = _uv_scale(domain)
    if any((value < bound - tol if i % 2 == 0 else value > bound + tol)
           for i, (value, bound) in enumerate(zip(trim, domain, strict=True))):
        raise ValueError(_DOMAIN_ERROR)
    edges = _trim_edges(face, trim, tol)
    return _Support(face, geometry, location, domain, trim, edges)


def _distance_path(support, side):
    if side not in _SIDES:
        raise ValueError('Choose a native spline extension edge.')
    index = _SIDES.index(side)
    start, stop = support.trim[index], support.domain[index]
    tol = _uv_scale(support.domain)
    sign = -1. if index % 2 == 0 else 1.
    if (stop - start) * sign <= tol:
        return None
    u0, u1, v0, v1 = support.trim
    # Distance is measured along the exact iso-curve through the midpoint
    # of the selected parameter edge, in world millimetres. It is not a
    # chord, and the same distance need not hold near the corner stations.
    curve = (support.geometry.VIso((v0 + v1) / 2.) if index < 2 else support.geometry.UIso((u0 + u1) / 2.))
    if curve is None:
        return None
    arc = GeomAdaptor_Curve(curve, min(start, stop), max(start, stop))
    length = GCPnts_AbscissaPoint.Length_s(arc, min(start, stop), max(start, stop), _LENGTH_EPS)
    if not isfinite(length) or length <= 2 * _LENGTH_EPS:
        return None
    return index, start, stop, sign, arc, length


def _destination(path, distance):
    index, start, stop, sign, arc, available = path
    if distance > available + _LENGTH_EPS:
        raise ValueError(_LIMIT_ERROR)
    if abs(distance - available) <= _LENGTH_EPS:
        return index, stop
    value = GCPnts_AbscissaPoint(_LENGTH_EPS, arc, sign * distance, start)
    if not value.IsDone():
        raise ValueError('Could not measure the extension along its native spline station.')
    target = value.Parameter()
    if not min(start, stop) < target < max(start, stop):
        raise ValueError(_LIMIT_ERROR)
    measured = GCPnts_AbscissaPoint.Length_s(arc, min(start, target), max(start, target), _LENGTH_EPS)
    if not isclose(distance, measured, abs_tol=4 * _LENGTH_EPS, rel_tol=1.e-8):
        raise ValueError('Could not measure the extension along its native spline station.')
    return index, target


def parametric_extension_edges(body):
    try:
        support = _support(body)
        choices = tuple(SurfaceExtent(side, support.edges[side], path[-1])
                        for side in _SIDES if (path := _distance_path(support, side)) is not None)
    except Standard_Failure as error:
        raise ValueError(_DOMAIN_ERROR) from error
    if not choices:
        raise ValueError('None of the selected spline edges has unused original support.')
    return choices


def _build_face(support, bounds, *, growing):
    builder = BRepBuilderAPI_MakeFace(support.geometry, *bounds, _LENGTH_EPS)
    if not builder.IsDone():
        raise ValueError('Could not build the extended spline trim on the original support.')
    native = builder.Face()
    native.Location(support.location)
    native.Orientation(support.face.wrapped.Orientation())
    result = cad.Face(native)
    area = result.area
    change = area - support.face.area if growing else support.face.area - area
    if not result.is_valid or not isfinite(area) or area <= 1.e-9 or change <= 1.e-9:
        raise ValueError('The requested spline range did not create a valid change in surface area.')
    _trim_edges(result, bounds, _uv_scale(support.domain))
    analyzer = BOPAlgo_ArgumentAnalyzer()
    analyzer.SetShape1(native)
    analyzer.SelfInterMode = True
    analyzer.StopOnFirstFaulty = True
    analyzer.SetUseOBB(True)
    analyzer.SetRunParallel(False)
    analyzer.Perform()
    if analyzer.HasFaulty():
        raise ValueError('The extended spline trim self-intersects.')
    return result


def extend_parametric_surface(body, side, distance):
    from UI.model.surface_body import SurfaceBody

    if type(distance) not in (int, float) or not isfinite(distance) or not 1.e-6 <= distance <= 1.e6:
        raise ValueError('Enter an extension distance between 0.000001 and 1000000 mm.')
    try:
        support = _support(body)
        path = _distance_path(support, side)
        if path is None:
            raise ValueError(_LIMIT_ERROR)
        index, new_limit = _destination(path, distance)
        bounds = list(support.trim)
        bounds[index] = new_limit
        return SurfaceBody(_build_face(support, bounds, growing=True), EXTEND_PARAMETRIC_SURFACE_KIND)
    except Standard_Failure as error:
        raise ValueError('Could not build the extended spline trim on the original support.') from error



def trim_parametric_surface(body, limits):
    """Keep a strict rectangle given by fractions of the current trim range."""
    from UI.model.surface_body import SurfaceBody

    valid = (isinstance(limits, (tuple, list)) and len(limits) == 4
             and all(type(value) in (int, float) and isfinite(value) for value in limits))
    if (not valid or not 0. <= limits[0] < limits[1] <= 1. or not 0. <= limits[2] < limits[3] <= 1.
            or min(limits[1] - limits[0], limits[3] - limits[2]) < 1.e-5
            or tuple(limits) == (0., 1., 0., 1.)):
        raise ValueError('Choose a smaller nonempty range between 0 and 100 percent in U and V.')
    try:
        support = _support(body)
        u0, u1, v0, v1 = support.trim
        u_min, u_max, v_min, v_max = limits
        bounds = [u0 + (u1 - u0) * u_min, u0 + (u1 - u0) * u_max,
                  v0 + (v1 - v0) * v_min, v0 + (v1 - v0) * v_max]
        return SurfaceBody(_build_face(support, bounds, growing=False), TRIM_PARAMETRIC_SURFACE_KIND)
    except Standard_Failure as error:
        raise ValueError('Could not build the smaller trim on the original spline support.') from error


def parametric_extension_strip(original, extended, side):
    """Return just the newly added part on the same support for preview."""
    if side not in _SIDES:
        raise ValueError('Choose a native spline extension edge.')
    old, new = _support(original), _support(extended)
    index = _SIDES.index(side)
    if any(not isclose(a, b, abs_tol=_uv_scale(old.domain), rel_tol=0.) for i, (a, b) in
           enumerate(zip(old.trim, new.trim, strict=True)) if i != index):
        raise ValueError('The spline extension changed an unrelated boundary.')
    bounds = list(new.trim)
    bounds[index ^ 1] = old.trim[index]
    builder = BRepBuilderAPI_MakeFace(old.geometry, *bounds, _LENGTH_EPS)
    if not builder.IsDone():
        raise ValueError('Could not preview the added spline strip.')
    native = builder.Face()
    native.Location(old.location)
    native.Orientation(old.face.wrapped.Orientation())
    return cad.Face(native)


def parametric_trim_edges(body):
    return _support(body).edges


def rebuild_parametric_surface(source, kind, args, number):
    if kind == EXTEND_PARAMETRIC_SURFACE_KIND and set(args) == {'side', 'distance'}:
        return extend_parametric_surface(source, args['side'], number(args['distance']))
    if kind == TRIM_PARAMETRIC_SURFACE_KIND and set(args) == {'ranges'}:
        return trim_parametric_surface(source, args['ranges'])
    raise ValueError('Invalid native spline trim or extension settings.')
