"""Associative reflection of sketch curves and points about a straight sketch edge."""
from dataclasses import dataclass

import build123d as cad

from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_projection_curves import sketch_curve_name


TOLERANCE = 1e-6


@dataclass(frozen=True)
class SketchReflection:
    edges: tuple = ()
    points: tuple = ()
    construction: frozenset = frozenset()


def reflection_plane(plane, axis):
    if axis.geom_type != cad.GeomType.LINE or axis.length <= TOLERANCE:
        raise ValueError('Choose a straight sketch segment as the mirror axis.')
    direction = axis.position_at(1) - axis.position_at(0)
    return cad.Plane(axis.position_at(0), x_dir=direction, z_dir=direction.cross(plane.z_dir))


def compatible_curve_bounds(original, alternate):
    return max((original.min - alternate.min).length, (original.max - alternate.max).length) <= TOLERANCE


def same_sketch_curve(edge, reflected, *, original_bounds=None, reflected_bounds=None):
    original = edge.bounding_box() if original_bounds is None else original_bounds
    alternate = reflected.bounding_box() if reflected_bounds is None else reflected_bounds
    if not compatible_curve_bounds(original, alternate):
        return False
    return all(cad.Vertex(*tuple(a.position_at(t))).distance_to(b) <= TOLERANCE
               for a, b in ((edge, reflected), (reflected, edge)) for t in (0., .17, .41, .63, .83, 1.))


def reflect_sketch(plane, axis, edges, points, identifier):
    """Mirror exact CAD edges, preserving identities by position in the saved selection."""
    frame = reflection_plane(plane, axis)
    output, reflected_points, construction = [], [], set()
    for i, (edge, is_construction) in enumerate(edges):
        reflected = edge.mirror(frame)
        if same_sketch_curve(edge, reflected):
            continue
        name = f'mirror:{identifier}:edge:{i}'
        output.append((name, reflected))
        if is_construction:
            construction.add(name)
    for i, value in enumerate(points):
        point = cad.Vector(value)
        distance = (point - frame.origin).dot(frame.z_dir)
        if abs(distance) > TOLERANCE:
            reflected_points.append((f'mirror:{identifier}:point:{i}', point - frame.z_dir * (2 * distance)))
    return SketchReflection(tuple(output), tuple(reflected_points), frozenset(construction))


def rebuild_sketch_mirrors(entries, plane, entities, tools, normal, derived_edges, named_points):
    if not isinstance(entries, list) or len(entries) > 1000:
        raise ValueError('Invalid sketch mirrors.')
    edges, ambiguous = {}, set()
    for entity, tool in zip(entities, tools):
        for segment, edge in indexed_sketch_edges(tool, normal):
            name = sketch_curve_name(entity, segment)
            if name in edges:
                ambiguous.add(name)
            edges[name] = edge, tool.is_construction
    for name, edge in derived_edges:
        if name in edges:
            ambiguous.add(name)
        edges[name] = edge, False
    for name in ambiguous:
        del edges[name]
    points = {name: plane.from_local_coords((*position, 0)) for name, position in named_points.items()}
    identifiers, output, reflected_points, construction = set(), [], [], set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('Invalid sketch mirror.')
        identifier, axis = entry.get('id'), entry.get('axis')
        if not isinstance(identifier, str) or not identifier or ':' in identifier or identifier in identifiers:
            raise ValueError('Invalid or duplicate sketch mirror ID.')
        identifiers.add(identifier)
        refs, point_refs = entry.get('curves', []), entry.get('points', [])
        for selection in (refs, point_refs):
            if (not isinstance(selection, list) or len(selection) > 1000
                    or not all(isinstance(name, str) for name in selection) or len(set(selection)) != len(selection)):
                raise ValueError('Invalid sketch mirror sources.')
        if not refs and not point_refs:
            raise ValueError('Select at least one sketch curve or point to mirror.')
        if not isinstance(axis, str) or axis not in edges:
            raise ValueError('The sketch mirror axis is missing or ambiguous.')
        if axis in refs or any(name not in edges for name in refs) or any(name not in points for name in point_refs):
            raise ValueError('A sketch mirror source is missing or ambiguous, or also used as the axis.')
        result = reflect_sketch(plane, edges[axis][0], [edges[name] for name in refs],
                                [points[name] for name in point_refs], identifier)
        if any(name in edges for name, _ in result.edges) or any(name in points for name, _ in result.points):
            raise ValueError('A reflected sketch identity conflicts with existing geometry.')
        for name, edge in result.edges:
            edges[name] = edge, name in result.construction
        points.update(result.points)
        output.extend(result.edges)
        reflected_points.extend(result.points)
        construction.update(result.construction)
    return SketchReflection(tuple(output), tuple(reflected_points), frozenset(construction))


def sketch_mirror_entry(graph, sketch_id, mirror_id):
    sketch = next((feature for feature in graph.features if feature.id == sketch_id), None)
    if sketch is None:
        raise ValueError('The sketch mirror is no longer available.')
    entry = next((item for item in sketch.parameters.get('mirrors', ()) if item['id'] == mirror_id), None)
    if entry is None:
        raise ValueError('Select a copy of a linked sketch mirror.')
    return entry


def sketch_mirror_owner(name, sketch, graph, sketch_id):
    """Only a live generated edge or point is a copy of this mirror."""
    if not isinstance(name, str) or not name.startswith('mirror:'):
        return None
    parts = name.split(':')
    if len(parts) != 4 or parts[2] not in ('edge', 'point'):
        return None
    if not any(ref == name for ref, _ in (sketch.mirror_edges if parts[2] == 'edge' else sketch.mirror_points)):
        return None
    try:
        return sketch_mirror_entry(graph, sketch_id, parts[1])['id']
    except ValueError:
        return None


def edit_sketch_mirror_axis(graph, sketch_id, mirror_id, axis):
    from UI.model.feature_graph import FeatureGraph
    from UI.model.sketch_association_edit import require_sketch_association_edit

    original = sketch_mirror_entry(graph, sketch_id, mirror_id)
    if axis == original['axis']:
        return graph
    if not isinstance(axis, str) or axis in original.get('curves', ()):
        raise ValueError('Choose a straight axis that is not one of the source curves.')
    params = next(feature.parameters for feature in graph.features if feature.id == sketch_id)
    entries = params['mirrors']
    index = next(i for i, entry in enumerate(entries) if entry['id'] == mirror_id)
    entries[index] = {**original, 'axis': axis}
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    require_sketch_association_edit(graph, candidate, sketch_id, 'Mirror edit')
    after = candidate.results[sketch_id]
    if not any(name.startswith(f'mirror:{mirror_id}:') for name, _ in (*after.mirror_edges, *after.mirror_points)):
        raise ValueError('Choose an axis that leaves at least one reflected curve or point.')
    return candidate
