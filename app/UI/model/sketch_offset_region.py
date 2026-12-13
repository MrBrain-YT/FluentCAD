"""One associative planar region offset with an outer boundary and inner holes."""
from itertools import combinations
import math

import build123d as cad


def _wire(plane, parts):
    wire = cad.Wire([plane.to_local_coords(edge) for edge in parts])
    if not wire.is_closed or not wire.is_valid:
        raise ValueError('A profile offset boundary must remain a valid closed loop.')
    face = cad.Face(wire)
    if not face.is_valid or face.area <= 1e-10:
        raise ValueError('A profile offset boundary collapses or intersects itself.')
    return wire, face


def _region_face(plane, loops):
    from UI.model.sketch_offset import _overlap_bounds

    wires, faces = zip(*(_wire(plane, loop) for loop in loops))
    cache = [[(edge, edge.bounding_box()) for edge in wire.edges()] for wire in wires]
    outer, *holes = faces
    for i, j in combinations(range(len(cache)), 2):
        for edge_a, bounds_a in cache[i]:
            for edge_b, bounds_b in cache[j]:
                if _overlap_bounds(bounds_a, bounds_b) and edge_a.intersect(edge_b):
                    raise ValueError('The offset profile boundaries meet or cross.')
        a, b = wires[i].position_at(.3), wires[j].position_at(.3)
        if i == 0:
            if not outer.is_inside(b):
                raise ValueError('An offset hole falls outside the outer boundary.')
        elif faces[i].is_inside(b) or faces[j].is_inside(a):
            raise ValueError('Offset holes cannot overlap or contain one another.')
    region = cad.Face(wires[0], list(wires[1:]))
    if (not region.is_valid or region.area <= 1e-10 or len(region.inner_wires()) != len(holes)):
        raise ValueError('The offset must preserve the full profile and its holes.')
    return region


def build_offset_region(plane, edges, outer, holes, distance, *, join, match_topology):
    """Positive distance grows material: outer moves out and holes move in."""
    from UI.model.sketch_offset import build_offset_chain

    chains = (outer, *holes)
    all_refs = [name for group in chains for name, _ in group]
    if (not holes or len(holes) > 12 or not 1 <= len(all_refs) <= 128 or
            len(set(all_refs)) != len(all_refs)):
        raise ValueError('Invalid or overlapping profile offset source boundaries.')
    if any(name not in edges or edges[name].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)
           for name in all_refs):
        raise ValueError('A profile with holes needs complete straight or circular source boundaries.')
    try:
        # Validate this too after model edits: a moved source hole cannot turn
        # into a separate island just because its prospective offset is valid.
        initial = _region_face(plane, [[edges[name] for name, _ in chain] for chain in chains])
        groups = [build_offset_chain(plane, edges, chain, distance if index == 0 else -distance,
                                     expected_closed=True, join=join, match_topology=match_topology)
                  for index, chain in enumerate(chains)]
        output = _region_face(plane, [[edge for group in loop for edge in group] for loop in groups])
        if (output.area - initial.area) * distance <= 0:
            raise ValueError('The offset did not move the full profile boundary in the requested direction.')
    except RuntimeError as exc:
        raise ValueError(f'The profile offset could not be rebuilt safely. {exc}') from exc
    # Global source ordinals remain deterministic; a hole always follows the
    # outer boundary and the saved hole order, never kernel wire enumeration.
    return tuple(group for loop in groups for group in loop)


def build_offset_region_sides(plane, edges, sources, holes, distance, *, join, match_topology, both_sides):
    from UI.model.sketch_offset import TOLERANCE, _overlap_bounds

    if not both_sides:
        return ((None, build_offset_region(plane, edges, sources, holes, distance,
                                          join=join, match_topology=match_topology)),)
    if not math.isfinite(distance) or distance <= TOLERANCE:
        raise ValueError('A two-sided offset needs a positive distance.')
    sides = []
    for side, sign in (('plus', 1), ('minus', -1)):
        try:
            groups = build_offset_region(plane, edges, sources, holes, sign * distance,
                                         join=join, match_topology=match_topology)
        except (RuntimeError, ValueError) as exc:
            raise ValueError(f'Two-sided profile offset was not applied: one side cannot be created. {exc}') from exc
        sides.append((side, groups))

    local = [[plane.to_local_coords(edge) for group in groups for edge in group] for _, groups in sides]
    left, right = [[(edge, edge.bounding_box()) for edge in side] for side in local]
    try:
        for a, first in left:
            for b, second in right:
                if _overlap_bounds(first, second) and a.intersect(b):
                    raise ValueError('The two offset profile boundaries meet or cross.')
    except RuntimeError as exc:
        raise ValueError('Could not verify that both offset profile boundaries stay separate.') from exc
    return tuple(sides)
