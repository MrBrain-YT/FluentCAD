"""Directed affine images of finite native Bézier and rational B-spline edges."""

import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Standard import Standard_Failure

from UI.model.curve_spans import native_curve


EXACT_ORTHOGRAPHIC_SPLINE = 'exact_orthographic_spline'
EXACT_ORTHOGRAPHIC_SPLINE_ARCHIVE = 656
EXACT_ORTHOGRAPHIC_PERIODIC = 'exact_orthographic_periodic'
EXACT_ORTHOGRAPHIC_PERIODIC_ARCHIVE = 678
EXACT_ORTHOGRAPHIC_PERIODIC_SPAN = 'exact_orthographic_periodic_span'
EXACT_ORTHOGRAPHIC_PERIODIC_SPAN_ARCHIVE = 679
_KINDS = (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)


def _bounded_positive_basis(edge):
    if edge.geom_type not in _KINDS or edge.is_closed or not edge.is_valid:
        raise ValueError('Choose an open native Bézier or B-spline for exact orthographic projection.')
    source, first, last = native_curve(edge)
    if (source.IsPeriodic() or not 1 <= source.Degree() <= 8 or not 2 <= source.NbPoles() <= 64
            or not math.isfinite(first) or not math.isfinite(last) or not first < last):
        raise ValueError('The native spline exceeds the exact orthographic projection bounds.')
    bounded = source.Copy()
    if edge.geom_type == cad.GeomType.BEZIER:
        bounded.Segment(first, last)
    else:
        bounded.Segment(first, last, 1.e-10)
    if (bounded.NbPoles() > 64 or any(
            not math.isfinite(bounded.Weight(i)) or not 1.e-8 <= bounded.Weight(i) <= 1.e8
            for i in range(1, bounded.NbPoles() + 1))):
        raise ValueError('Exact orthographic projection needs bounded positive spline weights.')
    return source, first, last, bounded


def _flatten(plane, point):
    local = plane.to_local_coords(point)
    return plane.from_local_coords((local.X, local.Y, 0.))


def qualifies_exact_spline(edge, target):
    """Only turn on the new recipe for independent spatial (not coplanar) edges."""
    try:
        _, _, _, basis = _bounded_positive_basis(edge)
        heights = [target.to_local_coords(basis.Pole(i).Coord()).Z for i in range(1, basis.NbPoles() + 1)]
        return max(heights) - min(heights) > 1.e-7
    except (ValueError, RuntimeError, Standard_Failure):
        return False


def exact_orthographic_spline(edge, target):
    """Affine projection commutes with positive-weight spline evaluation."""
    try:
        source, lo, hi, basis = _bounded_positive_basis(edge)
        poles = [_flatten(target, cad.Vector(basis.Pole(i).Coord())) for i in range(1, basis.NbPoles() + 1)]
        if any(not all(math.isfinite(coord) for coord in pole) for pole in poles):
            raise ValueError('The projected spline contains a nonfinite control point.')
        # Positive weights keep the entire finite projection within the
        # projected pole hull. This is stronger than coincident endpoints.
        if max((pole - poles[0]).length for pole in poles) <= 1.e-8:
            return poles[0]
        for i, pole in enumerate(poles, 1):
            basis.SetPole(i, pole.to_pnt(), basis.Weight(i))
        maker = BRepBuilderAPI_MakeEdge(basis)
        if not maker.IsDone():
            raise ValueError('Could not build the directed projected spline.')
        result = cad.Edge(maker.Edge())
        if not edge.is_forward:
            result = result.reversed()
        if result.geom_type != edge.geom_type or not result.is_valid:
            raise ValueError('Could not retain the exact native projected-spline family.')
        a, b = basis.FirstParameter(), basis.LastParameter()
        for station in (0., .17, .36, .51, .79, 1.):
            expected = _flatten(target, cad.Vector(source.Value(lo + (hi - lo) * station).Coord()))
            found = cad.Vector(basis.Value(a + (b - a) * station).Coord())
            if (found - expected).length > 1.e-7:
                raise ValueError('Could not verify the exact finite projected-spline stations.')
        return result
    except Standard_Failure as exc:
        raise ValueError('Could not project the exact bounded spline onto this sketch plane.') from exc

def _full_period_basis(edge):
    if edge.geom_type != cad.GeomType.BSPLINE or not edge.is_closed or not edge.is_valid:
        raise ValueError('Choose one complete native periodic B-spline for the projection.')
    source, first, last = native_curve(edge)
    if (not source.IsPeriodic() or not 1 <= source.Degree() <= 8 or not 3 <= source.NbPoles() <= 64
            or not math.isfinite(first) or not math.isfinite(last) or not first < last):
        raise ValueError('The periodic spline exceeds the exact orthographic projection bounds.')
    period = source.Period()
    if not math.isfinite(period) or abs((last-first)-period) > 1.e-9 * max(1., period):
        raise ValueError('Choose one complete native periodic B-spline for the projection.')
    weights = tuple(source.Weight(i) for i in range(1, source.NbPoles()+1))
    if any(not math.isfinite(w) or not 1.e-8 <= w <= 1.e8 for w in weights):
        raise ValueError('Exact orthographic projection needs bounded positive spline weights.')
    return source, first, last, weights


def qualifies_exact_periodic(edge, target):
    """Leave coplanar and parallel-offset periodic curves on their old recipe."""
    try:
        basis, _, _, weights = _full_period_basis(edge)
        heights = [target.to_local_coords(basis.Pole(i).Coord()).Z for i in range(1, len(weights)+1)]
        return all(map(math.isfinite, heights)) and max(heights)-min(heights) > 1.e-7
    except (ValueError, RuntimeError, Standard_Failure):
        return False


def exact_orthographic_periodic(edge, target):
    """Project the original homogeneous control net, keeping its single seam and period."""
    try:
        source, lo, hi, weights = _full_period_basis(edge)
        basis = source.Copy()
        poles = [_flatten(target, cad.Vector(source.Pole(i).Coord())) for i in range(1, len(weights)+1)]
        if any(not all(math.isfinite(coord) for coord in pole) for pole in poles):
            raise ValueError('The projected spline contains a nonfinite control point.')
        offsets = [pole-poles[0] for pole in poles[1:]]
        baseline = max(offsets, key=lambda offset: offset.length)
        if baseline.length <= 1.e-8:
            return poles[0]
        if all(baseline.cross(offset).length / baseline.length <= 1.e-8 for offset in offsets):
            raise ValueError('The periodic spline projects to a line, not a closed usable curve.')
        for i, (pole, weight) in enumerate(zip(poles, weights, strict=True), 1):
            basis.SetPole(i, pole.to_pnt(), weight)
        maker = BRepBuilderAPI_MakeEdge(basis, lo, hi)
        if not maker.IsDone():
            raise ValueError('Could not retain the seam of the projected periodic spline.')
        result = cad.Edge(maker.Edge())
        if not edge.is_forward:
            result = result.reversed()
        actual, first, last, projected_weights = _full_period_basis(result)
        if (actual.Degree() != source.Degree() or actual.NbKnots() != source.NbKnots()
                or projected_weights != weights or max(abs(first-lo), abs(last-hi)) > 1.e-8):
            raise ValueError('The projected periodic spline changed its native parameter basis.')
        for i in range(1, actual.NbKnots()+1):
            if actual.Knot(i) != source.Knot(i) or actual.Multiplicity(i) != source.Multiplicity(i):
                raise ValueError('The projected periodic spline changed its native knots.')
        for station in (0., .05, .17, .36, .51, .79, .95, 1.):
            parameter = lo + (hi-lo)*station
            expected = _flatten(target, cad.Vector(source.Value(parameter).Coord()))
            found = cad.Vector(actual.Value(parameter).Coord())
            if (found-expected).length > 1.e-7:
                raise ValueError('Could not verify the exact projected periodic stations.')
        return result
    except Standard_Failure as exc:
        raise ValueError('Could not project the exact bounded periodic spline onto this sketch plane.') from exc

def _finite_periodic_basis(edge):
    if edge.geom_type != cad.GeomType.BSPLINE or edge.is_closed or not edge.is_valid:
        raise ValueError('Choose an open trim of one native periodic B-spline.')
    source, first, last = native_curve(edge)
    if (not source.IsPeriodic() or not 1 <= source.Degree() <= 8 or not 3 <= source.NbPoles() <= 64
            or not math.isfinite(first) or not math.isfinite(last) or not first < last):
        raise ValueError('The periodic spline exceeds the exact orthographic projection bounds.')
    period = source.Period()
    interval = last-first
    if not math.isfinite(period) or not 1.e-8 < interval < period-1.e-9*max(1., period):
        raise ValueError('The selected trim must cover less than one complete period.')
    basis = source.Copy()
    basis.Segment(first,last,1.e-10)
    if (basis.IsPeriodic() or not 2 <= basis.NbPoles() <= 64 or basis.Degree() != source.Degree()
            or abs((basis.LastParameter()-basis.FirstParameter())-interval) > 1.e-8):
        raise ValueError('Could not retain the exact interval of the trimmed periodic spline.')
    weights = tuple(basis.Weight(i) for i in range(1, basis.NbPoles()+1))
    if any(not math.isfinite(w) or not 1.e-8 <= w <= 1.e8 for w in weights):
        raise ValueError('Exact orthographic projection needs bounded positive spline weights.')
    return source, first, last, basis, weights


def qualifies_exact_periodic_span(edge, target):
    try:
        _, _, _, basis, weights = _finite_periodic_basis(edge)
        heights = [target.to_local_coords(basis.Pole(i).Coord()).Z for i in range(1, len(weights)+1)]
        return all(map(math.isfinite, heights)) and max(heights)-min(heights) > 1.e-7
    except (ValueError, RuntimeError, Standard_Failure):
        return False


def exact_orthographic_periodic_span(edge, target):
    """Project the bounded, directed native interval even if it straddles the seam."""
    try:
        source, lo, hi, basis, weights = _finite_periodic_basis(edge)
        poles = [_flatten(target, cad.Vector(basis.Pole(i).Coord())) for i in range(1,len(weights)+1)]
        if any(not all(math.isfinite(coord) for coord in pole) for pole in poles):
            raise ValueError('The projected spline contains a nonfinite control point.')
        if max((pole-poles[0]).length for pole in poles) <= 1.e-8:
            return poles[0]
        for i, (pole, weight) in enumerate(zip(poles, weights, strict=True),1):
            basis.SetPole(i, pole.to_pnt(), weight)
        maker = BRepBuilderAPI_MakeEdge(basis)
        if not maker.IsDone():
            raise ValueError('Could not build the projected open periodic interval.')
        result = cad.Edge(maker.Edge())
        if not edge.is_forward:
            result = result.reversed()
        if result.geom_type != cad.GeomType.BSPLINE or result.is_closed or not result.is_valid:
            raise ValueError('Could not retain the native projected periodic interval.')
        actual, first, last = native_curve(result)
        if (actual.IsPeriodic() or actual.Degree() != source.Degree()
                or actual.IsRational() != basis.IsRational()
                or tuple(actual.Weight(i) for i in range(1, actual.NbPoles()+1)) != weights):
            raise ValueError('The projected interval changed its native spline family.')
        for station in (0., .05, .17, .36, .51, .79, .95, 1.):
            expected = _flatten(target, cad.Vector(source.Value(lo+(hi-lo)*station).Coord()))
            found = cad.Vector(actual.Value(first+(last-first)*station).Coord())
            if (found-expected).length > 1.e-7:
                raise ValueError('Could not verify the projected finite periodic stations.')
        return result
    except Standard_Failure as exc:
        raise ValueError('Could not project the exact open periodic interval onto this sketch plane.') from exc
