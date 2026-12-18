"""Exact swept volumes for linear convex tools and bounded spherical tools."""

import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_ON

from UI.model.geometry_references import resolve_reference
from UI.model.plane_along_path import native_path_length, point_along_edge, resolve_path_frame
from UI.model.sketch_projection_curves import projectable_sketch_curves

LINEAR_SOLID_SWEEP = 'linear_solid_sweep'
ALIGN_AXIS = 'align_axis'
BOOLEAN = 'boolean'
BALL_TOOL = 'ball_tool'
CLOSED_RING = 'closed_ring'
PERPENDICULAR_ENDS = 'perpendicular_ends'
_KEYS = {'body', 'references', 'fraction', 'reverse'}
_LIMIT = 1.e6


def linear_solid_sweep_source(args):
    if (not isinstance(args, dict) or not _KEYS <= args.keys() <= _KEYS | {ALIGN_AXIS, BOOLEAN, BALL_TOOL, CLOSED_RING, PERPENDICULAR_ENDS}
            or not isinstance(args['body'], str) or not args['body'] or len(args['body']) > 4096
            or type(args['reverse']) is not bool
            or ALIGN_AXIS in args and args[ALIGN_AXIS] not in ('X', 'Y', 'Z')
            or BALL_TOOL in args and (args[BALL_TOOL] is not True or ALIGN_AXIS in args)
            or CLOSED_RING in args and (args[CLOSED_RING] is not True or args.get(BALL_TOOL) is not True or args['reverse'])
            or PERPENDICULAR_ENDS in args and (args[PERPENDICULAR_ENDS] is not True
                                                or not args.get(BALL_TOOL) or args.get(CLOSED_RING))
            or not isinstance(args['references'], list)
            or len(args['references']) != (1 if args.get(CLOSED_RING) else 2)
            or any(not isinstance(ref, dict) for ref in args['references'])):
        raise ValueError('Invalid Solid Sweep inputs.')
    if BOOLEAN in args:
        operation = args[BOOLEAN]
        if (not isinstance(operation, dict) or set(operation) != {'kind', 'target'}
                or operation['kind'] not in ('cut', 'join') or not isinstance(target := operation['target'], str)
                or not target or len(target) > 4096 or target == args['body']):
            raise ValueError('Select one stationary Solid Sweep target, separate from the tool body.')
    curve = args['references'][0]
    source = curve.get('feature_id')
    if (not isinstance(source, str) or not source
            or not args.get(CLOSED_RING) and args['references'][1].get('feature_id') != source):
        raise ValueError('Select one earlier path and its saved start point when required.')
    return source


def linear_sweep_envelope(body, vector):
    """For a convex polyhedron, extrude its forward supporting faces and fuse the original volume."""
    faces = list(body.faces())
    vertices = [vertex.center() for vertex in body.vertices()]
    failure = 'Linear Solid Sweep supports one convex solid bounded by planar faces.'
    if (not body.is_valid or not 4 <= len(faces) <= 32 or not 4 <= len(vertices) <= 128
            or any(face.geom_type != cad.GeomType.PLANE or face.inner_wires() or
                   any(edge.geom_type != cad.GeomType.LINE for edge in face.edges()) for face in faces)):
        raise ValueError(failure)
    if not all(math.isfinite(component) for component in vector) or not 1.e-6 <= vector.length <= _LIMIT:
        raise ValueError('Solid Sweep distance must be between 0.000001 and 1000000 mm.')
    diagonal = math.hypot(*(max(values) - min(values) for values in zip(*(tuple(v) for v in vertices))))
    tolerance = max(1.e-7, diagonal * 1.e-9)
    swept_faces, volume = [], body.volume
    for face in faces:
        normal = face.normal_at().normalized()
        anchor = face.center()
        if any((vertex - anchor).dot(normal) > tolerance for vertex in vertices):
            raise ValueError(failure)
        advance = vector.dot(normal)
        if advance > 1.e-8:
            swept_faces.append(cad.Solid.extrude(face, vector))
            volume += face.area * advance
    if not swept_faces:
        raise ValueError('The selected Solid Sweep has no forward faces.')
    error = 'Could not verify one exact native Solid Sweep envelope.'
    # Fuse against a separate native handle so source display triangulation is untouched.
    base = body.moved(cad.Location())
    merged = base.fuse(*swept_faces)
    result = tuple(merged.solids()) if isinstance(merged, cad.Shape) else ()
    if (len(result) != 1 or not result[0].is_valid
            or not math.isclose(result[0].volume, volume, abs_tol=1.e-8, rel_tol=1.e-8)
            or any(face.geom_type != cad.GeomType.PLANE for face in result[0].faces())):
        raise ValueError(error)
    output, = result
    classify = BRepClass3d_SolidClassifier(output.wrapped)
    for point in vertices:
        for candidate in (point, point + vector):
            classify.Perform(candidate.to_pnt(), tolerance)
            if classify.State() not in (TopAbs_IN, TopAbs_ON):
                raise ValueError(error)
    return output


def align_tool_axis(body, origin, travel, axis_name):
    """Rotate the tool frame by the shortest turn about the path start."""
    if axis_name not in ('X', 'Y', 'Z'):
        raise ValueError('Choose a valid Solid Sweep tool axis.')
    location = body.location
    reference = cad.Vertex(0., 0., 0.).moved(location).center()
    vectors = [cad.Vertex(*axis).moved(location).center() - reference
               for axis in ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))]
    index = 'XYZ'.index(axis_name)
    initial, target = vectors[index].normalized(), travel.normalized()
    cross = initial.cross(target)
    cosine = max(-1., min(1., initial.dot(target)))
    if cross.length <= 1.e-10:
        if cosine > 0.:
            return body
        rotation, degrees = vectors[(index + 1) % 3], 180.
    else:
        rotation, degrees = cross, math.degrees(math.atan2(cross.length, cosine))
    axis = cad.Axis(origin, rotation)
    check = cad.Vertex(*initial).rotate(cad.Axis((0., 0., 0.), rotation), degrees).center()
    if (check - target).length > 1.e-7:
        raise ValueError('Could not align the selected tool axis with the path.')
    return body.rotate(axis, degrees)


def linear_sweep_boolean_target(args, names):
    operation = args.get(BOOLEAN)
    if operation is None:
        return None
    if names.count(operation['target']) != 1:
        raise ValueError('The stationary Solid Sweep target is missing or ambiguous.')
    return names.index(operation['target'])


def _sweep_boolean(target, envelope, kind):
    common = target.intersect(envelope)
    parts = (tuple(common.solids()) if isinstance(common, cad.Shape) else
             tuple(solid for region in common or () if isinstance(region, cad.Shape) for solid in region.solids()))
    overlap = math.fsum(part.volume for part in parts)
    tolerance = max(1.e-8, math.ulp(max(target.volume, envelope.volume)) * 128.)
    if not math.isfinite(overlap) or overlap <= tolerance:
        raise ValueError('The swept tool must overlap the stationary target by a positive volume.')
    expected = target.volume - overlap if kind == 'cut' else target.volume + envelope.volume - overlap
    changed = target.cut(envelope) if kind == 'cut' else target.fuse(envelope)
    solids = tuple(changed.solids()) if isinstance(changed, cad.Shape) else ()
    changed_volume = abs(expected - target.volume)
    if (expected <= tolerance or changed_volume <= tolerance or len(solids) != 1 or not solids[0].is_valid
            or not math.isclose(solids[0].volume, expected, rel_tol=1.e-8, abs_tol=tolerance)):
        raise ValueError('Solid Sweep must change the target and leave one valid connected solid.')
    return solids[0]


def full_sphere_tool(body):
    faces = body.faces()
    if not (body.is_valid and len(faces) == 1 and faces[0].geom_type == cad.GeomType.SPHERE):
        return None
    support = BRepAdaptor_Surface(faces[0].wrapped, True).Sphere()
    center, radius = cad.Vector(support.Location().Coord()), float(support.Radius())
    if (not math.isfinite(radius) or radius <= 1.e-6 or not all(math.isfinite(value) for value in center)
            or not math.isclose(body.volume, 4. / 3. * math.pi * radius ** 3, rel_tol=1.e-9, abs_tol=1.e-10)
            or not math.isclose(faces[0].area, 4. * math.pi * radius ** 2, rel_tol=1.e-9, abs_tol=1.e-10)):
        return None
    return center, radius


def spherical_sweep_envelope(body, edge, start, fraction, *, perpendicular=False):
    """Tube along a line or short circular arc, with optional normal cap planes."""
    proof = full_sphere_tool(body)
    if proof is None:
        raise ValueError('Spherical Solid Sweep needs one complete native sphere.')
    center, radius = proof
    if (start - center).length > max(1.e-7, radius * 1.e-9):
        raise ValueError('The spherical sweep path must start at the sphere center.')
    length = native_path_length(edge) * fraction
    if not math.isfinite(length) or not 1.e-6 <= length <= _LIMIT:
        raise ValueError('Solid Sweep distance must be between 0.000001 and 1000000 mm.')
    end = point_along_edge(edge, start, 'distance', length, extended=True)
    direction = (end - start).normalized()
    if edge.geom_type == cad.GeomType.LINE:
        sweep = cad.Solid.make_cylinder(radius, length, cad.Plane(start, z_dir=direction))
        wall = cad.GeomType.CYLINDER
    elif edge.geom_type == cad.GeomType.CIRCLE:
        centerline_radius = edge.radius
        sweep_angle = length / centerline_radius
        if centerline_radius <= radius + 1.e-6 or not 1.e-8 < sweep_angle <= math.pi + 1.e-10:
            raise ValueError('Spherical Solid Sweep requires a circular arc up to 180° with radius larger than the sphere.')
        arc_center = edge.arc_center
        radial = (start - arc_center).normalized()
        orient = next((edge.tangent_at(s) * (1 if s == 0. else -1) for s in (0., 1.)
                       if (edge.position_at(s) - start).length <= 1.e-7), None)
        if orient is None or abs(orient.dot(radial)) > 1.e-7:
            raise ValueError('The selected sphere path has no stable start tangent.')
        axis = radial.cross(orient).normalized()
        section = cad.Face(cad.Wire.make_circle(radius, cad.Plane(start, x_dir=radial, z_dir=orient)))
        sweep = cad.Solid.revolve(section, math.degrees(sweep_angle), cad.Axis(arc_center, axis))
        witness = arc_center + (cad.Vertex(*(start - arc_center)).rotate(cad.Axis((0., 0., 0.), axis),
                                                                        math.degrees(sweep_angle))).center()
        if (witness - end).length > max(1.e-7, centerline_radius * 1.e-9):
            raise ValueError('The exact spherical sweep did not reach the requested arc station.')
        wall = cad.GeomType.TORUS
    else:
        raise ValueError('Spherical Solid Sweep supports a straight line or one circular arc.')
    expected = math.pi * radius ** 2 * length
    if perpendicular:
        types = [face.geom_type for face in sweep.faces()]
        if (not sweep.is_valid or types.count(wall) != 1 or types.count(cad.GeomType.PLANE) != 2 or len(types) != 3
                or not math.isclose(sweep.volume, expected, rel_tol=1.e-8, abs_tol=1.e-8)):
            raise ValueError('Could not verify both perpendicular end faces of the spherical sweep.')
        return sweep
    result = sweep.fuse(body.moved(cad.Location()), body.translate(end - start))
    parts = tuple(result.solids()) if isinstance(result, cad.Shape) else ()
    expected += body.volume
    if len(parts) != 1 or not parts[0].is_valid or not math.isclose(parts[0].volume, expected, rel_tol=1.e-8, abs_tol=1.e-8):
        raise ValueError('Could not verify the exact swept sphere with both spherical end caps.')
    types = [face.geom_type for face in parts[0].faces()]
    if wall not in types or types.count(cad.GeomType.SPHERE) < 2 or set(types) - {wall, cad.GeomType.SPHERE}:
        raise ValueError('The spherical sweep did not retain the expected analytic faces.')
    return parts[0]


def resolve_ring_path(reference, results, names):
    feature_id = reference.get('feature_id')
    source = results.get(feature_id)
    if reference.get('kind') == 'sketch_curve':
        matches = [edge for token, edge in projectable_sketch_curves(source)
                   if token == reference.get('curve')]
        edge = matches[0] if len(matches) == 1 else None
    elif reference.get('kind') == 'edge' and source is not None:
        edge = source.edges()[resolve_reference(reference, source, feature_id, body_names=names.get(feature_id))]
    else:
        edge = None
    if (edge is None or edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed
            or not math.isclose(edge.length, math.tau * edge.radius, rel_tol=1.e-9, abs_tol=1.e-8)):
        raise ValueError('Select one complete native circle for the closed spherical sweep.')
    return edge


def spherical_ring_envelope(body, edge):
    proof = full_sphere_tool(body)
    if proof is None:
        raise ValueError('Spherical Solid Sweep needs one complete native sphere.')
    origin, radius = proof
    support = BRepAdaptor_Curve(edge.wrapped).Circle()
    center = cad.Vector(support.Location().Coord())
    normal = cad.Vector(support.Axis().Direction().Coord())
    major = support.Radius()
    along = origin - center
    tolerance = max(1.e-7, major * 1.e-9)
    if abs(along.dot(normal)) > tolerance or abs(along.length - major) > tolerance:
        raise ValueError('The sphere center must lie on the closed path circle.')
    if major <= radius + tolerance:
        raise ValueError('The closed path radius must exceed the spherical tool radius.')
    radial = (along - normal * along.dot(normal)).normalized()
    output = cad.Solid.make_torus(major, radius, cad.Plane(center, x_dir=radial, z_dir=normal))
    if (not output.is_valid or [face.geom_type for face in output.faces()] != [cad.GeomType.TORUS]
            or not math.isclose(output.volume, 2. * math.pi ** 2 * major * radius ** 2, rel_tol=1.e-9, abs_tol=1.e-8)):
        raise ValueError('Could not verify a single exact toroidal sweep.')
    return output


def build_linear_solid_sweep(source, source_id, results, body_names, args, number):
    linear_solid_sweep_source(args)
    if source is None:
        raise ValueError('Solid Sweep needs an earlier solid model.')
    names, solids = tuple(body_names.get(source_id, ())), tuple(source.solids())
    if len(names) != len(solids) or names.count(args['body']) != 1:
        raise ValueError('The swept tool body is missing or ambiguous.')
    body = solids[names.index(args['body'])]
    fraction = number(args['fraction'])
    if not math.isfinite(fraction) or not 0. < fraction <= 1.:
        raise ValueError('Use a Solid Sweep path fraction greater than 0 and at most 1.')
    if args.get(CLOSED_RING):
        if fraction != 1.:
            raise ValueError('Closed spherical sweep uses the full circle.')
        output = spherical_ring_envelope(body, resolve_ring_path(args['references'][0], results, body_names))
    else:
        edge, marked, _ = resolve_path_frame(args['references'], results, body_names, extended=True)
        if not args.get(BALL_TOOL) and edge.geom_type != cad.GeomType.LINE:
            raise ValueError('Choose one finite straight path for Linear Solid Sweep.')
        endpoints = edge.position_at(0.), edge.position_at(1.)
        matches = [i for i, point in enumerate(endpoints) if (point - marked).length <= 1.e-7]
        if len(matches) != 1:
            raise ValueError('The saved start of the Solid Sweep path is unavailable.')
        start_index = 1 - matches[0] if args['reverse'] else matches[0]
        origin, end = endpoints[start_index], endpoints[1 - start_index]
        classify = BRepClass3d_SolidClassifier(body.wrapped)
        classify.Perform(origin.to_pnt(), 1.e-7)
        if classify.State() not in (TopAbs_IN, TopAbs_ON):
            raise ValueError('The chosen path start must touch the swept body. Try reversing the path.')
        travel = (end - origin) * fraction
        tool = align_tool_axis(body, origin, travel, args[ALIGN_AXIS]) if ALIGN_AXIS in args else body
        output = (spherical_sweep_envelope(tool, edge, origin, fraction,
                                           perpendicular=args.get(PERPENDICULAR_ENDS) is True)
                  if args.get(BALL_TOOL) else linear_sweep_envelope(tool, travel))
    target_index = linear_sweep_boolean_target(args, names)
    if target_index is None:
        return cad.Compound([*solids, output])
    from UI.model.transforms import apply_to_body

    return apply_to_body(source, target_index, lambda target: _sweep_boolean(target, output, args[BOOLEAN]['kind']))
