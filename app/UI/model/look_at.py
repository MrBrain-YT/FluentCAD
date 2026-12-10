"""Look At target orientation for planar geometry and straight lines."""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class LookTarget:
    center: tuple
    normal: tuple
    up: tuple | None = None

    @classmethod
    def from_face(cls, face):
        if face.geom_type.name == 'PLANE':
            return cls(tuple(face.center()), tuple(face.normal_at()))
        return None

    @classmethod
    def from_line(cls, center, start, end, view_normal):
        horizontal = _unit(np.subtract(end, start))
        if horizontal is None:
            return None
        # Resolve the otherwise ambiguous perpendicular view in the direction
        # closest to the current camera. Make a deterministic choice end-on.
        normal = np.asarray(view_normal, dtype=float)
        normal = _unit(normal - np.dot(normal, horizontal) * horizontal)
        if normal is None:
            axis = np.eye(3)[np.argmin(np.abs(horizontal))]
            normal = _unit(axis - np.dot(axis, horizontal) * horizontal)
        return cls(tuple(center), tuple(normal), tuple(np.cross(normal, horizontal)))

    def camera_axes(self):
        normal = _unit(self.normal)
        if normal is None:
            raise ValueError('The selected geometry has no viewing direction.')
        hint = np.asarray(self.up if self.up is not None
                          else ((0., 0., 1.) if abs(normal[2]) < .9 else (0., 1., 0.)))
        up = _unit(hint - np.dot(hint, normal) * normal)
        if up is None:
            raise ValueError('The selected geometry has no viewing direction.')
        return normal, up


def _unit(values):
    direction = np.asarray(values, dtype=float)
    length = np.linalg.norm(direction)
    return direction / length if length > 1e-9 and np.isfinite(length) else None
