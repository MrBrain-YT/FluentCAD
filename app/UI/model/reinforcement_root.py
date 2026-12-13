"""Exact Rib/Web junction shaping from native Boolean face provenance."""
from math import isfinite

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_BOP, BOPAlgo_FUSE
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

from UI.model.rule_fillet import _edge_sense
from UI.model.surface_operations import fillet_edge_groups


def _face_witnesses(builder, shape):
    witnesses = {}
    for face in shape.faces():
        native = face.wrapped
        if not builder.IsDeleted(native):
            witnesses.setdefault(hash(native), []).append(native)
        for ancestor in builder.Modified(native):
            if ancestor.ShapeType() == TopAbs_FACE:
                witnesses.setdefault(hash(ancestor), []).append(ancestor)
    return witnesses


def reinforcement_join(target, tool, radius=0.):
    """Join one reinforcement to one stock body with optional concave roots.

    Only treat a crease shared by an original stock face and a reinforcement
    wall as a root, both proven by native Boolean history. The kernel may
    not silently extend the radius to other edges.
    """
    if not isfinite(radius) or radius < 0:
        raise ValueError('Enter a nonnegative reinforcement root radius.')
    fuse = BOPAlgo_BOP()
    fuse.SetOperation(BOPAlgo_FUSE)
    fuse.SetNonDestructive(True)
    fuse.AddArgument(target.wrapped)
    fuse.AddTool(tool.wrapped)
    try:
        fuse.Perform()
        if fuse.HasErrors() or fuse.Shape().IsNull():
            raise ValueError('The reinforcement could not join the selected body.')
        joined = cad.Compound(fuse.Shape()).solids()
    except RuntimeError as exc:
        raise ValueError('The reinforcement could not join the selected body.') from exc
    if len(joined) != 1 or not joined[0].is_valid or joined[0].volume <= target.volume + 1e-8:
        raise ValueError('The reinforcement must add material to one selected body.')
    stock, = joined
    if not radius:
        return stock

    supports = list(stock.faces())
    sources = _face_witnesses(fuse, target), _face_witnesses(fuse, tool)
    ownership = []

    for face in supports:
        native = face.wrapped
        members = tuple(i for i, source in enumerate(sources)
                        if any(candidate.IsSame(native) for candidate in source.get(hash(native), ())))
        ownership.append(members)

    mapping = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndUniqueAncestors_s(stock.wrapped, TopAbs_EDGE, TopAbs_FACE, mapping)
    classify = BRepClass3d_SolidClassifier(stock.wrapped)
    roots = []
    for i, edge in enumerate(stock.edges()):
        native = edge.wrapped
        if not mapping.Contains(native):
            continue
        ancestors = tuple(mapping.FindFromKey(native))
        witnesses = [(face, owner) for face, owner in zip(supports, ownership, strict=True)
                     if any(ancestor.IsSame(face.wrapped) for ancestor in ancestors)]
        if (len(ancestors) == len(witnesses) == 2 and {owner for _, owner in witnesses} == {(0,), (1,)}
                and _edge_sense(edge, [face for face, _ in witnesses], classify) == 'concave'):
            roots.append(i)
    if not roots:
        raise ValueError('No supported concave junctions were found for a reinforcement root fillet.')
    try:
        rounded = fillet_edge_groups(stock, [(roots, radius, None)], strict_scope=True)
    except ValueError as exc:
        raise ValueError('The selected reinforcement junctions cannot take that root radius.') from exc
    if rounded.volume <= stock.volume + 1e-8 or len(rounded.solids()) != 1:
        raise ValueError('The root radius did not add a valid fillet to the junction.')
    return rounded.solids()[0]
