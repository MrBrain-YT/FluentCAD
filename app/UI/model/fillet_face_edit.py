"""Resolve an editable Fillet generator from exact native face ancestry."""
from build123d import GeomType

from UI.model.fillet_feature_selection import surviving_operation_faces


def editable_fillet_face(graph, shape, index):
    if graph is None or shape is None or type(index) is not int:
        return None
    faces = list(shape.faces())
    if not 0 <= index < len(faces):
        return None
    target = faces[index]
    measured = _constant_round_radius(target)
    if measured is None:
        return None
    owning = []
    for feature in reversed(graph.features):
        if feature.kind != 'fillet' or feature.suppressed:
            continue
        args = feature.parameters
        if 'edges' not in args or 'radius' not in args or args.get('end_radius') is not None:
            continue
        from UI.model.expressions import evaluate_expression
        try:
            radius=evaluate_expression(str(args['radius']),graph.values_for(feature.id),expected='length')
        except ValueError:
            continue
        if abs(measured-radius)>max(1.e-7,1.e-8*radius):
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


def _constant_round_radius(face):
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    if face.geom_type == GeomType.CYLINDER:
        return face.radius
    if face.geom_type == GeomType.TORUS:
        return BRepAdaptor_Surface(face.wrapped,True).Torus().MinorRadius()
    if face.geom_type == GeomType.SPHERE:
        return BRepAdaptor_Surface(face.wrapped,True).Sphere().Radius()
    return None


def editable_group_law(saved):
    """Return the authored fillet dimensions, without converting chord to radius."""
    if 'chord_length' in saved:
        if 'radius' in saved or saved.get('end_radius') is not None or saved.get('radius_points'):
            return ()
        return (('chord_length',),)
    if 'radius' not in saved:
        return ()
    points = saved.get('radius_points') or []
    if points and saved.get('end_radius') is None:
        return ()
    fields = [('radius',)]
    if saved.get('end_radius') is not None:
        fields.append(('end_radius',))
        fields.extend(('radius_points',i,'radius') for i in range(len(points)))
    return tuple(fields)


def grouped_fillet_face(graph, shape, index):
    """Return exact generated-set ownership, or a feature without a set if ambiguous.

    Variable patches require the kernel's generated-face witness; a numerical
    radius or nearest-surface match cannot identify a spline blend's source law.
    """
    if graph is None or shape is None or type(index) is not int:
        return None
    faces = list(shape.faces())
    if not 0 <= index < len(faces):
        return None
    face = faces[index]
    supported = (GeomType.CYLINDER,GeomType.TORUS,GeomType.SPHERE,GeomType.BSPLINE,GeomType.BEZIER)
    if face.geom_type not in supported:
        return None
    found = []
    for feature in reversed(graph.features):
        if feature.kind != 'fillet' or feature.suppressed:
            continue
        args = feature.parameters
        groups = args.get('edge_groups')
        if groups is None:
            if args.get('end_radius') is None or 'edges' not in args:
                continue
            groups = [args]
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
            found.append((feature,None))
            continue
        group_index = owners.pop()
        if not 0 <= group_index < len(groups):
            found.append((feature,None))
            continue
        saved = groups[group_index]
        law = editable_group_law(saved)
        if not law:
            found.append((feature,None))
            continue
        from UI.model.expressions import evaluate_expression

        try:
            values=graph.values_for(feature.id)
            for path in law:
                value=saved
                for member in path:
                    value=value[member]
                radius=evaluate_expression(str(value),values,expected='length')
                if radius<=0.:
                    raise ValueError('Invalid fillet size.')
        except (ValueError,TypeError,KeyError,IndexError):
            found.append((feature,None))
            continue
        if law == (('radius',),):
            measured=_constant_round_radius(face)
            if measured is None or abs(measured-radius)>max(1.e-7,1.e-8*radius):
                found.append((feature,None))
                continue
        found.append((feature,group_index))
    if len(found)>1:
        return found[0][0],None
    return found[0] if found else None
