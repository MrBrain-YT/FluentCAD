"""Populate a newly created face sketch with stable, associative boundary edges."""
import build123d as cad

from UI.model.geometry_references import resolve_reference
from UI.model.sketch_links import make_sketch_link


def project_reference_face_edges(graph, sketch_id, plane_feature):
    reference = plane_feature.parameters.get('face')
    source_id = plane_feature.input_id
    if not isinstance(reference, dict) or source_id is None:
        return False
    shape = graph.results.get(source_id)
    names = graph.body_names.get(source_id)
    if shape is None or not names:
        return False
    try:
        face_index = resolve_reference(reference, shape, source_id, body_names=names)
    except (ValueError, RuntimeError):
        return False
    return _project_face(graph, sketch_id, plane_feature.id, source_id, face_index)


def project_coplanar_face_edges(graph, sketch_id, source_id, displayed_faces):
    """Seed a non-face sketch only from one unambiguous, coplanar visible face."""
    feature = graph.feature_step(sketch_id)
    sketch = graph.results.get(sketch_id)
    shape = graph.results.get(source_id)
    names = graph.body_names.get(source_id)
    if (feature is None or feature.kind != 'planar_sketch' or sketch is None or shape is None
            or not names or len(shape.solids()) != 1):
        return False
    faces = shape.faces()
    plane = sketch.plane
    if len(faces) > 256:
        return False
    matches = []
    for i in sorted(set(displayed_faces)):
        if not 0 <= i < len(faces):
            return False
        face = faces[i]
        if (face.geom_type == cad.GeomType.PLANE and abs(face.normal_at().dot(plane.z_dir)) >= 1. - 1.e-10
                and abs(plane.to_local_coords(face.center()).Z) <= 1.e-7):
            matches.append(i)
    if len(matches) != 1:
        return False
    return _project_face(graph, sketch_id, feature.input_id, source_id, matches[0])


def _project_face(graph, sketch_id, plane_id, source_id, face_index):
    feature = graph.feature_step(sketch_id)
    sketch = graph.results.get(sketch_id)
    if (feature is None or feature.kind != 'planar_sketch' or feature.input_id != plane_id
            or sketch is None or feature.parameters.get('links') or feature.parameters.get('entities')):
        return False
    shape = graph.results.get(source_id)
    names = graph.body_names.get(source_id)
    if shape is None or not names:
        return False
    try:
        face = shape.faces()[face_index]
        if not 1 <= len(face.edges()) <= 64:
            return False
        link, boundary = make_sketch_link('project', 'face', source_id, shape, face_index, names, sketch.plane)
        keys = {name for name, _ in boundary.edges}
        if (boundary.points or len(keys) != len(face.edges()) or len(keys) != len(boundary.edges)
                or len(link.get('anchors', ())) != len(keys)):
            return False
    except (ValueError, RuntimeError):
        # Leave sketch creation usable for faces without stable boundaries.
        return False

    # Build separately and publish a result only when the entire boundary
    # replays, so users never get a random subset of projected edges.
    from UI.model.feature_graph import FeatureGraph
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    try:
        candidate.edit(sketch_id, parameters={**feature.parameters, 'links': [link]})
    except (ValueError, RuntimeError):
        return False
    rebuilt = candidate.results.get(sketch_id)
    if (rebuilt is None or candidate.blocked != graph.blocked or candidate.link_issues != graph.link_issues
            or len(rebuilt.linked_edges) != len(keys) or {name for name, _ in rebuilt.linked_edges} != keys):
        return False
    return candidate
