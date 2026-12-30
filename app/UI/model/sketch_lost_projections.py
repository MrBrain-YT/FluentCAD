"""List and transactionally manage unresolved sketch projections."""
from copy import deepcopy
from math import dist, isfinite
from dataclasses import dataclass, replace

import build123d as cad

from UI.model.feature_graph import FeatureGraph, sketch_profile_index
from UI.model.project_to_surface import (
    FACE_PAIR_MODES, INTERSECTION_MODES, PROJECTION_DIRECTION_INVALID_PREFIX, SECTION_GROUP_MODES, SKETCH_PAIR_MODES,
    SurfaceProjectionReferenceLost, rebuild_surface_projection, resolve_projection_face, same_surface_projection,
    surface_projection_target_id,
)
from UI.model.sketch_association_edit import dependent_profile_selections, unsafe_profile_selection
from UI.model.sketch_links import LinkedSketchGeometry, restore_sketch_geometry, validate_sketch_links
from UI.model.sketch_round_point_recipe import ROUND_DATUM_POINT_MODES, ROUND_POINT_MODES
from UI.model.sketch_conical_opening_point import conical_opening_support, conical_two_opening_support
from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support
from UI.model.sketch_rational_ray_recipes import (
    CONICAL_OPENING_RAY_RECIPE, CONICAL_TWO_OPENING_RAY_RECIPE, CYLINDRICAL_OPENING_RAY_RECIPE,
    RATIONAL_SURFACE_RAY_MODES, RAY_RECIPE_BY_MODE,
)
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_OPENINGS
from UI.model.sketch_planar_point_projection import named_planar_source_point,native_datum_source_point
from UI.model.sketch_planar_point_projection import DATUM_POINT_KIND, PLANAR_DATUM_POINT_CLOSEST, PLANAR_POINT_AXIS_VECTOR, PLANAR_GEOMETRY_VECTOR_MODES, PLANAR_POINT_MODES, PLANAR_POINT_VECTOR, PLANAR_POINT_VECTOR_MODES
from UI.model.sketch_planar_vertex_projection import resolve_projection_vertex
from UI.model.sketch_round_vertex_projection import (
    CURVED_VERTEX_CLOSEST_MODES, ROUND_VERTEX_FAMILY, VERTEX_CLOSEST_MODES, validate_round_vertex_face,
)
from UI.model.sketch_planar_elliptic_point import PLANAR_ELLIPTIC_POINT_REGION
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_REGION, native_planar_ray_support_matches
from UI.model.sketch_planar_native_closest import PLANAR_NATIVE_CLOSEST_REGION
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_BSPLINE_POINT_TRIM, chamfered_rational_bspline_point_trim,
    OPENED_CHAMFERED_BSPLINE_TRIM, opened_chamfered_bspline_trim,
)
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_REGION
from UI.model.sketch_rational_bspline_point_projection import MULTI_RECTANGULAR_BSPLINE_OPENINGS
from UI.model.sketch_planar_round_point import PLANAR_ROUND_POINT_REGION
from UI.model.sketch_face_relink import reviewed_face_relink_available
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_projection_direction import PROJECTION_DIRECTION_REFERENCE, resolve_projection_direction
from UI.model.sketch_component_origin import KIND as ORIGIN_KIND, ORIGIN_PLACEMENT_REVIEW


_EXACT_POINT_RELINK_MODES = (*PLANAR_POINT_MODES, *ROUND_POINT_MODES, *VERTEX_CLOSEST_MODES, *RATIONAL_SURFACE_RAY_MODES)


@dataclass(frozen=True)
class LostProjection:
    identifier: str
    kind: str
    source_name: str
    issue: str
    can_relink: bool
    can_break: bool = False
    surface_projection: bool = False
    direction_mode: str = ''
    missing_direction: tuple | None = None

    @property
    def can_group_relink(self):
        return (self.can_relink and self.kind != ORIGIN_KIND and self.direction_mode not in _EXACT_POINT_RELINK_MODES
                and (not self.surface_projection or self.direction_mode.startswith('closest')
                     or self.direction_mode in INTERSECTION_MODES))


_FREEZABLE_EXACT_CURVES = {
    cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE,
}
_MAX_GEOMETRY_PER_RECORD = 64
_MAX_GROUP_GEOMETRY = 256


def _allows_exact_surface_point(link):
    from UI.model.sketch_tilted_ellipse_cone import TILTED_CONE_CORNER_POINT_MODES

    return link.get('direction_mode') in (*TILTED_CONE_CORNER_POINT_MODES, *_EXACT_POINT_RELINK_MODES, *PLANAR_POINT_VECTOR_MODES,
                                         *RATIONAL_SURFACE_RAY_MODES)


def is_reviewed_point_ray(link):
    return (link.get('direction_mode') in RATIONAL_SURFACE_RAY_MODES
            or (link.get('direction_mode') in PLANAR_POINT_VECTOR_MODES and PLANAR_NATIVE_RAY_REGION in link
                and link.get('kind') != 'vertex'))


def _is_reviewed_point_relink(link):
    return link.get('direction_mode') in _EXACT_POINT_RELINK_MODES or is_reviewed_point_ray(link)


def _saved_planar_projection_point(link):
    saved = link.get('fallback')
    if not isinstance(saved, dict) or set(saved) != {'edges', 'points', 'space'}:
        return None
    points = saved['points']
    if (saved['space'] != 'model' or saved['edges'] != [] or not isinstance(points, list)
            or len(points) != 1 or not isinstance(points[0], list) or len(points[0]) != 3
            or not all(type(value) in (float, int) and -1.e100 <= value <= 1.e100 for value in points[0])):
        return None
    return tuple(points[0])


def lost_planar_projection_point(graph, sketch_id, identifier):
    row, params, index = _current_lost_projection(graph, sketch_id, identifier)
    if not _is_reviewed_point_relink(params['links'][index]) or not row.can_relink:
        raise ValueError('The selected point projection is no longer available to relink.')
    return _saved_planar_projection_point(params['links'][index])


def _live_ray_source(graph,link):
    step=graph.feature_step(link['source_id'])
    if step is None or step.suppressed or step.id in graph.blocked:
        return None
    result=graph.results.get(step.id)
    if link['kind'] == 'vertex':
        try:
            return resolve_projection_vertex(link['source_vertex'], step.id, result, graph.body_names.get(step.id))
        except (ValueError, RuntimeError):
            return None
    if link['kind']==DATUM_POINT_KIND:
        return native_datum_source_point(result) if step.kind==DATUM_POINT_KIND else None
    return named_planar_source_point(result,link.get('point_name'))


def _lost_ray_support(graph,link):
    target=surface_projection_target_id(link)
    try:
        face = resolve_projection_face(link['target_face'],graph.results.get(target),graph.body_names.get(target))
    except (ValueError,RuntimeError):
        return True
    if PLANAR_NATIVE_RAY_REGION in link:
        return not native_planar_ray_support_matches(face, link[PLANAR_NATIVE_RAY_REGION])
    if CHAMFERED_BSPLINE_POINT_TRIM in link:
        try:
            return chamfered_rational_bspline_point_trim(face) != link[CHAMFERED_BSPLINE_POINT_TRIM]
        except (ValueError,RuntimeError):
            return True
    if OPENED_CHAMFERED_BSPLINE_TRIM in link:
        try:
            return opened_chamfered_bspline_trim(face) != link[OPENED_CHAMFERED_BSPLINE_TRIM]
        except (ValueError,RuntimeError):
            return True
    mode = link.get('direction_mode')
    for recipe, validate in ((CYLINDRICAL_OPENING_RAY_RECIPE, cylindrical_opening_support),
                             (CONICAL_OPENING_RAY_RECIPE, conical_opening_support),
                             (CONICAL_TWO_OPENING_RAY_RECIPE, conical_two_opening_support)):
        if mode not in recipe.modes:
            continue
        try:
            full = validate(face)[3]
        except (ValueError, RuntimeError):
            return True
        return full == recipe.is_trimmed(mode)
    return False


def _live_ray_guide(graph, link):
    if reference := link.get(PROJECTION_DIRECTION_REFERENCE):
        try:
            resolve_projection_direction(reference, graph.results, graph.body_names)
        except (ValueError, RuntimeError):
            return False
    return True


def _vertex_repair_role(graph, link):
    parent, target = link['source_id'], link['target_face']['feature_id']
    try:
        resolve_projection_vertex(link['source_vertex'], parent, graph.results.get(parent), graph.body_names.get(parent))
        vertex_live = True
    except ValueError:
        vertex_live = False
    try:
        face = resolve_projection_face(link['target_face'], graph.results.get(target), graph.body_names.get(target))
        if link['direction_mode'] in CURVED_VERTEX_CLOSEST_MODES:
            validate_round_vertex_face(link, face)
            face_live = True
        else:
            region = link.get(PLANAR_NATIVE_CLOSEST_REGION)
            face_live = face.geom_type == cad.GeomType.PLANE and (
                region is None or native_planar_ray_support_matches(face, region))
    except (ValueError, RuntimeError):
        face_live = False
    if vertex_live == face_live:
        return None
    return 'target_face' if vertex_live else 'source_vertex'


def lost_vertex_projection_repair(graph, sketch_id, identifier):
    row, params, index = _current_lost_projection(graph, sketch_id, identifier)
    if row.direction_mode not in VERTEX_CLOSEST_MODES or not row.can_relink:
        raise ValueError('Choose a projection with exactly one lost vertex or face reference.')
    original = params['links'][index]
    return _vertex_repair_role(graph, original), original


def _can_freeze(fallback, linked_edges, *, surface_projection, exact_surface_point=False):
    expected_space = 'model' if surface_projection else 'sketch'
    if not isinstance(fallback, dict) or fallback.get('space', 'sketch') != expected_space:
        return False
    edges, points = fallback.get('edges', []), fallback.get('points', [])
    if (not isinstance(edges, list) or not isinstance(points, list)
            or not 1 <= len(edges) + len(points) <= _MAX_GEOMETRY_PER_RECORD):
        return False
    if surface_projection and points and (not exact_surface_point or edges or len(points) != 1):
        return False
    if any(not isinstance(point, list) or len(point) != (3 if surface_projection else 2) for point in points):
        return False
    for name, _ in edges:
        matches = linked_edges.get(name, ())
        if len(matches) != 1 or matches[0].geom_type not in _FREEZABLE_EXACT_CURVES:
            return False
    return True


def _named_curves(edges):
    result = {}
    for name, edge in edges:
        result.setdefault(name, []).append(edge)
    return result


def unresolved_projection_direction(link, results, names, issue):
    # Keep the legacy planar construction-axis recipe unchanged.
    if link.get('direction_mode') == PLANAR_POINT_AXIS_VECTOR:
        return None
    reference = link.get(PROJECTION_DIRECTION_REFERENCE)
    if not reference:
        return None
    if not issue.startswith(PROJECTION_DIRECTION_INVALID_PREFIX):
        try:
            resolve_projection_direction(reference, results, names)
        except ValueError:
            pass
        else:
            return None
    return (reference['feature_id'], reference.get('axis'), reference.get('curve'), reference.get('model'), reference['sense'])


def can_repair_projection_directions(rows):
    return bool(rows) and len(rows) <= MAX_RELINK_BATCH and rows[0].missing_direction is not None and all(
        row.missing_direction == rows[0].missing_direction for row in rows)


def can_review_origin_group(rows):
    return 2 <= len(rows) <= MAX_RELINK_BATCH and all(row.kind == ORIGIN_KIND and row.can_relink for row in rows)


def _bound_component_origins(params):
    from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT
    return {entry['entities'][1] for entry in params.get('constraints', ())
            if entry['kind'] == PROJECTED_ORIGIN_COINCIDENT}


def lost_projections(graph, sketch_id):
    from UI.model.tracked_generic_trim_sections import TRACKED_GENERIC_TRIM
    from UI.model.tracked_physical_open_sections import TRACKED_PHYSICAL_OPEN_SECTION
    from UI.model.tracked_physical_seam_sections import TRACKED_PHYSICAL_SEAM_SECTION
    from UI.model.tracked_closed_revolution_section import TRACKED_CLOSED_REVOLUTION_SECTION
    from UI.model.tracked_convex_interior_section import INTERIOR_REFERENCE_MODES
    from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION
    from UI.model.sketch_generic_trimmed_closest import GENERIC_APPROXIMATE_CURVE_CLOSEST,GENERIC_NUMERICAL_POINT_MODES
    from UI.model.cylinder_arc_clamp_link import CYLINDER_ARC_CLAMP_MODE
    from UI.model.cylinder_axial_projection_link import CYLINDER_AXIAL_RIM_WITNESS

    if graph is None or sketch_id not in graph.results:
        return ()
    features = {step.id: step for step in graph.features}
    sketch = features.get(sketch_id)
    if sketch is None or sketch.kind != 'planar_sketch':
        return ()
    issues = graph.link_issues.get(sketch_id, {})
    bound_origins = _bound_component_origins(sketch.parameters)
    rows = []
    linked_edges = _named_curves(graph.results[sketch_id].linked_edges)
    for link in sketch.parameters.get('links', []):
        identifier = link['id']
        if link['operation'] not in ('project', 'project_surface') or identifier not in issues:
            continue
        source = features.get(link['source_id'])
        surface_projection = link['operation'] == 'project_surface'
        parent_ids = [link['source_id']]
        if surface_projection:
            parent_ids.append(surface_projection_target_id(link))
        if any(parent_id in features and (features[parent_id].suppressed or parent_id in graph.blocked)
               for parent_id in parent_ids):
            continue
        fallback = link.get('fallback', {})
        single = len(fallback.get('edges', ())) + len(fallback.get('points', ())) == 1
        relink = (single and link.get('direction_mode') not in (*VERTEX_CLOSEST_MODES, *PLANAR_POINT_VECTOR_MODES)
                  and link['kind'] in ('edge', 'vertex', 'sketch_curve')
                  or single and link['kind'] == ORIGIN_KIND and link.get(ORIGIN_PLACEMENT_REVIEW) is True
                  or surface_projection and link['direction_mode'] in SECTION_GROUP_MODES
                  or surface_projection and link['direction_mode'] in (*PLANAR_POINT_MODES, *ROUND_POINT_MODES)
                  and _saved_planar_projection_point(link) is not None
                  or surface_projection and is_reviewed_point_ray(link)
                  and _saved_planar_projection_point(link) is not None and _live_ray_source(graph,link) is not None
                  and _lost_ray_support(graph,link) and _live_ray_guide(graph, link)
                  or surface_projection and link['direction_mode'] in VERTEX_CLOSEST_MODES
                  and _saved_planar_projection_point(link) is not None and _vertex_repair_role(graph, link) is not None
                  or not surface_projection and link['kind'] == 'face'
                  and reviewed_face_relink_available(link, graph.results[sketch_id].plane))
        name = source.name if source else 'Missing source'
        if surface_projection and link['direction_mode'] in (*SKETCH_PAIR_MODES, *FACE_PAIR_MODES):
            other = features.get(parent_ids[1])
            name += ' / ' + (other.name if other else 'Missing source')
        missing_direction = unresolved_projection_direction(link, graph.results, graph.body_names, issues[identifier]) if surface_projection else None
        if (missing_direction is not None
                and (is_reviewed_point_ray(link) or link.get('direction_mode') in PLANAR_GEOMETRY_VECTOR_MODES)
                and (_lost_ray_support(graph,link) or _live_ray_source(graph,link) is None)):
            missing_direction = None
        rows.append(LostProjection(identifier, link['kind'], name, issues[identifier], relink and missing_direction is None
                                   and link.get('direction_mode') not in (TRACKED_GENERIC_TRIM, TRACKED_PHYSICAL_OPEN_SECTION, TRACKED_PHYSICAL_SEAM_SECTION, TRACKED_CLOSED_REVOLUTION_SECTION, *INTERIOR_REFERENCE_MODES, EXACT_REVOLUTION_PLANE_SECTION, GENERIC_APPROXIMATE_CURVE_CLOSEST, *GENERIC_NUMERICAL_POINT_MODES, CYLINDER_ARC_CLAMP_MODE)
                                   and CYLINDER_AXIAL_RIM_WITNESS not in link,
                                   identifier not in bound_origins and
                                   link.get('direction_mode') not in (*INTERIOR_REFERENCE_MODES,GENERIC_APPROXIMATE_CURVE_CLOSEST,*GENERIC_NUMERICAL_POINT_MODES) and
                                   _can_freeze(fallback, linked_edges, surface_projection=surface_projection,
                                               exact_surface_point=_allows_exact_surface_point(link)),
                                   surface_projection, link.get('direction_mode', ''), missing_direction))
    return tuple(rows)


def _current_lost_projections(graph, sketch_id, identifiers):
    identifiers = tuple(identifiers)
    if not identifiers or any(not isinstance(value, str) or not value for value in identifiers):
        raise ValueError('Select at least one unresolved projection.')
    wanted = set(identifiers)
    if len(wanted) != len(identifiers):
        raise ValueError('Select each lost projection only once.')
    rows = {item.identifier: item for item in lost_projections(graph, sketch_id)}
    if wanted - rows.keys():
        raise ValueError('One of these projections is no longer an unresolved reference in this sketch.')
    params = deepcopy(next(step.parameters for step in graph.features if step.id == sketch_id))
    matches = [(rows[link['id']], i) for i, link in enumerate(params['links']) if link['id'] in wanted]
    return matches, params


def _current_lost_projection(graph, sketch_id, identifier):
    matches, params = _current_lost_projections(graph, sketch_id, (identifier,))
    (row, index), = matches
    return row, params, index


def _dependent_profile_selectors(graph, sketch_id):
    return (selection for _, selection in dependent_profile_selections(graph, sketch_id))


def _preserve_dependent_profiles(graph, candidate, sketch_id):
    before, after = graph.results[sketch_id], candidate.results[sketch_id]
    if any(unsafe_profile_selection(before, after, selected)
           for selected in _dependent_profile_selectors(graph, sketch_id)):
        raise ValueError('A downstream feature still needs a profile from this projection.')


def _checked_candidate(graph, sketch_id, identifiers, params):
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    if set(identifiers).intersection(candidate.link_issues.get(sketch_id, {})):
        raise ValueError('The replacement projection is still unresolved.')
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('A dependent feature or projected curve still needs this geometry.')
    _preserve_dependent_profiles(graph, candidate, sketch_id)
    return candidate


def remove_lost_projections(graph, sketch_id, identifiers):
    matches, params = _current_lost_projections(graph, sketch_id, identifiers)
    matched = {row.identifier for row, _ in matches}
    params['links'] = [link for link in params['links'] if link['id'] not in matched]
    return _checked_candidate(graph, sketch_id, matched, params)


def remove_lost_projection(graph, sketch_id, identifier):
    return remove_lost_projections(graph, sketch_id, (identifier,))


_RELINK_FIELDS = ('kind', 'operation', 'source_id', 'body_id', 'reference', 'curve', 'curve_reference')
MAX_RELINK_BATCH = 12


def _review_replacement(row, original, replacement, geometry, sketch):
    if not row.can_relink:
        raise ValueError('Relink here requires a compatible edge, vertex, sketch curve, intersection group or supported planar face.')
    if any(replacement.get(field) != original[field] for field in ('id', 'operation', 'kind')):
        raise ValueError('The replacement must match the original projection type and identity.')
    from UI.model.sketch_exact_orthographic import EXACT_ORTHOGRAPHIC_CONIC, ORTHOGRAPHIC_CONIC_SHADOW

    from UI.model.sketch_spline_orthographic import (
        EXACT_ORTHOGRAPHIC_PERIODIC, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN, EXACT_ORTHOGRAPHIC_SPLINE,
    )

    if any(replacement.get(mode) != original.get(mode)
           for mode in (EXACT_ORTHOGRAPHIC_CONIC, EXACT_ORTHOGRAPHIC_SPLINE,
                        EXACT_ORTHOGRAPHIC_PERIODIC, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN, ORTHOGRAPHIC_CONIC_SHADOW)):
        raise ValueError('Relink must keep the original orthographic projection mode.')
    from UI.model.sketch_brep_blend_endpoints import BREP_BLEND_ENDS
    if (BREP_BLEND_ENDS in replacement) != (BREP_BLEND_ENDS in original):
        raise ValueError('Relink must keep the original identifiable model endpoints.')
    last = restore_sketch_geometry(original['fallback'], sketch.plane, row.identifier)
    if (len(last.points) != len(geometry.points) or last.spatial != geometry.spatial
            or sorted((name, edge.geom_type.name, edge.is_closed) for name, edge in last.edges) !=
               sorted((name, edge.geom_type.name, edge.is_closed) for name, edge in geometry.edges)):
        raise ValueError('Choose a replacement with the same curve type and projection topology.')
    if row.surface_projection:
        from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS

        from UI.model.tracked_physical_seam_sections import PHYSICAL_SEAM_JOINS
        from UI.model.tracked_closed_revolution_section import CLOSED_REVOLUTION_ANCHOR

        if (replacement.get(GENERIC_TRIM_ENDPOINTS) != original.get(GENERIC_TRIM_ENDPOINTS)
                or replacement.get(PHYSICAL_SEAM_JOINS) != original.get(PHYSICAL_SEAM_JOINS)
                or replacement.get(CLOSED_REVOLUTION_ANCHOR) != original.get(CLOSED_REVOLUTION_ANCHOR)):
            raise ValueError('Relink must retain the original directed physical trim boundaries.')
        from UI.model.sketch_planar_spline_boundary_path import PLANAR_SPLINE_BOUNDARY_WITNESS

        if replacement.get(PLANAR_SPLINE_BOUNDARY_WITNESS) != original.get(PLANAR_SPLINE_BOUNDARY_WITNESS):
            raise ValueError('Relink must retain the original planar spline boundary.')
        if replacement.get('direction_reference') != original.get('direction_reference'):
            raise ValueError('Relink must keep the original construction direction.')
        fields = ('direction_mode', 'section_topology') if original.get('direction_reference') else (
            'direction_mode', 'vector', 'section_topology')
        if any(replacement.get(key) != original.get(key) for key in fields):
            raise ValueError('Relink must keep the original surface projection direction and mode.')
        if any(replacement.get(field) != original.get(field)
               for field in (PLANAR_ROUND_POINT_REGION, PLANAR_ELLIPTIC_POINT_REGION,
                             PLANAR_NATIVE_RAY_REGION, PLANAR_NATIVE_CLOSEST_REGION)):
            raise ValueError('Relink must keep the original planar point boundary type.')
        from UI.model.sketch_spline_elliptic_closest import ELLIPTIC_SPLINE_WITNESS

        if replacement.get(ELLIPTIC_SPLINE_WITNESS) != original.get(ELLIPTIC_SPLINE_WITNESS):
            raise ValueError('Relink must keep the original elliptical opening types and native spline spans.')
        if replacement.get(ROUND_VERTEX_FAMILY) != original.get(ROUND_VERTEX_FAMILY):
            raise ValueError('Relink must keep the original round vertex face family.')
        if replacement.get(MULTI_RECTANGULAR_BSPLINE_OPENINGS) != original.get(MULTI_RECTANGULAR_BSPLINE_OPENINGS):
            raise ValueError('Keep the original opening count of the trimmed weighted B-spline face.')
        if replacement.get(CHAMFERED_BSPLINE_POINT_TRIM) != original.get(CHAMFERED_BSPLINE_POINT_TRIM):
            raise ValueError('Relink must retain the original outer chamfer of the weighted B-spline face.')
        if replacement.get(OPENED_CHAMFERED_BSPLINE_TRIM) != original.get(OPENED_CHAMFERED_BSPLINE_TRIM):
            raise ValueError('Keep the original outer chamfer and rectangular opening of the weighted B-spline face.')
        if replacement.get(TOROIDAL_POINT_REGION) != original.get(TOROIDAL_POINT_REGION):
            raise ValueError('Relink must keep the original toroidal trim family.')
        from UI.model.exact_sphere_pair_section import SPHERE_PAIR_ANCHOR

        if replacement.get(SPHERE_PAIR_ANCHOR) != original.get(SPHERE_PAIR_ANCHOR):
            raise ValueError('Relink must retain the saved spherical pair anchor and latitude branches.')
        from UI.model.spline_section_boundary_identity import SPLINE_SECTION_BOUNDARY_IDENTITY

        if replacement.get(SPLINE_SECTION_BOUNDARY_IDENTITY) != original.get(SPLINE_SECTION_BOUNDARY_IDENTITY):
            raise ValueError('Relink must retain the original bounded spline opening edges.')
        from UI.model.spline_section_outer_chamfer import SPLINE_SECTION_OUTER_CHAMFER

        if replacement.get(SPLINE_SECTION_OUTER_CHAMFER) != original.get(SPLINE_SECTION_OUTER_CHAMFER):
            raise ValueError('Relink must retain the original outer chamfer edges on both spline faces.')
        from UI.model.spline_section_endpoint_owners import SPLINE_SECTION_ENDPOINT_OWNERS

        if (SPLINE_SECTION_ENDPOINT_OWNERS in original
                and replacement.get(SPLINE_SECTION_ENDPOINT_OWNERS) != original[SPLINE_SECTION_ENDPOINT_OWNERS]):
            raise ValueError('Relink must retain the original directed spline endpoint boundaries.')
        from UI.model.exact_piecewise_projective_sketch_section import GUIDE_STATION_LAWS

        if replacement.get(GUIDE_STATION_LAWS) != original.get(GUIDE_STATION_LAWS):
            raise ValueError('Relink must keep the original guide station laws in authored order.')
        if replacement.get('section_roles') != original.get('section_roles'):
            from UI.model.exact_paired_reversing_sketch_section import REVERSING_SKETCH_MODES
            from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION

            if original.get('direction_mode') == TRACKED_TWO_SKETCH_SECTION:
                raise ValueError('The replacement must retain the same authored sketch boundaries.')
            if original.get('direction_mode') in REVERSING_SKETCH_MODES:
                raise ValueError('The replacement must retain the same directed finite guide crossings.')
            raise ValueError('Relink must keep the original round boundary roles and native pieces.')
        if replacement.get('section_corner_roles') != original.get('section_corner_roles'):
            raise ValueError('Relink must keep the original closest-point corner plateaus.')
        if replacement.get('section_ring') != original.get('section_ring'):
            raise ValueError('Relink must keep the original toroidal ring or minor rim.')
    if original['kind'] == 'face' and not row.surface_projection:
        from UI.model.sketch_face_relink import is_managed_rectangular_face, is_managed_round_face
        if not (is_managed_rectangular_face(replacement) or is_managed_round_face(replacement)):
            raise ValueError('Pick a supported planar face with stable body-local boundary identities.')
        return tuple(name for name, _ in last.edges)
    return ()


def _is_same_replacement(first, second):
    if first['operation'] == 'project_surface' or second['operation'] == 'project_surface':
        return same_surface_projection(first, second)
    return all(first.get(key) == second.get(key) for key in _RELINK_FIELDS)


def _prove_relinked_boundaries(graph, candidate, sketch_id, face_boundaries):
    before, after = graph.results[sketch_id], candidate.results[sketch_id]
    for selector in _dependent_profile_selectors(graph, sketch_id):
        old = before.profile_keys[sketch_profile_index(before, selector)]
        new = after.profile_keys[sketch_profile_index(after, selector)]
        if old is None or new != old:
            raise ValueError('The replacement face cannot keep an exact downstream profile identity.')
    for sketch in (before, after):
        curves = [key for key, _ in projectable_sketch_curves(sketch)]
        if any(curves.count(f'derived:{name}') != 1 for name in face_boundaries):
            raise ValueError('The replacement face cannot keep a unique downstream boundary identity.')


def _review_point_replacement(graph, params, index, replacement, geometry):
    validate_sketch_links([replacement])
    if (not isinstance(geometry, LinkedSketchGeometry) or not geometry.spatial or not geometry.live
            or geometry.edges or geometry.endpoint_anchors or len(geometry.points) != 1):
        raise ValueError('Relink requires one exact live model-space point.')
    if any(i != index and _is_same_replacement(item, replacement) for i, item in enumerate(params['links'])):
        raise ValueError('That replacement is already projected into the sketch.')
    parent, support = replacement['source_id'], surface_projection_target_id(replacement)
    if replacement['direction_mode'] in (PLANAR_DATUM_POINT_CLOSEST, *ROUND_DATUM_POINT_MODES):
        step = graph.feature_step(parent)
        if step is None or step.kind != DATUM_POINT_KIND:
            raise ValueError('Select a construction point from the Timeline.')
    elif replacement['direction_mode'] in VERTEX_CLOSEST_MODES:
        old = params['links'][index]
        role = _vertex_repair_role(graph, old)
        if role == 'target_face':
            if parent != old['source_id'] or replacement['source_vertex'] != old['source_vertex']:
                raise ValueError('Relink only the lost face and retain the original solid vertex.')
        elif role == 'source_vertex':
            if replacement['target_face'] != old['target_face']:
                raise ValueError('Relink only the lost vertex and retain the original target face.')
        else:
            raise ValueError('Choose a projection with exactly one lost vertex or face reference.')
    elif is_reviewed_point_ray(replacement):
        old = params['links'][index]
        if any(replacement.get(key)!=old.get(key) for key in ('source_id','point_name',RATIONAL_BSPLINE_RAY_OPENINGS)):
            raise ValueError('Relink only the support and keep the original ray source and trim family.')
        if _live_ray_source(graph,old) is None:
            raise ValueError('The original point source for this ray is unavailable.')
    exact = rebuild_surface_projection(replacement, graph.results.get(parent), graph.results.get(support),
                                       graph.body_names.get(support), source_names=graph.body_names.get(parent),
                                       direction_results=graph.results,direction_body_names=graph.body_names)
    try:
        error = dist(exact.points[0], geometry.points[0])
    except (TypeError, ValueError):
        error = float('inf')
    if not isfinite(error) or error > 1.e-8:
        raise ValueError('The proposed point does not match the exact replacement projection.')


def _require_locked_section_source(graph, original, replacement, geometry):
    from UI.model.project_to_surface import live_spherical_section_source
    from UI.model.plate_clipped_section_links import check_plate_section_repair
    from UI.model.cylinder_two_window_section_links import check_two_window_section_repair

    from UI.model.cone_window_section_links import check_cone_window_repair

    check_cone_window_repair(graph, original, replacement, geometry)
    check_plate_section_repair(graph, original, replacement)
    check_two_window_section_repair(graph, original, replacement)

    if (live_spherical_section_source(graph, original) is not None
            and (replacement['source_id'] != original['source_id']
                 or replacement.get('source_face') != original['source_face'])):
        raise ValueError('Keep the original live face of the spherical section.')


def reviewed_ray_support_replacement(graph,sketch_id,identifier,support_id,face_index):
    from UI.model.project_to_surface import _pin_projection_face

    row,params,index=_current_lost_projection(graph,sketch_id,identifier)
    if not is_reviewed_point_ray(params['links'][index]) or not row.can_relink:
        raise ValueError('The selected directed point projection cannot relink its support.')
    link={key:deepcopy(value) for key,value in params['links'][index].items() if key!='fallback'}
    positions = {step.id: i for i, step in enumerate(graph.features)}
    if positions.get(support_id, positions[sketch_id]) >= positions[sketch_id]:
        raise ValueError('Choose a replacement support created before the receiving sketch.')
    support=graph.results.get(support_id)
    names=graph.body_names.get(support_id)
    link['target_face']=_pin_projection_face(support_id,support,names,face_index)
    geometry=rebuild_surface_projection(link,graph.results.get(link['source_id']),support,names,
                                        direction_results=graph.results,direction_body_names=graph.body_names)
    check_lost_relink_pick(graph,sketch_id,identifier,link,geometry)
    return link,geometry


def check_lost_relink_pick(graph, sketch_id, identifier, replacement, geometry):
    row, params, index = _current_lost_projection(graph, sketch_id, identifier)
    _review_replacement(row, params['links'][index], replacement, geometry, graph.results[sketch_id])
    _require_locked_section_source(graph, params['links'][index], replacement, geometry)
    if _is_reviewed_point_relink(params['links'][index]):
        _review_point_replacement(graph, params, index, replacement, geometry)


def relink_lost_projections(graph, sketch_id, picks):
    """Resolve the whole reviewed set against one final graph and never mutate the input."""
    picks = tuple(picks)
    if len(picks) > MAX_RELINK_BATCH:
        raise ValueError('Relink at most 12 projections at a time.')
    identifiers = tuple(identifier for identifier, _, _ in picks)
    matches, params = _current_lost_projections(graph, sketch_id, identifiers)
    if len(matches) > 1 and any(_is_reviewed_point_relink(params['links'][index]) for _, index in matches):
        raise ValueError('Relink named surface points one at a time.')
    planned = {identifier: (replacement, geometry) for identifier, replacement, geometry in picks}
    sketch = graph.results[sketch_id]
    boundaries = []
    for row, index in matches:
        original = params['links'][index]
        replacement, geometry = planned[row.identifier]
        boundaries.extend(_review_replacement(row, original, replacement, geometry, sketch))
        _require_locked_section_source(graph, original, replacement, geometry)
        if _is_reviewed_point_relink(original):
            _review_point_replacement(graph, params, index, replacement, geometry)
        params['links'][index] = {**deepcopy(replacement), 'fallback': original['fallback']}

    # Check the final record set rather than rejecting a replacement based on a
    # different selected record that is itself about to take a new source.
    for _, index in matches:
        if any(index != i and _is_same_replacement(item, params['links'][index])
               for i, item in enumerate(params['links'])):
            raise ValueError('That replacement is already projected into the sketch.')
    candidate = _checked_candidate(graph, sketch_id, identifiers, params)
    if boundaries:
        _prove_relinked_boundaries(graph, candidate, sketch_id, boundaries)
    return candidate


def relink_lost_projection(graph, sketch_id, identifier, replacement, geometry):
    return relink_lost_projections(graph, sketch_id, ((identifier, replacement, geometry),))


def repair_projection_directions(graph, sketch_id, identifiers, reference):
    """Keep the source geometry and support face; repair only the lost vector witness."""
    from UI.model.project_to_surface import rebuild_surface_projection

    matches, params = _current_lost_projections(graph, sketch_id, identifiers)
    if not can_repair_projection_directions([row for row, _ in matches]):
        raise ValueError('Select projections with the same missing direction to repair together.')
    sketch = graph.results[sketch_id]
    vector = None
    if reference is not None:
        vector = resolve_projection_direction(reference, graph.results, graph.body_names)
        positions = {step.id: i for i, step in enumerate(graph.features)}
        if positions.get(reference['feature_id'], positions[sketch_id]) >= positions[sketch_id]:
            raise ValueError('The new direction must come from before the receiving sketch.')
    rows = []
    for row, index in matches:
        original = params['links'][index]
        source_id, target_id = original['source_id'], surface_projection_target_id(original)
        replaced = deepcopy(original)
        if reference is None:
            # The last validated vector has always been stored in the record.
            # The explicit fixed-vector option removes only its lost witness.
            replaced.pop(PROJECTION_DIRECTION_REFERENCE)
            if ray:=RAY_RECIPE_BY_MODE.get(original['direction_mode']):
                mode=original['direction_mode']
                replaced['direction_mode']=ray.mode(trimmed=ray.is_trimmed(mode),named=ray.is_named(mode),axis=False)
            elif original['direction_mode'] in PLANAR_GEOMETRY_VECTOR_MODES:
                replaced['direction_mode'] = PLANAR_POINT_VECTOR
        else:
            replaced[PROJECTION_DIRECTION_REFERENCE] = deepcopy(reference)
            replaced['vector'] = list(vector)
        geometry = rebuild_surface_projection(replaced, graph.results.get(source_id), graph.results.get(target_id),
                    graph.body_names.get(target_id), source_names=graph.body_names.get(source_id),
                    direction_results=graph.results, direction_body_names=graph.body_names)
        # Direction-only repair is allowed even when this projection mode
        # cannot replace source/face through the normal Relink entry point.
        _review_replacement(replace(row, can_relink=True), replaced, replaced, geometry, sketch)
        params['links'][index] = replaced
        rows.append((row.identifier, geometry))
    for _, index in matches:
        if any(i != index and _is_same_replacement(item, params['links'][index])
               for i, item in enumerate(params['links'])):
            raise ValueError('That replacement is already projected into the sketch.')
    candidate = _checked_candidate(graph, sketch_id, tuple(key for key, _ in rows), params)
    return candidate, tuple(rows)


def _prove_frozen_profile_geometry(graph, candidate, sketch_id):
    before, after = graph.results[sketch_id], candidate.results[sketch_id]
    checked = set()
    for selector in _dependent_profile_selectors(graph, sketch_id):
        old_index, new_index = sketch_profile_index(before, selector), sketch_profile_index(after, selector)
        old_key, new_key = before.profile_keys[old_index], after.profile_keys[new_index]
        if old_key is None or old_key != new_key:
            raise ValueError('Breaking this link cannot preserve a unique downstream profile identity.')
        pair = old_index, new_index
        if pair in checked:
            continue
        checked.add(pair)
        old, new = before.profiles[old_index], after.profiles[new_index]
        common = old.intersect(new)
        faces = common if isinstance(common, list) else common.faces() if common else ()
        overlap = sum(item.area for item in faces if isinstance(item, cad.Face))
        tolerance = max(1.e-8, old.area * 1.e-8)
        if abs(old.area - new.area) > tolerance or abs(old.area - overlap) > tolerance:
            raise ValueError('Breaking this link would change the geometry of a downstream profile.')


def _prove_frozen_curves(before, after, plane, edges):
    from UI.model.sketch_curve_identity import same_native_planar_curve

    old, new = (_named_curves(projectable_sketch_curves(result)) for result in (before, after))
    detached = _named_curves(after.detached_edges)
    cached = _named_curves(before.linked_edges)
    for name, frozen, spatial in edges:
        # Compare model-space curves in the world frame, not the sketch frame.
        frame = cad.Plane.XY if spatial else plane
        identity = f'derived:{name}'
        previous, current = old.get(identity, ()), new.get(identity, ())
        if name in getattr(before, 'unresolved_section_curves', ()):
            # An unresolved native section is still displayed exactly, but is
            # deliberately absent from the model's pickable path catalog.
            previous = cached.get(name, ())
        if (len(previous) != 1 or len(current) != 1 or len(detached.get(name, ())) != 1
                or any(not same_native_planar_curve(edge, frozen, frame) for edge in (*previous, *current))):
            raise ValueError('Breaking this link cannot preserve the exact projected curve identity.')


def break_lost_projections(graph, sketch_id, identifiers):
    """Freeze a group of cached links together with one dependency check."""
    matches, params = _current_lost_projections(graph, sketch_id, identifiers)
    if any(not row.can_break for row, _ in matches):
        raise ValueError('Break Link requires supported saved curves or points for every selected projection.')
    records = [params['links'][i] for _, i in matches]
    size = sum(len(link['fallback']['edges']) + len(link['fallback']['points']) for link in records)
    if size > _MAX_GROUP_GEOMETRY:
        raise ValueError(f'Break at most {_MAX_GROUP_GEOMETRY} saved curves and points at once.')
    return _freeze_projection_records(graph, sketch_id, params, records)


def detach_sketch_links(graph, sketch_id, identifiers):
    """Use the same exact transaction for links selected in the viewport."""
    identifiers = tuple(identifiers)
    if not identifiers or any(not isinstance(value, str) or not value for value in identifiers):
        raise ValueError('Select at least one linked sketch curve or point.')
    selected = set(identifiers)
    if len(selected) != len(identifiers):
        raise ValueError('Select each linked projection only once.')
    sketch = next((feature for feature in graph.features if feature.id == sketch_id), None)
    if sketch is None or sketch.kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Edit a sketch with linked geometry first.')
    params = sketch.parameters
    records = [link for link in params.get('links', ()) if link['id'] in selected]
    if len(records) != len(selected) or any('fallback' not in link for link in records):
        raise ValueError('A selected link has no saved geometry to keep.')
    # Ordinary Break Link also works on Include and Intersect records; their
    # BREP coordinates must not be flattened as if they were lost projections.
    return _freeze_projection_records(graph, sketch_id, params, records)


def _freeze_projection_records(graph, sketch_id, params, records):
    before = graph.results[sketch_id]
    from UI.model.sketch_generic_trimmed_closest import (
        GENERIC_APPROXIMATE_CURVE_CLOSEST,GENERIC_APPROXIMATE_REFERENCE_ONLY,
        GENERIC_NUMERICAL_POINT_MODES,GENERIC_NUMERICAL_POINT_REFERENCE_ONLY,
    )
    from UI.model.tracked_convex_interior_section import INTERIOR_REFERENCE_MODES,CONVEX_INTERIOR_REFERENCE_ONLY
    if any(link.get('direction_mode') in INTERIOR_REFERENCE_MODES for link in records):
        raise ValueError(CONVEX_INTERIOR_REFERENCE_ONLY)
    if any(link.get('direction_mode')==GENERIC_APPROXIMATE_CURVE_CLOSEST for link in records):
        raise ValueError(GENERIC_APPROXIMATE_REFERENCE_ONLY)
    if any(link.get('direction_mode') in GENERIC_NUMERICAL_POINT_MODES for link in records):
        raise ValueError(GENERIC_NUMERICAL_POINT_REFERENCE_ONLY)
    matched = {link['id'] for link in records}
    if matched & _bound_component_origins(params):
        raise ValueError('Remove the line endpoint constraint before breaking its component origin link.')
    edges, points = [], []
    params['links'] = [link for link in params['links'] if link['id'] not in matched]
    detached = params.setdefault('detached_links', [])
    for link in records:
        identifier, saved = link['id'], link['fallback']
        geometry = restore_sketch_geometry(saved, before.plane, identifier)
        if link['operation'] == 'project_surface' and not _can_freeze(
                saved, _named_curves(before.linked_edges), surface_projection=True,
                exact_surface_point=_allows_exact_surface_point(link)):
            raise ValueError('This surface projection has no supported exact cached model-space curve.')
        edges.extend((name, edge, geometry.spatial) for name, edge in geometry.edges)
        points.extend(geometry.points)
        detached.append({'id': identifier, 'geometry': saved})

    candidate = _checked_candidate(graph, sketch_id, matched, params)
    after = candidate.results[sketch_id]
    _prove_frozen_curves(before, after, before.plane, edges)
    if before.off_plane_edge_names != after.off_plane_edge_names:
        raise ValueError('Breaking this link would change which curves belong to the sketch plane.')
    # The independent BREP decoder preserves point order from each record.
    # Prove the exact number and position, including coincident points, rather
    # than accepting an unrelated existing point with the same coordinates.
    expected = (*before.detached_points, *points)
    if len(expected) != len(after.detached_points) or any(
            (point - restored).length > 1.e-8 for point, restored in zip(expected, after.detached_points)):
        raise ValueError('Could not preserve the last saved projection points.')
    _prove_frozen_profile_geometry(graph, candidate, sketch_id)
    return candidate


def break_lost_projection(graph, sketch_id, identifier):
    return break_lost_projections(graph, sketch_id, (identifier,))
