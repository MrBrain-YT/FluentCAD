"""Finite cylindrical thread interval measured from the selected hole entry."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface


TAP_SPAN = 'tap_span'
_TOLERANCE = 2.e-6


@dataclass(frozen=True)
class TappedSpan:
    start: float
    length: float

    @property
    def end(self):
        return self.start + self.length


def resolve_tap_span(raw, number):
    if not isinstance(raw, dict) or set(raw) != {'start', 'length'}:
        raise ValueError('Enter the start offset and length of the tapped portion.')
    if any(type(value) not in (int, float, str) for value in raw.values()):
        raise ValueError('Enter a finite start offset and thread length.')
    return {name: number(value) for name, value in raw.items()}


def validate_tap_span(raw, *, thread, depth, through_all, target, head_depth):
    if thread is None or through_all or target is not None:
        raise ValueError('A custom cylindrical thread length needs a Distance tapped hole.')
    resolved = resolve_tap_span(raw, lambda value: value)
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in resolved.values()):
        raise ValueError('Enter a finite start offset and thread length.')
    window = TappedSpan(**resolved)
    if window.start < 0 or window.length < thread.pitch or window.end > depth + _TOLERANCE:
        raise ValueError('The tapped portion must stay inside the hole and span at least one full turn.')
    if window.start < head_depth - _TOLERANCE:
        raise ValueError('Start the tapped portion below the countersink or counterbore.')
    if window.length > 200 * thread.pitch:
        raise ValueError('The tapped portion is limited to 200 revolutions.')
    return window


def _full_cylindrical_wall(face):
    adaptor = BRepAdaptor_Surface(face.wrapped)
    if abs(adaptor.LastUParameter() - adaptor.FirstUParameter() - math.tau) > 1e-7:
        return False
    # A full periodic parameter bound alone would also accept a wall
    # pierced by a side hole. Require exactly two complete circular rims.
    edges = list(face.edges())
    rings = [edge for edge in edges if edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed]
    return (len(rings) == 2 and len(edges) == 3
            and sum(edge.geom_type == cad.GeomType.LINE for edge in edges) == 1)


def resolve_tapped_walls(before, after, frames, thread, diameter, left, window):
    """Match each requested interval to exactly one wholly drilled body wall."""
    from UI.model.drilled_thread_trace import drilled_thread_walls

    walls = []
    for frame in frames:
        candidates = drilled_thread_walls(before, after, [frame], radius=diameter / 2, pitch=thread.pitch,
                                          left=left)
        hits = [record for record in candidates if record.first <= window.start + _TOLERANCE
                and record.last >= window.end - _TOLERANCE and _full_cylindrical_wall(record.face)]
        if len(hits) != 1:
            raise ValueError('The tapped portion needs one complete cylindrical bore wall for each center.')
        if any(hits[0].face.is_same(previous.face) for previous in walls):
            raise ValueError('Choose distinct centers for the custom tapped portions.')
        walls.append(hits[0])
    return tuple(walls)


def cut_tapped_wall(solid, wall, window, designation, tolerance, *, standard, thread_class_profile=None):
    from UI.model.solid_details import thread_cylinder, thread_face

    axis, _, _ = thread_cylinder(wall.face)
    same_direction = axis.direction.dot(wall.frame.z_dir) > 0.
    local = cad.Plane(axis.position, z_dir=axis.direction if same_direction else -axis.direction)
    low = local.to_local_coords(wall.face).bounding_box().min.Z
    start_world = wall.frame.origin + wall.frame.z_dir * window.start
    offset = max(0., local.to_local_coords(start_world).Z - low)
    result = thread_face(solid, wall.face, None, None, offset=offset, length=window.length, left=wall.left,
                         designation=designation, tolerance=tolerance, standard=standard, reverse=not same_direction,
                         thread_class_profile=thread_class_profile)
    if len(result.solids()) != 1 or not result.is_valid or solid.volume - result.volume <= 1e-8:
        raise ValueError('The custom tapped portion did not cut one valid solid.')
    return result


def cut_tapped_walls(part, walls, window, designation, tolerance, *, standard, thread_class_profile=None):
    solids = list(part.solids())
    for wall in walls:
        indices = [i for i, body in enumerate(solids) if any(face.is_same(wall.face) for face in body.faces())]
        if len(indices) != 1:
            raise ValueError('A custom tapped bore wall was changed by another cut.')
        index = indices[0]
        solids[index], = cut_tapped_wall(solids[index], wall, window, designation, tolerance, standard=standard,
                                         thread_class_profile=thread_class_profile).solids()
    if len(solids) == 1:
        return solids[0]
    result = cad.Part(solids)
    if not result.is_valid or any(not item.is_same(out) for item, out in zip(solids, result.solids(), strict=True)):
        raise ValueError('Custom tap could not preserve the untargeted bodies.')
    return result
