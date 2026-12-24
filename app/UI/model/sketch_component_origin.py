"""Planar projection of exact component occurrence origins before a sketch."""
from collections import Counter
from math import dist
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
ORIGIN_PLACEMENT_REVIEW = 'review_placement_changes'
ORIGIN_PLACEMENT_REVIEW_ARCHIVE = 584
ORIGIN_FRAME_MODELS = (ORIGIN_WITNESS, LINKED_ORIGIN_WITNESS, NESTED_ORIGIN_WITNESS,
                       SHARED_ROOT_ORIGIN_WITNESS)
_WITNESS_FLAG = 'pose_model'
_LEGACY_SOURCE_KINDS = frozenset({'component_create'})
_SOURCE_KINDS = _LEGACY_SOURCE_KINDS | {EXTERNAL_KIND, DETACHED_KIND}
MAX_ORIGIN_BATCH = 16


class OriginPlacementReview(ValueError):
    """The same occurrence has a new witness; a certified old point is available."""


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
            or (ORIGIN_PLACEMENT_REVIEW in link and link[ORIGIN_PLACEMENT_REVIEW] is not True)
            or (pose == source and mode not in ORIGIN_FRAME_MODELS)
            or set(link) - {'id', 'source_id', 'kind', 'operation', 'occurrence', 'pose_source',
                            'fallback', _WITNESS_FLAG, ORIGIN_PLACEMENT_REVIEW, *({'parent_path'} if nested else ())}):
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


def make_origin_link(source, occurrence, pose, *, pose_model=None, parent_path=None, review_placement=False):
    link = {'id': uuid4().hex, 'kind': KIND, 'operation': 'project',
            'source_id': source, 'occurrence': occurrence, 'pose_source': pose}
    if pose_model is not None:
        link[_WITNESS_FLAG] = pose_model
    if parent_path is not None:
        link['parent_path'] = [list(pair) for pair in parent_path]
    if review_placement:
        link[ORIGIN_PLACEMENT_REVIEW] = True
    validate_origin_link(link)
    return link


def project_origin_point(plane, world):
    local = plane.to_local_coords(world)
    return plane.from_local_coords((local.X, local.Y, 0.))


def detached_origin_geometry(plane, world, existing):
    """Keep the exact projected XY, with no occurrence or placement reference."""
    local = plane.to_local_coords(world)
    point = [float(local.X), float(local.Y)]
    for item in existing:
        geometry = item['geometry']
        if (geometry.get('space', 'sketch') == 'sketch'
                and not geometry.get('edges')
                and any(dist(old, point) <= 1.e-8 for old in geometry.get('points', ()))):
            raise ValueError('An independent point already exists at this projected origin.')
    return {'id': uuid4().hex, 'geometry': {'edges': [], 'points': [point]}}


def project_reviewed_origins(graph, sketch_id, active_occurrence, reviewed, *, keep_link=True, review_placement=False):
    """Build and validate the whole selection before the editor installs it."""
    from UI.model.feature_graph import FeatureGraph

    reviewed = tuple(reviewed)
    if not 1 <= len(reviewed) <= MAX_ORIGIN_BATCH:
        raise ValueError('Select one to sixteen component origins.')
    keys = [source for source, _occurrence, _pose in reviewed]
    if len(set(keys)) != len(keys):
        raise ValueError('Select each component origin only once.')
    choices = origin_choices(graph, sketch_id, active_occurrence, detailed=True)
    for source, occurrence, pose in reviewed:
        if source not in choices or choices[source][1:3] != (occurrence, pose):
            raise ValueError('The selected component origin has changed.')

    params = dict(graph.feature_step(sketch_id).parameters)
    if keep_link:
        links = list(params.get('links', []))
        existing = {link['occurrence'] for link in links if link['kind'] == KIND}
        for source, occurrence, pose in reviewed:
            if occurrence in existing:
                raise ValueError('That component origin is already projected in this sketch.')
            choice = choices[source]
            links.append(make_origin_link(source, occurrence, pose, pose_model=choice[4],
                                          parent_path=choice[5] if len(choice) > 5 else None,
                                          review_placement=review_placement))
            existing.add(occurrence)
        params['links'] = links
    else:
        fixed = list(params.get('detached_links', []))
        plane = graph.results[sketch_id].plane
        for source in keys:
            fixed.append(detached_origin_geometry(plane, choices[source][3], fixed))
        params['detached_links'] = fixed

    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    if (sketch_id not in candidate.results or candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('The selected origin would leave an unresolved sketch dependency.')
    return candidate


def cached_origin_point(link, plane):
    from UI.model.sketch_links import restore_sketch_geometry

    cache = link.get('fallback')
    if (not isinstance(cache, dict) or set(cache) != {'edges', 'points'} or cache['edges'] != []
            or not isinstance(cache['points'], list) or len(cache['points']) != 1):
        raise ValueError('The previous component origin must be one certified planar point.')
    return restore_sketch_geometry(cache, plane, link['id'])


def origin_placement_review_option(graph, sketch_id, active_occurrence, identifier):
    """Return only the current frame of the already referenced occurrence."""
    if graph is None or identifier not in graph.link_issues.get(sketch_id, {}) or sketch_id not in graph.results:
        return None
    step = graph.feature_step(sketch_id)
    if step is None or step.kind != 'planar_sketch':
        return None
    link = next((item for item in step.parameters.get('links', [])
                 if item['id'] == identifier and item['kind'] == KIND and item.get(ORIGIN_PLACEMENT_REVIEW)), None)
    if link is None:
        return None
    source = link['source_id']
    choice = origin_choices(graph, sketch_id, active_occurrence, detailed=True).get(source)
    if (choice is None or choice[1] != link['occurrence'] or choice[2] == link['pose_source']
            or choice[4] != link.get(_WITNESS_FLAG)
            or (len(choice) > 5 and tuple(map(tuple, link.get('parent_path', ()))) != tuple(choice[5]))):
        return None
    return source, choice


def accept_origin_placement_review(graph, sketch_id, active_occurrence, identifier, expected):
    return accept_origin_placement_reviews(graph, sketch_id, active_occurrence, ((identifier, expected),))


def origin_placement_review_options(graph, sketch_id, active_occurrence, identifiers):
    from UI.model.sketch_lost_projections import MAX_RELINK_BATCH

    identifiers = tuple(identifiers)
    if not 1 <= len(identifiers) <= MAX_RELINK_BATCH or len(set(identifiers)) != len(identifiers):
        raise ValueError('Select one to twelve distinct component origin projections.')
    result = []
    for identifier in identifiers:
        option = origin_placement_review_option(graph, sketch_id, active_occurrence, identifier)
        if option is None:
            raise ValueError('The selected component origin has changed.')
        result.append((identifier, option))
    return tuple(result)


def accept_origin_placement_reviews(graph, sketch_id, active_occurrence, expected):
    from UI.model.sketch_lost_projections import _checked_candidate, _current_lost_projections

    expected = tuple(expected)
    identifiers = tuple(identifier for identifier, _ in expected)
    current = origin_placement_review_options(graph, sketch_id, active_occurrence, identifiers)
    if current != expected:
        raise ValueError('The selected component origin has changed.')
    rows, params = _current_lost_projections(graph, sketch_id, identifiers)
    poses = {identifier: choice[2] for identifier, (_, choice) in current}
    for row, index in rows:
        params['links'][index]['pose_source'] = poses[row.identifier]
    return _checked_candidate(graph, sketch_id, identifiers, params)


def _validate_previous_origin(link, features, results, plane, body_names, target_occurrence):
    pose = link['pose_source']
    end = next((i + 1 for i, step in enumerate(features) if step.id == pose), None)
    if end is None or pose not in results:
        raise ValueError('The referenced component placement is no longer available.')
    original = {key: value for key, value in link.items() if key not in ('fallback', ORIGIN_PLACEMENT_REVIEW)}
    checked = rebuild_origin_link(original, features[:end], results, plane,
                                  body_names=body_names, target_occurrence=target_occurrence)
    kept = cached_origin_point(link, plane)
    if dist(tuple(kept.points[0]), tuple(checked.points[0])) > 1e-7:
        raise ValueError('The saved component origin does not match the previous placement.')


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
        if link.get(ORIGIN_PLACEMENT_REVIEW) and 'fallback' in link:
            _validate_previous_origin(link, features, results, plane, body_names, target_occurrence)
            raise OriginPlacementReview('The component placement changed. Review its projected origin.')
        raise ValueError('The component placement changed. Select its origin again.')
    return LinkedSketchGeometry((), (project_origin_point(plane, frame.position),))
