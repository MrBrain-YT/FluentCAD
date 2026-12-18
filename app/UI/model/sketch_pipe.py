"""Finite CAD tube sections built on an oriented, named sketch path."""
import math

import build123d as cad
from UI.model.finite_curve_path import finite_path_prefix
from UI.model.plane_along_path import native_path_length
from UI.model.sketch_offset import order_offset_chain
from UI.model.thin_tangent_chain import candidate_curves, resolve_tangent_plan

PIPE_KIND = 'pipe'
PIPE_CLOSED_EDGE = 'closed_circle_tangent'
PIPE_OPERATIONS = ('new_body', 'join', 'cut', 'intersect')
PIPE_SECTIONS = ('circular', 'square', 'triangular')
PIPE_CURVE_TYPES = (cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE)

_PATH_TOLERANCE = 1e-7


def _positive_number(value, name):
    if (isinstance(value, bool) or not isinstance(value, (float, int))
            or not math.isfinite(value) or value <= _PATH_TOLERANCE):
        raise ValueError(f'{name} must be finite and positive.')
    return float(value)


def pipe_path_source(path):
    """Validate the immutable path manifest before inspecting graph results."""
    if (not isinstance(path, list) or not 1 <= len(path) <= 128
            or any(not isinstance(ref, list) or len(ref) != 2
                   or any(not isinstance(item, str) or not item for item in ref) for ref in path)
            or len({ref[0] for ref in path}) != 1):
        raise ValueError('Choose one path from a named sketch (up to 128 segments).')
    return path[0][0]


def pipe_path(path, results, *, reverse=False):
    """Resolve the selected finite chain without inferring replacements."""
    if type(reverse) is not bool:
        raise ValueError('Choose a valid pipe direction.')
    sketch_id = pipe_path_source(path)
    keys = [ref[1] for ref in path]
    if len(set(keys)) != len(keys):
        raise ValueError('The same pipe path segment was selected twice.')
    curves = candidate_curves(results.get(sketch_id), wanted=set(keys))
    if any(key not in curves for key in keys):
        raise ValueError('A pipe path segment is missing, ambiguous or is construction geometry.')
    try:
        ordered = order_offset_chain({key: curves[key] for key in keys}, keys[0])
    except ValueError as exc:
        raise ValueError('Choose one connected pipe path without branches.') from exc
    edges = [curves[key].reversed() if flipped else curves[key] for key, flipped in ordered]
    closed = (edges[-1].position_at(1) - edges[0].position_at(0)).length <= _PATH_TOLERANCE
    if any(edge.geom_type not in PIPE_CURVE_TYPES for edge in edges):
        raise ValueError('Choose straight, circular or elliptical sketch segments for this pipe.')
    next_edges = [*edges[1:], edges[0]] if closed else edges[1:]
    if any(a.tangent_at(1).dot(b.tangent_at(0)) < 1 - 1e-8 for a, b in zip(edges, next_edges)):
        raise ValueError('Pipe path segments must meet tangentially. Round sharp corners first.')
    return [edge.reversed() for edge in reversed(edges)] if reverse else edges


def pipe_tangent_expansion(path, results):
    """Expand a reviewable selection; a saved Pipe never auto-adds new curves."""
    sketch_id = pipe_path_source(path)
    plan, _ = resolve_tangent_plan(path, sketch_id, results)
    if len(plan.paths) != 1:
        raise ValueError('Select seed curves on one tangent chain.')
    # The first clicked curve defines the traversal. Explicit, full membership
    # is saved only after the user applies the reviewed preview.
    expanded = [path[0], *(ref for ref in plan.references if ref != path[0])]
    pipe_path(expanded, results)
    return expanded


def pipe_prefix(edges, percent):
    percent = _positive_number(percent, 'Path percentage')
    if percent > 100:
        raise ValueError('Path percentage cannot exceed 100.')
    return finite_path_prefix(edges, percent / 100)


def pipe_section(frame, section, size, thickness=None):
    """An inward uniform wall; for polygons thickness offsets each side."""
    if section not in PIPE_SECTIONS:
        raise ValueError('Choose Circular, Square or Triangular.')
    size = _positive_number(size, 'Section size')
    if thickness is not None:
        thickness = _positive_number(thickness, 'Wall thickness')
    n = {'circular': 0, 'square': 4, 'triangular': 3}[section]
    # Section size is the diameter, square side, or equilateral side.
    inradius = size / (2 * math.tan(math.pi / n)) if n else size / 2
    radius = inradius / math.cos(math.pi / n) if n else inradius

    def wire(apothem):
        if n == 0:
            return cad.Wire(cad.Edge.make_circle(apothem, frame))
        circumscribed = apothem / math.cos(math.pi / n)
        phase = math.pi / 4 if n == 4 else math.pi / 2
        points = [frame.from_local_coords(
            (circumscribed * math.cos(phase + i * math.tau / n),
             circumscribed * math.sin(phase + i * math.tau / n), 0)) for i in range(n)]
        return cad.Wire.make_polygon(points, close=True)

    outer = wire(inradius)
    if thickness is None:
        return outer, [], radius
    inner = inradius - thickness
    if inner <= _PATH_TOLERANCE:
        raise ValueError('Wall thickness must leave an open inner section.')
    return outer, [wire(inner)], radius


def _require_path_clearance(edges, radius, closed):
    """Reject exact crossings and clearly unsafe nonlocal section overlap.

    Adjacent segments share an endpoint by construction. Nearby derivatives
    are checked separately by the arc radius and tangent constraints. A
    distant nonadjacent segment must leave at least the maximum section
    diameter; using the circumscribed radius conservatively handles polygons.
    """
    if len(edges) < 3:
        return
    lengths = [native_path_length(edge) for edge in edges]
    bounds = [edge.bounding_box() for edge in edges]
    total = math.fsum(lengths)
    clearance = 2 * radius
    for i, first in enumerate(edges[:-2]):
        intervening = 0.
        for j in range(i + 2, len(edges)):
            intervening += lengths[j - 1]
            if closed and i == 0 and j == len(edges) - 1:
                continue
            along = min(intervening, total - intervening - lengths[i] - lengths[j]) if closed else intervening
            limit = clearance if along > 2 * clearance else _PATH_TOLERANCE
            a, b = bounds[i], bounds[j]
            lower = math.sqrt(sum(max(0., u - y, x - v)**2
                                  for x, y, u, v in zip(a.min, a.max, b.min, b.max, strict=True)))
            if lower <= limit and first.distance_to(edges[j]) <= limit:
                raise ValueError('Pipe path sections cross or come too close for this section size.')


def _regular_bend_radius(edge):
    if edge.geom_type == cad.GeomType.CIRCLE:
        return edge.radius
    if edge.geom_type == cad.GeomType.ELLIPSE:
        ellipse = edge.geom_adaptor().Ellipse()
        major, minor = ellipse.MajorRadius(), ellipse.MinorRadius()
        if not math.isfinite(major) or not math.isfinite(minor) or minor <= _PATH_TOLERANCE:
            raise ValueError('The selected ellipse has no regular curvature bound.')
        # Minimum radius of curvature over the complete analytic ellipse.
        # Apply the same conservative bound to trimmed elliptical arcs.
        return minor * (minor / major)
    return math.inf


def build_pipe_on_edges(edges, *, section='circular', size=10., thickness=None, percent=100., section_axis=None):
    chosen = pipe_prefix(edges, percent)
    path_wire = cad.Wire(chosen, sequenced=True)
    start, tangent = chosen[0].position_at(0), chosen[0].tangent_at(0).normalized()

    def aligned(wire):
        return ((wire.position_at(0) - start).length <= _PATH_TOLERANCE
                and wire.tangent_at(0).normalized().dot(tangent) >= 1 - 1.e-8)

    if not aligned(path_wire):
        path_wire = path_wire.reversed()
    if not path_wire.is_valid or len(path_wire.edges()) != len(chosen) or not aligned(path_wire):
        raise ValueError('The selected segments cannot form one oriented path.')
    axis = section_axis
    if axis is None or axis.cross(tangent).length <= 1.e-8:
        axis = min((cad.Vector(0, 0, 1), cad.Vector(0, 1, 0), cad.Vector(1, 0, 0)),
                   key=lambda v: round(abs(v.dot(tangent)), 10))
    frame = cad.Plane(start, x_dir=(axis - tangent * axis.dot(tangent)).normalized(), z_dir=tangent)
    outer, holes, radius = pipe_section(frame, section, size, thickness)
    if any(_regular_bend_radius(edge) <= radius + _PATH_TOLERANCE for edge in chosen):
        raise ValueError('The section is too large for the tightest bend.')
    _require_path_clearance(chosen, radius, path_wire.is_closed)
    try:
        solid = cad.Solid.sweep(outer, path_wire, holes, transition=cad.Transition.TRANSFORMED)
    except (ValueError, RuntimeError) as exc:
        raise ValueError('The selected pipe would not form a valid solid.') from exc
    if len(solid.solids()) != 1 or not solid.is_valid or not math.isfinite(solid.volume) or solid.volume <= 1e-9:
        raise ValueError('The selected pipe would not form one valid solid.')
    return solid


def build_sketch_pipe(path, results, *, reverse=False, **section_options):
    edges = pipe_path(path, results, reverse=reverse)
    return build_pipe_on_edges(edges, section_axis=results[path[0][0]].plane.z_dir, **section_options)


def pipe_targets(body_ids, base, names):
    if (not isinstance(body_ids, list) or not body_ids or
            any(not isinstance(item, str) or not item for item in body_ids) or
            len(set(body_ids)) != len(body_ids)):
        raise ValueError('Select distinct affected bodies for this pipe.')
    names = tuple(names or ())
    if base is None or not hasattr(base, 'solids') or len(names) != len(base.solids()):
        raise ValueError('The pipe needs an existing solid result with reviewed body identities.')
    if any(names.count(identity) != 1 for identity in body_ids):
        raise ValueError('A reviewed pipe body is missing or ambiguous. Review the affected bodies.')
    return tuple(names.index(identity) for identity in body_ids)


def apply_pipe(tool, operation, base, names=(), body_ids=None):
    """Return the model and exact input index for each modified body.

    None provenance for New Body is handled separately by the graph. Use
    the existing exact scoped boolean for Cut/Intersect, preserving each
    untouched part. Join uses one expressly reviewed existing solid.
    """
    from UI.model.extrude_cut_scope import scoped_boolean
    from UI.model.solid_operations import combine_solid

    if operation not in PIPE_OPERATIONS:
        raise ValueError('Choose a supported pipe operation.')
    if operation == 'new_body':
        if body_ids is not None:
            raise ValueError('New Body does not use affected bodies.')
        return combine_solid(tool, operation, base), None
    indices = pipe_targets(body_ids, base, names)
    if operation != 'join':
        result = scoped_boolean(base, tool, indices, operation, label='Pipe')
        return result.shape, result.source_indices
    if len(indices) != 1:
        raise ValueError('Select exactly one body to join with the pipe.')
    index = indices[0]
    solids = list(base.solids())
    fused = combine_solid(tool, 'join', solids[index])
    if len(fused.solids()) != 1:
        raise ValueError('The pipe did not join into one solid.')
    solids[index] = fused.solids()[0]
    result = cad.Part(solids)
    output = list(result.solids())
    if (not result.is_valid or len(output) != len(solids)
            or any(not current.is_same(expected) for current, expected in zip(output, solids, strict=True))):
        raise ValueError('Could not retain the existing bodies after joining the pipe.')
    return result, tuple(range(len(output)))


def _closed_solid_circle(edge):
    if edge.geom_type != cad.GeomType.CIRCLE or not edge.is_closed:
        raise ValueError('Choose a complete circular edge for a closed solid Pipe path.')
    radius = edge.radius
    if not math.isfinite(radius) or radius <= _PATH_TOLERANCE or not math.isclose(
            native_path_length(edge), math.tau * radius, rel_tol=1.e-8):
        raise ValueError('Choose a complete circular edge for a closed solid Pipe path.')


def _local_circle_flow(edge, body):
    frame = cad.Plane(body.location)
    direction = edge.tangent_at(0).normalized()
    return tuple(max(-1., min(1., direction.dot(axis))) for axis in (frame.x_dir, frame.y_dir, frame.z_dir))


def pipe_solid_references(shape, identity, names, edge_index):
    from UI.model.geometry_references import make_reference
    from UI.model.plane_along_path import path_plane_references

    edges = list(shape.edges())
    if type(edge_index) is not int or not 0 <= edge_index < len(edges):
        raise ValueError('The selected Pipe path edge is unavailable.')
    edge = edges[edge_index]
    if not edge.is_closed:
        return path_plane_references(shape, identity, names, edge_index, extended=True), None
    _closed_solid_circle(edge)
    seam = [vertex for vertex in edge.vertices() if
            (vertex.center() - edge.position_at(0)).length <= _PATH_TOLERANCE]
    vertices = [i for i, vertex in enumerate(shape.vertices()) if any(vertex.is_same(v) for v in seam)]
    if len(vertices) != 1:
        raise ValueError('The solid circle has no stable seam to start the Pipe.')
    refs = [make_reference(identity, shape, 'edge', edge_index, names, body_frame=True),
            make_reference(identity, shape, 'vertex', vertices[0], names, body_frame=True)]
    body_id = refs[0].get('body_id')
    if (body_id is None or names.count(body_id) != 1
            or any(ref.get('version') != 3 or ref.get('body_id') != body_id
                   or ref.get('body_frame') is not True for ref in refs)):
        raise ValueError('The solid circle has no stable seam to start the Pipe.')
    return refs, list(_local_circle_flow(edge, shape.solids()[names.index(body_id)]))


def _resolve_closed_pipe(refs, flow, results, body_names):
    from UI.model.geometry_references import resolve_reference

    identity = refs[0]['feature_id']
    source, names = results.get(identity), body_names.get(identity, ())
    body_id = refs[0].get('body_id')
    if (source is None or not hasattr(source, 'solids') or not isinstance(body_id, str)
            or names.count(body_id) != 1 or len(source.solids()) != len(names)
            or any(ref.get('version') != 3 or ref.get('body_frame') is not True
                   or ref.get('body_id') != body_id for ref in refs)):
        raise ValueError('The solid circle has no stable seam to start the Pipe.')
    if (not isinstance(flow, list) or len(flow) != 3
            or any(type(value) not in (int, float) or not -1. <= value <= 1. for value in flow)
            or abs(math.hypot(*flow) - 1.) > 1.e-8):
        raise ValueError('The saved Pipe direction is invalid. Select the circle again.')
    edge = source.edges()[resolve_reference(refs[0], source, identity, body_names=names)]
    seam = source.vertices()[resolve_reference(refs[1], source, identity, body_names=names)]
    _closed_solid_circle(edge)
    if (not any(v.is_same(seam) for v in edge.vertices())
            or (edge.position_at(0) - seam.center()).length > _PATH_TOLERANCE):
        raise ValueError('The solid circle seam changed. Select the circle again.')
    body = source.solids()[names.index(body_id)]
    score = math.fsum(a * b for a, b in zip(_local_circle_flow(edge, body), flow, strict=True))
    if abs(score) < 1. - 1.e-8:
        raise ValueError('The saved Pipe direction changed. Select the circle again.')
    return edge.reversed() if score < 0 else edge


def pipe_input_id(args):
    has_sketch, has_edge = 'path' in args, 'solid_path' in args
    if has_sketch == has_edge:
        raise ValueError('Choose a sketch chain or a solid edge for Pipe, not both.')
    if has_sketch:
        if PIPE_CLOSED_EDGE in args:
            raise ValueError('A solid circle direction requires a solid Pipe path.')
        return pipe_path_source(args['path'])
    refs = args['solid_path']
    if (not isinstance(refs, list) or len(refs) != 2 or any(not isinstance(ref, dict) for ref in refs)
            or [ref.get('kind') for ref in refs] != ['edge', 'vertex']
            or not isinstance(refs[0].get('feature_id'), str)
            or refs[0]['feature_id'] != refs[1].get('feature_id')):
        raise ValueError('Choose a stable solid edge and its start vertex.')
    return refs[0]['feature_id']


def pipe_input_edges(args, results, body_names):
    from UI.model.plane_along_path import resolve_path_frame

    pipe_input_id(args)
    reverse = args.get('reverse', False)
    if type(reverse) is not bool:
        raise ValueError('Choose a valid pipe direction.')
    if 'path' in args:
        return pipe_path(args['path'], results, reverse=reverse)
    if PIPE_CLOSED_EDGE in args:
        edge = _resolve_closed_pipe(args['solid_path'], args[PIPE_CLOSED_EDGE], results, body_names)
        return [edge.reversed() if reverse else edge]
    edge, start, _ = resolve_path_frame(args['solid_path'], results, body_names, extended=True)
    if edge.geom_type not in PIPE_CURVE_TYPES:
        raise ValueError('Choose an open straight, circular or elliptical solid edge.')
    if (edge.position_at(0) - start).length > _PATH_TOLERANCE:
        if (edge.position_at(1) - start).length > _PATH_TOLERANCE:
            raise ValueError('The selected solid edge start changed. Reselect it.')
        edge = edge.reversed()
    return [edge.reversed() if reverse else edge]


def pipe_section_axis(args, edges, results, all_body_names):
    if 'path' in args:
        return results[args['path'][0][0]].plane.z_dir
    edge = edges[0]
    tangent = edge.tangent_at(0).normalized()
    if edge.geom_type in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE):
        return tangent.cross(edge.position_at(.5) - edge.position_at(0)).normalized()
    from UI.model.plane_along_path import resolve_path_frame

    _, _, frame = resolve_path_frame(args['solid_path'], results, all_body_names, extended=True)
    if frame is None:
        return None
    local = cad.Plane(frame)
    return min((local.z_dir, local.y_dir, local.x_dir), key=lambda v: round(abs(v.dot(tangent)), 10))


def rebuild_pipe(args, results, base, names, number, all_body_names):
    edges = pipe_input_edges(args, results, all_body_names)
    tool = build_pipe_on_edges(
        edges, section_axis=pipe_section_axis(args, edges, results, all_body_names),
        section=args.get('section', 'circular'),
        size=number(args.get('size', 10.)),
        thickness=number(args['thickness']) if 'thickness' in args else None,
        percent=number(args.get('percent', 100.)))
    return apply_pipe(tool, args.get('operation', 'new_body'), base, names, args.get('body_ids'))
