"""Insert a rigid translation into parametric history without dropping later steps."""
from dataclasses import replace
from math import isfinite

import build123d as cad

from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS
from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
from UI.model.body_lineage import body_names_for_feature
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies, geometry_references, resolve_parameters
from UI.model.geometry_references import resolve_reference
from UI.model.transforms import move_copy


_BODY_DESCRIPTOR = {'center', 'size', 'volume', 'faces', 'edges'}
_ENTITIES = {'face': 'faces', 'edge': 'edges', 'vertex': 'vertices'}


def _rebase(value, old_id, new_id, translation, moved_body):
    if isinstance(value, list):
        return [_rebase(item, old_id, new_id, translation, moved_body) for item in value]
    if not isinstance(value, dict):
        return value
    updated = {key: _rebase(item, old_id, new_id, translation, moved_body) for key, item in value.items()}
    for key in ('feature_id', 'source_id', 'base_id'):
        if value.get(key) == old_id:
            updated[key] = new_id
    if moved_body and value.keys() == _BODY_DESCRIPTOR:
        updated['center'] = [coordinate + delta for coordinate, delta in zip(value['center'], translation)]
    return updated


def _dependent_of(features, start, target):
    pending, visited = [start], set()
    while pending:
        identity = pending.pop()
        if identity == target:
            return True
        if identity not in visited and identity in features:
            visited.add(identity)
            pending.extend(feature_dependencies(features[identity]))
    return False


def insert_timeline_move(graph, step, translation):
    """Build a candidate; keep IDs, reject changed/broken references and never mutate graph."""
    features = graph.features
    if type(step) is not int or not 0 < step < len(features):
        raise ValueError('Choose a rolled-back marker before the end of the Timeline.')
    if any(feature.kind in (*COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS) for feature in features[step:]):
        raise ValueError('Cannot insert a solid operation before a component placement or rigid joint.')
    translation = tuple(float(value) for value in translation)
    if len(translation) != 3 or not all(isfinite(value) for value in translation):
        raise ValueError('Enter three finite offsets.')
    if not any(abs(value) > 1e-8 for value in translation):
        raise ValueError('Enter a non-zero move distance.')
    source_id = graph.solid_id_at(step)
    source = graph.results.get(source_id)
    if source is None:
        raise ValueError('There is no solid body at this history marker.')

    move = Feature.create('Move', 'move', {'translation': list(translation)}, source_id)
    moved = move_copy(source, translation)
    old_names = graph.body_names.get(source_id)
    new_names = body_names_for_feature(move, moved, graph.results, graph.body_names, resolve_parameters(graph.parameters))
    if old_names != new_names:
        raise ValueError('The moved bodies cannot be matched reliably to their previous identities.')

    shift = cad.Vector(*translation)
    rewritten = []
    for current in features[step:]:
        if source_id not in feature_dependencies(current):
            rewritten.append(current)
            continue
        moved_body = current.input_id == source_id or current.parameters.get('base_id') == source_id
        parameters = _rebase(current.parameters, source_id, move.id, translation, moved_body)
        revised = replace(current, parameters=parameters, input_id=move.id if current.input_id == source_id else current.input_id)
        if source_id in feature_dependencies(revised):
            raise ValueError(f'Cannot safely move before “{current.name}”: it uses a non-rebasable reference.')
        try:
            old_refs = [ref for ref in geometry_references(current.parameters) if ref['feature_id'] == source_id]
            new_refs = [ref for ref in geometry_references(parameters) if ref['feature_id'] == move.id]
            for old, new in zip(old_refs, new_refs, strict=True):
                method = _ENTITIES[old['kind']]
                before = resolve_reference(old, source, source_id, body_names=old_names)
                after = resolve_reference(new, moved, move.id, body_names=new_names)
                old_item = getattr(source, method)()[before]
                new_item = getattr(moved, method)()[after]
                # OCC can copy TShapes while applying a rigid location. Check the
                # independently resolved element in world coordinates, not its pointer.
                if (old_item.geom_type != new_item.geom_type
                        or (new_item.center() - old_item.center() - shift).length > 1.e-6):
                    raise ValueError('The original element did not survive the move uniquely.')
        except ValueError as exc:
            raise ValueError(f'Cannot preserve a reference in “{current.name}”: {exc}') from exc
        rewritten.append(revised)

    candidate = FeatureGraph((*features[:step], move, *rewritten), graph.parameters, previous=graph)
    for existing in features[step:]:
        if existing.id in graph.results and existing.id not in candidate.results:
            raise ValueError(f'Move would block “{existing.name}”.')
        if candidate.link_issues.get(existing.id) and candidate.link_issues.get(existing.id) != graph.link_issues.get(existing.id):
            raise ValueError(f'Move would break a sketch link in “{existing.name}”.')
    final_id = candidate.latest_solid_id
    if final_id != graph.latest_solid_id and graph.latest_solid_id != source_id:
        raise ValueError('Move would replace the final solid result.')
    if not _dependent_of({item.id: item for item in candidate.features}, final_id, move.id):
        raise ValueError('A later independent solid replaces this result. Move at or after that operation instead.')
    return candidate
