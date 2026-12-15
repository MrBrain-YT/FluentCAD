"""Exact root-axis motion shared by component previews and history."""
from dataclasses import dataclass

import build123d as cad


MAX_COORD = 1_000_000.
MAX_ANGLE = 360.
ZERO = (0., 0., 0.)


def _triplet(value, limit):
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(type(n) not in (int, float) or not -limit <= n <= limit for n in value)):
        raise ValueError('Enter three finite coordinates or angles within the supported range.')
    return tuple(float(n) for n in value)


def same_world_placement(first, second):
    left, right = (pose.wrapped.Transformation() for pose in (first, second))
    return all(abs(left.Value(row, col) - right.Value(row, col)) <= (1.e-8 if col == 4 else 1.e-12)
               for row in (1, 2, 3) for col in (1, 2, 3, 4))


@dataclass(frozen=True)
class RootRigidMotion:
    translation: tuple = ZERO
    rotation: tuple = ZERO
    pivot: tuple = ZERO

    def __post_init__(self):
        for key, limit in (('translation', MAX_COORD), ('rotation', MAX_ANGLE), ('pivot', MAX_COORD)):
            object.__setattr__(self, key, _triplet(getattr(self, key), limit))

    @classmethod
    def from_data(cls, args):
        if (not isinstance(args, dict) or set(args) != {'translation', 'rotation', 'pivot'}
                or any(not isinstance(v, list) for v in args.values())):
            raise ValueError('Invalid rigid component position.')
        return cls(**args)

    def to_data(self):
        return {key: list(getattr(self, key)) for key in ('translation', 'rotation', 'pivot')}

    def world_pivot(self):
        return tuple(a + b for a, b in zip(self.pivot, self.translation, strict=True))

    def location(self):
        return cad.Pos(*self.world_pivot()) * cad.Rot(*self.rotation) * cad.Pos(*(-v for v in self.pivot))

    def is_stationary(self):
        return same_world_placement(self.location(), cad.Location())

    def relative_to(self, previous):
        return self.location() * previous.location().inverse()

    def with_pivot(self, pivot, *, preserve_pose=False):
        revised = RootRigidMotion(self.translation, self.rotation, pivot)
        if preserve_pose:
            delta = self.location().position - revised.location().position
            revised = RootRigidMotion(tuple(cad.Vector(*self.translation) + delta), self.rotation, pivot)
        return revised
