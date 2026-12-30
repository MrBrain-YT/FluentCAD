"""Finite CAD tube sections built on an oriented, named sketch path."""
import math

import build123d as cad
from UI.model.curve_spans import native_curve
from UI.model.finite_curve_path import finite_path_prefix
from UI.model.plane_along_path import native_path_length
from UI.model.sketch_offset import order_offset_chain
from UI.model.thin_tangent_chain import candidate_curves, resolve_tangent_plan

PIPE_KIND = 'pipe'
EMBEDDED_PIPE_ARCHIVE = 578
EMBEDDED_PIPE_PATH = 'embedded_pipe_path'
FIXED_SECTION_PIPE_ARCHIVE = 647
STOCKED_FIXED_SECTION_PIPE_ARCHIVE = 708
FIXED_SECTION_PIPE_AXIS = 'fixed_section_pipe_axis'
NATIVE_BEZIER_PIPE_ARCHIVE = 652
NATIVE_BEZIER_PIPE_PATH = 'native_bezier_pipe_path'
NATIVE_C1_PIPE_ARCHIVE = 653
NATIVE_C1_PIPE_PATH = 'native_c1_spline_pipe_path'
NATIVE_PERIODIC_TRIM_PIPE_ARCHIVE = 693
NATIVE_PERIODIC_TRIM_PIPE_PATH = 'native_periodic_trim_pipe_path'
NATIVE_CLOSED_SPLINE_PIPE_ARCHIVE = 896
NATIVE_CLOSED_SPLINE_PIPE_PATH = 'native_closed_spline_pipe_path'
NATIVE_PARABOLA_PIPE_ARCHIVE = 710
NATIVE_PARABOLA_PIPE_PATH = 'native_parabola_pipe_path'
NATIVE_HYPERBOLA_PIPE_ARCHIVE = 711
NATIVE_HYPERBOLA_PIPE_PATH = 'native_hyperbola_pipe_path'
CYLINDER_SPLINE_RIM_PIPE_ARCHIVE = 726
CYLINDER_SPLINE_RIM_PIPE = 'cylinder_spline_rim_pipe'
CYLINDER_SPLINE_RIM_PIPE_OPTIONS = frozenset({
    'path', 'operation', 'section', 'size', 'percent', 'reverse', 'thickness', 'base_id', CYLINDER_SPLINE_RIM_PIPE,
})
NATIVE_OPEN_CONIC_PIPE_KINDS = {
    NATIVE_PARABOLA_PIPE_PATH: cad.GeomType.PARABOLA,
    NATIVE_HYPERBOLA_PIPE_PATH: cad.GeomType.HYPERBOLA,
}
_OPEN_CONIC_PIPE_MESSAGE = {
    NATIVE_PARABOLA_PIPE_PATH: 'A parabolic Pipe needs one complete live parabola, Circular and New Body.',
    NATIVE_HYPERBOLA_PIPE_PATH: 'A hyperbolic Pipe needs one complete live hyperbola, Circular and New Body.',
}
_OPEN_CONIC_RESTORE_MESSAGE = {
    NATIVE_PARABOLA_PIPE_PATH: 'Restore the original complete live parabolic intersection for this Pipe.',
    NATIVE_HYPERBOLA_PIPE_PATH: 'Restore the original complete live hyperbolic intersection for this Pipe.',
}
_OPEN_CONIC_CLEARANCE_MESSAGE = {
    NATIVE_PARABOLA_PIPE_PATH: 'Clearance is not certified for this diameter on the parabolic path.',
    NATIVE_HYPERBOLA_PIPE_PATH: 'Clearance is not certified for this diameter on the hyperbolic path.',
}
NATIVE_SPLINE_PIPE_KINDS = {
    NATIVE_BEZIER_PIPE_PATH: cad.GeomType.BEZIER,
    NATIVE_C1_PIPE_PATH: cad.GeomType.BSPLINE,
    NATIVE_PERIODIC_TRIM_PIPE_PATH: cad.GeomType.BSPLINE,
    NATIVE_CLOSED_SPLINE_PIPE_PATH: cad.GeomType.BSPLINE,
}
NATIVE_SPLINE_PIPE_OPTIONS = frozenset({
    'path', 'operation', 'section', 'size', 'percent', 'reverse', 'thickness', 'base_id', *NATIVE_SPLINE_PIPE_KINDS,
})
NATIVE_OPEN_CONIC_PIPE_OPTIONS = (NATIVE_SPLINE_PIPE_OPTIONS - NATIVE_SPLINE_PIPE_KINDS.keys()) | NATIVE_OPEN_CONIC_PIPE_KINDS.keys()
FIXED_SECTION_PIPE_OPTIONS = frozenset({
    'path', 'operation', 'section', 'size', 'percent', 'reverse', 'thickness', 'base_id', FIXED_SECTION_PIPE_AXIS,
})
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


def pipe_path(path, results, *, reverse=False, embedded_spatial=False):
    """Resolve the selected finite chain without inferring replacements."""
    if type(reverse) is not bool:
        raise ValueError('Choose a valid pipe direction.')
    sketch_id = pipe_path_source(path)
    keys = [ref[1] for ref in path]
    if len(set(keys)) != len(keys):
        raise ValueError('The same pipe path segment was selected twice.')
    curves = candidate_curves(results.get(sketch_id), wanted=set(keys), spatial_sections=True, embedded_spatial=embedded_spatial)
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


def section_pipe_paths(sketch_id, sketch, eligible):
    """Offer one complete native branch at a time; don't drop unsupported pieces."""
    groups = {}
    sections = getattr(sketch, 'reference_section_curves', ())
    for name, _ in (*getattr(sketch, 'linked_edges', ()), *getattr(sketch, 'detached_edges', ())):
        if name not in sections:
            continue
        link, _, branch, piece = name.rsplit(':', 3)
        groups.setdefault((link, int(branch)), []).append((int(piece), (sketch_id, f'derived:{name}')))
    paths = []
    for path in groups.values():
        members = tuple(ref for _, ref in sorted(path))
        if all(ref in eligible for ref in members) and len(set(members)) == len(members):
            paths.append(members)
    # A witnessed planar closest curve has a stable single-curve name,
    # not a section group. Only the live replay marker may add it here.
    boundaries = getattr(sketch,'live_planar_spline_boundaries',())
    for name in sorted(boundaries):
        ref=(sketch_id,'derived:'+name)
        if name.endswith(':curve') and name not in sections and ref in eligible:
            paths.append((ref,))
    return tuple(paths)



def native_open_conic_pipe_mode(args):
    chosen = tuple(key for key in NATIVE_OPEN_CONIC_PIPE_KINDS if key in args)
    if len(chosen) > 1:
        raise ValueError('Choose only one exact open-conic Pipe path mode.')
    return chosen[0] if chosen else None


def _finite_open_conic_adaptor(edge, family, error):
    from OCP.BRep import BRep_Tool

    if (edge.geom_type != family or edge.is_closed or not edge.is_valid
            or BRep_Tool.Tolerance_s(edge.wrapped) > 2.e-6):
        raise ValueError(error)
    adaptor = edge.geom_adaptor()
    lo, hi = adaptor.FirstParameter(), adaptor.LastParameter()
    if (not all(math.isfinite(value) and abs(value) <= 100_000. for value in (lo, hi))
            or hi - lo <= _PATH_TOLERANCE):
        raise ValueError(error)
    return adaptor


def native_parabolic_reach(edge):
    """Lower bound on clearance of all normal disks of one analytic parabola."""
    error = 'Choose a finite exact parabolic intersection branch.'
    adaptor = _finite_open_conic_adaptor(edge, cad.GeomType.PARABOLA, error)
    focal = adaptor.Parabola().Focal()
    if not _PATH_TOLERANCE < focal <= 100_000.:
        raise ValueError(error)
    # For y=a*x² with a=1/(4f), minimum curvature radius is 2f.
    # If two distinct normal planes meet, the sum of their in-plane
    # ordinate offsets is 1/a+a*(s+t)². One offset is at least 2f,
    # including intersections out of the plane of the parabola.
    return 2. * focal


def native_hyperbolic_reach(edge):
    """Conservative clearance for normal disks of ONE exact hyperbola branch."""
    error = 'Choose a finite exact hyperbolic intersection branch.'
    adaptor = _finite_open_conic_adaptor(edge, cad.GeomType.HYPERBOLA, error)
    curve = adaptor.Hyperbola()
    a, b = curve.MajorRadius(), curve.MinorRadius()
    if not all(_PATH_TOLERANCE < size <= 100_000. for size in (a, b)):
        raise ValueError(error)
    # X=g(Y)=±a*sqrt(1+(Y/b)²) has |g''|<=M=a/b² and radius
    # of curvature at least 1/M. For distinct spine points P and Q,
    # v in P's normal disk satisfies v_y=-g'(Y_P)*v_x.
    # Taylor bounds |v·(Q-P)| by |v|*M*(Y_Q-Y_P)²/2. If |v|<1/M,
    # P+v is strictly nearer P than Q. Normal disks cannot overlap.
    return (b / a) * b


def _native_open_conic_reach(mode, edge):
    return native_parabolic_reach(edge) if mode == NATIVE_PARABOLA_PIPE_PATH else native_hyperbolic_reach(edge)


def native_open_conic_section_candidates(sketch_id, sketch, mode):
    family = NATIVE_OPEN_CONIC_PIPE_KINDS[mode]
    names = getattr(sketch, 'reference_section_curves', ())
    unresolved = getattr(sketch, 'unresolved_section_curves', ())
    eligible = {(sketch_id, 'derived:' + name): edge for name, edge in getattr(sketch, 'linked_edges', ())
                if name in names and name not in unresolved and edge.geom_type == family}
    result = {}
    for branch in section_pipe_paths(sketch_id, sketch, eligible):
        if len(branch) != 1:
            continue
        ref, = branch
        edge = eligible[ref]
        try:
            _native_open_conic_reach(mode, edge)
        except (ValueError, RuntimeError):
            continue
        result[ref] = edge
    return result


def native_parabola_section_candidates(sketch_id, sketch):
    return native_open_conic_section_candidates(sketch_id, sketch, NATIVE_PARABOLA_PIPE_PATH)


def native_spline_pipe_mode(args):
    chosen = tuple(key for key in NATIVE_SPLINE_PIPE_KINDS if key in args)
    if len(chosen) > 1:
        raise ValueError('A spline intersection Pipe needs Circular and New Body with one native curve kind.')
    return chosen[0] if chosen else None


def native_spline_pipe_marker(edge):
    if edge.geom_type == cad.GeomType.BEZIER:
        return NATIVE_BEZIER_PIPE_PATH
    if edge.geom_type == cad.GeomType.BSPLINE:
        if edge.is_closed:
            return NATIVE_CLOSED_SPLINE_PIPE_PATH
        curve, _, _ = native_curve(edge)
        return NATIVE_PERIODIC_TRIM_PIPE_PATH if curve.IsPeriodic() else NATIVE_C1_PIPE_PATH
    return None


def _certified_radius(edge):
    from UI.model.bezier_pipe_certificate import certified_bezier_pipe_radius, certified_bspline_pipe_radius

    if edge.geom_type == cad.GeomType.BEZIER:
        return certified_bezier_pipe_radius(edge)
    if edge.geom_type == cad.GeomType.BSPLINE:
        if edge.is_closed:
            from UI.model.closed_spline_pipe_certificate import certified_closed_spline_pipe_radius
            return certified_closed_spline_pipe_radius(edge)
        return certified_bspline_pipe_radius(edge)
    raise ValueError('Choose an open native Bézier or C1 B-spline intersection branch.')


def native_spline_section_candidates(sketch_id, sketch, *, family=None):
    """Expose complete live single-edge branches with a whole-path proof."""
    families = NATIVE_SPLINE_PIPE_KINDS.values() if family is None else (family,)
    sources = set(getattr(sketch, 'reference_section_curves', ()))
    sources.update(getattr(sketch,'live_planar_spline_boundaries',()))
    unresolved = getattr(sketch, 'unresolved_section_curves', ())
    closed_sources=getattr(sketch,'live_closed_revolution_sections',())
    eligible = {(sketch_id, 'derived:' + name): edge for name, edge in getattr(sketch, 'linked_edges', ())
                if name in sources and name not in unresolved and edge.geom_type in families
                and (not edge.is_closed or name in closed_sources and edge.geom_type==cad.GeomType.BSPLINE)}
    accepted = {}
    for branch in section_pipe_paths(sketch_id, sketch, eligible):
        if len(branch) != 1:
            continue
        ref, = branch
        edge = eligible[ref]
        try:
            _certified_radius(edge)
        except (ValueError, RuntimeError):
            continue
        accepted[ref] = edge
    return accepted


def native_bezier_section_candidates(sketch_id, sketch):
    return native_spline_section_candidates(sketch_id, sketch, family=cad.GeomType.BEZIER)


def _native_spline_edges(args, results, reverse, mode):
    path = args['path']
    sketch_id = pipe_path_source(path)
    ref = tuple(path[0])
    choices = native_spline_section_candidates(sketch_id, results.get(sketch_id),
                                                family=NATIVE_SPLINE_PIPE_KINDS[mode])
    edge = choices.get(ref)
    if edge is None or native_spline_pipe_marker(edge) != mode:
        raise ValueError('Restore one complete live branch of the original spline kind for this Pipe.')
    return [edge.reversed() if reverse else edge]


def pipe_tangent_expansion(path, results, *, embedded_spatial=False):
    """Expand a reviewable selection; a saved Pipe never auto-adds new curves."""
    sketch_id = pipe_path_source(path)
    plan, _ = resolve_tangent_plan(path, sketch_id, results, spatial_sections=True, embedded_spatial=embedded_spatial)
    if len(plan.paths) != 1:
        raise ValueError('Select seed curves on one tangent chain.')
    # The first clicked curve defines the traversal. Explicit, full membership
    # is saved only after the user applies the reviewed preview.
    expanded = [path[0], *(ref for ref in plan.references if ref != path[0])]
    pipe_path(expanded, results, embedded_spatial=embedded_spatial)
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


def build_pipe_on_edges(edges, *, section='circular', size=10., thickness=None, percent=100., section_axis=None,
                        native_spline_kind=None, native_parabola=False, native_hyperbola=False,
                        native_closed_spline=False):
    if native_closed_spline and (native_spline_kind!=cad.GeomType.BSPLINE or section!='circular'
            or len(edges)!=1 or not edges[0].is_closed or _positive_number(percent,'Path percentage')!=100.):
        raise ValueError('A closed native spline Pipe requires one complete closed path, Circular and New Body.')
    if native_spline_kind is not None and not native_closed_spline and any(edge.is_closed for edge in edges):
        raise ValueError('Use the complete closed native spline mode for this Pipe.')
    if native_parabola and native_hyperbola:
        raise ValueError('Choose only one exact open-conic Pipe path mode.')
    conic_mode = (NATIVE_PARABOLA_PIPE_PATH if native_parabola else
                  NATIVE_HYPERBOLA_PIPE_PATH if native_hyperbola else None)
    if conic_mode is not None:
        if native_spline_kind is not None or len(edges) != 1 or section != 'circular':
            raise ValueError(_OPEN_CONIC_PIPE_MESSAGE[conic_mode])
        reach = _native_open_conic_reach(conic_mode, edges[0])
        radius = _positive_number(size, 'Section size') / 2.
        if reach - radius <= max(_PATH_TOLERANCE, reach * 1.e-9):
            raise ValueError(_OPEN_CONIC_CLEARANCE_MESSAGE[conic_mode])
    elif any(edge.geom_type in NATIVE_OPEN_CONIC_PIPE_KINDS.values() for edge in edges):
        raise ValueError('Use the native parabolic or hyperbolic intersection mode for this Pipe.')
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
    if native_spline_kind is not None:
        if section != 'circular' or len(edges) != 1 or edges[0].geom_type != native_spline_kind:
            raise ValueError('A spline intersection Pipe needs Circular and New Body with one native curve kind.')
        # Certify the saved path, not just its selected percentage.
        if _certified_radius(edges[0]) <= radius + _PATH_TOLERANCE:
            raise ValueError('The Pipe diameter exceeds the safe bound along this spline branch.')
    if any(_regular_bend_radius(edge) <= radius + _PATH_TOLERANCE for edge in chosen):
        raise ValueError('The section is too large for the tightest bend.')
    _require_path_clearance(chosen, radius, path_wire.is_closed)
    try:
        solid = cad.Solid.sweep(outer, path_wire, holes, transition=cad.Transition.TRANSFORMED)
    except (ValueError, RuntimeError) as exc:
        raise ValueError('The selected pipe would not form a valid solid.') from exc
    if len(solid.solids()) != 1 or not solid.is_valid or not math.isfinite(solid.volume) or solid.volume <= 1e-9:
        raise ValueError('The selected pipe would not form one valid solid.')
    if native_closed_spline:
        inner=radius-thickness if thickness is not None else 0.
        expected=math.pi*(radius**2-inner**2)*native_path_length(edges[0])
        # A complete tube must have no planar end caps and must be a closed
        # native shell with independently checked material volume.
        if (not path_wire.is_closed or any(face.geom_type==cad.GeomType.PLANE for face in solid.faces())
                or len(solid.shells())!=(1 if thickness is None else 2)
                or any(not shell.wrapped.Closed() for shell in solid.shells())
                or not math.isclose(solid.volume,expected,rel_tol=1.e-5,abs_tol=1.e-8)):
            raise ValueError('The closed spline Pipe did not produce the reviewed complete closed tube.')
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


def is_embedded_pipe_path(path):
    return isinstance(path,(list,tuple)) and any(
        isinstance(ref,(list,tuple)) and len(ref) == 2 and isinstance(ref[1],str)
        and ref[1].startswith('inline3d:') for ref in path)


def cylinder_spline_rim_pipe_candidates(sketch_id, sketch):
    """Only live exact bounded cylindrical rims, never saved reference cache."""
    from UI.model.sketch_spline_cylinder_rim import SPLINE_CYLINDER_RIM_MODES

    rims = getattr(sketch, 'live_cylinder_spline_rims', ())
    links = getattr(sketch, 'linked_edges', ())
    candidates = {}
    for name, mode in rims:
        edges = [edge for key, edge in links if key == name]
        if mode not in SPLINE_CYLINDER_RIM_MODES or not name.endswith(':arc') or len(edges) != 1:
            continue
        edge, = edges
        if edge.is_closed or not edge.is_valid or edge.geom_type != cad.GeomType.CIRCLE:
            continue
        radius = edge.radius
        length = edge.length
        if (math.isfinite(radius) and math.isfinite(length) and _PATH_TOLERANCE < radius <= 100_000.
                and _PATH_TOLERANCE < length <= math.pi * radius + _PATH_TOLERANCE):
            candidates[sketch_id, f'derived:{name}'] = (edge, mode)
    return candidates


def pipe_input_id(args):
    has_sketch, has_edge = 'path' in args, 'solid_path' in args
    if (conic_mode := native_open_conic_pipe_mode(args)) is not None:
        if (args[conic_mode] is not True or args.keys() - NATIVE_OPEN_CONIC_PIPE_OPTIONS
                or not has_sketch or args.get('section', 'circular') != 'circular'
                or args.get('operation', 'new_body') != 'new_body'):
            raise ValueError(_OPEN_CONIC_PIPE_MESSAGE[conic_mode])
        sketch_id = pipe_path_source(args['path'])
        if len(args['path']) != 1:
            raise ValueError(_OPEN_CONIC_PIPE_MESSAGE[conic_mode])
        return sketch_id
    if (mode := native_spline_pipe_mode(args)) is not None:
        if (args[mode] is not True or args.keys() - NATIVE_SPLINE_PIPE_OPTIONS
                or not has_sketch or args.get('section', 'circular') != 'circular'
                or args.get('operation', 'new_body') != 'new_body'):
            raise ValueError('A spline intersection Pipe needs Circular and New Body with one native curve kind.')
        sketch_id = pipe_path_source(args['path'])
        if len(args['path']) != 1:
            raise ValueError('Choose a single complete spline intersection branch.')
        return sketch_id
    if EMBEDDED_PIPE_PATH in args and (args[EMBEDDED_PIPE_PATH] is not True
            or not has_sketch or not is_embedded_pipe_path(args['path'])):
        raise ValueError('An embedded Pipe path requires a saved native 3D sketch segment.')
    if CYLINDER_SPLINE_RIM_PIPE in args:
        from UI.model.sketch_spline_cylinder_rim import SPLINE_CYLINDER_RIM_MODES

        if (args.keys() - CYLINDER_SPLINE_RIM_PIPE_OPTIONS or not has_sketch
                or args.get('operation', 'new_body') != 'new_body' or args.get('section', 'circular') != 'circular'
                or args[CYLINDER_SPLINE_RIM_PIPE] not in SPLINE_CYLINDER_RIM_MODES):
            raise ValueError('A cylindrical rim Pipe needs Circular and New Body with one live exact rim.')
        sketch_id = pipe_path_source(args['path'])
        if len(args['path']) != 1:
            raise ValueError('Choose one complete linked cylindrical rim.')
        return sketch_id
    if has_sketch == has_edge:
        raise ValueError('Choose a sketch chain or a solid edge for Pipe, not both.')
    if has_sketch:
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

    input_id = pipe_input_id(args)
    reverse = args.get('reverse', False)
    if type(reverse) is not bool:
        raise ValueError('Choose a valid pipe direction.')
    if CYLINDER_SPLINE_RIM_PIPE in args:
        ref, = args['path']
        candidate = cylinder_spline_rim_pipe_candidates(input_id, results.get(input_id)).get(tuple(ref))
        if candidate is None or candidate[1] != args[CYLINDER_SPLINE_RIM_PIPE]:
            raise ValueError('Restore the original live cylindrical rim recipe for this Pipe.')
        edge = candidate[0]
        return [edge.reversed() if reverse else edge]
    if (conic_mode := native_open_conic_pipe_mode(args)) is not None:
        ref, = args['path']
        edge = native_open_conic_section_candidates(input_id, results.get(input_id), conic_mode).get(tuple(ref))
        if edge is None:
            raise ValueError(_OPEN_CONIC_RESTORE_MESSAGE[conic_mode])
        return [edge.reversed() if reverse else edge]
    if (mode := native_spline_pipe_mode(args)) is not None:
        return _native_spline_edges(args, results, reverse, mode)
    if 'path' in args:
        return pipe_path(args['path'],results,reverse=reverse,embedded_spatial=args.get(EMBEDDED_PIPE_PATH,False))
    edge, start, _ = resolve_path_frame(args['solid_path'], results, body_names, extended=True)
    if edge.geom_type not in PIPE_CURVE_TYPES:
        raise ValueError('Choose an open straight, circular or elliptical solid edge.')
    if (edge.position_at(0) - start).length > _PATH_TOLERANCE:
        if (edge.position_at(1) - start).length > _PATH_TOLERANCE:
            raise ValueError('The selected solid edge start changed. Reselect it.')
        edge = edge.reversed()
    return [edge.reversed() if reverse else edge]


def _fixed_section_axis(args, edges, results):
    """Only a live complete native round branch may carry a world section axis."""
    axis = args[FIXED_SECTION_PIPE_AXIS]
    base_id = args.get('base_id')
    if (('base_id' in args and (not isinstance(base_id, str) or not base_id))
            or args.keys() - FIXED_SECTION_PIPE_OPTIONS or args.get('operation', 'new_body') != 'new_body'
            or args.get('section', 'circular') != 'circular'
            or not isinstance(axis, list) or len(axis) != 3
            or any(type(value) not in (int, float) or not -1. <= value <= 1. for value in axis)
            or abs(math.hypot(*axis) - 1.) > 1.e-10
            or not edges or any(edge.geom_type not in (cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE) for edge in edges)):
        raise ValueError('A fixed Pipe section axis requires a circular New Body on a complete live conic section.')
    path = args.get('path')
    identity = pipe_path_source(path)
    sketch = results[identity]
    choices = {(identity, f'derived:{name}') for name, _ in sketch.linked_edges
               if name not in sketch.unresolved_section_curves}
    if not any(path == [list(ref) for ref in branch] for branch in section_pipe_paths(identity, sketch, choices)):
        raise ValueError('Restore the original complete live conic section for this Pipe.')
    return cad.Vector(*axis)



def pipe_section_axis(args, edges, results, all_body_names):
    if CYLINDER_SPLINE_RIM_PIPE in args:
        return cad.Vector(edges[0].geom_adaptor().Circle().Axis().Direction().Coord())
    if (mode := native_open_conic_pipe_mode(args)) is not None:
        # Keep the seam normal to the conic's own plane, not
        # to an independently replaceable receiving sketch plane.
        adaptor = edges[0].geom_adaptor()
        conic = adaptor.Parabola() if mode == NATIVE_PARABOLA_PIPE_PATH else adaptor.Hyperbola()
        return cad.Vector(conic.Axis().Direction().Coord())
    if native_spline_pipe_mode(args) is not None:
        # A circular sweep's seam uses stable world axes, not a frame
        # on the independently movable sketch that receives the curve.
        return None
    if FIXED_SECTION_PIPE_AXIS in args:
        return _fixed_section_axis(args, edges, results)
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


def pipe_tool(args,results,number,all_body_names):
    edges = pipe_input_edges(args, results, all_body_names)
    size = number(args.get('size', 10.))
    if CYLINDER_SPLINE_RIM_PIPE in args:
        size = _positive_number(size, 'Pipe diameter')
        if size * .5 >= edges[0].radius - _PATH_TOLERANCE:
            raise ValueError('The Pipe diameter must be smaller than twice the cylindrical rim radius.')
    return build_pipe_on_edges(
        edges, section_axis=pipe_section_axis(args, edges, results, all_body_names),
        native_spline_kind=NATIVE_SPLINE_PIPE_KINDS.get(native_spline_pipe_mode(args)),
        native_parabola=NATIVE_PARABOLA_PIPE_PATH in args,
        native_hyperbola=NATIVE_HYPERBOLA_PIPE_PATH in args,
        native_closed_spline=NATIVE_CLOSED_SPLINE_PIPE_PATH in args,
        section=args.get('section', 'circular'),
        size=size,
        thickness=number(args['thickness']) if 'thickness' in args else None,
        percent=number(args.get('percent', 100.)))


def rebuild_pipe(args, results, base, names, number, all_body_names):
    tool=pipe_tool(args,results,number,all_body_names)
    return apply_pipe(tool, args.get('operation', 'new_body'), base, names, args.get('body_ids'))
