"""Finite directed trim witnesses for bounded generic face/face sections.

Catalog slots are ephemeral. A caller that persists a witness must pin the
owning native edges and resolve them into the current catalogs before replay.
"""
from dataclasses import dataclass
from math import isfinite

import build123d as cad
from OCP.BRep import BRep_Tool

_WITNESS_MM = 2.e-6
_AMBIGUITY_MM = 8.e-6
_MAX_EDGES = 128
_MAX_BRANCHES = 16
_OWNER_ERROR = 'The section endpoint has no unique interior physical trim owner.'
_ROLE_ERROR = 'The section no longer matches the original ordered directed trim owners.'


@dataclass(frozen=True, slots=True)
class DirectedTrimRole:
    start: tuple[int, int]
    end: tuple[int, int]


@dataclass(frozen=True, slots=True)
class OwnedSectionBranch:
    role: DirectedTrimRole
    edge: cad.Edge


def section_trim_catalog(face):
    """Use physical face edges only, not the artificial seams in periodic charts."""
    if not isinstance(face, cad.Face) or not face.is_valid:
        raise ValueError('Choose an original valid trimmed section support.')
    edges = tuple(edge for edge in face.edges()
                  if not BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped)
                  and not BRep_Tool.Degenerated_s(edge.wrapped))
    if not 1 <= len(edges) <= _MAX_EDGES:
        raise ValueError('Choose a bounded face with a finite physical trim catalog.')
    return edges


def _owner(point, catalogs):
    if not all(isfinite(value) for value in point):
        raise ValueError(_OWNER_ERROR)
    vertex = cad.Vertex(*point)
    nearby = []
    for operand, bounds in enumerate(catalogs):
        for slot, edge in enumerate(bounds):
            distance = edge.distance_to(vertex)
            if distance <= _AMBIGUITY_MM:
                nearby.append((operand, slot, edge, distance))
    if len(nearby) != 1 or nearby[0][3] > _WITNESS_MM:
        raise ValueError(_OWNER_ERROR)
    operand, slot, edge, _ = nearby[0]
    # Even a sole candidate at a periodic edge's artificial start/end is not
    # asserted to have an unambiguous interior trim owner in this mode.
    vertices = edge.vertices()
    if not vertices or any((item.center() - point).length <= _AMBIGUITY_MM for item in vertices):
        raise ValueError(_OWNER_ERROR)
    return operand, slot


def directed_open_branch_owners(pieces, catalogs, *, expected=None):
    """Verify bounded open native edges and order by exact directed owner pair.

    Reordering of section-builder output is harmless when each branch owns a
    unique directed pair. A vanished, swapped, reversed or ambiguous pair is
    refused; this intentionally does not handle closed loops or multi-edge chains.
    """
    if not isinstance(catalogs, (tuple, list)) or len(catalogs) != 2 or any(
            not isinstance(edges, (tuple, list)) or not 1 <= len(edges) <= _MAX_EDGES
            or any(not isinstance(edge, cad.Edge) or not edge.is_valid for edge in edges)
            for edges in catalogs):
        raise ValueError('Choose the two verified physical trim catalogs.')
    branches = tuple(pieces)
    if not 1 <= len(branches) <= _MAX_BRANCHES:
        raise ValueError('Choose one to sixteen bounded open section branches.')
    found = {}
    for branch in branches:
        if (not isinstance(branch, cad.Edge) or not branch.is_valid or branch.is_closed
                or branch.length <= _AMBIGUITY_MM or len(branch.vertices()) != 2):
            raise ValueError('Trim ownership needs an open native section edge.')
        start, end = (_owner(branch.position_at(station), catalogs) for station in (0., 1.))
        role = DirectedTrimRole(start, end)
        if role in found or start == end:
            raise ValueError('Separate section branches need different directed physical trim pairs.')
        found[role] = OwnedSectionBranch(role, branch)
    if expected is None:
        return tuple(sorted(found.values(), key=lambda witness: (witness.role.start, witness.role.end)))
    if (not isinstance(expected, (tuple, list)) or any(not isinstance(role, DirectedTrimRole) for role in expected)
            or len(expected) != len(found) or len(set(expected)) != len(found) or set(expected) != set(found)):
        raise ValueError(_ROLE_ERROR)
    return tuple(found[role] for role in expected)
