"""Reproject point-only native occurrence links while keeping the owned sketch."""
from math import dist

from UI.model.component_sketch_scope import read_sketch_scope
from UI.model.feature_graph import feature_dependencies
from UI.model.sketch_component_origin import (
    KIND, MAX_ORIGIN_BATCH, cached_origin_point, origin_dependency_ids, rebuild_origin_link, validate_origin_link,
)

_REPROJECT_ERROR = 'Only live component-origin points in a sketch without downstream operations can be reprojected here.'
_TOLERANCE = 2.e-7


def _point_links(graph, step):
    scope = read_sketch_scope(step.parameters)
    if (scope is None or graph.link_issues.get(step.id) or step.parameters.get('detached_links')
            or any(step.id in feature_dependencies(item) for item in graph.features)):
        raise ValueError(_REPROJECT_ERROR)
    links = step.parameters.get('links')
    if not isinstance(links, list) or not 1 <= len(links) <= MAX_ORIGIN_BATCH:
        raise ValueError(_REPROJECT_ERROR)
    earlier = set()
    for item in graph.features:
        if item.id == step.id:
            break
        earlier.add(item.id)
    identifiers = set()
    for link in links:
        if (not isinstance(link, dict) or link.get('kind') != KIND or link.get('operation') != 'project'
                or not isinstance(link.get('id'), str) or not link['id'] or link['id'] in identifiers
                or link.get('occurrence') == scope[1]
                or not origin_dependency_ids(link) <= earlier):
            raise ValueError(_REPROJECT_ERROR)
        source = graph.feature_step(link.get('source_id'))
        if source is None or source.kind != 'component_create' or source.id not in graph.results:
            raise ValueError(_REPROJECT_ERROR)
        validate_origin_link(link)
        identifiers.add(link['id'])
    return scope, links


def can_reproject_component_origins(graph, sketch_id):
    step = graph.feature_step(sketch_id)
    if step is None or step.kind != 'planar_sketch':
        return False
    try:
        _point_links(graph, step)
    except (ValueError, KeyError):
        return False
    return True


def confirm_live_component_points(graph, step):
    """Independently resolve each occurrence plus pose witness, never its fallback."""
    scope, links = _point_links(graph, step)
    sketch = graph.results[step.id]
    definition = graph.before(step.id)
    snap_points = dict(sketch.origin_snap_points)
    if (sketch.linked_edges or len(sketch.linked_points) != len(links)
            or len(snap_points) != len(links) or len(sketch.origin_snap_points) != len(links)):
        raise ValueError(_REPROJECT_ERROR)
    for link, linked in zip(links, sketch.linked_points, strict=True):
        selector = {key: value for key, value in link.items() if key != 'fallback'}
        exact = rebuild_origin_link(selector, definition.features, definition.results, sketch.plane,
                                    body_names=definition.body_names, target_occurrence=scope[1])
        saved = cached_origin_point(link, sketch.plane)
        stored = snap_points.get(link['id'])
        if stored is None or any(dist(tuple(exact.points[0]), tuple(candidate)) > _TOLERANCE
                                 for candidate in (saved.points[0], linked, stored)):
            raise ValueError(_REPROJECT_ERROR)


def review_component_origin_redefinition(before, after, sketch_id, transform):
    """Prove authored profile geometry and constraints, aside from reviewed guides."""
    from UI.model.sketch_plane_reprojection import review_live_reprojection, review_projected_origin_guides
    from UI.model.sketch_redefine_plane import (
        _fixed_spatial_curves, _same_curves, _same_local_sketch, _same_moved_geometry,
    )

    previous, revised = before.feature_step(sketch_id), after.feature_step(sketch_id)
    confirm_live_component_points(before, previous)
    confirm_live_component_points(after, revised)
    if ({key: value for key, value in previous.parameters.items() if key != 'links'}
            != {key: value for key, value in revised.parameters.items() if key != 'links'}):
        raise ValueError(_REPROJECT_ERROR)
    old, new = before.results[sketch_id], after.results[sketch_id]
    moved_points, guides = review_projected_origin_guides(old, new, previous.parameters)
    if not _same_local_sketch(old, new, transform, _fixed_spatial_curves(previous.parameters, old),
                              reprojecting=True, moved_points=moved_points, moved_guides=guides):
        raise ValueError('Reprojecting would change native sketch geometry, constraints, or profile identities.')
    review = review_live_reprojection(old, new, previous, revised, transform, _same_curves, _same_moved_geometry)
    return review, guides
