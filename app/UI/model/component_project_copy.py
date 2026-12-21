"""Write a native, independent copy of one component occurrence, including owned meshes."""

from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import build123d as cad

from UI.model.component_graph import (
    DETACHED_KIND, component_occurrence_projection, new_component_parameters, root_component_solids,
)
from UI.model.document_mesh import mesh_document
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.linked_occurrence import member_name
from UI.model.mesh_attachment import MeshAttachment
from UI.model.mesh_component_document import MeshComponentFrames, project_mesh
from UI.model.shared_project_folder import SharedProjectFolder, save_shared_snapshot
from UI.model.snapshot import save_snapshot


def component_copy_members(source, occurrence, meshes=()):
    # Root and sibling mesh bodies are never inferred from names, proximity,
    # visibility or shared component definitions.
    owned = tuple(mesh for mesh in meshes if mesh.attachment is not None and mesh.attachment.occurrence == occurrence)
    record, members = root_component_solids(source, occurrence, allow_empty=bool(owned))
    if len(members) > 32:
        raise ValueError('A component project copy supports at most 32 solid bodies.')
    return record, members, owned


def _copy_native_graph(source, definition, members):
    created = Feature.create('Independent Component Copy', 'component_create', new_component_parameters(
        definition.name, part_number=definition.part_number, description=definition.description))
    if not members:
        graph = FeatureGraph([created])
        if created.id not in graph.results or graph.blocked:
            raise ValueError('Could not build the independent component copy.')
        return graph
    solids = tuple(source.latest_solid.solids())
    part = cad.Part([solids[index] for index, _ in members])
    geometry = Feature.create('Copied Solid Bodies', 'frozen_body', {'brep': encode_body(part)})
    foundation = FeatureGraph([created, geometry])
    body_ids = tuple(foundation.body_names.get(geometry.id, ()))
    if len(body_ids) != len(members) or len(set(body_ids)) != len(body_ids):
        raise ValueError('Could not retain all component bodies in the copy.')
    assigned = Feature.create('Own Copied Solid Bodies', 'component_assign', {
        'body_ids': list(body_ids), 'destination': created.id,
    }, geometry.id)
    graph = foundation.inserting(len(foundation.features), [assigned])
    _, _, ownership = component_occurrence_projection(graph)
    if graph.blocked or any(ownership.get(identity) != created.parameters['occurrence_id'] for identity in body_ids):
        raise ValueError('Could not retain all component bodies in the copy.')
    return _copy_materials(source, members, graph)


def _copy_materials(source, members, graph):
    for new_index, (old_index, _) in enumerate(members):
        material = source.body_material(old_index)
        if material is not None:
            graph = graph.edit_body_material([new_index], material)
    return graph


def _copy_graph(source, record, members):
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
    return _copy_materials(source, members, graph)


def component_project_graph(source, occurrence):
    record, members, _ = component_copy_members(source, occurrence)
    return _copy_graph(source, record, members)


def component_project_content(source, occurrence, meshes):
    record, members, owned = component_copy_members(source, occurrence, mesh_document(meshes))
    if not owned:
        return _copy_graph(source, record, members), ()
    graph = _copy_native_graph(source, record.definition, members)
    records, _, _ = component_occurrence_projection(graph)
    destination, = records.values()
    new_id = destination.occurrence.identity
    target = MeshAttachment(new_id, MeshComponentFrames(graph).require(new_id))
    # Bake the reviewed world positions into the independent copy. Its new
    # origin follows the existing copied-solid origin, not the source graph.
    frames = MeshComponentFrames(source)
    transferred = tuple(replace(project_mesh(mesh, frames).world_edit_input(),
                                identity=uuid4().hex, attachment=target) for mesh in owned)
    return graph, mesh_document(transferred)


def write_component_project(path, source, occurrence, units, current=lambda: True, *, meshes=()):
    """The reviewed copy has new IDs and never replaces an existing path."""
    path = Path(path)
    folder = SharedProjectFolder.from_path(path.parent)
    if not current():
        raise ValueError('The selected component changed. Open Save Copy As again.')
    graph, copied = component_project_content(source, occurrence, meshes)

    def write(staged):
        save_snapshot(staged, graph.latest_solid, [], [], feature_graph=graph, units=units, meshes=copied)

    return save_shared_snapshot(folder, path.name, write, current)
