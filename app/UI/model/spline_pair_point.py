"""Unique transverse contact of two bounded native spline edges on certified planes."""

import math

import build123d as cad
import numpy as np
from OCP.Geom import Geom_TrimmedCurve
from OCP.Geom2dAPI import Geom2dAPI_InterCurveCurve, Geom2dAPI_ProjectPointOnCurve
from OCP.GeomAPI import GeomAPI
from OCP.GeomConvert import GeomConvert
from OCP.Standard import Standard_Failure
from OCP.StdFail import StdFail_NotDone
from OCP.gp import gp_Dir, gp_Pln

from UI.model.curve_spans import native_curve
from UI.model.spline_edge_plane_point import SPLINE_POINT_EDGES
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.conic_spline_point import _transverse_roots
from UI.model.spline_edge_plane_point import _canonical_spline_hits, _point_on_span


POINT_TWO_NATIVE_SPLINES = 'point_two_native_splines'
TWO_NATIVE_SPLINE_POINT_ARCHIVE = 681
_LIMIT = 64
_MISS = 'The selected finite splines do not intersect.'
_UNCERTAIN = 'Overlapping or near-tangent native splines do not define a stable intersection point.'


def _finite_bspline(edge):
    if (not isinstance(edge, cad.Edge) or edge.geom_type not in SPLINE_POINT_EDGES
            or edge.is_closed or not edge.is_valid):
        raise ValueError('Select two valid open native Bézier or B-spline edges.')
    source, a, b = native_curve(edge)
    if (not math.isfinite(a) or not math.isfinite(b) or not 1.e-10 < b-a
            or not 1 <= source.Degree() <= 8 or not 2 <= source.NbPoles() <= _LIMIT):
        raise ValueError('The selected spline edges exceed the native intersection bounds.')
    curve = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(source, a, b))
    controls = np.asarray([curve.Pole(i).Coord() for i in range(1, curve.NbPoles()+1)])
    weights = np.asarray([curve.Weight(i) for i in range(1, curve.NbPoles()+1)])
    if (len(controls) > _LIMIT or curve.NbKnots() > 25 or not np.isfinite(controls).all()
            or np.max(np.abs(controls)) > 1.e5 or not np.isfinite(weights).all()
            or np.min(weights) < 1.e-6 or np.max(weights) / np.min(weights) > 1.e6):
        raise ValueError('The selected spline edges exceed the native intersection bounds.')
    return curve, controls


def _shared_plane(all_controls, *, optional=False):
    # For positive weights, every curve point lies in the finite native
    # control hull, so testing its poles bounds the complete input, not samples.
    center = all_controls.mean(axis=0)
    relative = all_controls-center
    _, singular, frame = np.linalg.svd(relative, full_matrices=False)
    if singular[1] <= max(1.e-7, 1.e-9*singular[0]):
        raise ValueError('The two native splines do not define a stable common plane.')
    normal = frame[-1]
    tol = max(1.e-10, 64.*math.ulp(max(1., float(np.max(np.abs(all_controls))))))
    if np.max(np.abs(relative@normal)) > tol:
        if optional:
            return None
        raise ValueError('Each selected native spline must lie on its own stable plane.')
    return gp_Pln(cad.Vector(center).to_pnt(), gp_Dir(*map(float, normal)))


def _derivative(curve, parameter):
    vector = np.asarray(curve.DN(parameter, 1).Coord())
    length = float(np.linalg.norm(vector))
    if not np.isfinite(vector).all() or length <= 1.e-8:
        raise ValueError(_UNCERTAIN)
    return vector/length


def _unique_parameter(flat, point):
    a,b = flat.FirstParameter(),flat.LastParameter()
    tol = 2.e-8
    projection = Geom2dAPI_ProjectPointOnCurve(point,flat,a,b)
    params = [projection.Parameter(i) for i in range(1,projection.NbPoints()+1) if projection.Distance(i) <= tol]
    params.extend(t for t in (a,b) if flat.Value(t).Distance(point) <= tol)
    params = sorted(params)
    if not params or not all(math.isfinite(t) for t in params):
        raise ValueError(_UNCERTAIN)
    if params[-1]-params[0] > 1.e-9*max(1.,b-a):
        raise ValueError(_UNCERTAIN)
    return params[len(params)//2]


def _bounded_plane_crossings(edge, plane, tol):
    normal = cad.Vector(plane.Axis().Direction().Coord())
    center = cad.Vector(plane.Location().Coord())
    spans = _convert_edge(edge)
    if len(spans) > 24 or any(len(span.poles) > 9 for span in spans):
        raise ValueError('The selected spline edges exceed the native intersection bounds.')
    candidates = []
    for index, span in enumerate(spans):
        signed = np.asarray([(pole-center).dot(normal) for pole in span.poles])
        weights = np.asarray(span.weights)
        if (not np.isfinite(signed).all() or not np.isfinite(weights).all()
                or np.min(weights) < 1.e-6):
            raise ValueError(_UNCERTAIN)
        if np.max(np.abs(signed)) <= tol:
            raise ValueError(_UNCERTAIN)
        if np.min(signed) > tol or np.max(signed) < -tol:
            continue
        numerator = signed * weights
        uncertainty = max(tol * np.min(weights), 64. * math.ulp(float(np.max(np.abs(numerator)))))
        locations = _transverse_roots(numerator, uncertainty)
        for t in locations:
            point = _point_on_span(span,t)
            if abs((point-center).dot(normal)) > 2.*tol:
                raise ValueError(_UNCERTAIN)
            candidates.append((index,t,point))
    return _canonical_spline_hits(edge,len(spans),candidates,tol)


def _nonparallel_spline_contact(edges, native):
    planes = [_shared_plane(controls) for _,controls in native]
    normals = [cad.Vector(p.Axis().Direction().Coord()) for p in planes]
    parallel = normals[0].cross(normals[1]).length
    if parallel < 1.e-6:
        raise ValueError('The selected splines occupy separate or nearly parallel planes.')
    extent = max(float(np.max(np.abs(c))) for _,c in native)
    tol = max(2.e-10, 64.*math.ulp(max(1.,extent)))
    left,right = [_bounded_plane_crossings(edge, plane,tol)
                  for edge,plane in zip(edges,planes[::-1],strict=True)]
    matches = []
    for _,_,p in left:
        for _,_,q in right:
            distance = (p-q).length
            if distance <= 2.e-8:
                matches.append((p+q)*.5)
            elif distance <= 2.e-7:
                raise ValueError(_UNCERTAIN)
    if not matches:
        raise ValueError(_MISS)
    if len(matches) != 1:
        raise ValueError('The selected finite spline edges intersect at more than one station.')
    marker = cad.Vertex(matches[0])
    if max(edge.distance_to(marker) for edge in edges) > 1.e-7:
        raise ValueError('Could not verify the point on both original finite spline edges.')
    return matches[0]


def point_through_two_native_splines(first, second):
    if isinstance(first, cad.Edge) and isinstance(second, cad.Edge) and first.is_same(second):
        raise ValueError('Select two different native spline edges.')
    try:
        native = [_finite_bspline(edge) for edge in (first,second)]
        plane = _shared_plane(np.concatenate([controls for _, controls in native],axis=0), optional=True)
        if plane is None:
            return _nonparallel_spline_contact((first,second),native)
        flat = [GeomAPI.To2d_s(curve,plane) for curve,_ in native]
        result = Geom2dAPI_InterCurveCurve(*flat, 1.e-9)
        if result.NbSegments():
            raise ValueError(_UNCERTAIN)
        count = result.NbPoints()
        if count == 0:
            raise ValueError(_MISS)
        if count != 1:
            raise ValueError('The selected finite spline edges intersect at more than one station.')
        hit = result.Point(1)
        parameters = tuple(_unique_parameter(curve, hit) for curve in flat)
        contacts = []
        tangents = []
        for ((curve,_),uv) in zip(native,parameters,strict=True):
            a,b = curve.FirstParameter(),curve.LastParameter()
            if not math.isfinite(uv) or not a-1.e-10 <= uv <= b+1.e-10:
                raise ValueError(_MISS)
            u = min(b,max(a,uv))
            contacts.append(cad.Vector(curve.Value(u).Coord()))
            tangents.append(_derivative(curve,u))
        if (contacts[0]-contacts[1]).length > 2.e-8 or np.linalg.norm(np.cross(*tangents)) <= 1.e-5:
            raise ValueError(_UNCERTAIN)
        point = (contacts[0]+contacts[1])*.5
        marker = cad.Vertex(point)
        if max(first.distance_to(marker),second.distance_to(marker)) > 1.e-7:
            raise ValueError('Could not verify the point on both original finite spline edges.')
        return point
    except (Standard_Failure, StdFail_NotDone, np.linalg.LinAlgError) as error:
        raise ValueError(_UNCERTAIN) from error
