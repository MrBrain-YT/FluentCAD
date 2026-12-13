"""Conservative operation-edge picks for a current native solid."""
from bisect import bisect_right

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape


# Only operations whose retained input/output shapes describe stock creation
# or a change to existing stock. Transformations and read-only features must
# not claim they created the moved/copied edges.
_FEATURE_KINDS = frozenset({
    'primitive', 'frozen_body', 'extrude', 'revolve', 'sweep', 'loft', 'hole',
    'coil', 'fillet', 'chamfer', 'combine', 'shell', 'draft',
})
_TOLERANCE = 2.e-6


def fillet_feature_choices(graph):
    if graph is None:
        return ()
    return tuple((feature.id, feature.name) for feature in reversed(graph.features)
                 if feature.kind in _FEATURE_KINDS and not feature.suppressed
                 and _has_solids(graph.results.get(feature.id)))


def _has_solids(shape):
    return shape is not None and hasattr(shape, 'solids') and bool(shape.solids())


class _StockEdges:
    """Reject copied or split portions that already lay on a prior edge."""
    def __init__(self, shape):
        self.by_identity = {}
        boxes = []
        for edge in shape.edges() if _has_solids(shape) else ():
            self.by_identity.setdefault(hash(edge.wrapped), []).append(edge)
            b = edge.bounding_box()
            boxes.append((tuple(b.min), tuple(b.max), edge))
        self.boxes = sorted(boxes, key=lambda row: row[0][0])
        self.start = [lo[0] for lo, _, _ in self.boxes]

    def contains(self, edge):
        if any(e.is_same(edge) for e in self.by_identity.get(hash(edge.wrapped), ())):
            return True
        midpoint = edge.position_at(.5)
        x, y, z = midpoint
        tol = _TOLERANCE
        high = bisect_right(self.start, x + tol)
        probe = None
        for n in range(high):
            lo, hi, candidate = self.boxes[n]
            if hi[0] + tol < x or not lo[1] - tol <= y <= hi[1] + tol or not lo[2] - tol <= z <= hi[2] + tol:
                continue
            if probe is None:
                probe = cad.Vertex(*midpoint)
            if candidate.distance_to(probe) <= tol:
                return True
        return False


def _feature_shapes(graph, feature_id, current_shape):
    if graph is None or not _has_solids(current_shape):
        raise ValueError('Create a parametric solid before selecting an operation.')
    feature = next((f for f in graph.features if f.id == feature_id), None)
    if feature is None or feature.kind not in _FEATURE_KINDS or feature.suppressed:
        raise ValueError('Select a supported earlier solid operation.')
    result = graph.results.get(feature_id)
    if not _has_solids(result):
        raise ValueError('The selected operation does not have any solid edges.')
    base_id = feature.parameters.get('base_id')
    parent = graph.results.get(base_id or feature.input_id)
    if base_id and not _has_solids(parent):
        raise ValueError('The selected operation’s previous solid could not be verified.')
    if feature.input_id and not _has_solids(parent):
        # Some creation features use a sketch as input. They have no stock
        # only if they explicitly produce a new solid rather than editing
        # any pre-existing stock.
        if feature.parameters.get('operation', 'new_body') not in ('new_body', 'new_component'):
            raise ValueError('The selected operation’s previous solid could not be verified.')
    return result, parent


def surviving_operation_edges(graph, feature_id, current_shape):
    """Return reviewed seed candidates, not a reconstruction of replaced edges.

    An edge must come from the selected feature's native result, be absent
    from that feature's input stock, and survive by exact identity in the
    current solid. No nearest-edge fallback for later trims or movement.
    """
    result, parent = _feature_shapes(graph, feature_id, current_shape)
    if result is current_shape:
        source_edges = None
    else:
        source_edges = {}
        for edge in result.edges():
            source_edges.setdefault(hash(edge.wrapped), []).append(edge)
    original = _StockEdges(parent)
    adjacency = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndUniqueAncestors_s(current_shape.wrapped, TopAbs_EDGE, TopAbs_FACE, adjacency)
    reviewed = []
    for index, edge in enumerate(current_shape.edges()):
        native = edge.wrapped
        if source_edges is not None and not any(e.is_same(edge) for e in source_edges.get(hash(native), ())):
            continue
        if BRep_Tool.Degenerated_s(native) or not adjacency.Contains(native) or len(adjacency.FindFromKey(native)) != 2:
            continue
        if not original.contains(edge):
            reviewed.append(index)
    if not reviewed:
        raise ValueError('No edges created by this operation survive unchanged in the current solid.')
    return tuple(reviewed)



def _bounds(item):
    bounds = item.bounding_box()
    return tuple(bounds.min), tuple(bounds.max)


def _interior_probe(face):
    for u, v in ((.5, .5), (.31, .57), (.69, .43), (.23, .79)):
        point = face.position_at(u, v)
        probe = cad.Vertex(*point)
        if face.distance_to(probe) <= _TOLERANCE:
            return tuple(point), probe
    return None


def surviving_operation_faces(graph, feature_id, current_shape):
    """Find newly formed faces that survive by identity in the solid.

    An old support with only changed trim boundaries is not counted as new.
    The probe must be inside the actual trimmed face, and not touch any old
    face. If there is no reliable interior witness, leave the face out.
    """
    result, parent = _feature_shapes(graph, feature_id, current_shape)
    output = {}
    for face in result.faces():
        output.setdefault(hash(face.wrapped), []).append(face)
    old = [(*_bounds(face), face) for face in parent.faces()] if _has_solids(parent) else []
    selected = []
    tol = _TOLERANCE
    for index, face in enumerate(current_shape.faces()):
        if not any(f.is_same(face) for f in output.get(hash(face.wrapped), ())):
            continue
        if not old:
            selected.append(index)
            continue
        probe = _interior_probe(face)
        if probe is None:
            continue
        point, vertex = probe
        if any(all(lo[i] - tol <= p <= hi[i] + tol for i, p in enumerate(point))
               and earlier.distance_to(vertex) <= tol for lo, hi, earlier in old):
            continue
        selected.append(index)
    if not selected:
        raise ValueError('No faces created by this operation survive unchanged in the current solid.')
    return tuple(selected)
