"""Planar projection of exact component occurrence origins before a sketch."""
from collections import Counter
from types import SimpleNamespace
from uuid import uuid4

from UI.model.component_graph import (DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, MAX_COMPONENT_NESTING,
                                      MESH_COMPONENT_POSE, component_occurrence_projection,
                                      valid_component_identity)
from UI.model.component_origin_frame import ComponentOriginFrames, _same_transform
from UI.model.component_placement import (
    COMPONENT_PLACEMENT_KINDS, _preceding_solid, placement_world_transform,
)


KIND = 'component_origin'
ORIGIN_WITNESS = 'occurrence_frame'
ORIGIN_WITNESS_ARCHIVE = 319
LINKED_ORIGIN_WITNESS = 'linked_occurrence_frame'
LINKED_ORIGIN_ARCHIVE = 561
NESTED_ORIGIN_WITNESS = 'nested_occurrence_frame'
NESTED_ORIGIN_ARCHIVE = 562
SHARED_ROOT_ORIGIN_WITNESS = 'original_occurrence_frame'
SHARED_ROOT_ORIGIN_ARCHIVE = 563
ORIGIN_FRAME_MODELS = (ORIGIN_WITNESS, LINKED_ORIGIN_WITNESS, NESTED_ORIGIN_WITNESS,
                       SHARED_ROOT_ORIGIN_WITNESS)
_WITNESS_FLAG = 'pose_model'
_LEGACY_SOURCE_KINDS = frozenset({'component_create'})
_SOURCE_KINDS = _LEGACY_SOURCE_KINDS | {EXTERNAL_KIND, DETACHED_KIND}


def validate_origin_parent_chain(path, source, occurrence):
    if (not isinstance(path, list) or not 1 <= len(path) <= MAX_COMPONENT_NESTING
            or any(not isinstance(pair, list) or len(pair) != 2
                   or not isinstance(pair[0], str) or not 1 <= len(pair[0]) <= 128
                   or not valid_component_identity(pair[1]) for pair in path)):
        raise ValueError('Invalid parent chain in component origin projection.')
    if (len({source, *(pair[0] for pair in path)}) != len(path) + 1
            or len({occurrence, *(pair[1] for pair in path)}) != len(path) + 1):
        raise ValueError('Invalid parent chain in component origin projection.')
    return tuple(tuple(pair) for pair in path)


def origin_dependency_ids(link):
    ids = {key for field in ('source_id', 'pose_source') if isinstance(key := link.get(field), str)}
    if link.get(_WITNESS_FLAG) == NESTED_ORIGIN_WITNESS:
        path = link.get('parent_path')
        if isinstance(path, list):
            ids.update(pair[0] for pair in path if isinstance(pair, list) and len(pair) == 2
                       and isinstance(pair[0], str))
    return ids


def validate_origin_link(link):
    source, pose = link['source_id'], link.get('pose_source')
    occurrence = link.get('occurrence')
    mode = link.get(_WITNESS_FLAG)
    nested = mode == NESTED_ORIGIN_WITNESS
    if (link['operation'] != 'project' or not valid_component_identity(occurrence)
            or not isinstance(pose, str) or not 1 <= len(pose) <= 128
            or (_WITNESS_FLAG in link and mode not in ORIGIN_FRAME_MODELS)
            or (pose == source and mode not in ORIGIN_FRAME_MODELS)
            or set(link) - {'id', 'source_id', 'kind', 'operation', 'occurrence', 'pose_source',
                            'fallback', _WITNESS_FLAG, *({'parent_path'} if nested else ())}):
        raise ValueError('Invalid component origin projection.')
    if nested:
        validate_origin_parent_chain(link.get('parent_path'), source, occurrence)


def _records(features, results, kinds, *, with_children=False, shared_roots=False):
    creations, _, _ = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    allowed = {item.id for item in features if item.kind in kinds}
    linked = {item.id for item in features if item.kind == LINKED_KIND}
    native = {item.id for item in features if item.kind in _LEGACY_SOURCE_KINDS}
    counts = Counter(record.definition.identity for record in creations.values())
    return {key: record for key, record in creations.items()
            if key in allowed and (with_children or record.occurrence.owner_definition_id is None)
            and (key in linked or counts[record.definition.identity] == 1
                 or shared_roots and key in native and record.occurrence.owner_definition_id is None)}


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
    counts = Counter(record.definition.identity for record in frames.records.values())
    native = {item.id for item in features if item.kind in _LEGACY_SOURCE_KINDS}
    linked = {item.id for item in features if item.kind == LINKED_KIND}
    for key, record in _records(features, graph.results, _SOURCE_KINDS | {LINKED_KIND},
                                with_children=True, shared_roots=True).items():
        occurrence = record.occurrence.identity
        if occurrence == active_occurrence:
            continue
        try:
            if record.occurrence.owner_definition_id is not None:
                nested = frames.nested_frame_with_witness(key)
                if nested is not None:
                    base = (nested.label, occurrence, nested.witness, tuple(nested.location.position))
                    result[key] = (*base, NESTED_ORIGIN_WITNESS, nested.parents) if detailed else base
                continue
            exact = (frames.linked_frame_with_witness(occurrence) if key in linked
                     else frames.frame_with_witness(occurrence))
        except (ValueError, RuntimeError):
            continue
        if exact is None:
            continue
        witness, pose = exact
        shared = key in native and counts[record.definition.identity] > 1
        legacy = _legacy_pose(features, graph.results, aggregate, occurrence) if key in native and not shared else None
        matches_legacy = (legacy is not None and legacy[0] == witness and _same_transform(
            legacy[1].wrapped.Transformation(), pose.wrapped.Transformation()))
        base = (record.definition.name, occurrence, witness, tuple(pose.position))
        if key in linked:
            mode = LINKED_ORIGIN_WITNESS
        elif shared:
            mode = SHARED_ROOT_ORIGIN_WITNESS
        else:
            mode = None if matches_legacy else ORIGIN_WITNESS
        result[key] = (*base, mode) if detailed else base
    return result


def make_origin_link(source, occurrence, pose, *, pose_model=None, parent_path=None):
    link = {'id': uuid4().hex, 'kind': KIND, 'operation': 'project',
            'source_id': source, 'occurrence': occurrence, 'pose_source': pose}
    if pose_model is not None:
        link[_WITNESS_FLAG] = pose_model
    if parent_path is not None:
        link['parent_path'] = [list(pair) for pair in parent_path]
    validate_origin_link(link)
    return link


def project_origin_point(plane, world):
    local = plane.to_local_coords(world)
    return plane.from_local_coords((local.X, local.Y, 0.))


def rebuild_origin_link(link, features, results, plane, *, body_names=None, target_occurrence=None):
    from UI.model.sketch_links import LinkedSketchGeometry

    validate_origin_link(link)
    mode = link.get(_WITNESS_FLAG)
    witnessed = mode in ORIGIN_FRAME_MODELS
    linked = mode == LINKED_ORIGIN_WITNESS
    nested = mode == NESTED_ORIGIN_WITNESS
    shared = mode == SHARED_ROOT_ORIGIN_WITNESS
    sources = {LINKED_KIND} if linked else _LEGACY_SOURCE_KINDS if nested or shared or not witnessed else _SOURCE_KINDS
    component = _records(features, results, sources, with_children=nested, shared_roots=shared).get(link['source_id'])
    occurrence = link['occurrence']
    if (component is None or component.occurrence.identity != occurrence
            or nested != (component.occurrence.owner_definition_id is not None)
            or (witnessed and occurrence == target_occurrence)):
        raise ValueError('The selected component occurrence was removed, shared, or replaced.')
    pose_source = link['pose_source']
    if witnessed:
        frames = _prefix_frames(features, results, body_names)
        if nested:
            source = link['source_id']
            stored = validate_origin_parent_chain(link['parent_path'], source, occurrence)
            found = frames.nested_frame_with_witness(source)
            if found is None or found.parents != stored:
                raise ValueError('The selected component origin has a different parent chain.')
            exact = found.witness, found.location
        else:
            exact = frames.linked_frame_with_witness(occurrence) if linked else frames.frame_with_witness(occurrence)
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
    return LinkedSketchGeometry((), (project_origin_point(plane, frame.position),))
