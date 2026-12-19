"""Continuous strict-volume overlap intervals for world-axis rectangular boxes."""
from dataclasses import dataclass
from fractions import Fraction
from itertools import product

from UI.model.oriented_box_contact import oriented_box


@dataclass(frozen=True)
class OverlapInterval:
    start: Fraction
    end: Fraction
    includes_start: bool
    includes_end: bool


@dataclass(frozen=True)
class SlabContact:
    overlap: OverlapInterval | None


def exact_box_bounds(body):
    oriented_box(body)
    # Real CAD vertices, not padded rendering bounds. Require exactly two
    # stored levels per world coordinate; near-aligned rotations are rejected.
    points = tuple(tuple(vertex.center()) for vertex in body.vertices())
    coordinates = tuple(sorted(set(values)) for values in zip(*points, strict=True))
    if any(len(axis) != 2 for axis in coordinates) or set(points) != set(product(*coordinates)):
        raise ValueError('The box is not aligned to the world XYZ axes.')
    return tuple(axis[0] for axis in coordinates), tuple(axis[1] for axis in coordinates)


def _contact_for_slabs(slabs):
    """Intersect all strict open slabs with the closed time interval [0, 1]."""
    start, end = Fraction(0), Fraction(1)
    include_start = include_end = True
    for low, high, velocity in slabs:
        low, high, velocity = map(Fraction, (low, high, velocity))
        if low >= high:
            return SlabContact(None)
        if not velocity:
            if not low < 0 < high:
                return SlabContact(None)
            continue
        lower, upper = sorted((low / velocity, high / velocity))
        if lower >= start:
            start, include_start = lower, False
        if upper <= end:
            end, include_end = upper, False
        if start >= end:
            return SlabContact(None)
    return SlabContact(OverlapInterval(start, end, include_start, include_end))
