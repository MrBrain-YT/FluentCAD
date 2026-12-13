"""Exact periodic loft for compatible circular and elliptical sections on a ring."""
from itertools import combinations
import math

import build123d as cad


def _circle_wire(wire):
    edges = list(wire.edges())
    if (len(edges) != 1 or edges[0].geom_type != cad.GeomType.CIRCLE
            or not edges[0].is_closed):
        raise ValueError('Closed Loft requires exact circular rims for this ring.')
    circle = edges[0]
    return circle.arc_center, circle.radius


def _ring_rim(wire):
    edges = list(wire.edges())
    if (len(edges) != 1 or edges[0].geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)
            or not edges[0].is_closed):
        raise ValueError('Closed ring Loft requires exact circular or elliptical rims.')
    edge, = edges
    if edge.geom_type == cad.GeomType.CIRCLE:
        return edge.arc_center, edge.radius, edge.radius, None
    ellipse = edge.geom_adaptor().Ellipse()
    return (cad.Vector(ellipse.Location().Coord()), ellipse.MajorRadius(), ellipse.MinorRadius(),
            cad.Vector(ellipse.XAxis().Direction().Coord()))


def _section(face):
    if not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Closed Loft needs planar ring sections.')
    outer = _ring_rim(face.outer_wire())
    holes = face.inner_wires()
    inner = None
    if len(holes) > 1:
        raise ValueError('Closed ring Loft accepts at most one concentric hole per section.')
    if holes:
        inner = _ring_rim(holes[0])
        if (outer[0] - inner[0]).length > max(1., outer[1]) * 1.e-7:
            raise ValueError('Closed ring Loft requires a concentric inner rim.')
    return outer, inner, face.normal_at().normalized()


def _section_radii(rim, ring_axis, radial):
    _, major, minor, long_axis = rim
    if long_axis is None or abs(major - minor) <= 1.e-9:
        return major, minor
    if abs(long_axis.dot(radial)) > 1. - 1.e-8:
        return major, minor
    if abs(long_axis.dot(ring_axis)) > 1. - 1.e-8:
        return minor, major
    raise ValueError('Align the ellipse axes with the ring radial and axial directions.')

def _ring_frame(points):
    start = points[0]
    candidates = [(a - start, b - start) for a, b in combinations(points[1:], 2)]
    first, second = max(candidates, key=lambda pair: pair[0].cross(pair[1]).length**2)
    cross = first.cross(second)
    spread = max((point - start).length for point in points)
    if spread <= 1.e-7 or cross.length <= spread**2 * 1.e-7:
        raise ValueError('Choose spaced, noncollinear sections for a closed ring.')
    length2 = cross.length**2
    center = start + (second.cross(cross) * first.length**2
                      + cross.cross(first) * second.length**2) / (2 * length2)
    radius = (start - center).length
    if not math.isfinite(radius) or radius <= 1.e-7:
        raise ValueError('The selected sections do not define a regular ring.')
    return center, radius, (start - center).normalized(), cross.normalized()


def _one_lap(stations):
    angles = [*stations, stations[0]]
    forward = [(b - a) % math.tau for a, b in zip(angles, angles[1:])]
    if any(min(gap, math.tau - gap) <= 1.e-7 for gap in forward):
        raise ValueError('Two Closed Loft sections occupy the same ring station.')
    # The three-point circumcircle determines an unoriented axis. Either
    # traversal is valid, but jumping across already traversed stations is not.
    backward = [math.tau - gap for gap in forward]
    if min(abs(math.fsum(forward) - math.tau), abs(math.fsum(backward) - math.tau)) > 1.e-6:
        raise ValueError('Reorder Closed Loft sections to make one continuous lap.')


def closed_ring_loft(sections):
    """Close the loft with a native periodic toroidal surface and no end caps.

    Identical circles use analytic toroidal faces. Varying circles or
    axis-aligned ellipses use a native rational periodic patch network.
    Unsupported shapes fail before OCC receives partially compatible rings.
    """
    if not 3 <= len(sections) <= 100:
        raise ValueError('Closed Loft requires at least three sections.')
    rings = [_section(face) for face in sections]
    center, major, axis_x, normal = _ring_frame([outer[0] for outer, _, _ in rings])
    axis_y = normal.cross(axis_x).normalized()
    tolerance = max(1., major, max(outer[1] for outer, _, _ in rings)) * 1.e-7
    stations, all_outer, all_inner = [], [], []
    has_bore = rings[0][1] is not None
    for outer, inner, section_normal in rings:
        if (inner is not None) != has_bore:
            raise ValueError('The closed ring bore must be consistent across all sections.')
        origin = outer[0]
        offset = origin - center
        if abs(offset.dot(normal)) > tolerance or abs(offset.length - major) > tolerance:
            raise ValueError('The section centers must lie on one circular centerline.')
        radial = offset.normalized()
        if abs(normal.cross(radial).dot(section_normal)) < 1. - 1.e-8:
            raise ValueError('Each section must be perpendicular to the ring centerline.')
        radii = _section_radii(outer, normal, radial)
        if min(radii) <= tolerance or radii[0] >= major - tolerance:
            raise ValueError('The rim is too large for the ring, or too small to form a solid.')
        all_outer.append(radii)
        if inner is not None:
            inside = _section_radii(inner, normal, radial)
            if min(inside) <= tolerance or any(a - b <= tolerance for a, b in zip(radii, inside, strict=True)):
                raise ValueError('The closed loft wall or bore is too thin to build.')
            all_inner.append(inside)
        stations.append(math.atan2(radial.dot(axis_y), radial.dot(axis_x)))
    _one_lap(stations)
    minor, bore = all_outer[0][0], all_inner[0][0] if has_bore else None
    coaxial_circular = (all(abs(radius - minor) <= tolerance for rr in all_outer for radius in rr)
                       and (not has_bore or all(abs(radius - bore) <= tolerance
                                               for rr in all_inner for radius in rr)))
    if not coaxial_circular:
        from UI.model.variable_ring_loft import variable_ring_loft

        return variable_ring_loft(center, major, axis_x, axis_y, stations, all_outer, all_inner if has_bore else None)
    plane = cad.Plane(center, x_dir=axis_x, z_dir=normal)
    solid = cad.Solid.make_torus(major, minor, plane)
    if bore is not None:
        solid = solid.cut(cad.Solid.make_torus(major, bore, plane))
    expected = math.tau * major * math.pi * (minor**2 - (0. if bore is None else bore**2))
    if (not hasattr(solid, 'solids') or len(solid.solids()) != 1 or not solid.is_valid
            or not math.isfinite(solid.volume) or abs(solid.volume - expected) > 1.e-6 * max(1., expected)):
        raise ValueError('Closed Loft did not produce one verified periodic ring.')
    return solid
