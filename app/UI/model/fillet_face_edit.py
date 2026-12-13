"""Find the exact editable constant-radius operation behind a round face."""
from build123d import GeomType

from UI.model.fillet_feature_selection import surviving_operation_faces


def editable_fillet_face(graph, shape, index):
    if graph is None or shape is None or type(index) is not int:
        return None
    faces = list(shape.faces())
    if not 0 <= index < len(faces) or faces[index].geom_type != GeomType.CYLINDER:
        return None
    target = faces[index]
    owning = []
    for feature in reversed(graph.features):
        if feature.kind != 'fillet' or feature.suppressed:
            continue
        args = feature.parameters
        if 'edges' not in args or 'radius' not in args or args.get('end_radius') is not None:
            continue
        result = graph.results.get(feature.id)
        if result is None or not any(face.is_same(target) for face in result.faces()):
            continue
        try:
            if index in surviving_operation_faces(graph, feature.id, shape):
                owning.append(feature)
        except ValueError:
            continue
        if len(owning) > 1:
            return None
    return owning[0] if owning else None
