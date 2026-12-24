"""Verify the conserved boundary of an exact planar face division."""
import math

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse
from OCP.Standard import Standard_Failure

from UI.model.prismatic_face_offset import _solid_boolean

_MAX_BOUNDARY_EDGES = 192
_BOUNDARY_ERROR = 'The cut did not exactly retain the original outer boundary and opening rims.'


def _overlapping_boxes(a, b, tol):
    return all(max(alo, blo) <= min(ahi, bhi)+tol
               for alo, ahi, blo, bhi in zip(a.min, a.max, b.min, b.max, strict=True))


def _verified_union_length(fragments, tol):
    if not fragments:
        return 0.
    if len(fragments) == 1:
        return fragments[0].length
    shape = fragments[0]
    for fragment in fragments[1:]:
        shape = _solid_boolean(BRepAlgoAPI_Fuse, shape, fragment)
    distinct = tuple(shape.edges())
    if not distinct or any(not edge.is_valid or edge.length <= tol for edge in distinct):
        raise ValueError(_BOUNDARY_ERROR)
    return math.fsum(edge.length for edge in distinct)


def verify_native_planar_split_boundary(original, incidence):
    """Match external patch edges to exactly the same covered source boundary.

    The native splitter may subdivide a bore rim where a cut meets it.
    Do not demand identical kernel edge objects or preserve a whole inner
    wire in one patch, but do prove its full curve survives exactly once.
    """
    if original.geom_type != cad.GeomType.PLANE or any(count not in (1, 2) for count in incidence.values()):
        raise ValueError(_BOUNDARY_ERROR)
    source_edges = tuple(original.edges())
    exposed = tuple(edge for edge, count in incidence.items() if count == 1)
    if (not source_edges or not exposed
            or max(len(source_edges), len(exposed)) > _MAX_BOUNDARY_EDGES):
        raise ValueError(_BOUNDARY_ERROR)
    tol = max(2.e-6, 1.e-9*original.bounding_box().size.length)
    bounds = [(new, new.bounding_box()) for new in exposed]
    by_exposed = {edge: [] for edge in exposed}
    try:
        for old in source_edges:
            if old in by_exposed:
                by_exposed[old].append(old.length)
                continue
            found = []
            old_bounds = old.bounding_box()
            for new, box in bounds:
                if new.geom_type != old.geom_type or not _overlapping_boxes(old_bounds, box, tol):
                    continue
                overlapping = _solid_boolean(BRepAlgoAPI_Common, old, new)
                shared = tuple(edge for edge in overlapping.edges() if edge.length > tol)
                if not shared:
                    continue
                found.extend(shared)
                by_exposed[new].append(math.fsum(edge.length for edge in shared))
            # The sum catches double coverage; the fused union additionally
            # rejects overlaps that happen to hide a different missing span.
            if (not math.isclose(math.fsum(piece.length for piece in found), old.length,
                                 rel_tol=5.e-8, abs_tol=tol)
                    or not math.isclose(_verified_union_length(found, tol), old.length,
                                        rel_tol=5.e-8, abs_tol=tol)):
                raise ValueError(_BOUNDARY_ERROR)
        if any(not math.isclose(math.fsum(by_exposed[edge]), edge.length, rel_tol=5.e-8, abs_tol=tol)
               for edge in exposed):
            raise ValueError(_BOUNDARY_ERROR)
    except (RuntimeError, Standard_Failure) as exc:
        raise ValueError(_BOUNDARY_ERROR) from exc
