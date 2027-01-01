"""Preserve untouched native solids when transferring a flat assembly edit."""
import build123d as cad
from OCP.BRep import BRep_Builder
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_FORWARD, TopAbs_SOLID
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS_Compound, TopoDS_Iterator


def _members(part):
    root = part.wrapped
    if (root.ShapeType() != TopAbs_COMPOUND or root.Orientation() != TopAbs_FORWARD
            or not root.Location().IsIdentity()):
        return None
    children = []
    it = TopoDS_Iterator(root)
    while it.More():
        if it.Value().ShapeType() != TopAbs_SOLID:
            return None
        children.append(it.Value())
        it.Next()
    return children


def _compound(members):
    group = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(group)
    for member in members:
        builder.Add(group, member)
    return cad.Compound(group)


def _count(shape):
    nodes = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, nodes)
    return nodes.Extent()


def split_edit(previous, result):
    """Match by native shape identity, placement and orientation, never by size."""
    original = _members(previous)
    if not original or len(original) < 8:
        return None
    members = _members(result)
    if not members:
        return None
    index = TopTools_IndexedMapOfShape()
    for i, body in enumerate(original):
        if index.Add(body) != i + 1:
            return None
    order, changed = [], []
    for body in members:
        old = index.FindIndex(body) - 1
        if old >= 0 and original[old].IsEqual(body):
            order.append(old)
        else:
            changed.append(body)
            order.append(-len(changed))
    if (not changed or 2 * len(changed) > len(order) or len(set(order)) != len(order)):
        return None
    # Serializing a shared edge in only one half would break that adjacency.
    if _count(result.wrapped) != 1 + sum(_count(body) for body in members):
        return None
    return _compound(changed), (len(original), order)


def restore_edit(previous, changed, layout):
    count, order = layout
    original = _members(previous)
    updates = _members(changed)
    if (not original or not updates or count != len(original) or not order
            or len(set(order)) != len(order)
            or any(i >= count for i in order)
            or [i for i in order if i < 0] != list(range(-1, -len(updates)-1, -1))):
        raise ValueError('The model changed during calculation.')
    return _compound(original[i] if i >= 0 else updates[-i-1] for i in order)
