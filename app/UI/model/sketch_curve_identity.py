"""Check the exact native representation of a reconstructed planar CAD edge."""
import build123d as cad


def same_native_planar_curve(edge, restored, plane, *, tolerance=1.e-6):
    from UI.model.curve_spans import native_curve

    if (restored.geom_type != edge.geom_type or edge.is_closed != restored.is_closed
            or edge.is_forward != restored.is_forward or abs(restored.length - edge.length) > tolerance):
        return False
    original, start, end = native_curve(plane.to_local_coords(edge))
    independent, first, last = native_curve(plane.to_local_coords(restored))
    if max(abs(first - start), abs(last - end)) > 1e-8 * max(1., abs(start), abs(end)):
        return False
    if edge.geom_type in (cad.GeomType.BEZIER, cad.GeomType.BSPLINE):
        if (original.Degree() != independent.Degree() or original.NbPoles() != independent.NbPoles()
                or original.IsRational() != independent.IsRational()):
            return False
        for index in range(1, original.NbPoles() + 1):
            if (original.Pole(index).Distance(independent.Pole(index)) > tolerance
                    or abs(original.Weight(index) - independent.Weight(index)) > 1e-9):
                return False
        if edge.geom_type == cad.GeomType.BSPLINE:
            if original.IsPeriodic() != independent.IsPeriodic() or original.NbKnots() != independent.NbKnots():
                return False
            for index in range(1, original.NbKnots() + 1):
                if (abs(original.Knot(index) - independent.Knot(index)) > 1e-9
                        or original.Multiplicity(index) != independent.Multiplicity(index)):
                    return False
    return all(original.Value(start + (end - start) * t).Distance(
        independent.Value(first + (last - first) * t)) <= tolerance for t in (0., .25, .5, .75, 1.))
