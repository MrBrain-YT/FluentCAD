"""Exact intersection of affine-station native sketch curtains.

Two planar curves are extended in their different sketch-normal
directions. The cross of those normals defines a shared station axis.
Affine station spans can be clipped against independent source knots.
Nonlinear station spans may instead share an identical, strictly monotone
station law. The separately versioned composed recipe aligns independent
knots at exact stations, and can substitute one rational station into an
affine span. Polynomial controls then use a fixed 2×2 linear solve.
Rational spans use the same solve on homogeneous controls with the exact
product of their denominators. Station identities are checked in the
Bernstein basis.
"""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool

from UI.model.extrusion_round_slot import RoundSlotOpening, native_round_slot
from UI.model.parallel_sweep_native import BezierSpan, _span_controls, _spans, certify_monotone_projection
from UI.model.bernstein_section_clipping import finite_extrusion_intervals, restrict_controls
from UI.model.variable_ring_loft import bernstein_product

EXACT_AFFINE_SKETCH_SECTION = 'curtain_sketch_exact_affine'
EXACT_AFFINE_SKETCH_SECTION_ARCHIVE = 458
EXACT_COMPOSED_SKETCH_SECTION = 'curtain_sketch_exact_composed'
EXACT_COMPOSED_SKETCH_SECTION_ARCHIVE = 566
EXACT_REDUCED_SKETCH_SECTION = 'curtain_sketch_exact_station_reduced'
EXACT_REDUCED_SKETCH_SECTION_ARCHIVE = 570
EXACT_STATION_SKETCH_MODES = (EXACT_AFFINE_SKETCH_SECTION, EXACT_COMPOSED_SKETCH_SECTION, EXACT_REDUCED_SKETCH_SECTION)
EXACT_EXTRUDED_FACE_SECTION = 'exact_extruded_face_pair'
EXACT_EXTRUDED_FACE_SECTION_ARCHIVE = 459
EXACT_COMPOSED_EXTRUDED_SECTION = 'exact_composed_extruded_face_pair'
EXACT_COMPOSED_EXTRUDED_SECTION_ARCHIVE = 567
EXACT_NATIVE_CHART_EXTRUDED_SECTION = 'exact_native_chart_extruded_face_pair'
EXACT_NATIVE_CHART_EXTRUDED_ARCHIVE = 569
EXACT_REDUCED_EXTRUDED_SECTION = 'exact_station_reduced_extruded_face_pair'
EXACT_REDUCED_EXTRUDED_SECTION_ARCHIVE = 571
EXACT_ROUND_SLOT_EXTRUDED_SECTION = 'exact_round_slot_extruded_face_pair'
EXACT_ROUND_SLOT_EXTRUDED_ARCHIVE = 816
EXACT_STATION_EXTRUDED_MODES = (EXACT_EXTRUDED_FACE_SECTION, EXACT_COMPOSED_EXTRUDED_SECTION,
                              EXACT_NATIVE_CHART_EXTRUDED_SECTION, EXACT_REDUCED_EXTRUDED_SECTION,
                              EXACT_ROUND_SLOT_EXTRUDED_SECTION)
_TOL = 1.e-7
_MIN_STATION_RUN = 1.e-6
_MAX_PIECES = 16
_MAX_NATIVE_DEGREE = 10
_MAX_COMPOSED_RESULT_DEGREE = 24
_MIN_WEIGHT = 1.e-8
_BASE_SOURCE_KINDS = (cad.GeomType.LINE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
_OPEN_CONIC_KINDS = (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)


class SketchStationLawMismatch(ValueError):
    """The historical shared parameter recipe cannot pair these stations."""


class SketchStationAdvanceError(ValueError):
    """The source cannot parameterize the legacy section by monotone station."""


class SketchNativeChartRequired(ValueError):
    """The original native U parameter cannot be replaced by linear world station."""


class SketchRoundSlotRequired(ValueError):
    """New authoring can select the separate native round-slot recipe."""


@dataclass(frozen=True, slots=True)
class _StationSpan:
    low: float
    high: float
    controls: np.ndarray
    affine: bool
    native_u: tuple[float, float] | None = None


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


def _read_source(edge, origin, normal, axis, *, chart=None):
    if chart is not None:
        directed = _native_chart_curve(chart, edge)
    else:
        directed = tuple((span, None) for span in _spans((edge,)))
    spans = tuple(span for span, _ in directed)
    if len(spans) > _MAX_PIECES:
        raise ValueError('Exact Sketch Intersection exceeds the native span budget.')
    result, directions = [], []
    for span, native_u in directed:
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
            raise SketchStationAdvanceError('Each curve must advance along the common sketch station axis.')
        affine = np.max(np.abs(numerator-product)/denominator) <= _TOL
        if not affine:
            ascending = poles if delta > 0. else poles[::-1]
            ordered_weights = weights if delta > 0. else weights[::-1]
            witness = BezierSpan(tuple(cad.Vector(*row) for row in ascending), tuple(ordered_weights))
            try:
                certify_monotone_projection((witness,), cad.Vector(0,0,0), cad.Vector(*axis))
            except ValueError as exc:
                raise SketchStationAdvanceError('A shared sketch station law must advance strictly without turning back.') from exc
        planar = poles @ normal
        if np.max(np.abs(planar-planar[0])) > _TOL:
            raise ValueError('Each curve must remain in its own sketch plane.')
        controls = np.column_stack((poles*weights[:, None], weights))
        directions.append(delta > 0.)
        if delta > 0.:
            result.append(_StationSpan(float(station[0]), float(station[-1]), controls, affine, native_u))
        else:
            result.append(_StationSpan(float(station[-1]), float(station[0]), controls[::-1], affine,
                                       native_u[::-1] if native_u is not None else None))
    if len(set(directions)) != 1:
        raise SketchStationAdvanceError('The source curve reverses along the common sketch station axis.')
    ordered = result if directions[0] else result[::-1]
    for prior, following in zip(ordered, ordered[1:]):
        endpoint = _points(prior.controls)[-1]
        next_point = _points(following.controls)[0]
        if abs(prior.high-following.low) > _TOL or np.linalg.norm(endpoint-next_point) > _TOL:
            raise ValueError('Exact Sketch Intersection found a gap in the native curve stations.')
    return tuple(ordered), directions[0]


def _reduce_station_span(span, axis):
    """Recognize a straight or quadratic *geometric* law in linear station.

    The input may have a nonlinear rational parameter. Endpoints and one
    exact endpoint tangent determine the candidate quadratic. It is used
    only when homogeneous Bernstein coefficient identity proves the
    entire original curve lies on that same station law.
    """
    if span.affine or span.native_u is not None:
        return span
    source = span.controls
    points = _points(source)
    width = span.high-span.low
    step = points[1]-points[0]
    last_step = points[-1]-points[-2]
    first_ds, last_ds = float(step@axis),float(last_step@axis)
    if max(first_ds,last_ds) <= max(1.e-10,width*1.e-7):
        return span
    if first_ds >= last_ds:
        middle = points[0]+step*(.5*width/first_ds)
    else:
        middle = points[-1]-last_step*(.5*width/last_ds)
    # Use a scale-aware geometric certificate, not a fit to samples.
    # W² shares a positive Bernstein denominator with both expressions.
    weights = source[:,3]
    numerator = (source[:,:3]@axis - span.low*weights)/width
    other = weights-numerator
    basis = np.asarray((bernstein_product(other,other),
                        2.*np.asarray(bernstein_product(other,numerator)),
                        bernstein_product(numerator,numerator))).T
    denom = np.asarray(bernstein_product(weights,weights))
    raw = np.column_stack([bernstein_product(source[:,i],weights) for i in range(3)])
    expected = basis@np.vstack((points[0],middle,points[-1]))
    if (not np.isfinite(expected).all() or min(denom) <= 0.
            or np.max(np.linalg.norm((raw-expected)/denom[:,None],axis=1)) > _TOL*.25):
        return span
    # A straight candidate gets the minimal degree only when the same
    # coefficient proof also certifies its linear control net.
    linear_mid = .5*(points[0]+points[-1])
    linear = basis@np.vstack((points[0],linear_mid,points[-1]))
    if np.max(np.linalg.norm((raw-linear)/denom[:,None],axis=1)) <= _TOL*.25:
        reduced = points[[0,-1]]
    else:
        reduced = np.vstack((points[0],middle,points[-1]))
    return _StationSpan(span.low,span.high,np.column_stack((reduced,np.ones(len(reduced)))),True)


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


def _parameter_at_station(span, station, axis):
    if station <= span.low + 2.e-11:
        return 0.
    if station >= span.high - 2.e-11:
        return 1.
    # _read_source certified a strictly monotone rational station.
    # Solve its unique bracket without sampling a polyline or fitting a
    # replacement curve. Only the trim parameter is numerical.
    values = span.controls[:, :3] @ axis - station * span.controls[:, 3]
    first, last = 0., 1.
    if values[0] >= 0. or values[-1] <= 0.:
        raise SketchStationLawMismatch('Could not bracket the native spline station.')
    for _ in range(52):
        center = (first + last) * .5
        work = values.copy()
        while len(work) > 1:
            work = work[:-1]*(1.-center) + work[1:]*center
        if work[0] < 0.:
            first = center
        else:
            last = center
    return (first + last) * .5


def _bernstein_powers(coefficients, degree):
    powers = [np.ones(1)]
    for _ in range(degree):
        powers.append(np.asarray(bernstein_product(powers[-1], coefficients)))
    return powers


def _compose_station(outer, inner, low, high, axis):
    # The clipped outer span has affine station in its own parameter.
    # Substitute the inner rational station into each Bernstein basis
    # polynomial. N/D denotes normalized station in the common interval.
    degree, inner_degree = len(outer)-1, len(inner)-1
    if (degree + 1) * inner_degree > _MAX_COMPOSED_RESULT_DEGREE:
        raise ValueError('Composing the sketch station laws exceeds the native degree budget.')
    denominator = inner[:, 3]
    numerator = (inner[:, :3] @ axis - low*denominator) / (high-low)
    left = _bernstein_powers(denominator - numerator, degree)
    right = _bernstein_powers(numerator, degree)
    result = np.zeros((degree * inner_degree + 1, 4))
    for index, control in enumerate(outer):
        basis = np.asarray(bernstein_product(left[degree-index], right[index])) * math.comb(degree, index)
        result += basis[:, None] * control
    weights = result[:, 3]
    if (not np.isfinite(result).all() or min(weights) <= 0.
            or min(weights) / max(weights) < _MIN_WEIGHT):
        raise ValueError('The composed sketch station has unstable native weights.')
    return result / max(weights)


def _clip_span(span, start, stop, axis):
    if span.affine:
        width = span.high - span.low
        low = max(0., (start - span.low) / width)
        high = min(1., (stop - span.low) / width)
    else:
        low = _parameter_at_station(span, start, axis)
        high = _parameter_at_station(span, stop, axis)
    native_u = None
    if span.native_u is not None:
        one, two = span.native_u
        native_u = ((1.-low)*one+low*two, (1.-high)*one+high*two)
        if abs(native_u[1]-native_u[0]) <= 1.e-12:
            raise ValueError('The original native U interval is too short to certify.')
    return restrict_controls(span.controls, low, high), native_u


def _paired_intervals(first, second, axis, *, allow_composed=False):
    if not allow_composed and not all(span.affine for span in (*first, *second)):
        if len(first) != len(second) or any(
                max(abs(a.low-b.low), abs(a.high-b.high)) > _TOL for a,b in zip(first,second,strict=True)):
            raise SketchStationLawMismatch('Non-affine curves must share the same native station law and span limits.')
        return tuple((a.controls,b.controls,None,None) for a,b in zip(first,second,strict=True))
    pairs = []
    i = j = 0
    while i < len(first) and j < len(second):
        left, right = first[i], second[j]
        start, stop = max(left.low, right.low), min(left.high, right.high)
        if stop > start + _TOL:
            if stop-start <= _MIN_STATION_RUN:
                raise ValueError('A shared curve station interval is too short to retain safely.')
            p, u1 = _clip_span(left, start, stop, axis)
            q, u2 = _clip_span(right, start, stop, axis)
            if left.affine and not right.affine:
                p = _compose_station(p, q, start, stop, axis)
            elif right.affine and not left.affine:
                q = _compose_station(q, p, start, stop, axis)
            # A nonlinear span keeps its exact native parameter after
            # restriction. An affine one can instead recover its parameter
            # from station, including after substitution of its counterpart.
            pairs.append((p, q, (u1, left.affine, start, stop) if u1 else None,
                                (u2, right.affine, start, stop) if u2 else None))
        boundary = min(left.high, right.high)
        i += left.high <= boundary+_TOL
        j += right.high <= boundary+_TOL
    return tuple(pairs)


def exact_affine_sketch_intersection(first, first_normal, second, second_normal, *, finite_travels=None,
                                     finite_openings=(), finite_chart_openings=(), allow_composed=False,
                                     native_charts=(None, None), native_chart_openings=(), allow_station_reduction=False):
    if any(not isinstance(edge, cad.Edge) or edge.is_closed or not edge.is_valid for edge in (first, second)):
        raise ValueError('Choose two open native spline or line curves in nonparallel sketches.')
    kinds = (first.geom_type, second.geom_type)
    if any(kind not in (*_BASE_SOURCE_KINDS, *_OPEN_CONIC_KINDS) for kind in kinds):
        raise ValueError('Choose two open native line, conic arc or spline curves in nonparallel sketches.')
    allow_composed = allow_composed or allow_station_reduction
    if not allow_composed and any(kind in _OPEN_CONIC_KINDS for kind in kinds):
        # The explicit exact command may now select the composed recipe,
        # but replaying a historical affine record must not broaden it.
        raise SketchStationLawMismatch('Open conic arcs require the composed sketch station recipe.')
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
    a, forward = _read_source(first, origin, n1, axis, chart=native_charts[0])
    b, _ = _read_source(second, origin, n2, axis, chart=native_charts[1])
    if allow_station_reduction:
        a = tuple(_reduce_station_span(span,axis) for span in a)
        b = tuple(_reduce_station_span(span,axis) for span in b)
    low, high = max(a[0].low, b[0].low), min(a[-1].high, b[-1].high)
    if high-low <= _MIN_STATION_RUN:
        raise ValueError('The two curves do not overlap over a finite common station interval.')
    intersections, clipped = [], []
    projector = (n1-cosine*n2)/(magnitude*magnitude)
    second_projector = (cosine*n1-n2)/(magnitude*magnitude)
    for p,q,u1,u2 in _paired_intervals(a,b,axis,allow_composed=allow_composed):
        p, q, weights = _same_denominator(p,q)
        delta = q-p
        # p+α*n1=q+β*n2 on the common positive denominator. A bounded
        # coefficient residual checks equality of station law everywhere.
        if np.max(np.abs(delta @ axis)/weights) > 3.*_TOL:
            raise SketchStationLawMismatch('The curves do not share the same native station law.')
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
            chart_u = (u1, u2)
            base_weights = weights
            elevate_for_u = any(chart_u[owner] is not None and not chart_u[owner][1]
                                for owner, _, _ in native_chart_openings)
            if elevate_for_u:
                # Multiplication of affine native U(t) by W(t) raises
                # only the clipping equations, not the geometric section.
                def elevate(column):
                    return _elevate(column[:, None], len(column) + 1)[:, 0]

                travel, travel2, station, weights = (elevate(column) for column in (travel, travel2, station, weights))
            windows, ellipses, concave = [], [], []

            def clip_opening(u, v, opening):
                if isinstance(opening,_ConcaveUVOpening):
                    concave.append(opening.inequalities(u,v,weights))
                elif isinstance(opening,RoundSlotOpening):
                    strip,disks = opening.inequalities(u,v,weights)
                    windows.append(strip)
                    ellipses.extend(disks)
                elif hasattr(opening,'planes'):
                    windows.append(tuple((u-x*weights)*nu+(v-y*weights)*nv for x,y,nu,nv in opening.planes))
                else:
                    x,y = u-opening.center[0]*weights, v-opening.center[1]*weights
                    ellipses.append(tuple((nu*x+nv*y)/radius
                                         for (nu,nv),radius in zip(opening.axes,opening.radii,strict=True)))

            for owner,start,stop,begin,finish in holes:
                flow = travel if owner == 0 else travel2
                windows.append((station-start*weights,stop*weights-station,flow-begin*weights,finish*weights-flow))
            for owner,base,u0,v0,slope,opening in finite_chart_openings:
                offset = (np.asarray(tuple(base))-origin) @ axis
                u = (station-offset*weights)/slope + u0*weights
                v = (travel if owner == 0 else travel2) + v0*weights
                clip_opening(u, v, opening)
            for owner, v0, opening in native_chart_openings:
                if chart_u[owner] is None:
                    raise ValueError('The extrusion opening lost its certified native U interval.')
                (begin, finish), affine, span_low, span_high = chart_u[owner]
                if affine:
                    u = begin*weights + ((finish-begin)/(span_high-span_low))*(station-span_low*weights)
                else:
                    u = np.asarray(bernstein_product(base_weights, (begin, finish)))
                v = (travel if owner == 0 else travel2) + v0*weights
                clip_opening(u, v, opening)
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
            raise SketchNativeChartRequired('Oblique extrusion openings require an affine native U station chart.')
    return base,u0,v0,slope


def _native_chart_curve(support, edge):
    """Carry original U bounds through exact conversion of the actual generator."""
    from OCP.Geom import Geom_BSplineCurve, Geom_BezierCurve
    from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve

    u0, u1, v0, _ = support.trim
    curve = support.geometry.VIso(v0)
    if not isinstance(curve, (Geom_BSplineCurve, Geom_BezierCurve)):
        raise ValueError('Native U opening clipping requires a parameter-preserving spline generator.')
    domain = curve.FirstParameter(), curve.LastParameter()
    if not domain[0]-_TOL <= u0 < u1 <= domain[1]+_TOL:
        raise ValueError('The native extrusion U interval is out of its original spline domain.')
    placement = support.location.Transformation()
    if isinstance(curve, Geom_BezierCurve):
        # Segmentation of a Bezier resets its public parameter to [0,1].
        # Keep the original range beside the exact restricted controls.
        span = _span_controls(curve)
        values = np.asarray([tuple(point) for point in span.poles])
        weights = np.asarray(span.weights)
        controls = np.column_stack((values * weights[:, None], weights))
        width = domain[1]-domain[0]
        clipped = restrict_controls(controls, max(0., (u0-domain[0])/width), min(1., (u1-domain[0])/width))
        native = [(BezierSpan(tuple(cad.Vector(*point) for point in _points(clipped)),
                              tuple(clipped[:,3]/max(clipped[:,3]))), (u0,u1))]
    else:
        # Unlike a trimmed Bezier converted generically to BSpline, Segment
        # on a copied BSpline retains its original U knot clock.
        spline = curve.Copy()
        spline.Segment(u0, u1)
        converter = GeomConvert_BSplineCurveToBezierCurve(spline)
        knots = tuple(spline.Knot(i) for i in range(1,spline.NbKnots()+1))
        if (len(knots) != converter.NbArcs()+1 or not 2 <= len(knots) <= _MAX_PIECES+1
                or abs(knots[0]-u0) > _TOL or abs(knots[-1]-u1) > _TOL):
            raise ValueError('Could not preserve the native U bounds of every extrusion span.')
        native = [(_span_controls(converter.Arc(index)), bounds)
                  for index,bounds in enumerate(zip(knots,knots[1:]),1)]
    pieces = []
    for span,bounds in native:
        world = tuple(cad.Vector(pole.to_pnt().Transformed(placement).Coord()) for pole in span.poles)
        endpoints = tuple(cad.Vector(curve.Value(value).Transformed(placement).Coord()) for value in bounds)
        if any((found-expected).length > _TOL for found,expected in zip((world[0],world[-1]),endpoints,strict=True)):
            raise ValueError('The exact spline conversion did not retain original native U endpoints.')
        if bounds[1]-bounds[0] <= 1.e-10:
            raise ValueError('The original native U interval is too short to certify.')
        pieces.append((BezierSpan(world,span.weights),bounds))
    first, last = pieces[0][0].poles[0], pieces[-1][0].poles[-1]
    near, far = edge.position_at(0.), edge.position_at(1.)
    forward = (first-near).length <= _TOL and (last-far).length <= _TOL
    backward = (first-far).length <= _TOL and (last-near).length <= _TOL
    if forward == backward:
        raise ValueError('Could not determine a unique direction for the native extrusion generator.')
    if backward:
        pieces = [(span.reversed(), bounds[::-1]) for span,bounds in reversed(pieces)]
    return tuple(pieces)


def exact_extruded_face_intersection(first, second, *, allow_composed=False, allow_native_chart=False,
                                    allow_station_reduction=False, allow_round_slots=False,
                                    recognize_round_slots=False):
    """Section of two native spline-extrusion faces with rectangular outer trims.

    Each selected face must be regular and its actual trim must be the
    certified native U/V rectangle. The two selected lower edges define
    the exact finite generator curves. All surviving native segments are
    trimmed against both axial ranges and certified inner openings.
    The separate round-slot opt-in leaves existing saved recipes unchanged.
    """
    from OCP.GeomAbs import GeomAbs_Line
    from UI.model.parametric_surface_extension import _support
    from UI.model.restore_spline_domain import _outer_only
    from UI.model.spline_projection_openings import (
        ConcaveOpening, ConvexOpening, _native_closed_ellipse, _native_convex_polygon,
        _oriented_uv_polygon, native_opening_wires,
    )
    from UI.model.surface_body import SurfaceBody

    allow_native_chart = allow_native_chart or allow_round_slots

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
                slot = native_round_slot(adaptors,padding) if allow_round_slots or recognize_round_slots else None
                if slot is not None:
                    if not allow_round_slots:
                        raise SketchRoundSlotRequired('The selected opening requires the exact native round-slot section.')
                    charts.append(slot)
                    continue
                ellipse = _native_closed_ellipse(adaptors[0],bounds,padding) if len(adaptors) == 1 else None
                if ellipse is not None:
                    charts.append(ellipse)
                else:
                    polygon = _native_convex_polygon(adaptors,bounds,padding,
                                                     allow_straight_splines=allow_native_chart)
                    if (polygon is None and not allow_native_chart
                            and _native_convex_polygon(adaptors,bounds,padding,allow_straight_splines=True) is not None):
                        raise SketchNativeChartRequired('This extrusion opening requires the certified native spline chart.')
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
    charts, native_openings, native_charts = [], [], [None, None]
    if allow_round_slots and not any(isinstance(chart,RoundSlotOpening) for chart in (*charts1,*charts2)):
        raise ValueError('The selected extrusions have no certified native UV round slot.')
    if allow_native_chart and not (charts1 or charts2):
        raise ValueError('The original native U section needs an oblique or conic opening.')
    if charts1 or charts2:
        shared = n1.cross(n2)
        if shared.length <= .01:
            raise ValueError('The two source sketch planes must be nonparallel.')
        shared = shared.normalized()
        for owner,(support,groups) in enumerate(((support1,charts1),(support2,charts2))):
            if groups:
                if allow_native_chart:
                    native_charts[owner] = support
                    native_openings.extend((owner, support.trim[2], opening) for opening in groups)
                else:
                    affine = _affine_extrusion_u(support,shared)
                    charts.extend((owner,*affine,opening) for opening in groups)
    return exact_affine_sketch_intersection(a,n1,b,n2,finite_travels=(l1,l2),finite_openings=(*holes1,*holes2),
                                            finite_chart_openings=charts,
                                            allow_composed=allow_composed or allow_native_chart,
                                            native_charts=native_charts, native_chart_openings=native_openings,
                                            allow_station_reduction=allow_station_reduction)
