"""Associative exact straight-line projection onto a trimmed, named planar face."""
from uuid import uuid4

import build123d as cad
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_projection_curves import sketch_curve_name

PROJECT_SURFACE = 'project_surface'


def named_surface_projection_lines(sketch):
    edges = []
    for entity, tool in zip(getattr(sketch, 'entities', ()), getattr(sketch, 'tools', ())):
        names = entity.get('points', ())
        if (entity['type'] != 'line' or not isinstance(names, list) or not all(isinstance(name, str) for name in names)
                or getattr(tool, 'corner_limits', {})):
            continue
        for segment, edge in indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)):
            if edge.geom_type == cad.GeomType.LINE:
                edges.append((sketch_curve_name(entity, segment), edge))
    counts = {}
    for key, _ in edges:
        counts[key] = counts.get(key, 0) + 1
    return [(key, edge) for key, edge in edges if counts[key] == 1]


def _direction(vector):
    if (not isinstance(vector, (list, tuple)) or len(vector) != 3
            or not all(type(value) in (float, int) and -1.e100 <= value <= 1.e100 for value in vector)):
        raise ValueError('Enter a finite world XYZ direction vector.')
    value = np.asarray(vector, dtype=float)
    length = np.linalg.norm(value)
    if not np.isfinite(length) or length <= 1e-10:
        raise ValueError('Enter a nonzero world XYZ direction vector.')
    return value / length


def exact_projection_on_planar_face(edge, face, vector=None):
    """Transfer the whole exact line; reject clipping at outer wires or holes."""
    if edge.geom_type != cad.GeomType.LINE:
        raise ValueError('Project to Surface currently supports named straight sketch segments only.')
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Project to Surface currently requires a planar solid face.')
    normal = np.asarray(tuple(face.normal_at()))
    origin = np.asarray(tuple(face.center()))
    direction = normal if vector is None else _direction(vector)
    denominator = float(np.dot(direction, normal))
    if abs(denominator) <= 1.e-9:
        raise ValueError('The projection vector is parallel to the selected face.')
    endpoints = [np.asarray(tuple(edge.position_at(u))) for u in (0., 1.)]
    distances = [float(np.dot(origin - point, normal)) / denominator for point in endpoints]
    if vector is not None and min(distances) < -1e-8:
        raise ValueError('The selected face is behind an endpoint along that vector. Reverse the vector or choose another face.')
    projected = [tuple(point + distance * direction) for point, distance in zip(endpoints, distances)]
    if np.linalg.norm(np.subtract(*projected)) <= 1.e-6:
        raise ValueError('The segment projects to a point, not a straight segment.')
    result = cad.Edge.make_line(*projected)
    common = BRepAlgoAPI_Common(result.wrapped, face.wrapped)
    if not common.IsDone() or common.Shape().IsNull():
        raise ValueError('Could not verify containment on the trimmed face.')
    contained = cad.Compound(common.Shape()).edges()
    # A sum of edge lengths alone could accept overlapping fragments, or a
    # clipped segment across a hole. Require one exact matching edge.
    tolerance = max(2.e-7, result.length * 1.e-9)
    if len(contained) == 1 and abs(contained[0].length - result.length) <= tolerance:
        a, b = [cad.Vector(point) for point in projected]
        hit_a, hit_b = contained[0].position_at(0.), contained[0].position_at(1.)
        if min(max((a - hit_a).length, (b - hit_b).length),
               max((a - hit_b).length, (b - hit_a).length)) <= tolerance:
            return result
    raise ValueError('The projection must stay entirely on the trimmed face, outside holes.')


def validate_surface_projection(link):
    target = link.get('target_face')
    if (not isinstance(target, dict) or target.get('kind') != 'face' or not isinstance(target.get('feature_id'), str)
            or not target['feature_id'] or target.get('version') != 3 or target.get('body_frame') is not True
            or target.get('track_survivors') is not False or not isinstance(link.get('curve'), str)):
        raise ValueError('Project to Surface requires a stable named line and body-local planar face.')
    mode = link.get('direction_mode')
    if mode == 'vector':
        _direction(link.get('vector'))
    elif mode != 'normal' or 'vector' in link:
        raise ValueError('Choose Face Normal or Along Vector for Project to Surface.')


def rebuild_surface_projection(link, sketch, target_shape, target_names):
    from UI.model.sketch_links import LinkedSketchGeometry
    validate_surface_projection(link)
    source = dict(named_surface_projection_lines(sketch)).get(link['curve'])
    if source is None:
        raise ValueError('The selected named sketch segment is missing or ambiguous.')
    target = link['target_face']
    if target_shape is None or not target_shape.solids():
        raise ValueError('The target solid face of Project to Surface is unavailable.')
    face_index = resolve_reference(target, target_shape, target['feature_id'], tolerance=1.e-6,
                                   body_names=target_names)
    face = list(target_shape.faces())[face_index]
    result = exact_projection_on_planar_face(source, face, link.get('vector'))
    return LinkedSketchGeometry(((f"{link['id']}:line", result),), (), spatial=True)


def make_surface_projection(source_id, sketch, key, target_id, target_shape, face_index, target_names, vector=None):
    if not 0 <= face_index < len(target_shape.faces()) or target_shape.faces()[face_index].geom_type != cad.GeomType.PLANE:
        raise ValueError('Select an actual planar solid face.')
    reference = make_reference(target_id, target_shape, 'face', face_index, target_names, body_frame=True)
    reference['track_survivors'] = False
    link = {'id': uuid4().hex, 'operation': PROJECT_SURFACE, 'kind': 'sketch_curve', 'source_id': source_id,
            'curve': key, 'target_face': reference, 'direction_mode': 'normal' if vector is None else 'vector'}
    if vector is not None:
        link['vector'] = list(vector)
    validate_surface_projection(link)
    if resolve_reference(reference, target_shape, target_id, tolerance=1.e-6, body_names=target_names) != face_index:
        raise ValueError('The selected face cannot be identified uniquely.')
    return link, rebuild_surface_projection(link, sketch, target_shape, target_names)


def _has_surface_projection_graph(graph):
    if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
        return False
    for feature in graph['features']:
        params = feature.get('parameters') if isinstance(feature, dict) and feature.get('kind') == 'planar_sketch' else None
        if isinstance(params, dict) and isinstance(params.get('links'), list):
            if any(isinstance(link, dict) and link.get('operation') == PROJECT_SURFACE for link in params['links']):
                return True
    return False


def has_sketch_surface_projection_manifest(manifest):
    graphs = [manifest.get('feature_graph')]
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            if isinstance(history.get(key), list):
                graphs.extend(history[key])
    draft = manifest.get('sketch_draft')
    if isinstance(draft, dict):
        graphs.append(draft.get('graph'))
    return any(_has_surface_projection_graph(graph) for graph in graphs)
