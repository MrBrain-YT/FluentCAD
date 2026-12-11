"""Read-only measurements of the current solid and selected surface."""
import math


def measure_model(shape):
    if shape is None or not shape.solids():
        raise ValueError('Create or import a solid body first.')
    bounds = shape.bounding_box()
    dimensions = (bounds.max.X - bounds.min.X, bounds.max.Y - bounds.min.Y,
                  bounds.max.Z - bounds.min.Z)
    return {'volume': shape.volume, 'area': sum(face.area for face in shape.faces()),
            'dimensions': dimensions, 'bodies': len(shape.solids())}


def measure_face(face):
    if face is None:
        raise ValueError('Select a face or profile first.')
    center = tuple(face.center())
    return {'area': face.area, 'perimeter': sum(edge.length for edge in face.edges()),
            'center': center, 'geometry': face.geom_type.name}


def measure_edges(shape, indices):
    if shape is None:
        raise ValueError('Select one or more edges first.')
    edges = list(shape.edges())
    if not indices or any(type(index) is not int or not 0 <= index < len(edges) for index in indices):
        raise ValueError('Select one or more valid edges first.')
    chosen = [edges[index] for index in sorted(set(indices))]
    return {'count': len(chosen), 'length': sum(edge.length for edge in chosen),
            'types': sorted({edge.geom_type.name for edge in chosen})}


def measure_component(manager, occurrence_id):
    """Exact solid properties of one proven occurrence; independent of visibility."""
    from collections import Counter
    from UI.model.component_graph import component_projection

    graph, part = manager.parametric_graph, manager.current_part
    if graph is None or graph.latest_solid is not part:
        raise ValueError('Component properties are unavailable at this Timeline state.')
    records, owners = component_projection(graph)
    matches = [record for record in records.values() if record.occurrence.identity == occurrence_id]
    if len(matches) != 1:
        raise ValueError('The selected component occurrence is unavailable.')
    record, = matches
    definition = record.definition.identity
    bodies = list(part.solids()) if part is not None else []
    names = graph.body_names.get(graph.latest_solid_id, ())
    counts = Counter(names)
    if (len(names) != len(bodies)
            or sum(other.definition.identity == definition for other in records.values()) != 1
            or any(count > 1 and owners.get(name) == definition for name, count in counts.items())):
        raise ValueError('Component properties are unavailable because body ownership is ambiguous.')
    indices = sorted(manager.project_selection.component_index()[1].get(occurrence_id, ()))
    volumes = [float(bodies[index].volume) for index in indices]
    if any(not math.isfinite(volume) or volume <= 0 for volume in volumes):
        raise ValueError('A component body has no valid solid volume.')
    materials = [graph.body_material(index) for index in indices]
    mass = (math.fsum(volume * 1e-9 * material['density_kg_m3']
                      for volume, material in zip(volumes, materials))
            if materials and all(material is not None for material in materials) else None)
    return {'name': record.definition.name, 'count': len(indices), 'volume': math.fsum(volumes), 'mass': mass}
