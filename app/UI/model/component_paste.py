"""Snapshot an occurrence's exact owned solids into an independent component."""

from collections import Counter

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.component_graph import component_occurrence_projection, descendant_components, new_component_parameters


_MAX_BODIES = 64
_MAX_ENCODED_BYTES = 4 * 1024 * 1024
_MAX_OFFSET = 1_000_000.


def source_component_bodies(graph, occurrence_id):
    """Resolve currently active members solely by unique canonical B-rep IDs."""
    records, _, ownership = component_occurrence_projection(graph)
    record = next((item for item in records.values() if item.occurrence.identity == occurrence_id), None)
    if (record is None or record.occurrence.owner_definition_id is not None
            or descendant_components(records, record.definition.identity)):
        raise ValueError('Choose an active independent root occurrence.')
    if graph.latest_solid is None:
        raise ValueError('This component contains no active solid bodies.')
    members = {identity for identity, owner in ownership.items() if owner == occurrence_id}
    solids = tuple(graph.latest_solid.solids())
    names = graph.body_names.get(graph.latest_solid_id, ())
    counts = Counter(names)
    if not members:
        raise ValueError('An empty component cannot be duplicated.')
    if len(members) > _MAX_BODIES:
        raise ValueError('Duplicate as New Component supports up to 64 solid bodies.')
    if len(names) != len(solids) or any(counts[identity] != 1 for identity in members):
        raise ValueError('An owned body is missing or ambiguous. Nothing was duplicated.')
    return record, tuple(body for body, identity in zip(solids, names, strict=True) if identity in members)


def suggested_offset(bodies):
    boxes = [body.bounding_box() for body in bodies]
    width = max(box.max.X for box in boxes) - min(box.min.X for box in boxes)
    desired = width + max(5., width * .1)
    return min(desired, _MAX_OFFSET)


def duplicate_as_new(graph, occurrence_id, name, offset):
    """Freeze owned copies once; replay never reads the source component."""
    from UI.model.feature_graph import Feature
    from UI.model.legacy_conversion import encode_body

    if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.strip().isprintable()):
        raise ValueError('Enter a component name of at most 80 printable characters.')
    vector = tuple(offset)
    if (len(vector) != 3 or any(type(value) not in (float, int) or not -_MAX_OFFSET <= value <= _MAX_OFFSET for value in vector)
            or not any(abs(value) > 1.e-8 for value in vector)):
        raise ValueError('Enter a finite, non-zero world XYZ offset.')
    record, source = source_component_bodies(graph, occurrence_id)
    copies = []
    for original in source:
        # build123d copy.copy shares TShape, intentionally useful for linked
        # occurrences but wrong for Paste New. Copy topology AND geometry.
        copier = BRepBuilderAPI_Copy(original.wrapped, True, False)
        if not copier.IsDone():
            raise ValueError('Could not create independent exact component geometry.')
        clone = cad.Solid(copier.Shape()).move(cad.Pos(*vector))
        if not clone.is_valid or clone.wrapped.IsPartner(original.wrapped):
            raise ValueError('Could not create independent exact component geometry.')
        copies.append(clone)
    exact = cad.Part(copies)
    if not exact.is_valid or len(exact.solids()) != len(copies):
        raise ValueError('Could not retain all copied solids.')
    payload = encode_body(exact)
    if len(payload) > _MAX_ENCODED_BYTES:
        raise ValueError('The copied exact geometry exceeds the 4 MiB snapshot limit.')

    # Reuse the exact append primitive, not an association with the source
    # occurrence. Only the aggregate input is a normal graph dependency.
    append = Feature.create('Paste New: exact bodies', 'frozen_body',
                            {'brep': payload, 'imported_project': True}, graph.latest_solid_id)
    create = Feature.create(f'New Component: {name.strip()}', 'component_create',
                            new_component_parameters(name.strip(), part_number=record.definition.part_number,
                                                     description=record.definition.description))
    copied_ids = [f'body:{append.id}:{index + 1}' for index in range(len(copies))]
    transfer = Feature.create('Paste New: ownership', 'component_assign',
                              {'body_ids': copied_ids, 'destination': create.id}, append.id)
    candidate = graph.inserting(len(graph.features), (append, create, transfer))
    if not all(step.id in candidate.results for step in (append, create, transfer)):
        raise ValueError('Could not install the independent component. Nothing was duplicated.')
    return candidate, create.id
