"""One native Frenet sweep: an axial line along an exact minor circular arc."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipe
from OCP.GeomFill import GeomFill_IsFrenet
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopoDS import TopoDS

from UI.model.surface_body import (SWEEP_ARC_SURFACE_KIND, SurfaceBody, _equal_straight_edges,
                                   resolve_surface_segment, surface_path_fraction, surface_sweep_path)


def _copied_edge(edge):
    copy = BRepBuilderAPI_Copy(edge.wrapped, True, False)
    if not copy.IsDone():
        raise ValueError('Could not copy the exact sketch section or path.')
    return cad.Edge(TopoDS.Edge_s(copy.Shape()))


def _matched_arc(test, path, displacement, tolerance):
    if test.geom_type != cad.GeomType.CIRCLE or not math.isclose(test.length, path.length, rel_tol=1.e-9, abs_tol=1.e-8):
        return False
    target = [path.position_at(t) + displacement for t in (0., .5, 1.)]
    observed = [test.position_at(t) for t in (0., .5, 1.)]
    return any(all((p - q).length <= tolerance for p, q in zip(target, points))
               for points in (observed, list(reversed(observed))))


def sweep_arc_sketch_segment(sketch, guide, parameters, number=float):
    """An exact cylindrical strip with an axial section and a single arc as its boundary."""
    _guide_id, key = surface_sweep_path(parameters, arc=True)
    meridian = parameters.get('meridian_section') is True
    section = resolve_surface_segment(sketch, parameters['segment_key'])
    path = resolve_surface_segment(guide, key)
    if path.geom_type != cad.GeomType.CIRCLE or not meridian and section.geom_type != cad.GeomType.LINE:
        raise ValueError('Circular Surface Sweep needs one open straight section and one open circular arc.')
    fraction = surface_path_fraction(parameters, number)
    if fraction < 1.:
        from UI.model.finite_curve_path import finite_path_prefix

        ends = tuple(section.position_at(i) for i in (0., 1.))
        hits = [i for i in (0., 1.) if any((path.position_at(i) - endpoint).length <= 1.e-7 for endpoint in ends)]
        if len(hits) != 1:
            raise ValueError('Exactly one arc endpoint must coincide with an endpoint of the section.')
        if hits[0] == 1.:
            path = path.reversed()
        path, = finite_path_prefix((path,), fraction)
    circle = BRepAdaptor_Curve(path.wrapped).Circle()
    radius = circle.Radius()
    if not math.isfinite(radius) or radius <= 1.e-7 or not 1.e-5 <= path.length / radius <= math.pi + 1.e-9:
        raise ValueError('Circular Surface Sweep currently supports a nonzero arc up to 180°.')
    axis = cad.Vector(circle.Axis().Direction().Coord())
    origin = cad.Vector(circle.Location().Coord())
    if meridian:
        return _meridian_sweep(sketch, section, path, axis, origin, radius, path.length / radius)
    ends = tuple(section.position_at(i) for i in (0, 1))
    if (ends[1] - ends[0]).normalized().cross(axis).length > 1.e-10:
        raise ValueError('The selected straight section must be parallel to the arc axis.')
    path_ends = tuple(path.position_at(i) for i in (0, 1))
    hits = [(i, j) for i, p in enumerate(path_ends) for j, q in enumerate(ends) if (p - q).length <= 1.e-7]
    if len(hits) != 1:
        raise ValueError('Exactly one arc endpoint must coincide with an endpoint of the straight section.')
    path_start, section_start = hits[0]
    if path_start:
        path = path.reversed()
    axial = ends[1 - section_start] - ends[section_start]
    start, end = (path.position_at(i) for i in (0, 1))

    wire = cad.Wire([_copied_edge(path)])
    profile = _copied_edge(section)
    pipe = BRepOffsetAPI_MakePipe(wire.wrapped, profile.wrapped, GeomFill_IsFrenet, False)
    if not pipe.IsDone():
        raise ValueError('OCC could not solve the circular path and its axial section.')
    output = pipe.Shape()
    if output.IsNull():
        raise ValueError('Circular Sweep produced no face.')
    if output.ShapeType() == TopAbs_FACE:
        face = cad.Face(TopoDS.Face_s(output))
    elif output.ShapeType() == TopAbs_SHELL and len(faces := cad.Shell(TopoDS.Shell_s(output)).faces()) == 1:
        face = faces[0]
    else:
        raise ValueError('Circular Sweep did not produce a single open cylindrical face.')
    if (face.geom_type != cad.GeomType.CYLINDER or not face.is_valid or face.inner_wires()
            or not face.outer_wire().is_closed or len(face.edges()) != 4
            or not math.isclose(face.area, section.length * path.length, rel_tol=1.e-9, abs_tol=1.e-8)):
        raise ValueError('OCC did not preserve the expected exact cylindrical surface.')
    support = BRepAdaptor_Surface(face.wrapped, True).Cylinder()
    direction = cad.Vector(support.Axis().Direction().Coord())
    support_origin = cad.Vector(support.Location().Coord())
    if (abs(support.Radius() - radius) > 1.e-7 or direction.cross(axis).length > 1.e-10
            or (origin - support_origin).cross(axis).length > 1.e-7):
        raise ValueError('OCC changed the expected circular sweep axis or radius.')

    # Prove both exact section boundaries and both circular traces, rather
    # than accepting a cylindrical surface with the wrong trim or frame.
    axial_ends = [cad.Edge.make_line(point, point + axial) for point in (start, end)]
    arcs = [edge for edge in face.edges() if edge.geom_type == cad.GeomType.CIRCLE]
    lines = [edge for edge in face.edges() if edge.geom_type == cad.GeomType.LINE]
    circle_matches = [{i for i, edge in enumerate(arcs) if _matched_arc(edge, path, shift, 1.e-7)}
                      for shift in (cad.Vector(0., 0., 0.), axial)]
    line_matches = [{i for i, edge in enumerate(lines) if _equal_straight_edges(target, edge)}
                    for target in axial_ends]
    if (len(arcs) != 2 or len(lines) != 2 or any(len(group) != 1 for group in circle_matches + line_matches)
            or circle_matches[0] == circle_matches[1] or line_matches[0] == line_matches[1]):
        raise ValueError('Circular Sweep did not retain the guide and both exact axial end sections.')
    samples = [path.position_at(fraction) + axial * .43 for fraction in (.17, .5, .83)]
    radials = [(sample - origin - axis * (sample - origin).dot(axis)).normalized() for sample in samples]
    if face.normal_at(samples[1]).dot(radials[1]) < 0.:
        face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
    for point, radial in zip(samples, radials):
        if (face.distance_to(cad.Vertex(*point)) > 1.e-7 or face.normal_at(point).dot(radial) < 1. - 1.e-9):
            raise ValueError('Circular Sweep did not preserve the expected outward normal or trim.')
    return SurfaceBody(face, SWEEP_ARC_SURFACE_KIND)


def _trace(point, direction, origin, angle):
    axis = cad.Axis(origin, direction)
    return cad.Vertex(*point).rotate(axis, angle).center()


def _meridian_sweep(sketch, section, path, axis, origin, radius, angle):
    """Revolve one normal-plane open section over the exact travelled arc."""
    from UI.model.surface_revolution import arc_meridian_mean_radius

    endpoints = tuple(section.position_at(i) for i in (0., 1.))
    hits = [i for i in (0., 1.) for point in endpoints if (path.position_at(i) - point).length <= 1.e-7]
    if len(hits) != 1:
        raise ValueError('Exactly one arc endpoint must coincide with an endpoint of the meridian section.')
    if hits[0] == 1.:
        path = path.reversed()
    start = path.position_at(0.)
    radial = (start - origin).normalized()
    tangent = path.tangent_at(0.).normalized()
    if radial.cross(tangent).dot(axis) < 0:
        axis = -axis
    center_axis = cad.Axis(origin, axis)
    if abs(sketch.plane.z_dir.dot(tangent)) < 1. - 1.e-9:
        raise ValueError('The meridian section plane must be normal to the path at its start.')
    if section.geom_type == cad.GeomType.CIRCLE:
        mean_radius = arc_meridian_mean_radius(section, sketch.plane, center_axis)
    elif section.geom_type == cad.GeomType.LINE:
        radii = [float((point - origin).dot(radial)) for point in endpoints]
        if min(radii) <= 1.e-7:
            raise ValueError('The meridian section must not touch or cross the circular path axis.')
        mean_radius = math.fsum(radii) * .5
    else:
        raise ValueError('The meridian section needs one native open line or circular arc.')
    degrees = math.degrees(angle)
    face = cad.Face.revolve(_copied_edge(section), degrees, center_axis)
    if (not face.is_valid or face.inner_wires() or len(face.edges()) != 4
            or not math.isclose(face.area, mean_radius * section.length * angle, rel_tol=1.e-8, abs_tol=1.e-8)):
        raise ValueError('The exact meridian sweep face or its trim could not be verified.')
    expected = [tuple(_trace(section.position_at(t), axis, origin, phase) for t in (0., .5, 1.))
                for phase in (0., degrees)]
    expected += [tuple(_trace(endpoint, axis, origin, degrees * t) for t in (0., .5, 1.))
                 for endpoint in endpoints]
    candidates = [tuple(edge.position_at(t) for t in (0., .5, 1.)) for edge in face.edges()]
    for sequence in expected:
        hits = [i for i, points in enumerate(candidates)
                if any(all((a - b).length <= 1.e-7 * max(1., radius) for a, b in zip(sequence, test, strict=True))
                       for test in (points, points[::-1]))]
        if len(hits) != 1:
            raise ValueError('The native result changed an end section or a circular trace.')
        candidates.pop(hits[0])
    return SurfaceBody(face, SWEEP_ARC_SURFACE_KIND)
