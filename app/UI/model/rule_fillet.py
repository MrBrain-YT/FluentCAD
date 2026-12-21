"""Resolve a face-based fillet rule against the current B-rep."""
from build123d import GeomType
from OCP.BRep import BRep_Tool
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.Precision import Precision
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_OUT
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from OCP.gp import gp_Pnt
from UI.model.geometry_references import resolve_reference

RULE_FILLET_MODES = (('All Edges', 'all'), ('Between Faces', 'between'))
MIXED_RULE_FACES = 'direct_face_sets'
MIXED_RULE_ARCHIVE = 279


def mixed_rule_used(args):
    rule = args.get('rule_fillet')
    if not isinstance(rule, dict) or MIXED_RULE_FACES not in rule:
        return False
    selectors = rule[MIXED_RULE_FACES]
    if (not isinstance(selectors, list) or len(selectors) != 2 or 'operation_sets' not in rule
            or not any(selectors)
            or any(not isinstance(group, list) or len(group) > 80 for group in selectors)
            or any(not isinstance(ref, dict) or ref.get('kind') != 'face' for group in selectors for ref in group)):
        raise ValueError('Invalid mixed Rule Fillet face sets.')
    return True


RULE_EDGE_TYPES = (('Rounds and Fillets', 'both'), ('Rounds Only', 'convex'), ('Fillets Only', 'concave'))


def _edge_sense(edge, supports, classifier):
    # In a local normal section the two mixed-sign quadrants are outside
    # a convex wedge and inside a concave wedge. Work on one owning solid
    # (not fused tessellation), and require agreement along the native edge.
    if edge.geom_type not in (GeomType.LINE, GeomType.CIRCLE) or any(
            face.geom_type not in (GeomType.PLANE, GeomType.CYLINDER) for face in supports):
        return None
    sense = None
    tolerance = max(Precision.Confusion_s(), BRep_Tool.Tolerance_s(edge.wrapped),
                    *(BRep_Tool.Tolerance_s(face.wrapped) for face in supports))
    for station in (.25, .5, .75):
        position = edge.position_at(station)
        try:
            a, b = (face.normal_at(position).normalized() for face in supports)
            difference = a - b
            if difference.length < 1e-4 or (a + b).length < 1e-4:
                return None
            direction = difference.normalized()
        except (RuntimeError, ValueError):
            return None
        # Probe both sides with two offsets safely above modeling tolerance.
        # Classifications that change with scale are not reliable witnesses.
        scale = max(48 * tolerance / difference.length, edge.length * 2e-6)
        if scale > edge.length * .002:
            return None
        for distance in (scale, scale * 2.):
            states = []
            for sign in (-1, 1):
                point = position + direction * (sign * distance)
                classifier.Perform(gp_Pnt(point.X, point.Y, point.Z), tolerance)
                states.append(classifier.State())
            observed = ('convex' if states == [TopAbs_OUT, TopAbs_OUT]
                        else 'concave' if states == [TopAbs_IN, TopAbs_IN] else None)
            if observed is None or sense is not None and observed != sense:
                return None
            sense = observed
    return sense


def rule_fillet_edges(shape, mode, first, second=(), edge_type='both'):
    if mode not in ('all', 'between'):
        raise ValueError('Choose a supported fillet rule.')
    if edge_type not in {key for _, key in RULE_EDGE_TYPES}:
        raise ValueError('Choose a supported Rule Fillet edge type.')
    if not first or mode == 'between' and not second:
        raise ValueError('Select faces for every set used by the rule.')
    if mode == 'between' and set(first).intersection(second):
        raise ValueError('The two sets must contain different faces.')

    faces = list(shape.faces())
    if any(type(index) is not int or not 0 <= index < len(faces)
           for index in (*first, *second)):
        raise ValueError('Choose valid solid faces for the rule.')

    # Unique face ancestors exclude periodic seams, degenerate poles and
    # non-manifold joints. The selected rule is evaluated on the input solid,
    # never on the tessellation or on the previous rounded preview.
    adjacency = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndUniqueAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, adjacency)
    first, second = [tuple(faces[index].wrapped for index in group) for group in (first, second)]

    def touches(neighbors, group):
        return any(neighbor.IsSame(face) for neighbor in neighbors for face in group)

    owners = []
    if edge_type != 'both':
        owners = [(tuple(solid.edges()), BRepClass3d_SolidClassifier(solid.wrapped)) for solid in shape.solids()]
    edges = []
    for index, edge in enumerate(shape.edges()):
        native = edge.wrapped
        if BRep_Tool.Degenerated_s(native) or not adjacency.Contains(native):
            continue
        neighbors = tuple(adjacency.FindFromKey(native))
        if (len(neighbors) == 2 and touches(neighbors, first)
                and (mode != 'between' or touches(neighbors, second))):
            if owners:
                classifiers = [c for candidates, c in owners
                               if any(candidate.wrapped.IsSame(native) for candidate in candidates)]
                supports = [face for face in faces if any(a.IsSame(face.wrapped) for a in neighbors)]
                if len(classifiers) != 1 or len(supports) != 2 or _edge_sense(edge, supports, classifiers[0]) != edge_type:
                    continue
            edges.append(index)
    if not edges and edge_type != 'both':
        raise ValueError('The selected faces do not have any edges matching this Rule Fillet type.')
    if not edges:
        raise ValueError('The selected face sets do not share any edges.' if mode == 'between'
                         else 'The selected faces do not have any edges.')
    return tuple(edges)


def resolve_rule_feature_sets(graph, shape, selections, *, direct=None):
    from UI.model.fillet_feature_selection import surviving_operation_faces

    if (not isinstance(selections, (tuple, list)) or len(selections) != 2 or (not any(selections) if direct is not None else not selections[0])
            or any(not isinstance(group, (tuple, list)) or len(group) > 40
                   or any(not isinstance(identity, str) or not identity for identity in group)
                   or len(set(group)) != len(group) for group in selections)
            or set(selections[0]).intersection(selections[1])):
        raise ValueError('Select different operations for the Rule Fillet sets.')
    output = []
    for group in selections:
        indices = {index for identity in group for index in surviving_operation_faces(graph, identity, shape)}
        output.append(tuple(sorted(indices)))
    if direct is None:
        return tuple(output)
    if (len(direct) != 2 or not any(direct)
            or any(len(group) > 80 or len(set(group)) != len(group) for group in direct)):
        raise ValueError('Mixed Rule Fillet needs faces and operations.')
    if any(set(expanded).intersection(explicit) for expanded, explicit in zip(output, direct, strict=True)):
        raise ValueError('A directly selected face already belongs to an operation in its set.')
    return tuple(tuple(sorted(set(expanded).union(explicit)))
                 for expanded, explicit in zip(output, direct, strict=True))


def rebuild_rule_fillet(shape, config, radius, source_id, body_names, *, graph=None):
    from UI.model.surface_operations import fillet_edge_groups

    keys = {'mode', 'first', 'second'}
    if not isinstance(config, dict) or not keys <= set(config) <= keys | {'edge_type', 'operation_sets', MIXED_RULE_FACES}:
        raise ValueError('Invalid Rule Fillet settings.')

    def faces(group):
        if not isinstance(group, list) or any(not isinstance(ref, dict) or ref.get('kind') != 'face'
                                              for ref in group):
            raise ValueError('Rule Fillet requires saved face references.')
        return [resolve_reference(ref, shape, source_id, body_names=body_names) for ref in group]

    edge_type = config.get('edge_type', 'both')
    first, second = faces(config['first']), faces(config['second'])
    operation_sets = config.get('operation_sets')
    if 'operation_sets' in config:
        mixed = mixed_rule_used({'rule_fillet': config})
        direct = [faces(group) for group in config[MIXED_RULE_FACES]] if mixed else None
        if direct is not None and config['mode'] == 'all' and (direct[1] or operation_sets[1]):
            raise ValueError('All Edges uses only the first Rule Fillet set.')
        live = resolve_rule_feature_sets(graph, shape, operation_sets, direct=direct)
        if live != (tuple(sorted(first)), tuple(sorted(second))):
            raise ValueError('The selected operations changed their reviewed faces. Review the sets again.')
    elif MIXED_RULE_FACES in config:
        raise ValueError('Mixed Rule Fillet needs saved operations.')
    edges = rule_fillet_edges(shape, config['mode'], first, second, edge_type)
    return fillet_edge_groups(shape, [(edges, radius, None)],
                              strict_scope=edge_type != 'both' or operation_sets is not None)
