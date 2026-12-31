"""Prepare continuous contact constraints once for a fixed-orientation drag."""

from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from math import gcd, lcm

from UI.model.cylinder_translation_contact import INCOMPATIBLE_AXES, ContactCylinder, _parallel, cylinder_contact_entry
from UI.model.oriented_box_contact import OrientedBox
from UI.model.sphere_translation_contact import ContactSphere, sphere_contact_entry


_XYZ = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
_OVERLAP = 'Contact motion is unavailable because the components already overlap.'


def _integers(values):
    """Clear denominators without rounding any of the certified input values."""
    ratios = tuple(v.as_integer_ratio() for v in values)
    scale = lcm(*(d for _, d in ratios))
    return tuple(n * (scale // d) for n, d in ratios)


def _dot(a, b):
    return a[0]*b[0] + a[1]*b[1] + a[2]*b[2]


def _cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])


@lru_cache(maxsize=128)
def _box_frame(box):
    # Each half edge contributes its projected length to the support of
    # the box. Scale the entire frame together so even tiny crosses survive.
    edges = (Fraction(span) * Fraction(v) for span, axis in zip(box.half_lengths, box.axes, strict=True)
             for v in axis)
    data = _integers((*box.center, *edges, 1))
    return data[:3], (data[3:6], data[6:9], data[9:12]), data[-1]


def _box_slabs(first, second):
    a, left, da = _box_frame(first)
    b, right, db = _box_frame(second)
    delta = tuple(y*da - x*db for x, y in zip(a, b, strict=True))
    # Continuous separating axes: six face normals and nine edge crosses.
    normals = tuple(_cross(frame[i], frame[(i + 1) % 3]) for frame in (left, right) for i in range(3))
    seen = set()
    for axis in (*normals, *(_cross(u, v) for u in left for v in right)):
        divisor = gcd(*axis)
        if not divisor:
            continue
        axis = tuple(v // divisor for v in axis)
        if axis in seen or tuple(-v for v in axis) in seen:
            continue
        seen.add(axis)
        center = _dot(axis, delta)
        radius = (db * sum(abs(_dot(axis, edge)) for edge in left)
                  + da * sum(abs(_dot(axis, edge)) for edge in right))
        yield (*(v*da*db for v in axis), center - radius, center + radius)


def oriented_slabs(first, second, offset):
    for x, y, z, low, high in _box_slabs(first, second):
        yield low, high, _dot((x, y, z), offset)


def _curve_slabs(first, second):
    """Necessary intervals in the frame translated to the first body's center."""
    if isinstance(first, OrientedBox) or isinstance(second, OrientedBox):
        box, other = (first, second) if isinstance(first, OrientedBox) else (second, first)
        axes = tuple(tuple(map(Fraction, axis)) for axis in box.axes)
        reach = [other.radius] * 3
        if isinstance(other, ContactCylinder):
            scale = max(other.half_height, other.radius, *box.half_lengths)
            aligned = [i for i, axis in enumerate(box.axes) if _parallel(other.axis, axis, scale)]
            if len(aligned) != 1:
                raise ValueError(INCOMPATIBLE_AXES)
            reach[aligned[0]] = other.half_height
        extents = tuple(Fraction(h) + Fraction(r) for h, r in zip(box.half_lengths, reach, strict=True))
    else:
        axes = _XYZ
        radius = Fraction(first.radius) + Fraction(second.radius)
        extents = (radius,) * 3
        if isinstance(first, ContactCylinder):
            scale = max(first.half_height, second.half_height, first.radius, second.radius)
            if not _parallel(first.axis, second.axis, scale):
                raise ValueError(INCOMPATIBLE_AXES)
            # The cylinder solver projects onto the plane normal to the
            # first axis. Add the maximum axial contribution per coordinate.
            axis = tuple(map(Fraction, first.axis))
            axial = (Fraction(first.half_height) + Fraction(second.half_height)) / _dot(axis, axis)
            extents = tuple(radius + abs(v) * axial for v in axis)
    for axis, radius in zip(axes, extents, strict=True):
        center = _dot(axis, second.center)
        yield _integers((*axis, center - radius, center + radius))


@dataclass(frozen=True)
class PreparedPair:
    creation: str
    name: str
    slabs: tuple[tuple[int, int, int, int, int], ...]
    curved: tuple = ()


def _curve_entry(first, second, offset):
    if isinstance(first, ContactCylinder) or isinstance(second, ContactCylinder):
        return cylinder_contact_entry(first, second, offset)
    return sphere_contact_entry(first, second, offset)


def _prepare_pair(first, second, creation, name):
    curved = ()
    if isinstance(first, (ContactCylinder, ContactSphere)) or isinstance(second, (ContactCylinder, ContactSphere)):
        delta = tuple(Fraction(b) - Fraction(a) for a, b in zip(first.center, second.center, strict=True))
        curved = replace(first, center=(0, 0, 0)), replace(second, center=delta)
        slabs = tuple(_curve_slabs(*curved))
    elif isinstance(first, OrientedBox):
        slabs = tuple(_box_slabs(first, second))
    else:
        slabs = tuple(_integers((*axis, Fraction(f0) - Fraction(a1), Fraction(f1) - Fraction(a0)))
                      for axis, a0, a1, f0, f1 in zip(_XYZ, *first, *second, strict=True))
    if (all(low < 0 < high for _, _, _, low, high in slabs)
            and (not curved or _curve_entry(*curved, (0, 0, 0))[1])):
        raise ValueError(_OVERLAP)
    return PreparedPair(creation, name, slabs, curved)


def prepare_pairs(pairs):
    # Equal relative geometry occurs often in repeated rows of an assembly.
    # These pairs have identical entries for every drag vector. Retain the
    # same tie-break by creation id as an exhaustive sweep.
    distinct = {}
    for spec in pairs:
        pair = _prepare_pair(*spec)
        key = pair.slabs, pair.curved
        if key not in distinct or pair.creation < distinct[key].creation:
            distinct[key] = pair
    return tuple(distinct.values())


def _entry(slabs, motion):
    """Intersect low < t * (axis dot offset) < high with [0, 1].

    Compare ratios by cross multiplication. Most body pairs miss, so only
    construct a Fraction for a nonempty interval, never for individual axes.
    """
    dx, dy, dz, scale = motion
    start, start_den, end, end_den = 0, 1, 1, 1
    for x, y, z, low, high in slabs:
        speed = x*dx + y*dy + z*dz
        if not speed:
            if not low < 0 < high:
                return None
            continue
        if speed < 0:
            low, high, speed = -high, -low, -speed
        low *= scale
        high *= scale
        if low * start_den > start * speed:
            start, start_den = low, speed
        if high * end_den < end * speed:
            end, end_den = high, speed
        if start * end_den >= end * start_den:
            return None
    return Fraction(start, start_den)


def first_contact(pairs, offset):
    motion = _integers((*offset, 1))
    nearest = None
    candidates = []
    for pair in pairs:
        entry = _entry(pair.slabs, motion)
        if entry is None:
            continue
        if pair.curved:
            candidates.append((entry, pair))
        elif nearest is None or (entry, pair.creation) < nearest[:2]:
            nearest = entry, pair.creation, pair.name
    if candidates:
        exact = tuple(map(Fraction, offset))
        for earliest, pair in sorted(candidates, key=lambda row: (row[0], row[1].creation)):
            if nearest is not None and earliest > nearest[0]:
                break
            # A later tie cannot change the blocker. Restrict its search to
            # the already certified free prefix, avoiding repeated bisection
            # on parallel rows of spheres or cylinders with the same stop.
            if nearest is not None and pair.creation >= nearest[1]:
                if earliest >= nearest[0]:
                    continue
                entry, _ = _curve_entry(*pair.curved, tuple(v * nearest[0] for v in exact))
                if entry is not None:
                    entry *= nearest[0]
            else:
                entry, _ = _curve_entry(*pair.curved, exact)
            if entry is not None and (nearest is None or (entry, pair.creation) < nearest[:2]):
                nearest = entry, pair.creation, pair.name
    return (nearest[0], nearest[2]) if nearest else (None, None)
