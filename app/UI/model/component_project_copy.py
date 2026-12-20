"""Write a native, independent solid-only copy of one component occurrence."""

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from UI.model.component_graph import DETACHED_KIND, component_occurrence_projection, root_component_solids
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.linked_occurrence import member_name
from UI.model.shared_project_folder import SharedProjectFolder, save_shared_snapshot
from UI.model.snapshot import save_snapshot


def component_project_graph(source, occurrence):
    record, members = root_component_solids(source, occurrence)
    if len(members) > 32:
        raise ValueError('A component project copy supports at most 32 solid bodies.')
    definition = record.definition
    args = {
        'name': definition.name,
        'part_number': definition.part_number,
        'description': definition.description,
        'definition': uuid4().hex,
        'occurrence': uuid4().hex,
        'offset': [0., 0., 0.],
        'angles': [0., 0., 0.],
    }
    feature = Feature.create('Independent Component Copy', DETACHED_KIND, args)
    solids = tuple(source.latest_solid.solids())
    args['members'] = [{'id': member_name(feature.id, identity), 'brep': encode_body(solids[index])}
                       for index, identity in members]
    graph = FeatureGraph([replace(feature, parameters=args)])
    if graph.latest_solid_id != feature.id or graph.blocked:
        raise ValueError(graph.blocked.get(feature.id, 'Could not build the independent component copy.'))
    _, _, ownership = component_occurrence_projection(graph)
    if tuple(ownership.values()) != (args['occurrence'],) * len(members):
        raise ValueError('Could not retain all component bodies in the copy.')
    for new_index, (old_index, _) in enumerate(members):
        material = source.body_material(old_index)
        if material is not None:
            graph = graph.edit_body_material([new_index], material)
    return graph


def write_component_project(path, source, occurrence, units, current=lambda: True):
    """The reviewed copy has new IDs and never replaces an existing path."""
    path = Path(path)
    folder = SharedProjectFolder.from_path(path.parent)
    if not current():
        raise ValueError('The selected component changed. Open Save Copy As again.')
    graph = component_project_graph(source, occurrence)

    def write(staged):
        save_snapshot(staged, graph.latest_solid, [], [], feature_graph=graph, units=units)

    return save_shared_snapshot(folder, path.name, write, current)
