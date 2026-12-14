"""Read-only local parts list for the current root assembly."""

from collections import Counter, defaultdict
from dataclasses import dataclass

from UI.model.component_graph import component_projection


@dataclass(frozen=True)
class PartRow:
    name: str
    definition_id: str
    quantity: int
    solid_bodies: int
    unresolved: int
    part_number: str = ''
    description: str = ''


@dataclass(frozen=True)
class PartsList:
    rows: tuple[PartRow, ...]
    root_bodies: int
    unidentified_bodies: int


def assembly_parts_list(graph, legacy_shape=None):
    """Count active occurrence IDs, never names, history rows or solid copies."""
    if graph is None:
        return PartsList((), len(legacy_shape.solids()) if legacy_shape is not None else 0, 0)
    records, owners = component_projection(graph)
    active = defaultdict(dict)
    for record in records.values():
        occurrence = record.occurrence
        if occurrence.owner_definition_id is not None:
            raise ValueError('The local parts list supports root component occurrences only.')
        active[occurrence.definition_id][occurrence.identity] = record.definition

    shape = graph.latest_solid
    size = len(shape.solids()) if shape is not None else 0
    names = graph.body_names.get(graph.latest_solid_id, ()) if shape is not None else ()
    root = unknown = 0
    bodies, missing = Counter(), Counter()
    if size != len(names):
        unknown = size
        names = ()
    counts = Counter(names)
    for name in names:
        if name is None or counts[name] != 1:
            unknown += 1
        elif (definition := owners.get(name)) is None:
            root += 1
        elif definition in active and len(active[definition]) == 1:
            # Assignment metadata belongs to the definition, not to an
            # individual occurrence. Never multiply a list of bodies.
            bodies[definition] += 1
        else:
            unknown += 1
    for name, owner in owners.items():
        if owner in active and (counts[name] != 1 or len(active[owner]) != 1):
            missing[owner] += 1

    rows = []
    for definition_id, occurrences in active.items():
        definition = next(iter(occurrences.values()))
        rows.append(PartRow(definition.name, definition_id, len(occurrences), bodies[definition_id],
                            missing[definition_id], definition.part_number, definition.description))
    return PartsList(tuple(sorted(rows, key=lambda row: (row.name.casefold(), row.definition_id))), root, unknown)
