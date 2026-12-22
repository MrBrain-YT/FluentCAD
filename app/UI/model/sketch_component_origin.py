"""Planar projection of exact component occurrence origins before a sketch."""
from collections import Counter
from types import SimpleNamespace
from uuid import uuid4

from UI.model.component_graph import (DETACHED_KIND, EXTERNAL_KIND, MESH_COMPONENT_POSE,
                                      component_occurrence_projection, valid_component_identity)
from UI.model.component_origin_frame import ComponentOriginFrames, _same_transform
from UI.model.component_placement import (
    COMPONENT_PLACEMENT_KINDS, _preceding_solid, placement_world_transform,
)


KIND = 'component_origin'
ORIGIN_WITNESS = 'occurrence_frame'
ORIGIN_WITNESS_ARCHIVE = 319
_WITNESS_FLAG = 'pose_model'
_LEGACY_SOURCE_KINDS = frozenset({'component_create'})
_SOURCE_KINDS = _LEGACY_SOURCE_KINDS | {EXTERNAL_KIND, DETACHED_KIND}


def validate_origin_link(link):
    source, pose = link['source_id'], link.get('pose_source')
    if (link['operation'] != 'project' or not valid_component_identity(link.get('occurrence'))
            or not isinstance(pose, str) or not 1 <= len(pose) <= 128
            or (_WITNESS_FLAG in link and link[_WITNESS_FLAG] != ORIGIN_WITNESS)
            or (pose == source and link.get(_WITNESS_FLAG) != ORIGIN_WITNESS)
            or set(link) - {'id', 'source_id', 'kind', 'operation', 'occurrence', 'pose_source',
                            'fallback', _WITNESS_FLAG}):
        raise ValueError('Invalid component origin projection.')


def _records(features, results, kinds):
    creations, _, _ = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    allowed = {item.id for item in features if item.kind in kinds}
    counts = Counter(record.definition.identity for record in creations.values())
    return {key: record for key, record in creations.items()
            if key in allowed and record.occurrence.owner_definition_id is None
            and counts[record.definition.identity] == 1}


def _prefix_frames(features, results, body_names):
    from UI.model.feature_graph import FeatureGraph

    graph = SimpleNamespace(features=features, results=results, body_names=body_names,
                            solid_id_at=lambda step: FeatureGraph._solid_id(features, results, step))
    return ComponentOriginFrames(graph)


def _legacy_pose(features, results, aggregate, occurrence):
    try:
        witness, frame = placement_world_transform(features, results, aggregate, occurrence)
    except ValueError:
        return None
    return (witness, frame) if witness is not None else None


def origin_choices(graph, sketch_id, active_occurrence, *, detailed=False):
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
    frames = _prefix_frames(features, graph.results, graph.body_names)
    native = {item.id for item in features if item.kind in _LEGACY_SOURCE_KINDS}
    for key, record in _records(features, graph.results, _SOURCE_KINDS).items():
        occurrence = record.occurrence.identity
        if occurrence == active_occurrence:
            continue
        try:
            exact = frames.frame_with_witness(occurrence)
        except (ValueError, RuntimeError):
            continue
        if exact is None:
            continue
        witness, pose = exact
        if witness == key and key in native:
            continue  # An untouched local component would project the root zero.
        legacy = _legacy_pose(features, graph.results, aggregate, occurrence) if key in native else None
        matches_legacy = (legacy is not None and legacy[0] == witness and _same_transform(
            legacy[1].wrapped.Transformation(), pose.wrapped.Transformation()))
        base = (record.definition.name, occurrence, witness, tuple(pose.position))
        result[key] = (*base, None if matches_legacy else ORIGIN_WITNESS) if detailed else base
    return result


def make_origin_link(source, occurrence, pose, *, pose_model=None):
    link = {'id': uuid4().hex, 'kind': KIND, 'operation': 'project',
            'source_id': source, 'occurrence': occurrence, 'pose_source': pose}
    if pose_model is not None:
        link[_WITNESS_FLAG] = pose_model
    validate_origin_link(link)
    return link


def rebuild_origin_link(link, features, results, plane, *, body_names=None, target_occurrence=None):
    from UI.model.sketch_links import LinkedSketchGeometry

    validate_origin_link(link)
    witnessed = link.get(_WITNESS_FLAG) == ORIGIN_WITNESS
    sources = _SOURCE_KINDS if witnessed else _LEGACY_SOURCE_KINDS
    component = _records(features, results, sources).get(link['source_id'])
    occurrence = link['occurrence']
    if (component is None or component.occurrence.identity != occurrence
            or (witnessed and occurrence == target_occurrence)):
        raise ValueError('The selected component occurrence was removed, shared, or replaced.')
    pose_source = link['pose_source']
    if witnessed:
        exact = _prefix_frames(features, results, body_names).frame_with_witness(occurrence)
        if exact is None:
            raise ValueError('The referenced component placement is no longer available.')
        latest, frame = exact
    else:
        if not any(item.id == pose_source and item.kind in (*COMPONENT_PLACEMENT_KINDS, MESH_COMPONENT_POSE)
                   for item in features):
            raise ValueError('The referenced component placement is no longer available.')
        aggregate = _preceding_solid(features, results)
        latest, frame = placement_world_transform(features, results, aggregate, occurrence)
    if latest != pose_source:
        raise ValueError('The component placement changed. Select its origin again.')
    local = plane.to_local_coords(frame.position)
    point = plane.from_local_coords((local.X, local.Y, 0.))
    return LinkedSketchGeometry((), (point,))
