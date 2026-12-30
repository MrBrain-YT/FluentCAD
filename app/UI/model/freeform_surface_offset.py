"""Certified regular offsets of bounded polynomial tensor-product surface faces.

The result uses OCC's mathematical Geom_OffsetSurface, not a sampled fit.
The supported domain is deliberately limited: rectangular trims of finite,
nonperiodic, nonrational C2 surfaces with a certified injective planar
projection. Native boundary curves are approximated by OCC within a checked
B-rep tolerance; their pcurves retain the rectangular parameter domain.
"""
from dataclasses import dataclass
from math import hypot, isfinite

import build123d as cad
import numpy as np
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeFace
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_BezierSurface, Geom_BSplineSurface, Geom_OffsetSurface
from OCP.GeomAbs import GeomAbs_BezierCurve, GeomAbs_BSplineCurve, GeomAbs_Line
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.parametric_surface_extension import _support, _uv_scale


FREEFORM_OFFSET_KIND = 'offset_freeform_surface'
FREEFORM_OFFSET_ARCHIVE = 327
FREEFORM_SUPPORT_TYPES = frozenset((cad.GeomType.BEZIER, cad.GeomType.BSPLINE))
MAX_BREP_ERROR = 5.e-6
_MAX_POLES = 32
_MAX_DEGREE = 8
_MAX_DISTANCE = 1.e6
_MARGIN = .75
_DOMAIN_ERROR = 'Choose a finite rectangular nonrational C2 spline face.'
_PROJECTION_ERROR = 'The spline has no certified one-to-one planar projection.'
_DISTANCE_ERROR = 'The requested offset exceeds the certified regular distance of this spline.'
_BOUNDARY_ERROR = 'The native offset could not retain the four exact parameter boundaries within tolerance.'


@dataclass(frozen=True)
class OffsetCertificate:
    support: object
    projection_error: float
    normal_derivative_bound: float
    max_distance: float
    tube_distance: float
    axis_u: tuple
    axis_v: tuple

    def check_distance(self, distance):
        if (type(distance) not in (int, float) or not isfinite(distance)
                or abs(distance) > _MAX_DISTANCE):
            raise ValueError('Enter a finite spline offset within 1000000 mm.')
        if abs(distance) > self.max_distance or (
                self.projection_error + abs(distance)*self.normal_derivative_bound >= _MARGIN):
            raise ValueError(_DISTANCE_ERROR)


def _knots(surface, axis, count, degree, physical_length):
    """Expand the actual full knot vector in physical coordinates."""
    if isinstance(surface, Geom_BezierSurface):
        return np.r_[np.zeros(degree+1), np.full(degree+1, physical_length)]
    unique = getattr(surface, 'Nb' + axis + 'Knots')()
    values = np.asarray([getattr(surface, axis+'Knot')(i) for i in range(1, unique+1)])
    multiplicities = [getattr(surface, axis+'Multiplicity')(i) for i in range(1, unique+1)]
    if (unique < 2 or not np.isfinite(values).all() or np.any(np.diff(values) <= 1.e-10)
            or multiplicities[0] != degree+1 or multiplicities[-1] != degree+1
            or any(not 1 <= m <= degree-2 for m in multiplicities[1:-1])
            or sum(multiplicities) != count+degree+1):
        raise ValueError(_DOMAIN_ERROR)
    scaled = (values-values[0])/(values[-1]-values[0])*physical_length
    if np.min(np.diff(scaled)) <= 1.e-8:
        raise ValueError(_DOMAIN_ERROR)
    return np.repeat(scaled, multiplicities)


def _derivative(poles, knots, degree, axis):
    """Exact polynomial derivative control net and its trimmed knot vector.

    Derivative control vectors bound every derivative in their convex hull;
    this is not a finite sampling estimate.
    """
    if degree <= 0:
        raise ValueError(_DOMAIN_ERROR)
    moved = np.moveaxis(poles, axis, 0)
    count = len(moved)-1
    denominators = knots[degree+1:degree+1+count]-knots[1:count+1]
    if len(denominators) != count or np.any(denominators <= 1.e-10):
        raise ValueError(_DOMAIN_ERROR)
    net = degree*np.diff(moved, axis=0)/denominators[:, None, None]
    if not np.isfinite(net).all():
        raise ValueError(_DOMAIN_ERROR)
    return np.moveaxis(net, 0, axis), knots[1:-1], degree-1


def _max_norm(vectors):
    return float(np.max(np.linalg.norm(vectors, axis=-1)))


def _project(vectors, x, y):
    return np.stack((vectors @ x, vectors @ y), axis=-1)


def _certify(support):
    surface = support.geometry
    if (not isinstance(surface, (Geom_BezierSurface, Geom_BSplineSurface))
            or surface.IsURational() or surface.IsVRational()
            or support.face.wrapped.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED)):
        raise ValueError(_DOMAIN_ERROR)
    nu, nv = surface.NbUPoles(), surface.NbVPoles()
    pu, pv = surface.UDegree(), surface.VDegree()
    # A refined Form Plane can have 32 simple intervals and 35 cubic poles.
    # Retain the original budget for other spline families.
    limit = 35 if pu == pv == 3 and surface.Bounds() == (0., 1., 0., 1.) else _MAX_POLES
    if not (2 <= pu <= _MAX_DEGREE and 2 <= pv <= _MAX_DEGREE
            and pu < nu <= limit and pv < nv <= limit):
        raise ValueError(_DOMAIN_ERROR)
    poles = np.asarray([[surface.Pole(u+1, v+1).Coord() for v in range(nv)] for u in range(nu)])
    if not np.isfinite(poles).all() or np.max(np.abs(poles)) > 1.e8:
        raise ValueError(_DOMAIN_ERROR)
    # Construct a reference orthonormal projection plane from full-support
    # corner chords, and scale both native parameter directions to mm.
    # This also handles a rotated source without assuming global XY.
    poles -= poles[0, 0].copy()
    du, dv = poles[-1, 0], poles[0, -1]
    width = np.linalg.norm(du)
    if not 1.e-4 <= width <= 1.e7:
        raise ValueError(_PROJECTION_ERROR)
    x = du/width
    transverse = dv-x*np.dot(dv, x)
    height = np.linalg.norm(transverse)
    if not 1.e-4 <= height <= 1.e7:
        raise ValueError(_PROJECTION_ERROR)
    y = transverse/height
    ku = _knots(surface, 'U', nu, pu, width)
    kv = _knots(surface, 'V', nv, pv, height)
    u, ku1, pu1 = _derivative(poles, ku, pu, 0)
    v, kv1, pv1 = _derivative(poles, kv, pv, 1)
    uu, _, _ = _derivative(u, ku1, pu1, 0)
    uv, _, _ = _derivative(u, kv, pv, 1)
    vv, _, _ = _derivative(v, kv1, pv1, 1)

    # Every first derivative is a convex combination of derivative poles.
    # A Frobenius bound on the projected Jacobian's departure from I also
    # bounds the spectral norm. It implies a positive lower singular value.
    error = hypot(_max_norm(_project(u, x, y)-[1., 0.]),
                  _max_norm(_project(v, x, y)-[0., 1.]))
    if not isfinite(error) or error >= .45:
        raise ValueError(_PROJECTION_ERROR)
    # |S_u × S_v| >= the positive projected area determinant,
    # whose lower bound is (1-error)^2. For the unit normal of this cross
    # product, |N_u| <= |(S_u × S_v)_u| / |S_u × S_v|.
    # Bound the cross derivatives by the second derivative control nets.
    mu, mv = _max_norm(u), _max_norm(v)
    muu, muv, mvv = _max_norm(uu), _max_norm(uv), _max_norm(vv)
    cross_lower = (1.-error)**2
    normal_bound = hypot((muu*mv + mu*muv)/cross_lower,
                         (muv*mv + mu*mvv)/cross_lower)
    if not isfinite(normal_bound):
        raise ValueError(_PROJECTION_ERROR)
    limit = min(_MAX_DISTANCE, (.74-error)/max(normal_bound, 1.e-15))
    # For any points a,b in the rectangle, integrate the projected offset
    # Jacobian along their segment. Its deviation from I is bounded by
    # error + |distance|*normal_bound < 1. This proves injectivity and
    # excludes cusps/folds over the entire domain, not only sample points.
    # A stronger, separate tubular-neighborhood bound. For X=S(p)+wN(p),
    # |X-S(q)|²-w² >= ((1-error)^2-|w|H)|p-q|², by Taylor's
    # remainder and projected lower Lipschitz bound. Thus S(p) is the
    # unique nearest point of the whole graph. Two normal segments with
    # |w| below this bound cannot intersect, even at different distances.
    hessian = float(np.sqrt(muu*muu + 2.*muv*muv + mvv*mvv))
    tube_limit = min(limit, .8*cross_lower/max(hessian, 1.e-15))
    return OffsetCertificate(support, error, normal_bound, float(limit), float(tube_limit), tuple(x), tuple(y))


def certified_offset_source(face):
    from UI.model.surface_body import SurfaceBody

    if not isinstance(face, cad.Face) or face.geom_type not in FREEFORM_SUPPORT_TYPES:
        raise ValueError(_DOMAIN_ERROR)
    try:
        support = _support(SurfaceBody(face))
        return _certify(support)
    except Standard_Failure as error:
        raise ValueError(_DOMAIN_ERROR) from error


def _curve_poles(curve):
    """Control points of the UV boundary; reject nonlinear/rational detours."""
    kind = curve.GetType()
    if kind == GeomAbs_Line:
        return np.asarray([curve.Value(u).Coord() for u in (curve.FirstParameter(), curve.LastParameter())])
    if kind not in (GeomAbs_BSplineCurve, GeomAbs_BezierCurve):
        raise ValueError(_BOUNDARY_ERROR)
    native = curve.BSpline() if kind == GeomAbs_BSplineCurve else curve.Bezier()
    if native.IsRational() or not 2 <= native.NbPoles() <= 128:
        raise ValueError(_BOUNDARY_ERROR)
    return np.asarray([native.Pole(i).Coord() for i in range(1, native.NbPoles()+1)])


def _verified_boundaries(face, support):
    trim = support.trim
    eps = _uv_scale(support.domain)
    native = face.wrapped
    if (not face.outer_wire().is_closed or face.inner_wires() or len(face.edges()) != 4
            or not np.allclose(BRepTools.UVBounds_s(native), trim, atol=eps, rtol=0.)):
        raise ValueError(_BOUNDARY_ERROR)
    seen = {}
    for edge in face.edges():
        tolerance = BRep_Tool.Tolerance_s(edge.wrapped)
        if (not isfinite(tolerance) or tolerance > MAX_BREP_ERROR or not BRep_Tool.SameParameter_s(edge.wrapped)
                or not BRep_Tool.SameRange_s(edge.wrapped) or edge.length <= 1.e-7):
            raise ValueError(_BOUNDARY_ERROR)
        curve = BRepAdaptor_Curve2d(edge.wrapped, native)
        points = _curve_poles(curve)
        first = np.asarray(curve.Value(curve.FirstParameter()).Coord())
        last = np.asarray(curve.Value(curve.LastParameter()).Coord())
        matches = []
        for axis in (0, 1):
            varying = 1-axis
            interval = trim[2*varying:2*varying+2]
            for side in (0, 1):
                constant = trim[2*axis+side]
                if (np.max(np.abs(points[:, axis]-constant)) <= eps
                        and max(abs(first[axis]-constant), abs(last[axis]-constant)) <= eps
                        and np.allclose(sorted((first[varying], last[varying])), interval, atol=eps, rtol=0.)):
                    direction = 1. if last[varying] > first[varying] else -1.
                    if (np.all(np.diff(points[:, varying])*direction >= -eps)
                            and np.min(points[:, varying]) >= interval[0]-eps
                            and np.max(points[:, varying]) <= interval[1]+eps):
                        matches.append((axis, side))
        if len(matches) != 1 or matches[0] in seen:
            raise ValueError(_BOUNDARY_ERROR)
        seen[matches[0]] = edge
    if len(seen) != 4 or any(BRep_Tool.Tolerance_s(v.wrapped) > MAX_BREP_ERROR for v in face.vertices()):
        raise ValueError(_BOUNDARY_ERROR)
    if not BRepCheck_Analyzer(native, True, False, True).IsValid():
        raise ValueError(_BOUNDARY_ERROR)
    return seen


def _verify_normal_offset(source, offset, distance, support):
    """Independent kernel value/normal checks at every corner and interior samples."""
    old = BRepAdaptor_Surface(source.wrapped, True)
    new = BRepAdaptor_Surface(offset.wrapped, True)
    sign = -1. if source.wrapped.Orientation() == TopAbs_REVERSED else 1.
    u0, u1, v0, v1 = support.trim
    for u in np.linspace(u0, u1, 7):
        for v in np.linspace(v0, v1, 7):
            point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
            old.D1(float(u), float(v), point, du, dv)
            normal = np.cross(du.Coord(), dv.Coord())
            length = np.linalg.norm(normal)
            if not isfinite(length) or length <= 1.e-12:
                raise ValueError(_PROJECTION_ERROR)
            normal *= sign/length
            expected = np.asarray(point.Coord())+distance*normal
            result, ru, rv = gp_Pnt(), gp_Vec(), gp_Vec()
            new.D1(float(u), float(v), result, ru, rv)
            direction = np.cross(ru.Coord(), rv.Coord())
            norm = np.linalg.norm(direction)
            if (not isfinite(norm) or norm <= 1.e-12
                    or np.linalg.norm(np.asarray(result.Coord())-expected) > MAX_BREP_ERROR
                    or abs(np.dot(direction/norm, normal)*sign-1.) > 1.e-7):
                raise ValueError('The spline offset did not retain the requested normal displacement.')


def freeform_offset(face, distance):
    certificate = certified_offset_source(face)
    certificate.check_distance(distance)
    support = certificate.support
    try:
        if distance == 0.:
            copy = BRepBuilderAPI_Copy(face.wrapped, True, False)
            if not copy.IsDone():
                raise ValueError(_BOUNDARY_ERROR)
            result = cad.Face(TopoDS.Face_s(copy.Shape()))
        else:
            signed = -distance if face.wrapped.Orientation() == TopAbs_REVERSED else distance
            geometry = Geom_OffsetSurface(support.geometry.Copy(), signed)
            maker = BRepBuilderAPI_MakeFace(geometry, *support.trim, 1.e-7)
            if not maker.IsDone():
                raise ValueError(_BOUNDARY_ERROR)
            native = maker.Face()
            native.Location(support.location)
            native.Orientation(face.wrapped.Orientation())
            result = cad.Face(native)
        if (result.is_same(face) or not result.is_valid or not isfinite(result.area)
                or result.area <= 1.e-9 or (distance != 0. and result.geom_type != cad.GeomType.OFFSET)):
            raise ValueError(_BOUNDARY_ERROR)
        _verified_boundaries(result, support)
        _verify_normal_offset(face, result, distance, support)
        analyzer = BOPAlgo_ArgumentAnalyzer()
        analyzer.SetShape1(result.wrapped)
        analyzer.SelfInterMode = True
        analyzer.StopOnFirstFaulty = True
        analyzer.SetUseOBB(True)
        analyzer.SetRunParallel(False)
        analyzer.Perform()
        if analyzer.HasFaulty():
            raise ValueError(_DISTANCE_ERROR)
        return result
    except Standard_Failure as error:
        raise ValueError(_BOUNDARY_ERROR) from error


def freeform_solid_reference(graph,index,*,certify=certified_offset_source):
    solid, identity = graph.latest_solid, graph.latest_solid_id
    if solid is None or type(index) is not int or not 0 <= index < len(faces := solid.faces()):
        raise ValueError('Select one supported spline face of the solid.')
    certify(faces[index])
    names = graph.body_names.get(identity)
    ref = make_reference(identity, solid, 'face', index, names, body_frame=True)
    if ref.get('version') != 3 or ref.get('body_frame') is not True:
        raise ValueError('The spline face has no unambiguous body-local identity.')
    ref['track_survivors'] = False
    if resolve_reference(ref, solid, identity, tolerance=1.e-6, body_names=names) != index:
        raise ValueError('The spline face has no unambiguous body-local identity.')
    return identity, ref


def rebuild_freeform_offset(source,identity,settings,names,number,*,build=freeform_offset,kind=FREEFORM_OFFSET_KIND):
    from UI.model.surface_body import SurfaceBody

    if isinstance(source, SurfaceBody) and set(settings) == {'distance'}:
        face = source.face
    elif hasattr(source, 'solids') and source.solids() and set(settings) == {'face', 'distance'}:
        ref = settings['face']
        if (not isinstance(ref, dict) or ref.get('kind') != 'face' or ref.get('version') != 3
                or ref.get('body_frame') is not True or ref.get('track_survivors') is not False):
            raise ValueError('Spline Offset needs a persistent body-local face selection.')
        index = resolve_reference(ref, source, identity, tolerance=1.e-6, body_names=names)
        face = source.faces()[index]
    else:
        raise ValueError('Spline Offset needs one supported spline face or surface body.')
    return SurfaceBody(build(face,number(settings['distance'])),kind)
