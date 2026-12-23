"""Compose an affine spline chart with a bounded polynomial or rational source curve."""
from bisect import bisect_right
import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_BezierSurface
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface,GeomConvert_CompCurveToBSplineCurve

from UI.model.curve_spans import native_curve
from UI.model.parallel_sweep_native import BezierSpan,_convert_edge
from UI.model.sketch_spline_polygon_closest import _evaluate, _roots

_TOL = 2.e-7
_PATCH_SPAN_LIMIT = 128


def _product(a,b):
    """Multiply scalar or scalar-vector Bernstein polynomials."""
    m,n=len(a)-1,len(b)-1
    return tuple(sum((a[i]*b[k-i]*(math.comb(m,i)*math.comb(n,k-i)/math.comb(m+n,k))
                      for i in range(max(0,k-n),min(m,k)+1)),start=a[0]*b[0]*0.)
                 for k in range(m+n+1))


def _powers(coefficients,degree):
    values=[(1.,)]
    for _ in range(degree):
        values.append(_product(values[-1],coefficients))
    return values


def _basis(coefficients,degree):
    a=_powers(coefficients,degree)
    b=_powers(tuple(1.-c for c in coefficients),degree)
    return tuple(tuple(value*math.comb(degree,i) for value in _product(a[i],b[degree-i]))
                 for i in range(degree+1))


def _compose(patch,uv,source,ray,transverse):
    m,n=patch.UDegree(),patch.VDegree()
    source_degree=len(source)-1
    degree=source_degree*(m+n)
    if degree>12:
        raise ValueError('The projected polynomial spline exceeds the exact degree budget of 12.')
    u_basis=_basis(tuple(p[0] for p in uv),m)
    v_basis=_basis(tuple(p[1] for p in uv),n)
    poles=[cad.Vector() for _ in range(degree+1)]
    for i,ui in enumerate(u_basis):
        for j,vj in enumerate(v_basis):
            point=cad.Vector(patch.Pole(i+1,j+1).Coord())
            for k,coefficient in enumerate(_product(ui,vj)):
                poles[k]+=point*coefficient
    raised=_product((1.,)*(degree-source_degree+1),source)
    for result,original in zip(poles,raised,strict=True):
        delta=result-original
        if transverse(delta).length>_TOL or delta.dot(ray)<-_TOL:
            raise ValueError('The complete native spline curve is not certified first-forward along this vector.')
    return BezierSpan(tuple(poles),(1.,)*len(poles)).edge()


def _homogeneous_basis(numerator, weights, degree):
    powers = _powers(numerator, degree)
    complements = _powers(tuple(w - p for p, w in zip(numerator, weights, strict=True)), degree)
    return tuple(tuple(value * math.comb(degree, index)
                       for value in _product(powers[index], complements[degree - index]))
                 for index in range(degree + 1))


def _compose_rational(patch, uv, span, ray, transverse):
    """Compose the chart tensor product in homogeneous Bernstein form.

    With source chart coordinates U/W and V/W, each U/V Bernstein
    factor has a numerator in U, V, W-U and W-V. The joined surface
    numerator is over W to the power m+n, not over the old source W.
    """
    m, n = patch.UDegree(), patch.VDegree()
    exponent = m + n
    degree = (len(span.poles) - 1) * exponent
    if not 2 <= degree <= 12:
        raise ValueError('The projected rational spline exceeds the exact degree budget of 12.')
    weights = span.weights
    weight_powers = _powers(weights, exponent)
    denominator = weight_powers[-1]
    if min(denominator) < 1.e-8 * max(denominator):
        raise ValueError('The projected rational spline weights exceed the exact conditioning budget.')
    a = _homogeneous_basis(tuple(u * w for (u, _v), w in zip(uv, weights, strict=True)), weights, m)
    b = _homogeneous_basis(tuple(v * w for (_u, v), w in zip(uv, weights, strict=True)), weights, n)
    # A local origin keeps forward-ray certification stable when a
    # component and its entire sketch were translated far from world zero.
    origin = span.poles[0]
    target = [cad.Vector() for _ in denominator]
    for i, u_basis in enumerate(a, 1):
        for j, v_basis in enumerate(b, 1):
            pole = cad.Vector(patch.Pole(i, j).Coord()) - origin
            for k, coefficient in enumerate(_product(u_basis, v_basis)):
                target[k] += pole * coefficient
    source = _product(weight_powers[exponent - 1],
                      tuple((p - origin) * w for p, w in zip(span.poles, weights, strict=True)))
    poles = []
    for q, p, weight in zip(target, source, denominator, strict=True):
        delta = (q - p) / weight
        if not math.isfinite(delta.length) or transverse(delta).length > _TOL or delta.dot(ray) < -_TOL:
            raise ValueError('The complete native spline curve is not certified first-forward along this vector.')
        poles.append(origin + q / weight)
    normalizer = max(denominator)
    return BezierSpan(tuple(poles), tuple(w / normalizer for w in denominator)).edge()


def _knot_intervals(surface,axis):
    knot=getattr(surface,axis+'Knot')
    values=tuple(knot(i) for i in range(1,getattr(surface,'Nb'+axis+'Knots')()+1))
    return tuple(zip(values[:-1],values[1:],strict=True))


def _choose_patch(surface,converter,uv):
    if converter is None:
        return surface,uv
    indices,intervals=[],[]
    for i,axis in enumerate(('U','V')):
        coordinates=[p[i] for p in uv]
        choices=[(j,lo,hi) for j,(lo,hi) in enumerate(_knot_intervals(surface,axis),1)
                 if lo-1.e-10<=min(coordinates) and max(coordinates)<=hi+1.e-10]
        if len(choices)!=1:
            raise ValueError('Each polynomial source span must lie within one unambiguous native knot patch.')
        j,lo,hi=choices[0]
        indices.append(j)
        intervals.append((lo,hi))
    local=tuple(tuple(max(0.,min(1.,(p[i]-lo)/(hi-lo))) for i,(lo,hi) in enumerate(intervals)) for p in uv)
    return converter.Patch(*indices),local


def _split_controls(values, t):
    """de Casteljau restriction without linearizing 3D or rational weights."""
    left, right = [values[0]], [values[-1]]
    while len(values) > 1:
        values = tuple(a * (1. - t) + b * t for a, b in zip(values[:-1], values[1:], strict=True))
        left.append(values[0])
        right.append(values[-1])
    return tuple(left), tuple(reversed(right))


def _split_native_span(span, t):
    source = tuple(point * weight for point, weight in zip(span.poles, span.weights, strict=True))
    result = []
    for homogeneous, weights in zip(_split_controls(source, t), _split_controls(span.weights, t), strict=True):
        poles = tuple(p / w for p, w in zip(homogeneous, weights, strict=True))
        scale = max(weights)
        result.append(BezierSpan(poles, tuple(w / scale for w in weights)))
    return tuple(result)


def _patch_events(uv, weights, grids):
    cuts = [0., 1.]
    for axis, knots in enumerate(grids):
        q = tuple(p[axis] for p in uv)
        low, high = min(q), max(q)
        for knot in knots[1:-1]:
            if low <= knot <= high:
                numerator = tuple((value - knot) * w for value, w in zip(q, weights, strict=True))
                cuts.extend(_roots(numerator))
    events = []
    for t in sorted(cuts):
        if not events or t - events[-1] > 64. * math.ulp(1.):
            events.append(t)
    events[-1] = 1.
    if len(events) > _PATCH_SPAN_LIMIT + 1:
        raise ValueError('The directed spline exceeds the native knot crossing budget.')
    if any(b - a < 1.e-10 for a, b in zip(events[:-1], events[1:], strict=True)):
        raise ValueError('The directed spline crosses indistinguishable native knot stations.')
    return events


def _patch_for_middle(uv, weights, grids, t=.5):
    weight = float(_evaluate(weights, t))
    middle = tuple(float(_evaluate(tuple(p[axis] * w for p, w in zip(uv, weights, strict=True)), t)) / weight
                   for axis in (0, 1))
    indices = tuple(max(0, min(len(knots) - 2, bisect_right(knots, value) - 1))
                    for value, knots in zip(middle, grids, strict=True))
    return indices


def _certify_knot_patch(span, coordinates, grids, indices, depth=0):
    uv = tuple(coordinates(p) for p in span.poles)
    limits = tuple((grid[i], grid[i+1]) for grid, i in zip(grids, indices, strict=True))
    if all(lo - 64. * math.ulp(max(1., abs(lo))) <= point[j]
           <= hi + 64. * math.ulp(max(1., abs(hi)))
           for j, (lo, hi) in enumerate(limits) for point in uv):
        yield span, tuple(tuple(max(0., min(1., (point[j] - lo) / (hi - lo)))
                                for j, (lo, hi) in enumerate(limits)) for point in uv)
        return
    # Extra homogeneous subdivisions are only a control-hull proof
    # inside the same selected patch. They never select a patch by sample.
    if depth >= 8:
        raise ValueError('The complete directed spline span is not certified within a native knot patch.')
    for half in _split_native_span(span, .5):
        yield from _certify_knot_patch(half, coordinates, grids, indices, depth + 1)


def _directed_knot_pieces(surface, converter, span, coordinates, uv):
    intervals = tuple(_knot_intervals(surface, axis) for axis in ('U', 'V'))
    grids = tuple((values[0][0], *(b for _a, b in values)) for values in intervals)
    if (len(grids[0])-1, len(grids[1])-1) != (converter.NbUPatches(), converter.NbVPatches()):
        raise ValueError('The native Bézier patch decomposition changed the spline knot grid.')
    events = _patch_events(uv, span.weights, grids)
    rest = span
    for start, end in zip(events[:-1], events[1:], strict=True):
        current, rest = (rest, None) if end == 1. else _split_native_span(rest, (end - start) / (1. - start))
        # The complete homogeneous hull, not the midpoint, is the
        # certificate. On a shared knot the right patch is canonical.
        indices = _patch_for_middle(tuple(coordinates(p) for p in current.poles), current.weights, grids)
        patch = converter.Patch(indices[0] + 1, indices[1] + 1)
        for piece, local in _certify_knot_patch(current, coordinates, grids, indices):
            yield patch, piece, local


def _inside_finite_trim(uv, limits):
    return all(lo - 1.e-9 <= value <= hi + 1.e-9
               for point in uv for value, (lo, hi) in zip(point, limits, strict=True))


def _certify_conic_trim(span, coordinates, limits, depth=0):
    """Refine positive rational control hulls that overhang the finite trim."""
    uv = tuple(coordinates(point) for point in span.poles)
    if _inside_finite_trim(uv, limits):
        yield span
        return
    # Subdivision preserves exact conic pole/weight data. The endpoints
    # can disprove a candidate, but only the whole hull may accept it.
    if depth >= 16 or not _inside_finite_trim((uv[0], uv[-1]), limits):
        raise ValueError('The complete directed conic is not certified within the finite native spline trim.')
    for part in _split_native_span(span, .5):
        yield from _certify_conic_trim(part, coordinates, limits, depth + 1)


def _clearance_pieces(spans, coordinates, openings, certify):
    for span in spans:
        yield from certify(span, coordinates, openings, _split_native_span)


def project_polynomial_spans(edge, surface, trim, coordinates, ray, transverse, *, allow_rational=False,
                             weighted_chart=False, preserve_closure=False, openings=()):
    from UI.model.weighted_spline_chart import compose_weighted_patch
    spans=_convert_edge(edge)
    if not 1<=len(spans)<=32:
        raise ValueError('Use at most 32 native spans for a directed spline projection.')
    converter=None if isinstance(surface,Geom_BezierSurface) else GeomConvert_BSplineSurfaceToBezierSurface(surface)
    if converter is not None and converter.NbUPatches()*converter.NbVPatches()>256:
        raise ValueError('The target exceeds the native spline knot patch budget.')
    limits=tuple(zip(trim[::2],trim[1::2],strict=True))
    curves=[]
    checked_spans = (piece for span in spans for piece in _certify_conic_trim(span, coordinates, limits)) if preserve_closure else spans
    if openings:
        from UI.model.spline_projection_openings import certify_opening_clearance

        checked_spans = _clearance_pieces(checked_spans, coordinates, openings, certify_opening_clearance)
    for span in checked_spans:
        rational = max(span.weights) - min(span.weights) > 1.e-10
        if rational and not allow_rational:
            raise ValueError('Only polynomial source spline spans are supported for directed spline projection.')
        uv=tuple(coordinates(p) for p in span.poles)
        if not _inside_finite_trim(uv, limits):
            raise ValueError('The source control hull exceeds the finite native spline trim.')
        if converter is not None and allow_rational:
            pieces = _directed_knot_pieces(surface, converter, span, coordinates, uv)
        else:
            patch, local = _choose_patch(surface, converter, uv)
            pieces = ((patch, span, local),)
        for patch, piece, local in pieces:
            if len(curves) >= _PATCH_SPAN_LIMIT:
                raise ValueError('The directed spline exceeds the native knot crossing budget.')
            if weighted_chart:
                projected = compose_weighted_patch(patch, local, piece, ray, transverse)
            else:
                projected = (_compose_rational(patch, local, piece, ray, transverse) if rational
                             else _compose(patch, local, piece.poles, ray, transverse))
            curve, _, _ = native_curve(projected)
            curves.append(curve)
    if len(curves)==1:
        result=cad.Edge(BRepBuilderAPI_MakeEdge(curves[0]).Edge())
    else:
        joined=GeomConvert_CompCurveToBSplineCurve(curves[0])
        for curve in curves[1:]:
            if not joined.Add(curve,1.e-9,True,True,curve.Degree()):
                raise ValueError('The projected spans are not one continuous native curve.')
        result=cad.Edge(BRepBuilderAPI_MakeEdge(joined.BSplineCurve()).Edge())
    if not result.is_valid or result.length<=_TOL:
        raise ValueError('The projected native spline curve is invalid.')
    if preserve_closure and result.is_closed != edge.is_closed:
        raise ValueError('The exact conic restriction changed the source closure.')
    for source,target in zip((edge.position_at(0.),edge.position_at(1.)),
                             (result.position_at(0.),result.position_at(1.)),strict=True):
        delta=target-source
        if transverse(delta).length>_TOL or delta.dot(ray)<-_TOL:
            raise ValueError('The native spline curve did not retain both source rays.')
    return result
