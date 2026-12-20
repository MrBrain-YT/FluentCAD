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


def grouped_fillet_face(graph, shape, index):
    """Return exact generated-set ownership, or a feature without a set if ambiguous."""
    if graph is None or shape is None or type(index) is not int:
        return None
    faces = list(shape.faces())
    if not 0 <= index < len(faces) or faces[index].geom_type != GeomType.CYLINDER:
        return None
    face = faces[index]
    for feature in reversed(graph.features):
        if feature.kind != 'fillet' or feature.suppressed or 'edge_groups' not in feature.parameters:
            continue
        result = graph.results.get(feature.id)
        if result is None or not any(original.is_same(face) for original in result.faces()):
            continue
        try:
            if index not in surviving_operation_faces(graph, feature.id, shape):
                continue
        except ValueError:
            continue
        mapping = getattr(graph, 'fillet_patch_groups', {}).get(feature.id, ())
        owners = {i for i, patch in mapping if patch.is_same(face)}
        if len(owners) != 1:
            return feature, None
        group_index = owners.pop()
        groups = feature.parameters['edge_groups']
        if not 0 <= group_index < len(groups):
            return feature, None
        saved = groups[group_index]
        if 'radius' not in saved or saved.get('end_radius') is not None or saved.get('radius_points'):
            return feature, None
        from UI.model.expressions import evaluate_expression

        try:
            radius = evaluate_expression(str(saved['radius']), graph.values_for(feature.id), expected='length')
        except ValueError:
            return feature, None
        if abs(face.radius - radius) > max(1.e-7, 1.e-8 * radius):
            return feature, None
        return feature, group_index
    return None
