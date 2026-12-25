"""Read-only measurements of the current solid and selected surface."""
import math

from UI.model.mass_properties import reported_solid_volume
from UI.model.surface_reporting import reported_edge_length, reported_face_area


def measure_model(shape):
    if shape is None or not (bodies := shape.solids()):
        raise ValueError('Create or import a solid body first.')
    bounds = shape.bounding_box()
    dimensions = (bounds.max.X - bounds.min.X, bounds.max.Y - bounds.min.Y,
                  bounds.max.Z - bounds.min.Z)
    return {'volume': math.fsum(reported_solid_volume(body) for body in bodies),
            'area': math.fsum(reported_face_area(face) for face in shape.faces()), 'dimensions': dimensions, 'bodies': len(bodies)}


def measure_face(face):
    if face is None:
        raise ValueError('Select a face or profile first.')
    center = tuple(face.center())
    return {'area': reported_face_area(face), 'perimeter': math.fsum(reported_edge_length(edge) for edge in face.edges()),
            'center': center, 'geometry': face.geom_type.name}


def measure_edges(shape, indices):
    if shape is None:
        raise ValueError('Select one or more edges first.')
    edges = list(shape.edges())
    if not indices or any(type(index) is not int or not 0 <= index < len(edges) for index in indices):
        raise ValueError('Select one or more valid edges first.')
    chosen = [edges[index] for index in sorted(set(indices))]
    return {'count': len(chosen), 'length': math.fsum(reported_edge_length(edge) for edge in chosen),
            'types': sorted({edge.geom_type.name for edge in chosen})}


def measure_component(manager, occurrence_id):
    """Exact solid properties of one proven occurrence; independent of visibility."""
    from collections import Counter
    from UI.model.component_graph import component_occurrence_projection

    graph, part = manager.parametric_graph, manager.current_part
    if graph is None or graph.latest_solid is not part:
        raise ValueError('Component properties are unavailable at this Timeline state.')
    records, _, owners = component_occurrence_projection(graph)
    matches = [record for record in records.values() if record.occurrence.identity == occurrence_id]
    if len(matches) != 1:
        raise ValueError('The selected component occurrence is unavailable.')
    record, = matches
    bodies = list(part.solids()) if part is not None else []
    names = graph.body_names.get(graph.latest_solid_id, ())
    counts = Counter(names)
    if (len(names) != len(bodies)
            or any(count > 1 and owners.get(name) == occurrence_id for name, count in counts.items())):
        raise ValueError('Component properties are unavailable because body ownership is ambiguous.')
    indices = sorted(manager.project_selection.component_index()[1].get(occurrence_id, ()))
    from UI.model.mass_properties import MassInput, combined_mass, solid_integrals

    solids = [bodies[index] for index in indices]
    geometry = [solid_integrals(body) for body in solids]
    volume = math.fsum(item.volume_mm3 for item in geometry)
    area = math.fsum(reported_face_area(face) for body in solids for face in body.faces())
    if not math.isfinite(area):
        raise ValueError('A component body has no valid surface area.')
    materials = [graph.body_material(index) for index in indices]
    physical = (combined_mass(MassInput(item, material['density_kg_m3'])
                              for item, material in zip(geometry, materials, strict=True))
                if materials and all(material is not None for material in materials) else None)
    return {'name': record.definition.name, 'count': len(indices), 'volume': volume, 'area': area,
            'mass': physical.mass_kg if physical else None, 'center_of_mass': physical.center_mm if physical else None}
