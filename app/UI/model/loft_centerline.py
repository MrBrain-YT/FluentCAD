"""Use centerline stations and geometric end conditions in one solid loft."""
from bisect import bisect_right

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from scipy.interpolate import make_interp_spline
from scipy.optimize import brentq

from UI.model.loft_patch_continuity import PATCH_SUPPORTS, TOLERANCE, support_meets_section
from UI.model.nurbs import nurbs_edge


def _section_parameters(sections, path, start, end):
    probes = np.linspace(0., 1., 129)
    points = [path.position_at(float(t)) for t in probes]
    stations = [start]
    for face in sections[1:-1]:
        origin, normal = face.center(), face.normal_at()
        signed = [(point - origin).dot(normal) for point in points]
        hits = [float(t) for t, value in zip(probes, signed) if abs(value) <= TOLERANCE]
        for i, (a, b) in enumerate(zip(signed, signed[1:])):
            if a * b < -TOLERANCE**2:
                hits.append(brentq(lambda t: (path.position_at(t) - origin).dot(normal), probes[i], probes[i + 1]))
        if len(hits) != 1 or hits[0] <= stations[-1] + 1e-8:
            raise ValueError('The centerline must cross each intermediate section once in its listed order.')
        stations.append(hits[0])
    return [*stations, end]


def _support_jet(face, mode, point, center, derivative, speed):
    if face.geom_type == cad.GeomType.PLANE:
        normal = face.normal_at()
        tangent = derivative - normal * derivative.dot(normal)
        if tangent.length <= TOLERANCE:
            tangent = point - center
    elif face.geom_type == cad.GeomType.CONE:
        cone = BRepAdaptor_Surface(face.wrapped).Cone()
        tangent = point - cad.Vector(cone.Apex().Coord())
    elif face.geom_type == cad.GeomType.CYLINDER:
        tangent = cad.Vector(BRepAdaptor_Surface(face.wrapped).Cylinder().Axis().Direction().Coord())
    else:
        tangent = cad.Vector(BRepAdaptor_Surface(face.wrapped).Direction().Coord())
    if tangent.length <= TOLERANCE:
        raise ValueError('The end condition has a singular tangent at the profile.')
    tangent = tangent.normalized()
    if tangent.dot(derivative) < 0:
        tangent = -tangent
    tangent *= max(abs(tangent.dot(derivative)), speed / 8)
    return [(1, tuple(tangent)), (2, (0., 0., 0.))] if mode == 'curvature' else [(1, tuple(tangent))]


def _rails(sections, path, stations, ends):
    section_wires = [section.outer_wire() for section in sections]
    origin, end = stations[0], stations[-1]
    points = [path.position_at(t) for t in stations]
    start_direction = sections[0].normal_at()
    marks = [0., .25, .5, .75]
    samples = sorted({*stations, *(float(t) for t in np.linspace(origin, end, 9)
                                    if all(abs(t - s) > 1e-7 for s in stations))})
    for fraction in marks:
        rims = [wire.position_at(fraction if start_direction.dot(face.normal_at()) >= 0 else (1 - fraction) % 1)
                for wire, face in zip(section_wires, sections)]
        offsets = [rim - point for rim, point in zip(rims, points)]
        positions = []
        for station in samples:
            span = min(bisect_right(stations, station) - 1, len(stations) - 2)
            weight = (station - stations[span]) / (stations[span + 1] - stations[span])
            positions.append(path.position_at(station) + offsets[span] * (1 - weight) + offsets[span + 1] * weight)
        jets = []
        for side, index, neighbor in (('start', 0, 1), ('end', -1, -2)):
            step = samples[neighbor] - samples[index]
            velocity = (positions[neighbor] - positions[index]) / step
            if side in ends:
                mode, support = ends[side]
                jet = _support_jet(support, mode, rims[index], sections[index].center(), velocity, path.length)
            else:
                jet = [(1, tuple(velocity))]
            # A natural second derivative preserves a smooth continuation at an unconstrained rail end.
            if len(jet) == 1:
                jet.append((2, (0., 0., 0.)))
            jets.append(jet)
        spline = make_interp_spline(samples, [tuple(p) for p in positions], k=5, bc_type=tuple(jets))
        yield nurbs_edge(spline.c, 5, spline.t, None)


def centerline_with_ends(sections, path, ends):
    from UI.model.guided_loft import guided_loft
    from UI.model.loft_end_conditions import constrained_loft

    start, end = path.position_at(0), path.position_at(1)
    length = (end - start).length
    if abs(path.length - length) <= TOLERANCE:
        direction = (end - start).normalized()
        if all(abs(abs(face.normal_at().dot(direction)) - 1) <= TOLERANCE for face in sections):
            try:
                return constrained_loft(sections, ends)
            except ValueError:
                pass
    for side, (_, support) in ends.items():
        if support.geom_type not in PATCH_SUPPORTS:
            raise ValueError('This centerline needs a planar, cylindrical, conical or extruded end support.')
        if not support_meets_section(sections[0 if side == 'start' else -1], support):
            raise ValueError('The support face boundary must coincide with the end section.')
    stations = _section_parameters(sections, path, 0., 1.)
    return guided_loft(sections, list(_rails(sections, path, stations, ends)), ends)


def validate_model_centerline(sections, edge):
    """Orient an exact model guide by its unique crossings of the ordered caps.

    A bounded edge may not be extended to reach an omitted section. Contacts
    with intermediate planes outside the profile, oscillations across a plane,
    and tangent contacts are rejected instead of asking the sweep kernel to
    pick an arbitrary station.
    """
    from OCP.Geom import Geom_Plane, Geom_TrimmedCurve
    from OCP.GeomAPI import GeomAPI_IntCS
    from OCP.gp import gp_Pln

    from UI.model.curve_spans import curve_fraction_at_point, native_curve

    curve, first, last = native_curve(edge)
    trimmed = Geom_TrimmedCurve(curve, first, last)
    positions = []
    tol = TOLERANCE
    ends = edge.position_at(0.), edge.position_at(1.)
    for face in sections:
        normal, origin = face.normal_at(), face.center()
        plane = Geom_Plane(gp_Pln(origin.to_pnt(), normal.to_dir()))
        solver = GeomAPI_IntCS(trimmed, plane)
        if not solver.IsDone() or solver.NbSegments():
            raise ValueError('The model centerline must cross each section plane once.')
        points = [cad.Vector(solver.Point(i).Coord()) for i in range(1, solver.NbPoints() + 1)]
        pin = [point for point in ends if abs((point - origin).dot(normal)) <= tol]
        hits = []
        for point in [*pin, *points]:
            if (not any((point - known).length <= tol for known in hits)
                    and cad.Vertex(*point).distance_to(edge) <= tol):
                hits.append(point)
        if len(hits) != 1:
            raise ValueError('The model centerline must cross each section plane once.')
        point, = hits
        # The centerline may lie inside a hole but must be in the outer contour.
        outer = cad.Face(face.outer_wire())
        if outer.distance_to(cad.Vertex(*point)) > tol:
            raise ValueError('The model centerline must cross inside every outer section contour.')
        if any(border.distance_to(cad.Vertex(*point)) <= tol for border in outer.edges()):
            raise ValueError('A centerline must pass through the interior, not a section rim.')
        fraction = curve_fraction_at_point(edge, point, require_unique=True)
        tangent = edge.tangent_at(point)
        if abs(tangent.dot(normal)) < 1.e-7:
            raise ValueError('The model centerline must cross, not touch, every section plane.')
        positions.append(fraction)
    param_tol = min(1.e-6, tol / max(edge.length, tol))
    reverse = positions[0] > positions[-1]
    oriented = [1. - t if reverse else t for t in positions]
    if abs(oriented[0]) > param_tol or abs(oriented[-1] - 1.) > param_tol:
        raise ValueError('The model centerline must start and end on the first and last sections.')
    if any(b - a <= param_tol for a, b in zip(oriented, oriented[1:])):
        raise ValueError('The model centerline must cross the sections in their listed order.')
    return edge.reversed() if reverse else edge
