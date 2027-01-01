"""Topological tangent-chain selection and local solid offsets."""

from collections import defaultdict, deque
import math

import build123d as cad
from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Skin
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
from OCP.GeomAbs import GeomAbs_Intersection
from OCP.Standard import Standard_Failure
from OCP.TopTools import TopTools_IndexedMapOfShape


# Compare outward normals at interior points of the shared edge. Using marked
# OCC continuity alone misses smooth joins on imported or Boolean-built B-reps.
_NORMAL_COS = math.cos(math.radians(.05))
_EDGE_SAMPLES = (.1, .25, .5, .75, .9)


def _tangent(edge, left, right):
    try:
        if edge.length <= 1.e-7:
            return False
        for t in _EDGE_SAMPLES:
            p = edge.position_at(t)
            if left.normal_at(p).dot(right.normal_at(p)) < _NORMAL_COS:
                return False
        return True
    except (ValueError, RuntimeError, Standard_Failure):
        # A degenerate shared edge is not a usable selection bridge.
        return False


class TangentFaceGraph:
    """Use shared topological edges within one solid, never spatial proximity."""

    def __init__(self, shape):
        self.faces = tuple(shape.faces())
        self.bodies = tuple(shape.solids())
        self._owners = {}
        self._shared = set()
        self._adjacency = {}
        self._tested = {}
        mapper = TopTools_IndexedMapOfShape()
        global_ids = {mapper.Add(face.wrapped): i for i, face in enumerate(self.faces)}
        self._body_faces = []
        for body_id, body in enumerate(self.bodies):
            body_faces = []
            for face in body.faces():
                index = global_ids.get(mapper.FindIndex(face.wrapped))
                if index is not None:
                    # A shared face in inconsistent/nonmanifold input must not
                    # create a bridge between body islands.
                    if self._owners.setdefault(index, body_id) != body_id:
                        self._shared.add(index)
                    body_faces.append(index)
            self._body_faces.append(tuple(body_faces))

    def unique_owner(self, face_index):
        return None if face_index in self._shared else self._owners.get(face_index)

    def _edges_of_body(self, body_id):
        adjacency = self._adjacency.get(body_id)
        if adjacency is not None:
            return adjacency
        mapper = TopTools_IndexedMapOfShape()
        uses = defaultdict(dict)
        for i in self._body_faces[body_id]:
            if self._owners[i] != body_id:
                continue
            for edge in self.faces[i].edges():
                uses[mapper.Add(edge.wrapped)][i] = edge
        adjacency = defaultdict(list)
        for edge_id, adjacent in uses.items():
            if len(adjacent) != 2:
                continue
            (left, edge), (right, _) = adjacent.items()
            witness = body_id, edge_id
            adjacency[left].append((right, witness, edge))
            adjacency[right].append((left, witness, edge))
        self._adjacency[body_id] = adjacency
        return adjacency

    def chain(self, seeds):
        included = set(seeds)
        frontier = deque(sorted(included))
        while frontier:
            index = frontier.popleft()
            if index not in self._owners:
                raise ValueError('Select faces that belong to a solid body.')
            adjacency = self._edges_of_body(self._owners[index])
            for other, witness, edge in adjacency[index]:
                if other in included:
                    continue
                if witness not in self._tested:
                    self._tested[witness] = _tangent(edge, self.faces[index], self.faces[other])
                if self._tested[witness]:
                    included.add(other)
                    frontier.append(other)
        return tuple(sorted(included))

    def by_body(self, indices):
        members = defaultdict(list)
        for index in indices:
            members[self._owners[index]].append(self.faces[index])
        return members


def _offset_body(body, selected, distance):
    """Offset the selected supports; intersect them with unchanged supports."""
    if len(selected) == 1:
        # Preserve the exact single-face behavior already used by Press Pull.
        from UI.model.solid_details import press_pull
        pieces = press_pull(body, selected, distance).solids()
        if len(pieces) != 1 or (pieces[0].volume - body.volume) * distance <= 0:
            raise ValueError('This offset does not produce a single modified solid.')
        return pieces[0]
    def checked_result(builder):
        if not builder.IsDone():
            raise ValueError('No offset result.')
        result = cad.Compound(builder.Shape()).solids()
        if len(result) != 1 or not result[0].is_valid or (result[0].volume - body.volume) * distance <= 0:
            raise ValueError('The offset is not a valid single solid.')
        return result[0]

    original = tuple(body.faces())
    try:
        chosen = TopTools_IndexedMapOfShape()
        for face in selected:
            chosen.Add(face.wrapped)
        builder = BRepOffset_MakeOffset()
        builder.Initialize(body.wrapped, distance, 1.e-6, BRepOffset_Skin,
                           False, False, GeomAbs_Intersection, False, True)
        for face in original:
            builder.SetOffsetOnFace(face.wrapped, distance if chosen.Contains(face.wrapped) else 0.)
        builder.MakeOffsetShape()
        return checked_result(builder)
    except (RuntimeError, ValueError, Standard_Failure) as initial_error:
        error = initial_error

    if len(selected) == len(original):
        # A fully smooth closed shell (e.g. a capsule) may need the simple
        # offset path. Never use a whole-shell fallback for a partial selection.
        try:
            simple = BRepOffsetAPI_MakeOffsetShape()
            simple.PerformBySimple(body.wrapped, distance)
            return checked_result(simple)
        except (RuntimeError, ValueError, Standard_Failure) as fallback_error:
            error = fallback_error
    raise ValueError('The tangent-chain offset does not fit these faces at this distance. '
                     'Try a smaller offset or turn off Tangent Chain.') from error


def offset_tangent_faces(shape, seeds, distance):
    if not seeds or not math.isfinite(distance) or abs(distance) <= 1.e-6:
        raise ValueError('Select faces and enter a non-zero offset.')
    topology = TangentFaceGraph(shape)
    members = topology.by_body(topology.chain(seeds))
    bodies = [_offset_body(body, members[i], distance) if i in members else body
              for i, body in enumerate(topology.bodies)]
    return cad.Part(bodies)
