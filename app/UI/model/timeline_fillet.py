"""Conservative one-edge Fillet insertion into the active history trunk."""
from dataclasses import replace
from math import isfinite

from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS
from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies, geometry_references
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.timeline_move import _dependent_of


_ENTITIES = {'face': 'faces', 'edge': 'edges', 'vertex': 'vertices'}
_BODY_DESCRIPTOR = {'center', 'size', 'volume', 'faces', 'edges'}


def fillet_at_boundary(graph, step, edge, radius):
    features = graph.features
    if type(step) is not int or not 0 < step < len(features):
        raise ValueError('Choose a rolled-back marker before the end of the Timeline.')
    if any(feature.kind in (*COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS) for feature in features[step:]):
        raise ValueError('Cannot insert a solid operation before a component placement or rigid joint.')
    source_id = graph.solid_id_at(step)
    source = graph.results.get(source_id)
    if source is None or len(source.solids()) != 1:
        raise ValueError('Fillet at Marker requires a single historical body.')
    if type(edge) is not int or not 0 <= edge < len(source.edges()):
        raise ValueError('Choose an edge on the historical body.')
    if not isfinite(radius) or radius <= 0:
        raise ValueError('Enter a positive fillet radius.')
    ref = make_reference(source_id, source, 'edge', edge, graph.body_names.get(source_id))
    fillet = Feature.create('Fillet', 'fillet', {'edges': [ref], 'radius': radius}, source_id)
    prefix = FeatureGraph((*features[:step], fillet), graph.parameters, previous=graph)
    return fillet, prefix


def _entity(graph, reference):
    source_id = reference['feature_id']
    shape = graph.results.get(source_id)
    if shape is None:
        raise ValueError('The referenced body is unavailable.')
    kind = reference['kind']
    index = resolve_reference(reference, shape, source_id, body_names=graph.body_names.get(source_id))
    return getattr(shape, _ENTITIES[kind])()[index]


def _rebase_exact(value, old_graph, new_graph, old_id, new_id):
    if isinstance(value, list):
        return [_rebase_exact(item, old_graph, new_graph, old_id, new_id) for item in value]
    if not isinstance(value, dict):
        return value
    if value.keys() == _BODY_DESCRIPTOR:
        raise ValueError('A body reference has no stable name.')
    kind = value.get('kind')
    if kind in _ENTITIES and value.get('feature_id') == old_id:
        entity = _entity(old_graph, value)
        shape = new_graph.results[new_id]
        matches = [i for i, current in enumerate(getattr(shape, _ENTITIES[kind])()) if current.is_same(entity)]
        if len(matches) != 1:
            raise ValueError('A referenced face, edge or vertex was modified by the fillet.')
        return make_reference(new_id, shape, kind, matches[0], new_graph.body_names.get(new_id),
                              body_frame=value.get('body_frame', False))
    output = {key: _rebase_exact(item, old_graph, new_graph, old_id, new_id) for key, item in value.items()}
    for key in ('feature_id', 'source_id', 'base_id'):
        if value.get(key) == old_id:
            output[key] = new_id
    return output


def insert_timeline_fillet(graph, step, edge, radius):
    fillet, prefix = fillet_at_boundary(graph, step, edge, radius)
    source_id = fillet.input_id
    if graph.body_names.get(source_id) != prefix.body_names.get(fillet.id):
        raise ValueError('Could not retain the historical body identity.')
    originals = graph.features[step:]
    rewritten = []
    for current in originals:
        if source_id not in feature_dependencies(current):
            rewritten.append(current)
            continue
        try:
            args = _rebase_exact(current.parameters, graph, prefix, source_id, fillet.id)
            new = replace(current, parameters=args, input_id=fillet.id if current.input_id == source_id else current.input_id)
            if source_id in feature_dependencies(new):
                raise ValueError('The operation uses a non-rebasable reference.')
            rewritten.append(new)
        except ValueError as exc:
            raise ValueError(f'Cannot preserve “{current.name}”: {exc}') from exc
    candidate = FeatureGraph((*prefix.features, *rewritten), graph.parameters, previous=prefix)
    for old in originals:
        if old.id in graph.results and old.id not in candidate.results:
            raise ValueError(f'Fillet would block “{old.name}”.')
        if candidate.link_issues.get(old.id) and candidate.link_issues.get(old.id) != graph.link_issues.get(old.id):
            raise ValueError(f'Fillet would break a sketch link in “{old.name}”.')
        # A later result may have changed even if its own inputs could be
        # rebound. Do not silently trust approximate matching on such results.
        for ref in geometry_references(old.parameters):
            identity = ref['feature_id']
            if identity == source_id or graph.results.get(identity) is candidate.results.get(identity):
                continue
            try:
                if not _entity(graph, ref).is_same(_entity(candidate, ref)):
                    raise ValueError('A later geometry reference has changed.')
            except ValueError as exc:
                raise ValueError(f'Cannot preserve “{old.name}”: {exc}') from exc
    final_id = candidate.latest_solid_id
    if final_id != graph.latest_solid_id and graph.latest_solid_id != source_id:
        raise ValueError('Fillet would replace the final solid result.')
    if not _dependent_of({item.id: item for item in candidate.features}, final_id, fillet.id):
        raise ValueError('A later independent solid replaces this result.')
    return candidate
