"""Cosmetic marks on native walls cut by a tapped Hole operation.

A mark never changes export geometry. It belongs to the resulting trimmed
face, not to a reusable XYZ location or to an inferred successor body.
"""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface


# Long sets still build real holes. Mark only a bounded number of walls so
# a very large hole pattern cannot stall the application on display refresh.
_MAX_MARKED_WALLS = 192
_FACE_TOLERANCE = 2.e-6
_NPT_SLOPE = -1 / 32


@dataclass(frozen=True)
class DrilledThreadWall:
    face: cad.Face
    frame: cad.Plane
    radius: float
    slope: float
    pitch: float
    first: float
    last: float
    left: bool

    def trace_lines(self):
        from UI.model.cosmetic_thread import sample_trimmed_thread

        lift = max(1e-5, self.radius * 2e-5)
        direction = -1. if self.left else 1.

        def point_at(distance):
            theta = math.tau * (direction * distance / self.pitch + .11)
            outward = self.frame.x_dir * math.cos(theta) + self.frame.y_dir * math.sin(theta)
            point = (self.frame.origin + self.frame.z_dir * distance
                     + outward * (self.radius + self.slope * distance))
            return self.face.is_inside(point, tolerance=1e-6), tuple(point - outward * lift)

        return sample_trimmed_thread(point_at, self.first, self.last, self.pitch)


def _support_axis(face, slope):
    if slope == 0. and face.geom_type == cad.GeomType.CYLINDER:
        model = BRepAdaptor_Surface(face.wrapped).Cylinder()
    elif slope and face.geom_type == cad.GeomType.CONE:
        model = BRepAdaptor_Surface(face.wrapped).Cone()
        if abs(abs(math.tan(model.SemiAngle())) - abs(slope)) > 1e-8:
            return None
    else:
        return None
    return cad.Vector(model.Location().Coord()), cad.Vector(model.Axis().Direction().Coord())


def _inside_wall(face, support, frame, radius, slope):
    origin, direction = support
    axis = frame.z_dir
    if ((origin - frame.origin).cross(axis).length > _FACE_TOLERANCE
            or abs(abs(axis.dot(direction)) - 1.) > 1e-8):
        return False
    first = face.position_at(.32, .25)
    second = face.position_at(.36, .75)
    for point in (first, second):
        offset = point - frame.origin
        height = offset.dot(axis)
        radial = offset - axis * height
        # The sample is used only to compare exact analytic supports and
        # face orientation, never to guess a matching face after an edit.
        if (abs(radial.length - (radius + height * slope)) > _FACE_TOLERANCE
                or face.normal_at(point).dot(radial) >= 0.):
            return False
    return True


def drilled_thread_walls(before, after, frames, *, radius, pitch, left, taper=False, depth=None):
    slope = _NPT_SLOPE if taper else 0.
    existing = [(face, axis) for face in before.faces() if (axis := _support_axis(face, slope)) is not None]
    candidates = [(face, axis) for face in after.faces() if (axis := _support_axis(face, slope)) is not None]
    walls = []
    # Spatially coincident old native bores cannot be distinguished from
    # a new cut on the same axis. In that case omit the annotation.
    for frame in frames[:_MAX_MARKED_WALLS]:
        if any(_inside_wall(face, axis, frame, radius, slope) for face, axis in existing):
            continue
        for face, axis in candidates:
            if not _inside_wall(face, axis, frame, radius, slope):
                continue
            bounds = frame.to_local_coords(face).bounding_box()
            first = max(0., bounds.min.Z)
            last = bounds.max.Z if depth is None else min(depth, bounds.max.Z)
            if last - first <= _FACE_TOLERANCE or any(face.is_same(record.face) for record in walls):
                continue
            walls.append(DrilledThreadWall(face, frame, radius, slope, pitch, first, last, left))
            if len(walls) == _MAX_MARKED_WALLS:
                return tuple(walls)
    return tuple(walls)
