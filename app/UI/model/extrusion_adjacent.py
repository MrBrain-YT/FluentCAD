"""Exact B-rep termination on a patch of connected target faces."""

from dataclasses import dataclass

import build123d as cad


@dataclass(frozen=True)
class AdjacentFaceLimit:
    solid: cad.Solid
    seed_index: int


def _intersection_area(face, other):
    common = face.intersect(other)
    return sum(part.area for part in common.faces()) if common is not None else 0.


def _overlap(a, b):
    return not any(getattr(a.max, axis) + 1.e-6 < getattr(b.min, axis)
                   or getattr(b.max, axis) + 1.e-6 < getattr(a.min, axis)
                   for axis in 'XYZ')


def _check_contact(tool, limit, axis):
    geometry = limit.solid.faces()
    target = [(i, f, f.bounding_box()) for i, f in enumerate(geometry)]
    contact = set()
    ends = 0
    for face in tool.faces():
        # A step riser parallel to the extrusion direction is not an end
        # cap, but contacting it can connect two caps at different heights.
        alignment = face.normal_at().dot(axis)
        if alignment < -1.e-7:
            continue
        required = alignment > 1.e-7
        bounds = face.bounding_box()
        tolerance = max(1.e-7, face.area * 1.e-6)
        covered = 0.
        for index, support, support_bounds in target:
            if _overlap(bounds, support_bounds):
                area = _intersection_area(face, support)
                if area > 1.e-9:
                    covered += area
                    contact.add(index)
        if required:
            ends += 1
            if abs(covered - face.area) > tolerance:
                raise ValueError('The selected face and its neighbors must cover the entire profile.')
    if not ends or limit.seed_index not in contact:
        raise ValueError('The selected face must touch the extrusion end.')
    edges = {index: set(geometry[index].edges()) for index in contact}
    connected = {limit.seed_index}
    queue = [limit.seed_index]
    while queue:
        current = queue.pop()
        for candidate in contact - connected:
            if not edges[current].isdisjoint(edges[candidate]):
                connected.add(candidate)
                queue.append(candidate)
    if connected != contact:
        raise ValueError('The extrusion reaches disconnected target faces. Select a connected face patch.')


def extrude_to_adjacent_faces(profile, direction, limit):
    """Take the continuous start-side piece and require a connected cap.

    A long prism alone could also bridge blind holes or disconnected target
    islands; an uncovered artificial end or unrelated cap is rejected.
    """
    axis = cad.Vector(direction)
    solid = limit.solid
    tolerance = max(1.e-7, profile.area * 1.e-6)
    overlap = _intersection_area(profile.translate(axis * 1.e-6), solid)
    if overlap > tolerance and abs(overlap - profile.area) > tolerance:
        raise ValueError('The profile partly intersects the target body at the start.')
    frame = cad.Plane(profile.center(), z_dir=axis)
    length = frame.to_local_coords(solid).bounding_box().max.Z
    if length <= 1.e-7:
        raise ValueError('The selected face must be ahead of the profile. Try Flip direction.')
    try:
        prism = cad.Solid.extrude(profile, axis * (length + max(1.e-5, length * 1.e-6)))
        clipped = prism.intersect(solid) if overlap > tolerance else prism.cut(solid)
        parts = clipped.solids() if isinstance(clipped, cad.Shape) else [
            part for fragment in clipped or () for part in fragment.solids()]
        continuous = [part for part in parts if _intersection_area(profile, part) >= profile.area - tolerance]
        if len(continuous) != 1:
            raise ValueError('The selected face does not bound a continuous extrusion from the entire profile.')
        tool = continuous[0]
        _check_contact(tool, limit, axis)
    except (RuntimeError, IndexError) as exc:
        raise ValueError('Could not terminate the extrusion on a connected group of target faces.') from exc
    return tool
