"""Resolve a face-based fillet rule against the current B-rep."""
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from UI.model.geometry_references import resolve_reference

RULE_FILLET_MODES = (('All Edges', 'all'), ('Between Faces', 'between'))


def rule_fillet_edges(shape, mode, first, second=()):
    if mode not in ('all', 'between'):
        raise ValueError('Choose a supported fillet rule.')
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

    edges = []
    for index, edge in enumerate(shape.edges()):
        native = edge.wrapped
        if BRep_Tool.Degenerated_s(native) or not adjacency.Contains(native):
            continue
        neighbors = tuple(adjacency.FindFromKey(native))
        if (len(neighbors) == 2 and touches(neighbors, first)
                and (mode != 'between' or touches(neighbors, second))):
            edges.append(index)
    if not edges:
        raise ValueError('The selected face sets do not share any edges.' if mode == 'between'
                         else 'The selected faces do not have any edges.')
    return tuple(edges)


def rebuild_rule_fillet(shape, config, radius, source_id, body_names):
    from UI.model.surface_operations import fillet_edge_groups

    if not isinstance(config, dict) or set(config) != {'mode', 'first', 'second'}:
        raise ValueError('Invalid Rule Fillet settings.')

    def faces(group):
        if not isinstance(group, list) or any(not isinstance(ref, dict) or ref.get('kind') != 'face'
                                              for ref in group):
            raise ValueError('Rule Fillet requires saved face references.')
        return [resolve_reference(ref, shape, source_id, body_names=body_names) for ref in group]

    edges = rule_fillet_edges(shape, config['mode'], faces(config['first']), faces(config['second']))
    return fillet_edge_groups(shape, [(edges, radius, None)])
