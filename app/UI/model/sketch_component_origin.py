"""Planar projection of a placed independent root component's authored origin."""
from types import SimpleNamespace
from uuid import uuid4

from UI.model.component_graph import component_occurrence_projection, valid_component_identity
from UI.model.component_placement import (
    COMPONENT_PLACEMENT_KINDS, _preceding_solid, placement_world_transform,
)


KIND = 'component_origin'


def validate_origin_link(link):
    source, pose = link['source_id'], link.get('pose_source')
    if (link['operation'] != 'project' or not valid_component_identity(link.get('occurrence'))
            or not isinstance(pose, str) or not 1 <= len(pose) <= 128 or pose == source
            or set(link) - {'id', 'source_id', 'kind', 'operation', 'occurrence', 'pose_source', 'fallback'}):
        raise ValueError('Invalid component origin projection.')


def _records(features, results):
    creations, _, _ = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    local = {item.id for item in features if item.kind == 'component_create'}
    return {key: record for key, record in creations.items()
            if key in local and record.occurrence.owner_definition_id is None
            and sum(other.definition.identity == record.definition.identity
                    for other in creations.values()) == 1}


def origin_choices(graph, sketch_id, active_occurrence):
    if graph is None:
        return {}
    features = graph.features
    if sketch_id is not None:
        end = next((i for i, step in enumerate(features) if step.id == sketch_id), None)
        if end is None:
            return {}
        features = features[:end]
    result = {}
    aggregate = _preceding_solid(features, graph.results)
    if aggregate is None:
        return result
    for key, record in _records(features, graph.results).items():
        occurrence = record.occurrence.identity
        if occurrence == active_occurrence:
            continue
        try:
            placement, frame = placement_world_transform(features, graph.results, aggregate, occurrence)
        except ValueError:
            continue
        if placement is not None:
            result[key] = (record.definition.name, occurrence, placement, tuple(frame.position))
    return result


def make_origin_link(source, occurrence, pose):
    link = {'id': uuid4().hex, 'kind': KIND, 'operation': 'project',
            'source_id': source, 'occurrence': occurrence, 'pose_source': pose}
    validate_origin_link(link)
    return link


def rebuild_origin_link(link, features, results, plane):
    from UI.model.sketch_links import LinkedSketchGeometry

    validate_origin_link(link)
    component = _records(features, results).get(link['source_id'])
    if component is None or component.occurrence.identity != link['occurrence']:
        raise ValueError('The selected component occurrence was removed, shared, or replaced.')
    pose_source = link['pose_source']
    if not any(item.id == pose_source and item.kind in COMPONENT_PLACEMENT_KINDS for item in features):
        raise ValueError('The referenced component placement is no longer available.')
    aggregate = _preceding_solid(features, results)
    latest, frame = placement_world_transform(features, results, aggregate, link['occurrence'])
    if latest != pose_source:
        raise ValueError('The component placement changed. Select its origin again.')
    local = plane.to_local_coords(frame.position)
    point = plane.from_local_coords((local.X, local.Y, 0.))
    return LinkedSketchGeometry((), (point,))
