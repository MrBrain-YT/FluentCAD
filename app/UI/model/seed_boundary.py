"""Exact bounded face regions on one solid's BRep, independent of tessellation."""
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class FaceIncidence:
    """Canonical ID tables only; no geometry or visibility is cached."""
    face_edges: MappingProxyType
    incident_faces: MappingProxyType
    non_manifold: bool

    @classmethod
    def build(cls, face_edges):
        incidence = defaultdict(list)
        face_edges = {face: frozenset(edges) for face, edges in face_edges.items()}
        for face, edges in face_edges.items():
            for edge in edges:
                incidence[edge].append(face)
        return cls(MappingProxyType(face_edges),
                   MappingProxyType({edge: tuple(faces) for edge, faces in incidence.items()}),
                   any(len(faces) > 2 for faces in incidence.values()))

    def flood(self, seed, boundary_edges):
        """Return the seed side of an exact complete, non-leaking cut."""
        if seed not in self.face_edges or not boundary_edges:
            raise ValueError('Select one solid face and Ctrl-click its boundary edges.')
        incidence = self.incident_faces
        if any(len(incidence.get(edge, ())) != 2 for edge in boundary_edges):
            raise ValueError('Each boundary edge must join two faces of the seed body.')
        if self.non_manifold:
            raise ValueError('The seed body has non-manifold face adjacency.')

        reached, queue = {seed}, deque([seed])
        while queue:
            face = queue.popleft()
            for edge in self.face_edges[face] - boundary_edges:
                for adjacent in incidence[edge]:
                    if adjacent not in reached:
                        reached.add(adjacent)
                        queue.append(adjacent)
        # A leak reconnects both sides, while an unrelated picked edge touches
        # neither side. Every picked edge must separate the region and complement.
        if any(sum(face in reached for face in incidence[edge]) != 1 for edge in boundary_edges):
            raise ValueError('The boundary is open, leaks, or includes edges outside the seed region.')
        return reached


    def flood_to_faces(self, seed, barrier_faces):
        """Stop the region at selected native faces, excluding the barriers."""
        barriers=frozenset(barrier_faces)
        if seed not in self.face_edges or not barriers or seed in barriers:
            raise ValueError('Choose a seed and at least one different boundary face.')
        if not barriers <= self.face_edges.keys():
            raise ValueError('Every boundary face must belong to the seed body.')
        if self.non_manifold:
            raise ValueError('The seed body has non-manifold face adjacency.')
        reached,queue={seed},deque([seed])
        cut=set()
        adjacent_barriers=set()
        while queue:
            face=queue.popleft()
            for edge in self.face_edges[face]:
                for adjacent in self.incident_faces[edge]:
                    if adjacent in barriers:
                        cut.add(edge)
                        adjacent_barriers.add(adjacent)
                    elif adjacent not in reached:
                        reached.add(adjacent)
                        queue.append(adjacent)
        if adjacent_barriers!=barriers or not cut:
            raise ValueError('Some boundary faces do not touch the seed region.')
        # Independently replay the derived native edge cut. No face ordinal
        # can become an invented barrier or leave a leak in the boundary.
        if self.flood(seed,cut)!=reached:
            raise ValueError('The boundary faces do not define one complete cut.')
        return reached,frozenset(cut)


def flood_faces(seed, face_edges, boundary_edges):
    """One-off graph walk used when there is no canonical BRep snapshot."""
    return FaceIncidence.build(face_edges).flood(seed, boundary_edges)


def build_native_incidence(face_ids, canonical_faces, canonical_edge_ids):
    # Exact native edge identity, not proximity or a triangle edge. Refuse
    # the entire table if a modeled edge cannot be resolved unambiguously.
    face_edges = {}
    for face_id in face_ids:
        indices = [canonical_edge_ids.get(edge) for edge in canonical_faces[face_id].edges()]
        if any(index is None for index in indices):
            raise ValueError('Some edges of the seed body have no unique selection identity.')
        face_edges[face_id] = indices
    return FaceIncidence.build(face_edges)


class SeedBoundaryIncidenceCache:
    """Bounded per-scene LRU scoped to the exact canonical topology and IDs."""

    def __init__(self, capacity=4):
        self.capacity = capacity
        self._entries = OrderedDict()
        self._source = ()

    def clear(self):
        self._entries.clear()
        self._source = ()

    def for_body(self, topology, owner, canonical_faces, canonical_edge_ids):
        source = (topology, canonical_faces, canonical_edge_ids)
        if len(self._source) != len(source) or any(a is not b for a, b in zip(self._source, source)):
            self.clear()
            self._source = source
        if owner not in self._entries:
            self._entries[owner] = build_native_incidence(topology[2][owner], canonical_faces, canonical_edge_ids)
            if len(self._entries) > self.capacity:
                self._entries.popitem(last=False)
        self._entries.move_to_end(owner)
        return self._entries[owner]


def _solid_incidence(manager,seed,visible_faces):
    topology = manager._cached_solid_topology()
    if topology is None or not 0 <= seed < len(topology[1]) or int(topology[1][seed]) < 0:
        raise ValueError('The seed must belong to exactly one solid body.')
    owner = int(topology[1][seed])
    if seed not in visible_faces:
        raise ValueError('The seed face and its enclosed region must be visible.')
    manager._cache_body_topology()
    incidence = manager._seed_boundary_cache.for_body(topology, owner, manager._body_faces, manager._edge_ids)
    return topology,owner,incidence


def _validate_visible_region(topology,owner,faces,visible_faces):
    if any(int(topology[1][face]) != owner for face in faces):
        raise ValueError('The enclosed region contains faces shared by more than one body.')
    # Visibility and requested boundaries are never cached. A visibility
    # change can't create a false cut or resurrect a formerly visible result.
    if not faces <= visible_faces:
        raise ValueError('The seed face and its enclosed region must be visible.')
    return faces


def solid_region(manager,seed,boundary_edges,visible_faces):
    topology,owner,incidence=_solid_incidence(manager,seed,visible_faces)
    faces=incidence.flood(seed,set(boundary_edges))
    return _validate_visible_region(topology,owner,faces,visible_faces)


def solid_region_to_faces(manager,seed,barrier_faces,visible_faces):
    topology,owner,incidence=_solid_incidence(manager,seed,visible_faces)
    barriers=frozenset(barrier_faces)
    if not barriers<=visible_faces:
        raise ValueError('Every boundary face must be visible.')
    if any(type(face) is not int or not 0<=face<len(topology[1])
           or int(topology[1][face])!=owner for face in barriers):
        raise ValueError('Every boundary face must belong to the seed body.')
    faces,cut=incidence.flood_to_faces(seed,barriers)
    return _validate_visible_region(topology,owner,faces,visible_faces),cut


def native_boundary_wire(face, canonical_edge_ids, picked):
    """Expand a reviewed edge to its sole exact, closed wire on that face."""
    candidates = []
    for wire in face.wires():
        members = [canonical_edge_ids.get(edge) for edge in wire.edges()]
        if picked not in members:
            continue
        if not wire.is_closed or None in members or len(members) != len(set(members)):
            raise ValueError('This edge does not belong to one uniquely closed face contour.')
        candidates.append(frozenset(members))
    if len(candidates) != 1:
        raise ValueError('This edge does not belong to one uniquely closed face contour.')
    return candidates[0]
