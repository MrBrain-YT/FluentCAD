"""Exact intersection of affine-station native sketch curtains.

Two planar curves are extended in their different sketch-normal
directions. The cross of those normals defines a shared station axis.
Affine station spans can be clipped against independent source knots.
Nonlinear station spans may instead share an identical, strictly monotone
station law. Polynomial controls then use a fixed 2×2 linear solve.
Rational spans use the same solve on homogeneous controls with the exact
product of their denominators. Station identities are checked in the
Bernstein basis.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool

from UI.model.parallel_sweep_native import BezierSpan, _spans, certify_monotone_projection
from UI.model.bernstein_section_clipping import finite_extrusion_intervals, restrict_controls
from UI.model.sweep_curved_rail import _split_controls
from UI.model.variable_ring_loft import bernstein_product

EXACT_AFFINE_SKETCH_SECTION = 'curtain_sketch_exact_affine'
EXACT_AFFINE_SKETCH_SECTION_ARCHIVE = 458
EXACT_EXTRUDED_FACE_SECTION = 'exact_extruded_face_pair'
EXACT_EXTRUDED_FACE_SECTION_ARCHIVE = 459
_TOL = 1.e-7
_MIN_STATION_RUN = 1.e-6
_MAX_PIECES = 16
_MAX_NATIVE_DEGREE = 10
_MIN_WEIGHT = 1.e-8


@dataclass(frozen=True, slots=True)
class _StationSpan:
    low: float
    high: float
    controls: np.ndarray
    affine: bool

    def trim(self, low, high):
        scale = self.high-self.low
        a = max(0., (low-self.low)/scale)
        b = min(1., (high-self.low)/scale)
        if not 0. <= a < b <= 1.:
            raise ValueError('The two sketch spans do not have a common station interval.')
        front, _ = _split_controls(self.controls, b)
        _, interval = _split_controls(front, a/b)
        return interval


def _elevate(controls, count):
    while len(controls) < count:
        n = len(controls)
        blend = np.arange(1, n)[:, None] / n
        controls = np.concatenate((controls[:1], controls[:-1]*blend + controls[1:]*(1.-blend), controls[-1:]))
    return controls


def _normal(raw):
    values = np.asarray(tuple(raw), dtype=float)
    length = np.linalg.norm(values)
    if values.shape != (3,) or not math.isfinite(length) or length <= _TOL:
        raise ValueError('The sketch does not have a valid plane normal.')
    return values/length


def _points(controls):
    return controls[:, :3]/controls[:, 3:4]


def _read_source(edge, origin, normal, axis):
    spans = _spans((edge,))
    if len(spans) > _MAX_PIECES:
        raise ValueError('Exact Sketch Intersection exceeds the native span budget.')
    result, directions = [], []
    for span in spans:
        if len(span.poles)-1 > _MAX_NATIVE_DEGREE:
            raise ValueError('Exact Sketch Intersection exceeds the native curve degree budget.')
        poles = np.asarray([tuple(pole) for pole in span.poles])-origin
        weights = np.asarray(span.weights)
        if not np.isfinite(weights).all() or not np.isfinite(poles).all() or min(weights) <= 0.:
            raise ValueError('The sketch curve must have finite positive rational weights.')
        weights = weights/max(weights)
        if min(weights) < _MIN_WEIGHT:
            raise ValueError('The sketch curve weights exceed the stable native range.')
        station = poles @ axis
        delta = station[-1]-station[0]
        # z(t)=A(t)/W(t); prove A = linear_station × W in Bernstein
        # coefficient space. Check an absolute geometric distance after
        # dividing each coefficient residual by the elevated denominator.
        numerator = _elevate((weights*station)[:, None], len(weights)+1)[:, 0]
        product = bernstein_product(weights, (station[0], station[-1]))
        denominator = _elevate(weights[:, None], len(weights)+1)[:, 0]
        if abs(delta) <= _MIN_STATION_RUN:
            raise ValueError('Each curve must advance along the common sketch station axis.')
        affine = np.max(np.abs(numerator-product)/denominator) <= _TOL
        if not affine:
            ascending = poles if delta > 0. else poles[::-1]
            ordered_weights = weights if delta > 0. else weights[::-1]
            witness = BezierSpan(tuple(cad.Vector(*row) for row in ascending), tuple(ordered_weights))
            try:
                certify_monotone_projection((witness,), cad.Vector(0,0,0), cad.Vector(*axis))
            except ValueError as exc:
                raise ValueError('A shared sketch station law must advance strictly without turning back.') from exc
        planar = poles @ normal
        if np.max(np.abs(planar-planar[0])) > _TOL:
            raise ValueError('Each curve must remain in its own sketch plane.')
        controls = np.column_stack((poles*weights[:, None], weights))
        directions.append(delta > 0.)
        if delta > 0.:
            result.append(_StationSpan(float(station[0]), float(station[-1]), controls, affine))
        else:
            result.append(_StationSpan(float(station[-1]), float(station[0]), controls[::-1], affine))
    if len(set(directions)) != 1:
        raise ValueError('The source curve reverses along the common sketch station axis.')
    ordered = result if directions[0] else result[::-1]
    for prior, following in zip(ordered, ordered[1:]):
        endpoint = _points(prior.controls)[-1]
        next_point = _points(following.controls)[0]
        if abs(prior.high-following.low) > _TOL or np.linalg.norm(endpoint-next_point) > _TOL:
            raise ValueError('Exact Sketch Intersection found a gap in the native curve stations.')
    return tuple(ordered), directions[0]


def _same_denominator(p, q):
    """Put each station contact on one common rational denominator."""
    wp, wq = p[:, 3], q[:, 3]
    if np.all(wp == wp[0]) and np.all(wq == wq[0]):
        count = max(len(p), len(q))
        return _elevate(_points(p), count), _elevate(_points(q), count), np.ones(count)
    denominator = np.asarray(bernstein_product(wp, wq))
    first = np.column_stack([bernstein_product(p[:, i], wq) for i in range(3)])
    second = np.column_stack([bernstein_product(q[:, i], wp) for i in range(3)])
    return first, second, denominator


def _paired_intervals(first, second):
    if not all(span.affine for span in (*first, *second)):
        if len(first) != len(second) or any(
                max(abs(a.low-b.low), abs(a.high-b.high)) > _TOL for a,b in zip(first,second,strict=True)):
            raise ValueError('Non-affine curves must share the same native station law and span limits.')
        return tuple((a.controls,b.controls) for a,b in zip(first,second,strict=True))
    pairs = []
    i = j = 0
    while i < len(first) and j < len(second):
        left, right = first[i], second[j]
        start, stop = max(left.low, right.low), min(left.high, right.high)
        if stop > start + _TOL:
            if stop-start <= _MIN_STATION_RUN:
                raise ValueError('A shared curve station interval is too short to retain safely.')
            pairs.append((left.trim(start, stop), right.trim(start, stop)))
        boundary = min(left.high, right.high)
        # Round-off at coincident source knots is not an independent native
        # station: advance both when their common join differs within tolerance.
        i += left.high <= boundary+_TOL
        j += right.high <= boundary+_TOL
    return tuple(pairs)


def exact_affine_sketch_intersection(first, first_normal, second, second_normal, *, finite_travels=None,
                                     finite_openings=(), finite_chart_openings=()):
    if (any(not isinstance(edge, cad.Edge) or edge.is_closed or not edge.is_valid for edge in (first, second))
            or first.geom_type not in (cad.GeomType.LINE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
            or second.geom_type not in (cad.GeomType.LINE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE)):
        raise ValueError('Choose two open native spline or line curves in nonparallel sketches.')
    n1, n2 = _normal(first_normal), _normal(second_normal)
    cosine = float(n1 @ n2)
    cross = np.cross(n1, n2)
    magnitude = float(np.linalg.norm(cross))
    if magnitude <= .01:
        raise ValueError('The two source sketch planes must be nonparallel.')
    axis = cross/magnitude
    origin = np.asarray(tuple(first.position_at(0.)))
    holes = []
    for owner, first_corner, last_corner, begin, finish in finite_openings:
        start, stop = sorted((np.asarray(tuple(point))-origin) @ axis for point in (first_corner,last_corner))
        if not stop-start > _MIN_STATION_RUN:
            raise ValueError('The extrusion opening has no stable transverse station range.')
        holes.append((owner,start,stop,begin,finish))
    a, forward = _read_source(first, origin, n1, axis)
    b, _ = _read_source(second, origin, n2, axis)
    low, high = max(a[0].low, b[0].low), min(a[-1].high, b[-1].high)
    if high-low <= _MIN_STATION_RUN:
        raise ValueError('The two curves do not overlap over a finite common station interval.')
    intersections, clipped = [], []
    projector = (n1-cosine*n2)/(magnitude*magnitude)
    second_projector = (cosine*n1-n2)/(magnitude*magnitude)
    for p,q in _paired_intervals(a,b):
        p, q, weights = _same_denominator(p,q)
        delta = q-p
        # p+α*n1=q+β*n2 on the common positive denominator. A bounded
        # coefficient residual checks equality of station law everywhere.
        if np.max(np.abs(delta @ axis)/weights) > 3.*_TOL:
            raise ValueError('The curves do not share the same native station law.')
        travel = delta @ projector
        result = np.column_stack((p+travel[:, None]*n1, weights))
        if (not np.isfinite(result).all() or len(intersections) >= _MAX_PIECES
                or min(weights) <= 0. or min(weights)/max(weights) < _MIN_WEIGHT):
            raise ValueError('Exact Sketch Intersection exceeds the result complexity or weight budget.')
        if intersections and np.linalg.norm(_points(result)[0]-_points(intersections[-1])[-1]) > 3.*_TOL:
            raise ValueError('The exact intersection would produce an open seam between segments.')
        intersections.append(result)
        if finite_travels is not None:
            travel2 = delta @ second_projector
            station = result[:,:3] @ axis
            windows, ellipses, concave = [], [], []
            for owner,start,stop,begin,finish in holes:
                flow = travel if owner == 0 else travel2
                windows.append((station-start*weights,stop*weights-station,flow-begin*weights,finish*weights-flow))
            for owner,base,u0,v0,slope,opening in finite_chart_openings:
                offset = (np.asarray(tuple(base))-origin) @ axis
                u = (station-offset*weights)/slope + u0*weights
                v = (travel if owner == 0 else travel2) + v0*weights
                if isinstance(opening,_ConcaveUVOpening):
                    concave.append(opening.inequalities(u,v,weights))
                elif hasattr(opening,'planes'):
                    windows.append(tuple((u-x*weights)*nu+(v-y*weights)*nv for x,y,nu,nv in opening.planes))
                else:
                    x,y = u-opening.center[0]*weights, v-opening.center[1]*weights
                    ellipses.append(tuple((nu*x+nv*y)/radius
                                         for (nu,nv),radius in zip(opening.axes,opening.radii,strict=True)))
            for a0,b0 in finite_extrusion_intervals(travel,travel2,weights,finite_travels,windows,ellipses,concave):
                clipped.append(restrict_controls(result,a0,b0))
                if len(clipped) > _MAX_PIECES:
                    raise ValueError('The finite extrusion crossing exceeds the native branch budget.')
    if not intersections:
        raise ValueError('The two curves do not overlap over a finite common station interval.')
    start = float(_points(intersections[0])[0] @ axis)
    stop = float(_points(intersections[-1])[-1] @ axis)
    if abs(start-low)>3.*_TOL or abs(stop-high)>3.*_TOL:
        raise ValueError('The exact intersection did not cover all common curve stations.')
    chosen = intersections if finite_travels is None else clipped
    if not chosen:
        raise ValueError('The finite extrusions share no nondegenerate crossing curve.')
    directed = chosen if forward else [array[::-1] for array in reversed(chosen)]
    edges = []
    for controls in directed:
        poles = tuple(cad.Vector(*(point+origin)) for point in _points(controls))
        weights = tuple(controls[:, 3]/max(controls[:, 3]))
        edge = cad.Edge.make_line(*poles) if len(poles) == 2 else BezierSpan(poles, weights).edge()
        if (not edge.is_valid or edge.is_closed or edge.length < _MIN_STATION_RUN
                or BRep_Tool.Tolerance_s(edge.wrapped) > 1.e-6):
            raise ValueError('The exact sketch intersection did not create a valid native open curve.')
        edges.append(edge)
    return tuple(edges)



@dataclass(frozen=True, slots=True)
class _ConcaveUVOpening:
    triangles: tuple
    perimeter: tuple

    def inequalities(self,u,v,weights):
        triangles=tuple(tuple((u-x*weights)*nu+(v-y*weights)*nv for x,y,nu,nv in triangle)
                        for triangle in self.triangles)
        boundary=[]
        for (x,y),(a,b) in zip(self.perimeter,(*self.perimeter[1:],self.perimeter[0]),strict=True):
            length=math.hypot(a-x,b-y)
            dx,dy=(a-x)/length,(b-y)/length
            pu,pv=u-x*weights,v-y*weights
            parallel=pu*dx+pv*dy
            perpendicular=-pu*dy+pv*dx
            boundary.append((perpendicular,-perpendicular,parallel,length*weights-parallel))
        return triangles,tuple(boundary)


def _affine_extrusion_u(support, axis):
    """Prove station = s0 + slope*(native U-u0) across every native U span."""
    from OCP.Geom import Geom_TrimmedCurve
    from OCP.GeomConvert import GeomConvert, GeomConvert_BSplineCurveToBezierCurve

    u0,u1,v0,_ = support.trim
    transform = support.location.Transformation()
    base = cad.Vector(support.geometry.Value(u0,v0).Transformed(transform).Coord())
    far = cad.Vector(support.geometry.Value(u1,v0).Transformed(transform).Coord())
    slope = (far-base).dot(axis)/(u1-u0)
    if abs(slope)*(u1-u0) <= _MIN_STATION_RUN:
        raise ValueError('The extrusion has no affine native U station chart.')
    spline = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(support.geometry.BasisCurve(),u0,u1))
    converter = GeomConvert_BSplineCurveToBezierCurve(spline)
    knots = tuple(spline.Knot(i) for i in range(1,spline.NbKnots()+1))
    if (len(knots) != converter.NbArcs()+1 or len(knots) > _MAX_PIECES+1
            or abs(knots[0]-u0) > _TOL or abs(knots[-1]-u1) > _TOL):
        raise ValueError('Could not resolve each original native U station span.')
    for index, (start,stop) in enumerate(zip(knots,knots[1:]),1):
        arc=converter.Arc(index)
        count=arc.NbPoles()
        weights=np.asarray([arc.Weight(i) for i in range(1,count+1)])
        projected=np.asarray([(cad.Vector(arc.Pole(i).Transformed(transform).Coord())-base).dot(axis)
                              for i in range(1,count+1)])
        if (not np.isfinite(weights).all() or np.min(weights) <= 0. or not np.isfinite(projected).all()):
            raise ValueError('The extrusion native U parameter weights are invalid.')
        numerator=_elevate((projected*weights)[:,None],count+1)[:,0]
        denominator=_elevate(weights[:,None],count+1)[:,0]
        exact=bernstein_product(weights,(slope*(start-u0),slope*(stop-u0)))
        if np.max(np.abs(numerator-exact)/denominator) > _TOL:
            raise ValueError('Oblique extrusion openings require an affine native U station chart.')
    return base,u0,v0,slope


def exact_extruded_face_intersection(first, second):
    """Section of two complete rectangular spline-extrusion faces.

    Each selected face must be regular and its actual trim must be the
    certified native U/V rectangle. The two selected lower edges define
    the exact finite generator curves. All surviving native segments are
    trimmed against both axial ranges, including disconnected branches.
    """
    from OCP.GeomAbs import GeomAbs_Line
    from UI.model.parametric_surface_extension import _support
    from UI.model.restore_spline_domain import _outer_only
    from UI.model.spline_projection_openings import (
        ConcaveOpening, ConvexOpening, _native_closed_ellipse, _native_convex_polygon,
        _oriented_uv_polygon, native_opening_wires,
    )
    from UI.model.surface_body import SurfaceBody

    def native(face, owner):
        if not isinstance(face,cad.Face) or face.geom_type != cad.GeomType.EXTRUSION or not face.is_valid:
            raise ValueError('Choose two finite native spline extrusion faces.')
        if len(face.inner_wires()) > 8:
            raise ValueError('Exact Extruded Face Intersection supports up to eight openings per face.')
        support = _support(SurfaceBody(_outer_only(face)), generated=True)
        u, _, low, high = support.trim
        placement = support.location.Transformation()
        start = cad.Vector(support.geometry.Value(u,low).Transformed(placement).Coord())
        end = cad.Vector(support.geometry.Value(u,high).Transformed(placement).Coord())
        run = end-start
        if not _MIN_STATION_RUN < run.length <= 1.e6:
            raise ValueError('The spline extrusion has no finite stable axial travel.')
        edge = support.edges['v_min']
        openings, charts = [], []
        if face.inner_wires():
            padding, wires = native_opening_wires(face,support)
            for bounds, adaptors in wires:
                vertices = (_oriented_uv_polygon(adaptors,padding*.125) if len(adaptors) == 4 and
                            all(curve.GetType() == GeomAbs_Line for curve in adaptors) else None)
                if vertices is not None:
                    (u0,u1),(v0,v1) = tuple((min(column),max(column)) for column in zip(*vertices,strict=True))
                    corners = ((u0,v0),(u1,v0),(u1,v1),(u0,v1))
                    if (min(u1-u0,v1-v0) > 4.*padding and all(
                            sum(math.dist(point,corner) <= padding for point in vertices) == 1 for corner in corners)
                            and all(sum(abs(a-b) <= padding for a,b in zip(p,q,strict=True)) == 1
                                    for p,q in zip(vertices,(*vertices[1:],vertices[0]),strict=True))):
                        endpoints = [cad.Vector(support.geometry.Value(value,low).Transformed(placement).Coord())
                                     for value in (u0,u1)]
                        openings.append((owner,*endpoints,v0-low,v1-low))
                        continue
                ellipse = _native_closed_ellipse(adaptors[0],bounds,padding) if len(adaptors) == 1 else None
                if ellipse is not None:
                    charts.append(ellipse)
                else:
                    polygon = _native_convex_polygon(adaptors,bounds,padding)
                    if isinstance(polygon,ConcaveOpening):
                        perimeter = _oriented_uv_polygon(adaptors,padding*.125)
                        if perimeter is None:
                            raise ValueError('Could not prove the original concave opening boundary.')
                        charts.append(_ConcaveUVOpening(polygon.triangles,perimeter))
                    elif isinstance(polygon,ConvexOpening):
                        charts.append(polygon)
                    else:
                        raise ValueError('Exact Extruded Face Intersection requires straight-sided polygon or full conic UV openings.')
        return edge,run.normalized(),run.length,tuple(openings),support,charts

    a,n1,l1,holes1,support1,charts1 = native(first,0)
    b,n2,l2,holes2,support2,charts2 = native(second,1)
    charts = []
    if charts1 or charts2:
        shared = n1.cross(n2)
        if shared.length <= .01:
            raise ValueError('The two source sketch planes must be nonparallel.')
        shared = shared.normalized()
        for owner,(support,groups) in enumerate(((support1,charts1),(support2,charts2))):
            if groups:
                affine = _affine_extrusion_u(support,shared)
                charts.extend((owner,*affine,opening) for opening in groups)
    return exact_affine_sketch_intersection(a,n1,b,n2,finite_travels=(l1,l2),finite_openings=(*holes1,*holes2),
                                            finite_chart_openings=charts)
