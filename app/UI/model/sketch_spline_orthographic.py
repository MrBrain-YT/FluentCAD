"""Directed affine images of finite native Bézier and rational B-spline edges."""

import math

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Standard import Standard_Failure

from UI.model.curve_spans import native_curve


EXACT_ORTHOGRAPHIC_SPLINE = 'exact_orthographic_spline'
EXACT_ORTHOGRAPHIC_SPLINE_ARCHIVE = 656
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
