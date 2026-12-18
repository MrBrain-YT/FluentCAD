"""Associative exact projection of named sketch geometry onto supported solid faces."""
import math
from uuid import uuid4

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.cylindrical_surface_offset import cylindrical_rectangle

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_projection_curves import sketch_curve_name

PROJECT_SURFACE = 'project_surface'
PARALLEL_CURVE_MODES = ('normal_curve', 'vector_curve')
INTERSECTION_MODES = ('intersection', 'intersection_cylinder', 'intersection_sphere')
CIRCULAR_CLOSEST_MODES = ('closest_circle_cylinder', 'closest_circle_sphere')
PLANAR_CURVE_KINDS = (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE)


def named_surface_projection_lines(sketch):
    edges = []
    for entity, tool in zip(getattr(sketch, 'entities', ()), getattr(sketch, 'tools', ())):
        names = entity.get('points', ())
        if (entity['type'] != 'line' or not isinstance(names, list) or not all(isinstance(name, str) for name in names)
                or getattr(tool, 'corner_limits', {})):
            continue
        for segment, edge in indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)):
            if edge.geom_type == cad.GeomType.LINE:
                edges.append((sketch_curve_name(entity, segment), edge))
    counts = {}
    for key, _ in edges:
        counts[key] = counts.get(key, 0) + 1
    return [(key, edge) for key, edge in edges if counts[key] == 1]


def named_surface_projection_curves(sketch):
    edges = list(named_surface_projection_lines(sketch))
    for entity, tool in zip(getattr(sketch, 'entities', ()), getattr(sketch, 'tools', ())):
        if entity['type'] not in ('circle', 'arc', 'curve', 'ellipse', 'fit_spline', 'spline', 'nurbs', 'periodic_nurbs'):
            continue
        refs = entity.get('points', [entity.get('center')])
        if not isinstance(refs, list) or not refs or not all(isinstance(ref, str) and ref for ref in refs):
            continue
        for segment, edge in indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)):
            if edge.geom_type in PLANAR_CURVE_KINDS:
                edges.append((sketch_curve_name(entity, segment), edge))
    counts = {}
    for key, _ in edges:
        counts[key] = counts.get(key, 0) + 1
    return [(key, edge) for key, edge in edges if counts[key] == 1]


def _direction(vector):
    if (not isinstance(vector, (list, tuple)) or len(vector) != 3
            or not all(type(value) in (float, int) and -1.e100 <= value <= 1.e100 for value in vector)):
        raise ValueError('Enter a finite world XYZ direction vector.')
    value = np.asarray(vector, dtype=float)
    length = np.linalg.norm(value)
    if not np.isfinite(length) or length <= 1e-10:
        raise ValueError('Enter a nonzero world XYZ direction vector.')
    return value / length


def _projected_segment(edge, face, vector, *, forward_only):
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Project to Surface currently supports named straight sketch segments only.')
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Project to Surface currently requires a planar solid face.')
    normal = np.asarray(tuple(face.normal_at()))
    origin = np.asarray(tuple(face.center()))
    direction = normal if vector is None else _direction(vector)
    denominator = float(np.dot(direction, normal))
    if abs(denominator) <= 1.e-9:
        raise ValueError('The projection vector is parallel to the selected face.')
    endpoints = [np.asarray(tuple(edge.position_at(u))) for u in (0., 1.)]
    distances = [float(np.dot(origin - point, normal)) / denominator for point in endpoints]
    if forward_only and min(distances) < -1e-8:
        raise ValueError('The selected face is behind an endpoint along that vector. Reverse the vector or choose another face.')
    projected = [tuple(point + distance * direction) for point, distance in zip(endpoints, distances)]
    if np.linalg.norm(np.subtract(*projected)) <= 1.e-6:
        raise ValueError('The segment projects to a point, not a straight segment.')
    return cad.Edge.make_line(*projected), projected


def _lines_inside_face(line, face):
    common = BRepAlgoAPI_Common(line.wrapped, face.wrapped)
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not verify containment on the trimmed face.')
    return cad.Compound(common.Shape()).edges()


def exact_projection_on_planar_face(edge, face, vector=None):
    """Transfer the whole exact line; reject clipping at outer wires or holes."""
    result, projected = _projected_segment(edge, face, vector, forward_only=vector is not None)
    contained = _lines_inside_face(result, face)
    # A sum of edge lengths alone could accept overlapping fragments, or a
    # clipped segment across a hole. Require one exact matching edge.
    tolerance = max(2.e-7, result.length * 1.e-9)
    if len(contained) == 1 and abs(contained[0].length - result.length) <= tolerance:
        a, b = [cad.Vector(point) for point in projected]
        hit_a, hit_b = contained[0].position_at(0.), contained[0].position_at(1.)
        if min(max((a - hit_a).length, (b - hit_b).length),
               max((a - hit_b).length, (b - hit_a).length)) <= tolerance:
            return result
    raise ValueError('The projection must stay entirely on the trimmed face, outside holes.')


def exact_curve_projection_on_parallel_face(edge, source_normal, face, vector=None):
    """Use a rigid native translation, so radii, poles and parameterization are retained."""
    if edge.geom_type not in PLANAR_CURVE_KINDS or face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Select a named curved sketch edge and a planar target face.')
    normal = np.asarray(tuple(face.normal_at()))
    if np.linalg.norm(np.cross(_direction(source_normal), normal)) > 1.e-10:
        raise ValueError('Curved projection requires the target face to be parallel to the source sketch.')
    direction = normal if vector is None else _direction(vector)
    denominator = float(np.dot(direction, normal))
    if abs(denominator) <= 1.e-9:
        raise ValueError('The projection vector is parallel to the selected face.')
    a = np.asarray(tuple(edge.position_at(0.)))
    origin = np.asarray(tuple(face.center()))
    distance = float(np.dot(origin - a, normal) / denominator)
    if vector is not None and distance < -1.e-8:
        raise ValueError('The target face is behind the source curve along that vector.')
    result = edge.moved(cad.Pos(*tuple(direction * distance)))
    if not result.is_valid:
        raise ValueError('Could not translate the native source curve.')
    common = _lines_inside_face(result, face)
    # Common is a subset of the translated edge. Require a single connected
    # piece of the same length and closure, not a union of clipped fragments.
    if (len(common) != 1 or common[0].is_closed != result.is_closed
            or not math.isclose(common[0].length, result.length, rel_tol=1.e-9, abs_tol=2.e-7)):
        raise ValueError('The projection must stay entirely on the trimmed face, outside holes.')
    return result


def intersection_curve_on_planar_face(edge, source_normal, face):
    """Intersect the source segment's normal extrusion with a trimmed planar face."""
    infinite_strip_crossing, endpoints = _projected_segment(edge, face, source_normal, forward_only=False)
    clipped = _lines_inside_face(infinite_strip_crossing, face)
    if len(clipped) != 1 or clipped[0].geom_type != cad.GeomType.LINE or clipped[0].length <= 1.e-6:
        raise ValueError('Intersection Curve requires exactly one nondegenerate connected segment on the face.')
    start = cad.Vector(endpoints[0])
    a, b = [clipped[0].position_at(t) for t in (0., 1.)]
    if (b - start).length < (a - start).length:
        a, b = b, a
    return cad.Edge.make_line(a, b)


def intersection_curve_on_cylindrical_face(edge, source_normal, face):
    """Exact closed conic from a straight sketch strip across a complete cylinder."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Intersection Curve requires a straight source segment.')
    try:
        cylinder, _, full, _, _ = cylindrical_rectangle(face)
    except ValueError as exc:
        raise ValueError('Intersection Curve needs a complete cylindrical side without holes.') from exc
    if not full:
        raise ValueError('Intersection Curve needs a complete cylindrical side without holes.')
    a, b = [np.asarray(tuple(edge.position_at(t))) for t in (0., 1.)]
    span = b - a
    length = float(np.linalg.norm(span))
    if not math.isfinite(length) or length <= 1.e-6:
        raise ValueError('Intersection Curve requires a straight source segment.')
    along = span / length
    extrusion = _direction(source_normal)
    if abs(np.dot(along, extrusion)) > 1.e-9:
        raise ValueError('The source segment must lie in its sketch plane.')
    normal = np.cross(along, extrusion)
    normal /= np.linalg.norm(normal)
    axis = np.asarray(cylinder.Axis().Direction().Coord())
    origin = np.asarray(cylinder.Location().Coord())
    cosine = float(np.clip(np.dot(axis, normal), -1., 1.))
    if abs(cosine) <= 1.e-4:
        raise ValueError('The sketch strip must cross the cylinder, not run parallel to its axis.')
    axial = float(np.dot(a - origin, normal) / cosine)
    center = origin + axial * axis
    radius = cylinder.Radius()
    major_direction = axis - cosine * normal
    sine = float(np.linalg.norm(major_direction))
    semimajor = radius / abs(cosine)
    if sine <= 1.e-12:
        major_direction = along
    else:
        major_direction /= sine
    minor_direction = np.cross(normal, major_direction)
    axial_extent = semimajor * sine
    support = BRepAdaptor_Surface(face.wrapped, True)
    tolerance = max(1.e-7, 1.e-9 * semimajor)
    if (axial - axial_extent <= support.FirstVParameter() + tolerance
            or axial + axial_extent >= support.LastVParameter() - tolerance):
        raise ValueError('The whole section must lie between the cylindrical rims.')
    extent = math.hypot(semimajor * np.dot(along, major_direction), radius * np.dot(along, minor_direction))
    center_u = float(np.dot(center - a, along))
    if center_u - extent < -tolerance or center_u + extent > length + tolerance:
        raise ValueError('The source segment is too short to span the complete cylindrical section.')
    plane = cad.Plane(origin=tuple(center), x_dir=tuple(major_direction), z_dir=tuple(normal))
    if sine <= 1.e-12 or semimajor == radius:
        result = cad.Edge.make_circle(radius, plane)
    else:
        result = cad.Edge.make_ellipse(semimajor, radius, plane)
    if not result.is_valid or not result.is_closed:
        raise ValueError('Could not construct a valid closed cylindrical section.')
    return result


def closest_projection_on_cylinder(edge, face):
    """Project to a complete finite cylindrical band where the exact result is simple."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Closest Point currently supports named straight sketch segments only.')
    try:
        cylinder, _, full, _, _ = cylindrical_rectangle(face)
    except ValueError as exc:
        raise ValueError('Closest Point requires a complete cylindrical side without holes or irregular trims.') from exc
    if not full:
        raise ValueError('Closest Point requires a complete cylindrical side, not a sector.')
    support = BRepAdaptor_Surface(face.wrapped, True)
    origin = np.asarray(cylinder.Location().Coord())
    axis = np.asarray(cylinder.Axis().Direction().Coord())
    a, b = [np.asarray(tuple(edge.position_at(t))) - origin for t in (0., 1.)]
    za, zb = np.dot(a, axis), np.dot(b, axis)
    tolerance = 1.e-8
    if (min(za, zb) < support.FirstVParameter() - tolerance
            or max(za, zb) > support.LastVParameter() + tolerance):
        raise ValueError('The projected segment must stay between the cylindrical rims.')
    ra, rb = a - za * axis, b - zb * axis
    radial_delta = rb - ra
    radial_change = np.linalg.norm(radial_delta)
    if radial_change <= tolerance:
        radial = (ra + rb) / 2.
        distance = np.linalg.norm(radial)
        if distance <= 1.e-6:
            raise ValueError('Closest Point is ambiguous on the cylinder axis.')
        if abs(zb - za) <= 1.e-6:
            raise ValueError('Closest Point does not produce a nondegenerate curve.')
        foot = origin + cylinder.Radius() * radial / distance
        return cad.Edge.make_line(tuple(foot + za * axis), tuple(foot + zb * axis))
    if abs(zb - za) > tolerance:
        raise ValueError('Use a segment parallel or perpendicular to the cylinder axis.')
    t = float(np.clip(-np.dot(ra, radial_delta) / np.dot(radial_delta, radial_delta), 0., 1.))
    if np.linalg.norm(ra + t * radial_delta) <= 1.e-6:
        raise ValueError('Closest Point is ambiguous where the segment reaches the cylinder axis.')
    foot = origin + (za + zb) / 2. * axis
    points = [foot + cylinder.Radius() * point / np.linalg.norm(point) for point in (ra, (ra + rb) / 2., rb)]
    if np.linalg.norm(points[0] - points[-1]) <= 1.e-6:
        raise ValueError('The segment projects to a point, not a curve.')
    result = cad.Edge.make_three_point_arc(*(tuple(point) for point in points))
    if not result.is_valid or result.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Could not construct an exact circular projection.')
    return result


def _complete_sphere(face):
    if face.geom_type != cad.GeomType.SPHERE or face.inner_wires() or not face.is_valid:
        raise ValueError('Choose a complete spherical face, not a sector or cap.')
    support = BRepAdaptor_Surface(face.wrapped, True)
    sphere = support.Sphere()
    radius = sphere.Radius()
    start, stop = support.FirstVParameter(), support.LastVParameter()
    if (not math.isfinite(radius) or not 1.e-6 < radius <= 1.e8
            or not math.isclose(support.LastUParameter() - support.FirstUParameter(), 2. * math.pi, abs_tol=1.e-9)
            or not math.isclose(start, -math.pi / 2., abs_tol=1.e-9)
            or not math.isclose(stop, math.pi / 2., abs_tol=1.e-9)
            or not math.isclose(face.area, 4. * math.pi * radius ** 2, rel_tol=1.e-9)):
        raise ValueError('Choose a complete spherical face, not a sector or cap.')
    return np.asarray(sphere.Location().Coord()), radius


def intersection_curve_on_spherical_face(edge, source_normal, face):
    """Intersect the source normal strip with a sphere: one full circle or contiguous arc."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Intersection Curve requires a straight source segment.')
    origin, radius = _complete_sphere(face)
    a, b = (np.asarray(tuple(edge.position_at(t))) for t in (0., 1.))
    length = float(np.linalg.norm(b - a))
    if not math.isfinite(length) or length <= 1.e-6:
        raise ValueError('Intersection Curve requires a finite nonzero segment.')
    along = (b - a) / length
    extrusion = _direction(source_normal)
    if abs(np.dot(along, extrusion)) > 1.e-9:
        raise ValueError('The source segment must lie in its sketch plane.')
    normal = np.cross(along, extrusion)
    normal /= np.linalg.norm(normal)
    extrusion = np.cross(normal, along)
    signed = float(np.dot(origin - a, normal))
    tolerance = max(1.e-7, radius * 1.e-9)
    if abs(signed) >= radius - tolerance:
        raise ValueError('The source strip misses or is only tangent to the sphere.')
    center = origin - signed * normal
    section_radius = math.sqrt((radius - abs(signed)) * (radius + abs(signed)))
    station = float(np.dot(center - a, along))
    low, high = -station, length - station
    if high <= -section_radius + tolerance or low >= section_radius - tolerance:
        raise ValueError('The finite source segment does not reach the spherical section.')
    reaches_left, reaches_right = low <= -section_radius + tolerance, high >= section_radius - tolerance
    if reaches_left and reaches_right:
        frame = cad.Plane(origin=tuple(center), x_dir=tuple(along), z_dir=tuple(normal))
        result = cad.Edge.make_circle(section_radius, frame)
    elif reaches_left or reaches_right:
        limit = high if reaches_left else low
        h = math.sqrt(max(0., (section_radius - abs(limit)) * (section_radius + abs(limit))))
        end = center + along * limit
        middle = center + along * (-section_radius if reaches_left else section_radius)
        result = cad.Edge.make_three_point_arc(tuple(end - extrusion * h), tuple(middle), tuple(end + extrusion * h))
    else:
        raise ValueError('The strip crosses two separate arcs. Extend one end to include a whole side.')
    if (not result.is_valid or result.geom_type != cad.GeomType.CIRCLE
            or result.is_closed != (reaches_left and reaches_right)):
        raise ValueError('Could not construct a valid native spherical section.')
    curve = BRepAdaptor_Curve(result.wrapped).Circle()
    if (abs(curve.Radius() - section_radius) > tolerance
            or np.linalg.norm(np.asarray(curve.Location().Coord()) - center) > tolerance):
        raise ValueError('The spherical section did not preserve its analytic circle.')
    return result


def closest_projection_on_sphere(edge, face):
    # A line and the sphere center span one plane. Radial normalization
    # maps the complete line segment to a minor great-circle arc (unless
    # it reaches the center or projects to one point).
    if edge.geom_type != cad.GeomType.LINE or face.geom_type != cad.GeomType.SPHERE or face.inner_wires():
        raise ValueError('Closest Point requires a straight line and a complete spherical face.')
    center, radius = _complete_sphere(face)
    a, b = [np.asarray(tuple(edge.position_at(t))) - center for t in (0., 1.)]
    span = b - a
    squared = float(np.dot(span, span))
    if not math.isfinite(squared) or squared <= 1.e-12:
        raise ValueError('Closest Point requires a finite nonzero segment.')
    near = float(np.clip(-np.dot(a, span) / squared, 0., 1.))
    if np.linalg.norm(a + near * span) <= max(1.e-6, radius * 1.e-10):
        raise ValueError('Closest Point is ambiguous where the segment reaches the sphere center.')
    points = tuple(center + radius * vector / np.linalg.norm(vector) for vector in (a, (a + b) / 2., b))
    if np.linalg.norm(points[0] - points[2]) <= max(1.e-6, radius * 1.e-8):
        raise ValueError('The segment projects to a point, not a curve.')
    result = cad.Edge.make_three_point_arc(*(tuple(point) for point in points))
    if not result.is_valid or result.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Could not construct an exact great-circle projection.')
    circle = BRepAdaptor_Curve(result.wrapped).Circle()
    tolerance = max(1.e-7, 1.e-7 * radius)
    if (abs(circle.Radius() - radius) > tolerance
            or np.linalg.norm(np.asarray(circle.Location().Coord()) - center) > tolerance
            or result.length >= math.pi * radius):
        raise ValueError('The projected arc could not be verified on the complete sphere.')
    return result


def closest_projection_of_circle(edge, face):
    """Project a coaxial source arc or ring to a complete analytic side."""
    if edge.geom_type != cad.GeomType.CIRCLE:
        raise ValueError('Circular Closest Point requires a named circle or circular arc.')
    native = BRepAdaptor_Curve(edge.wrapped).Circle()
    center = cad.Vector(native.Location().Coord())
    normal = cad.Vector(native.Axis().Direction().Coord())
    source_radius = native.Radius()
    if not math.isfinite(source_radius) or source_radius <= 1.e-6:
        raise ValueError('Circular Closest Point requires a nondegenerate circle.')
    if face.geom_type == cad.GeomType.CYLINDER:
        cylinder, _, full, _, _ = cylindrical_rectangle(face)
        axis = cad.Vector(cylinder.Axis().Direction().Coord())
        origin = cad.Vector(cylinder.Location().Coord())
        offset = center - origin
        station = offset.dot(axis)
        radius = cylinder.Radius()
        tolerance = max(1.e-7, radius * 1.e-9)
        if not full or normal.cross(axis).length > 1.e-9 or (offset - station * axis).length > tolerance:
            raise ValueError('The sketch circle must be coaxial with a complete cylindrical side.')
        support = BRepAdaptor_Surface(face.wrapped, True)
        if not support.FirstVParameter() - tolerance <= station <= support.LastVParameter() + tolerance:
            raise ValueError('The projected circle must stay between the cylindrical rims.')
        target = origin + station * axis
    elif face.geom_type == cad.GeomType.SPHERE:
        center_array, sphere_radius = _complete_sphere(face)
        origin = cad.Vector(tuple(center_array))
        offset = center - origin
        station = offset.dot(normal)
        tolerance = max(1.e-7, sphere_radius * 1.e-9)
        if (offset - station * normal).length > tolerance:
            raise ValueError('The axis of the sketch circle must pass through the sphere center.')
        scale = sphere_radius / math.hypot(station, source_radius)
        radius = source_radius * scale
        target = origin + station * scale * normal
    else:
        raise ValueError('Choose a complete cylindrical or spherical face.')
    if not math.isfinite(radius) or radius <= tolerance:
        raise ValueError('Circular Closest Point would collapse at a sphere pole.')

    def radial(fraction):
        vector = edge.position_at(fraction) - center
        return (vector - vector.dot(normal) * normal).normalized()

    if edge.is_closed:
        start = radial(0.)
        direction = start.cross(edge.tangent_at(0.)).normalized()
        result = cad.Edge.make_circle(radius, plane=cad.Plane(target, x_dir=start, z_dir=direction))
    else:
        result = cad.Edge.make_three_point_arc(*(target + radius * radial(t) for t in (0., .5, 1.)))
    if (not result.is_valid or result.geom_type != cad.GeomType.CIRCLE or result.is_closed != edge.is_closed
            or not math.isclose(result.length, edge.length * radius / source_radius, rel_tol=1.e-8, abs_tol=tolerance)):
        raise ValueError('Could not preserve the projected circle or arc span.')
    output = BRepAdaptor_Curve(result.wrapped).Circle()
    if (abs(output.Radius() - radius) > tolerance
            or (cad.Vector(output.Location().Coord()) - target).length > tolerance
            or any((result.position_at(t) - (target + radius * radial(t))).length > tolerance
                   for t in ((0., .5) if edge.is_closed else (0., .5, 1.)))):
        raise ValueError('Could not verify the projected circular rim and direction.')
    return result


def validate_surface_projection(link):
    target = link.get('target_face')
    if (not isinstance(target, dict) or target.get('kind') != 'face' or not isinstance(target.get('feature_id'), str)
            or not target['feature_id'] or target.get('version') != 3 or target.get('body_frame') is not True
            or target.get('track_survivors') is not False or not isinstance(link.get('curve'), str)):
        raise ValueError('Project to Surface requires a stable named curve and body-local face.')
    mode = link.get('direction_mode')
    if mode in ('vector', 'vector_curve'):
        _direction(link.get('vector'))
    elif mode not in ('normal', 'normal_curve', 'closest', 'closest_sphere', *INTERSECTION_MODES, *CIRCULAR_CLOSEST_MODES) or 'vector' in link:
        raise ValueError('Invalid sketch surface projection mode or vector.')


class SurfaceProjectionReferenceLost(ValueError):
    """A source identity disappeared, distinct from an invalid new projection."""


def rebuild_surface_projection(link, sketch, target_shape, target_names):
    from UI.model.sketch_links import LinkedSketchGeometry
    validate_surface_projection(link)
    mode = link['direction_mode']
    named = (named_surface_projection_curves if mode in (*PARALLEL_CURVE_MODES, *CIRCULAR_CLOSEST_MODES)
             else named_surface_projection_lines)
    source = dict(named(sketch)).get(link['curve'])
    if source is None:
        raise SurfaceProjectionReferenceLost('The selected named sketch curve is missing or ambiguous.')
    target = link['target_face']
    if target_shape is None or not target_shape.solids():
        raise SurfaceProjectionReferenceLost('The target solid face of Project to Surface is unavailable.')
    try:
        face_index = resolve_reference(target, target_shape, target['feature_id'], tolerance=1.e-6,
                                       body_names=target_names)
    except ValueError as exc:
        raise SurfaceProjectionReferenceLost(f'The target face reference is unresolved: {exc}') from exc
    face = list(target_shape.faces())[face_index]
    if mode in PARALLEL_CURVE_MODES:
        result = exact_curve_projection_on_parallel_face(source, tuple(sketch.plane.z_dir), face, link.get('vector'))
    elif mode in CIRCULAR_CLOSEST_MODES:
        expected = cad.GeomType.SPHERE if mode.endswith('sphere') else cad.GeomType.CYLINDER
        if face.geom_type != expected:
            raise ValueError('The selected circular projection support changed type.')
        result = closest_projection_of_circle(source, face)
    elif mode == 'intersection':
        result = intersection_curve_on_planar_face(source, tuple(sketch.plane.z_dir), face)
    elif link['direction_mode'] == 'intersection_cylinder':
        result = intersection_curve_on_cylindrical_face(source, tuple(sketch.plane.z_dir), face)
    elif mode == 'intersection_sphere':
        result = intersection_curve_on_spherical_face(source, tuple(sketch.plane.z_dir), face)
    elif link['direction_mode'] == 'closest':
        result = closest_projection_on_cylinder(source, face)
    elif link['direction_mode'] == 'closest_sphere':
        result = closest_projection_on_sphere(source, face)
    else:
        result = exact_projection_on_planar_face(source, face, link.get('vector'))
    suffix = ('curve' if mode in PARALLEL_CURVE_MODES else 'section' if mode in ('intersection_cylinder', 'intersection_sphere')
              else 'arc' if result.geom_type == cad.GeomType.CIRCLE else 'line')
    return LinkedSketchGeometry(((f"{link['id']}:{suffix}", result),), (), spatial=True)


def make_surface_projection(source_id, sketch, key, target_id, target_shape, face_index, target_names, vector=None,
                            *, closest=False, intersection=False, link_id=None):
    if closest and intersection:
        raise ValueError('Choose one projection mode.')
    accepted = {cad.GeomType.CYLINDER, cad.GeomType.SPHERE} if closest else {cad.GeomType.PLANE}
    if intersection:
        accepted.update((cad.GeomType.CYLINDER, cad.GeomType.SPHERE))
    if not 0 <= face_index < len(target_shape.faces()) or target_shape.faces()[face_index].geom_type not in accepted:
        raise ValueError('Select a cylindrical or spherical solid face for Closest Point.' if closest
                         else 'Select a planar, cylindrical or spherical solid face for Intersection Curve.' if intersection
                         else 'Select an actual planar solid face.')
    target_kind = target_shape.faces()[face_index].geom_type
    spherical = closest and target_kind == cad.GeomType.SPHERE
    source = dict(named_surface_projection_curves(sketch)).get(key)
    if source is None:
        raise ValueError('The selected named sketch curve is missing or ambiguous.')
    curved = source.geom_type != cad.GeomType.LINE
    if curved and (intersection or closest and source.geom_type != cad.GeomType.CIRCLE):
        raise ValueError('Choose a straight segment or use Closest Point with a coaxial circle or circular arc.')
    reference = make_reference(target_id, target_shape, 'face', face_index, target_names, body_frame=True)
    reference['track_survivors'] = False
    link = {'id': uuid4().hex if link_id is None else link_id, 'operation': PROJECT_SURFACE, 'kind': 'sketch_curve', 'source_id': source_id,
            'curve': key, 'target_face': reference,
            'direction_mode': ('intersection_cylinder' if intersection and target_kind == cad.GeomType.CYLINDER
                               else 'intersection_sphere' if intersection and target_kind == cad.GeomType.SPHERE
                               else 'intersection' if intersection
                               else ('closest_circle_sphere' if spherical else 'closest_circle_cylinder') if closest and curved
                               else 'closest_sphere' if spherical else 'closest' if closest
                               else ('normal_curve' if vector is None else 'vector_curve') if curved
                               else 'normal' if vector is None else 'vector')}
    if vector is not None:
        link['vector'] = list(vector)
    validate_surface_projection(link)
    if resolve_reference(reference, target_shape, target_id, tolerance=1.e-6, body_names=target_names) != face_index:
        raise ValueError('The selected face cannot be identified uniquely.')
    return link, rebuild_surface_projection(link, sketch, target_shape, target_names)


def _has_surface_projection_graph(graph, mode=None):
    if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
        return False
    for feature in graph['features']:
        params = feature.get('parameters') if isinstance(feature, dict) and feature.get('kind') == 'planar_sketch' else None
        if isinstance(params, dict) and isinstance(params.get('links'), list):
            if any(isinstance(link, dict) and link.get('operation') == PROJECT_SURFACE
                   and (mode is None or link.get('direction_mode') == mode) for link in params['links']):
                return True
    return False


def has_sketch_surface_projection_manifest(manifest, mode=None):
    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            if isinstance(history.get(key), list):
                graphs.extend(history[key])
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    return any(_has_surface_projection_graph(graph, mode) for graph in graphs)
