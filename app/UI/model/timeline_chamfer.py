"""Insert a native equal-distance chamfer on a safely auditable history trunk."""
from dataclasses import replace
from math import isfinite

from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer

from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS
from UI.model.chamfer_operations import chamfer_reference_faces
from UI.model.component_graph import ASSEMBLY_JOINT_KINDS
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies, geometry_references
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.timeline_fillet import _entity
from UI.model.timeline_move import _dependent_of


def _supported_dependant(graph, feature):
    args = feature.parameters
    if feature.kind == 'move':
        # Whole-solid rigid motion, including an explicit exact body ID
        # as authored by the native Move command. Geometric body descriptors,
        # point/face picks and copies have different meanings; reject them.
        if set(args) - {'translation', 'rotation', 'pivot', 'body_targets', 'copy'} or args.get('copy', False) is not False:
            return False
        if 'body_targets' not in args:
            return True
        names, targets = graph.body_names.get(feature.input_id, ()), args['body_targets']
        return (len(names) == 1 and isinstance(targets, list) and targets == [names[0]]
                and isinstance(targets[0], str))
    if feature.kind == 'datum_plane':
        return (set(args) == {'face'} and isinstance(args['face'], dict)
                and args['face'].get('kind') == 'face' and args['face'].get('feature_id') == feature.input_id)
    return False


def _surviving_reference(old_graph, new_graph, ref, inserted_id):
    original = _entity(old_graph, ref)
    shape = new_graph.results[inserted_id]
    names = new_graph.body_names[inserted_id]
    matches = [i for i, face in enumerate(shape.faces()) if face.wrapped.IsEqual(original.wrapped)]
    if len(matches) != 1:
        raise ValueError('The referenced face is not an unchanged oriented survivor of the chamfer.')
    fresh = make_reference(inserted_id, shape, 'face', matches[0], names, body_frame=ref.get('body_frame', False))
    if ref.get('version') == 3:
        if fresh.get('version') != 3 or fresh.get('body_id') != ref.get('body_id'):
            raise ValueError('The referenced face no longer has its original body identity.')
        # This switch is deliberate in existing Joint/Datum witness callers.
        fresh['track_survivors'] = ref.get('track_survivors') is True
    if resolve_reference(fresh, shape, inserted_id, body_names=names) != matches[0]:
        raise ValueError('The unchanged face could not be uniquely reattached.')
    return fresh


def insert_timeline_chamfer(graph, step, edge, distance):
    features = graph.features
    if type(step) is not int or not 0 < step < len(features):
        raise ValueError('Choose a marker between Timeline operations.')
    source_id = graph.solid_id_at(step)
    source = graph.results.get(source_id)
    if source is None or len(source.solids()) != 1:
        raise ValueError('Chamfer at Marker requires one historical solid body.')
    if type(distance) not in (int, float) or not 0. < distance <= 1.e6 or not isfinite(distance):
        raise ValueError('Enter a positive chamfer distance up to 1,000,000 mm.')
    edges = source.edges()
    if type(edge) is not int or not 0 <= edge < len(edges) or edge not in chamfer_reference_faces(source):
        raise ValueError('Choose one straight edge between two planar faces on the historical body.')
    later = features[step:]
    if any(entry.kind in (*COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS) for entry in later):
        raise ValueError('Cannot insert a chamfer before a component placement or assembly joint.')
    original_graph = {entry.id: entry for entry in features}
    for entry in later:
        if (_dependent_of(original_graph, entry.id, source_id) and not _supported_dependant(graph, entry)):
            raise ValueError(f'Cannot safely chamfer before “{entry.name}”: an unsupported dependent operation.')

    # The same native OCC contour as ordinary equal-distance Chamfer must
    # contain exactly the selected edge, not tangent-propagate to others.
    builder = BRepFilletAPI_MakeChamfer(source.solids()[0].wrapped)
    try:
        builder.Add(distance, edges[edge].wrapped)
        contour = builder.Contour(edges[edge].wrapped)
        if contour <= 0 or builder.NbEdges(contour) != 1:
            raise ValueError('Choose an isolated edge without tangent propagation.')
    except RuntimeError as exc:
        raise ValueError('Cannot prepare this historical chamfer edge.') from exc

    names = graph.body_names.get(source_id)
    ref = make_reference(source_id, source, 'edge', edge, names)
    if ref.get('version') == 3:
        ref['track_survivors'] = False
    feature = Feature.create('Chamfer', 'chamfer', {'edges': [ref], 'distance': distance}, source_id)
    prefix = FeatureGraph((*features[:step], feature), graph.parameters, previous=graph)
    result = prefix.results.get(feature.id)
    if result is None:
        raise ValueError(prefix.blocked.get(feature.id, 'Could not chamfer the historical solid.'))
    if len(result.solids()) != 1 or prefix.body_names.get(feature.id) != names or not result.volume < source.volume:
        raise ValueError('The chamfer did not retain the historical body or remove material.')

    rewritten = []
    for entry in later:
        if source_id not in feature_dependencies(entry):
            rewritten.append(entry)
            continue
        args = entry.parameters
        if entry.kind == 'datum_plane':
            try:
                args = {'face': _surviving_reference(graph, prefix, args['face'], feature.id)}
            except ValueError as exc:
                raise ValueError(f'Cannot preserve “{entry.name}”: {exc}') from exc
        rewritten.append(replace(entry, input_id=feature.id, parameters=args))

    candidate = FeatureGraph((*prefix.features, *rewritten), graph.parameters, previous=prefix)
    for entry in later:
        if (entry.id in graph.results) != (entry.id in candidate.results):
            raise ValueError(f'Chamfer would change availability of “{entry.name}”.')
        if candidate.link_issues.get(entry.id) != graph.link_issues.get(entry.id):
            raise ValueError(f'Chamfer would change a sketch link in “{entry.name}”.')
        if (old_names := graph.body_names.get(entry.id)) is not None and old_names != candidate.body_names.get(entry.id):
            raise ValueError(f'Chamfer would change body identities at “{entry.name}”.')
        for reference in geometry_references(entry.parameters):
            ref_id = reference['feature_id']
            if ref_id == source_id or graph.results.get(ref_id) is candidate.results.get(ref_id):
                continue
            try:
                if not _entity(graph, reference).wrapped.IsEqual(_entity(candidate, reference).wrapped):
                    raise ValueError('A later geometry reference has changed.')
            except ValueError as exc:
                raise ValueError(f'Cannot preserve “{entry.name}”: {exc}') from exc
    final_id = candidate.latest_solid_id
    if final_id != graph.latest_solid_id and graph.latest_solid_id != source_id:
        raise ValueError('Chamfer would replace the final solid result.')
    if not _dependent_of({entry.id: entry for entry in candidate.features}, final_id, feature.id):
        raise ValueError('A later independent solid replaces this result.')
    return candidate
