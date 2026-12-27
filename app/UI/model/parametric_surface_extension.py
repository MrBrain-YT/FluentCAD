"""Extend a trimmed tensor-product face on its exact existing B-rep support."""

from dataclasses import dataclass
from math import hypot, isclose, isfinite, tau

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.Geom import (Geom_BezierSurface, Geom_BSplineSurface, Geom_RectangularTrimmedSurface,
                      Geom_SurfaceOfLinearExtrusion,Geom_SurfaceOfRevolution)
from OCP.GeomAbs import GeomAbs_Line
from OCP.GeomAdaptor import GeomAdaptor_Curve
from OCP.Standard import Standard_Failure
from OCP.TopLoc import TopLoc_Location


EXTEND_PARAMETRIC_SURFACE_KIND = 'extend_parametric_surface'
TRIM_PARAMETRIC_SURFACE_KIND = 'trim_parametric_surface'
PARAMETRIC_SURFACE_EXTEND_VERSION = 315
MULTI_SURFACE_EXTENSION = 'extended_edges'
MULTI_SURFACE_EXTENSION_ARCHIVE = 424
GENERATED_SURFACE_RANGE='generated_surface_range'
GENERATED_SURFACE_RANGE_ARCHIVE=378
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
    generated: bool = False


def _bounds(raw):
    values = tuple(raw)
    if (len(values) != 4 or not all(isfinite(x) and abs(x) <= 1.e8 for x in values)
            or not values[1] > values[0] + _UV_EPS or not values[3] > values[2] + _UV_EPS):
        raise ValueError(_DOMAIN_ERROR)
    return values


def _uv_scale(domain):
    return min(1000., max(1., domain[1] - domain[0], domain[3] - domain[2])) * _UV_EPS


def _trim_edges(face, trim, tol, *, wire=None):
    if wire is None:
        if face.inner_wires():
            raise ValueError(_DOMAIN_ERROR)
        wire = face.outer_wire()
    edges = tuple(wire.edges())
    if not wire.is_closed or len(edges) != 4:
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


def is_generated_surface(body):
    return getattr(getattr(body,'face',None),'geom_type',None) in (cad.GeomType.EXTRUSION,cad.GeomType.REVOLUTION)


def _generated_domain(geometry,trim):
    u0,u1,v0,v1=trim
    if isinstance(geometry,Geom_SurfaceOfLinearExtrusion):
        # The axial direction is mathematically infinite. Limit any one
        # operation to the application's explicit 1e6 mm travel budget.
        # The original generator's parameter range is still finite.
        basis=geometry.BasisCurve()
        return _bounds((basis.FirstParameter(),basis.LastParameter(),v0-1.e6,v1+1.e6))
    if isinstance(geometry,Geom_SurfaceOfRevolution):
        if u1-u0>=tau-1.e-6:
            raise ValueError('Choose an open rectangular revolution trim below a full turn.')
        basis=geometry.BasisCurve()
        # A partial revolution may grow around either angular edge,
        # including across parameter zero, but never overlap its own seam.
        return _bounds((u1-tau+1.e-6,u0+tau-1.e-6,basis.FirstParameter(),basis.LastParameter()))
    raise ValueError('Choose a native extrusion or revolution face with a rectangular trim.')


def _certify_generated_face(face,trim):
    from UI.model.generated_isocurve_support import certify_generated_surface_range

    certify_generated_surface_range(face,((trim[0],trim[1]),(trim[2],trim[3])))


def _support(body, *, generated=False):
    from UI.model.surface_body import SurfaceBody

    if not isinstance(body, SurfaceBody) or not body.face.is_valid:
        raise ValueError(_DOMAIN_ERROR)
    face = body.face
    location = TopLoc_Location()
    geometry = BRep_Tool.Surface_s(face.wrapped, location)
    # A rectangular wrapper intentionally bounds its mathematical surface.
    # Its basis is the existing untrimmed support, not a fitted substitute.
    while isinstance(geometry, Geom_RectangularTrimmedSurface):
        geometry = geometry.BasisSurface()
    if abs(location.Transformation().ScaleFactor()-1.)>1.e-9:
        raise ValueError(_DOMAIN_ERROR)
    trim = _bounds(BRepTools.UVBounds_s(face.wrapped))
    if generated:
        if not is_generated_surface(body):
            raise ValueError('Choose a native extrusion or revolution face with a rectangular trim.')
        domain=_generated_domain(geometry,trim)
        _certify_generated_face(face,trim)
    else:
        if (not isinstance(geometry, (Geom_BezierSurface, Geom_BSplineSurface))
                or geometry.IsUPeriodic() or geometry.IsVPeriodic()
                or geometry.IsUClosed() or geometry.IsVClosed()):
            raise ValueError(_DOMAIN_ERROR)
        domain=_bounds(geometry.Bounds())
    tol = _uv_scale(domain)
    if any((value < bound - tol if i % 2 == 0 else value > bound + tol)
           for i, (value, bound) in enumerate(zip(trim, domain, strict=True))):
        raise ValueError(_DOMAIN_ERROR)
    edges = _trim_edges(face, trim, tol)
    return _Support(face, geometry, location, domain, trim, edges, generated)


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


PRESERVE_SPLINE_RANGE_HOLES='preserve_spline_range_holes'
PRESERVE_SPLINE_RANGE_HOLES_ARCHIVE=396


def _range_outline(body,generated,preserve_holes):
    if preserve_holes:
        if generated:
            raise ValueError('Preserving trim holes here requires a native Bézier or B-spline face.')
        from UI.model.restore_spline_domain import native_spline_outer
        return native_spline_outer(body)
    return body


def parametric_extension_edges(body,*,generated=False,preserve_holes=False):
    try:
        support = _support(_range_outline(body,generated,preserve_holes),generated=generated)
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
    if support.generated:
        actual=_bounds(BRepTools.UVBounds_s(native))
        expected=list(bounds)
        if isinstance(support.geometry,Geom_SurfaceOfRevolution):
            # OCC may shift a partial periodic chart by a whole turn.
            shift=round((actual[0]-expected[0])/tau)*tau
            expected[0]+=shift
            expected[1]+=shift
        if any(abs(a-b)>_uv_scale(support.domain) for a,b in zip(actual,expected,strict=True)):
            raise ValueError('The generated surface changed the requested native parameter range.')
        bounds=actual
        _certify_generated_face(result,bounds)
    area = result.area
    change = area - support.face.area if growing else support.face.area - area
    if not result.is_valid or not isfinite(area) or area <= 1.e-9 or change <= 1.e-9:
        raise ValueError('The requested spline range did not create a valid change in surface area.')
    _trim_edges(result, bounds, _uv_scale(support.domain))
    # Generated supports have a stronger whole-domain injectivity proof
    # (above) than OCC's general approximate face/edge self-intersection
    # check, which can falsely reject native rational ruled trims.
    if support.generated:
        return result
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


def extend_parametric_surface(body, side, distance,*,generated=False,preserve_holes=False):
    from UI.model.surface_body import SurfaceBody

    if preserve_holes:
        _range_outline(body,generated,True)
        from UI.model.restore_spline_domain import edit_native_spline_outer
        return edit_native_spline_outer(body,lambda outer:extend_parametric_surface(outer,side,distance).face,
                                        EXTEND_PARAMETRIC_SURFACE_KIND)

    if type(distance) not in (int, float) or not isfinite(distance) or not 1.e-6 <= distance <= 1.e6:
        raise ValueError('Enter an extension distance between 0.000001 and 1000000 mm.')
    try:
        support = _support(body,generated=generated)
        path = _distance_path(support, side)
        if path is None:
            raise ValueError(_LIMIT_ERROR)
        index, new_limit = _destination(path, distance)
        bounds = list(support.trim)
        bounds[index] = new_limit
        return SurfaceBody(_build_face(support, bounds, growing=True), EXTEND_PARAMETRIC_SURFACE_KIND)
    except Standard_Failure as error:
        raise ValueError('Could not build the extended spline trim on the original support.') from error



def _extension_choices(rows):
    if not isinstance(rows, (tuple, list)) or not 2 <= len(rows) <= len(_SIDES):
        raise ValueError('Choose two to four distinct spline extension edges.')
    result = {}
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'side', 'distance'}
                or not isinstance(row['side'], str) or row['side'] not in _SIDES
                or row['side'] in result or type(row['distance']) not in (int, float, str)):
            raise ValueError('Choose two to four distinct spline extension edges.')
        result[row['side']] = row['distance']
    return result


def extend_parametric_edges(body, rows, *, generated=False, preserve_holes=False):
    """Measure and extend each edge in the original chart, atomically."""
    from UI.model.surface_body import SurfaceBody

    distances = _extension_choices(rows)
    if any(type(distance) not in (int, float) or not isfinite(distance) or not 1.e-6 <= distance <= 1.e6
           for distance in distances.values()):
        raise ValueError('Enter an extension distance between 0.000001 and 1000000 mm.')
    if preserve_holes:
        _range_outline(body, generated, True)
        from UI.model.restore_spline_domain import edit_native_spline_outer

        return edit_native_spline_outer(body, lambda outer: extend_parametric_edges(outer, rows).face,
                                        EXTEND_PARAMETRIC_SURFACE_KIND)
    try:
        support = _support(body, generated=generated)
        bounds = list(support.trim)
        for side in _SIDES:
            if side not in distances:
                continue
            path = _distance_path(support, side)
            if path is None:
                raise ValueError(_LIMIT_ERROR)
            index, parameter = _destination(path, distances[side])
            bounds[index] = parameter
        if isinstance(support.geometry, Geom_SurfaceOfRevolution) and bounds[1] - bounds[0] > tau - 1.e-6:
            raise ValueError('The combined extensions would overlap the revolution seam.')
        return SurfaceBody(_build_face(support, bounds, growing=True), EXTEND_PARAMETRIC_SURFACE_KIND)
    except Standard_Failure as error:
        raise ValueError('Could not build the extended spline trim on the original support.') from error


def parametric_extension_strips(original, extended, rows, *, generated=False, preserve_holes=False):
    """Return disjoint native preview strips. U strips own the new corners."""
    sides = _extension_choices(rows)
    old = _support(_range_outline(original, generated, preserve_holes), generated=generated)
    new = _support(_range_outline(extended, generated, preserve_holes), generated=generated)
    before, after = old.trim, list(new.trim)
    if isinstance(old.geometry, Geom_SurfaceOfRevolution):
        shift = round((sum(before[:2]) - sum(after[:2])) / (2. * tau)) * tau
        after[0] += shift
        after[1] += shift
    tolerance = _uv_scale(old.domain)
    for i, side in enumerate(_SIDES):
        change = (after[i] - before[i]) * (-1. if i % 2 == 0 else 1.)
        if (side in sides and change <= 0.) or (side not in sides and abs(change) > tolerance):
            raise ValueError('The spline extension changed an unrelated boundary.')
    strips = []
    for i, side in enumerate(_SIDES):
        if side not in sides:
            continue
        bounds = list(after if i < 2 else before)
        bounds[i] = after[i]
        bounds[i ^ 1] = before[i]
        maker = BRepBuilderAPI_MakeFace(old.geometry, *bounds, _LENGTH_EPS)
        if not maker.IsDone():
            raise ValueError('Could not preview the added spline strip.')
        native = maker.Face()
        native.Location(old.location)
        native.Orientation(old.face.wrapped.Orientation())
        face = cad.Face(native)
        if not face.is_valid:
            raise ValueError('Could not preview the added spline strip.')
        strips.append(face)
    from UI.model.split_face_review import native_face_area

    increase = native_face_area(new.face) - native_face_area(old.face)
    if not isclose(sum(native_face_area(face) for face in strips), increase, rel_tol=5.e-7, abs_tol=1.e-7):
        raise ValueError('The preview strips do not cover the added surface range.')
    return tuple(strips)


def trim_parametric_surface(body, limits,*,generated=False,preserve_holes=False):
    """Keep a strict rectangle given by fractions of the current trim range."""
    from UI.model.surface_body import SurfaceBody

    if preserve_holes:
        _range_outline(body,generated,True)
        from UI.model.restore_spline_domain import edit_native_spline_outer
        return edit_native_spline_outer(body,lambda outer:trim_parametric_surface(outer,limits).face,
                                        TRIM_PARAMETRIC_SURFACE_KIND)

    valid = (isinstance(limits, (tuple, list)) and len(limits) == 4
             and all(type(value) in (int, float) and isfinite(value) for value in limits))
    if (not valid or not 0. <= limits[0] < limits[1] <= 1. or not 0. <= limits[2] < limits[3] <= 1.
            or min(limits[1] - limits[0], limits[3] - limits[2]) < 1.e-5
            or tuple(limits) == (0., 1., 0., 1.)):
        raise ValueError('Choose a smaller nonempty range between 0 and 100 percent in U and V.')
    try:
        support = _support(body,generated=generated)
        u0, u1, v0, v1 = support.trim
        u_min, u_max, v_min, v_max = limits
        bounds = [u0 + (u1 - u0) * u_min, u0 + (u1 - u0) * u_max,
                  v0 + (v1 - v0) * v_min, v0 + (v1 - v0) * v_max]
        return SurfaceBody(_build_face(support, bounds, growing=False), TRIM_PARAMETRIC_SURFACE_KIND)
    except Standard_Failure as error:
        raise ValueError('Could not build the smaller trim on the original spline support.') from error


def parametric_extension_strip(original, extended, side,*,generated=False,preserve_holes=False):
    """Return just the newly added part on the same support for preview."""
    if side not in _SIDES:
        raise ValueError('Choose a native spline extension edge.')
    old=_support(_range_outline(original,generated,preserve_holes),generated=generated)
    new=_support(_range_outline(extended,generated,preserve_holes),generated=generated)
    index = _SIDES.index(side)
    aligned=list(new.trim)
    if generated and isinstance(old.geometry,Geom_SurfaceOfRevolution):
        fixed=1 if index==0 else 0
        shift=round((old.trim[fixed]-aligned[fixed])/tau)*tau
        aligned[0]+=shift
        aligned[1]+=shift
    if any(not isclose(a, b, abs_tol=_uv_scale(old.domain), rel_tol=0.) for i, (a, b) in
           enumerate(zip(old.trim, aligned, strict=True)) if i != index):
        raise ValueError('The spline extension changed an unrelated boundary.')
    bounds = aligned
    bounds[index ^ 1] = old.trim[index]
    builder = BRepBuilderAPI_MakeFace(old.geometry, *bounds, _LENGTH_EPS)
    if not builder.IsDone():
        raise ValueError('Could not preview the added spline strip.')
    native = builder.Face()
    native.Location(old.location)
    native.Orientation(old.face.wrapped.Orientation())
    return cad.Face(native)


def parametric_trim_edges(body,*,generated=False,preserve_holes=False):
    return _support(_range_outline(body,generated,preserve_holes),generated=generated).edges


def generated_range_used(args):
    if GENERATED_SURFACE_RANGE not in args:
        return False
    if args[GENERATED_SURFACE_RANGE] is not True:
        raise ValueError('Invalid native generated surface range settings.')
    return True


def rebuild_parametric_surface(source, kind, args, number):
    generated=generated_range_used(args)
    marker={GENERATED_SURFACE_RANGE} if generated else set()
    preserve=PRESERVE_SPLINE_RANGE_HOLES in args
    if preserve:
        if generated or args[PRESERVE_SPLINE_RANGE_HOLES] is not True:
            raise ValueError('Invalid native spline trim hole preservation settings.')
        marker.add(PRESERVE_SPLINE_RANGE_HOLES)
    if kind == EXTEND_PARAMETRIC_SURFACE_KIND and set(args) == {MULTI_SURFACE_EXTENSION} | marker:
        distances = _extension_choices(args[MULTI_SURFACE_EXTENSION])
        rows = [{'side': side, 'distance': number(distances[side])} for side in _SIDES if side in distances]
        return extend_parametric_edges(source, rows, generated=generated, preserve_holes=preserve)
    if kind == EXTEND_PARAMETRIC_SURFACE_KIND and set(args) == {'side', 'distance'}|marker:
        return extend_parametric_surface(source, args['side'], number(args['distance']),generated=generated,preserve_holes=preserve)
    if kind == TRIM_PARAMETRIC_SURFACE_KIND and set(args) == {'ranges'}|marker:
        return trim_parametric_surface(source, args['ranges'],generated=generated,preserve_holes=preserve)
    raise ValueError('Invalid native spline trim or extension settings.')
