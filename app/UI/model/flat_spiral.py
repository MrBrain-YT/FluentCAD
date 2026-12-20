"""Planar Archimedean centerline and a constant native swept section."""

from dataclasses import dataclass
import math

import build123d as cad


SPIRAL_MODE = 'flat_spiral'
SPIRAL_MAX_TURNS = 8.
_PATH_TOLERANCE = .002


@dataclass(frozen=True)
class SpiralDimensions:
    turns: float
    pitch: float

    @property
    def growth(self):
        return self.turns * self.pitch


def spiral_dimensions(turns, pitch):
    if (type(turns) not in (int, float) or not math.isfinite(turns)
            or not .05 <= turns <= SPIRAL_MAX_TURNS):
        raise ValueError('Flat spiral supports 0.05–8 turns.')
    if (type(pitch) not in (int, float) or not math.isfinite(pitch)
            or not .001 <= pitch <= 10000.):
        raise ValueError('Enter a positive radial pitch of at most 10,000 mm.')
    return SpiralDimensions(float(turns), float(pitch))


def _validate_spacing(dims, radius, half):
    width = 2 * half + 4 * _PATH_TOLERANCE
    if radius <= 2 * width:
        raise ValueError('The initial spiral radius is too small for this section.')
    # Neighbors a full revolution apart differ radially by a full pitch.
    # Before then, compare both the radial gap and the angular chord.
    # A sampled bound includes a Lipschitz allowance for unsampled gaps.
    if dims.turns >= 1. and dims.pitch <= width:
        raise ValueError('Radial pitch must exceed the section size.')
    stop = min(math.tau, math.tau * dims.turns)
    first = math.pi / 2
    if stop < first:
        return
    slope = dims.pitch / math.tau
    count = 384
    step = (stop - first) / count
    bounds = []
    for i in range(count + 1):
        gap = first + i * step
        bounds.append(math.hypot(slope * gap, 2 * radius * math.sin(gap / 2)))
    if min(bounds) - math.hypot(slope, radius) * step / 2 <= width:
        raise ValueError('The spiral ends or neighboring turns are too close.')


def spiral_path(frame, dimensions, radius, half, left=False):
    """Return one C2 spline preserving exact endpoints and tangent directions.

    The curve approximates the analytic centerline; do not model it as a
    collection of arcs or advertise it as an exact conic.
    """
    if type(left) is not bool:
        raise ValueError('Choose a valid spiral direction.')
    _validate_spacing(dimensions, radius, half)
    length = dimensions.turns * math.tau
    rate = dimensions.pitch / math.tau
    sign = -1. if left else 1.

    def local(q):
        r = radius + rate * q
        a = sign * q
        c, s = math.cos(a), math.sin(a)
        return (r * c, r * s), (rate * c - sign * r * s, rate * s + sign * r * c)

    def tangent(q):
        _, (x, y) = local(q)
        return frame.x_dir * x + frame.y_dir * y

    def point(q):
        return frame.from_local_coords(local(q)[0])

    # Pick a small enough interval for the outermost turn, then check the
    # native interpolation at interior angular positions as well.
    count = max(6, math.ceil(length / .14))
    while count <= 1536:
        params = [length * i / count for i in range(count + 1)]
        curve = cad.Edge.make_spline([point(q) for q in params], parameters=params,
                                     tangents=[tangent(0.), tangent(length)], scale=False)
        from OCP.BRepAdaptor import BRepAdaptor_Curve

        evaluator = BRepAdaptor_Curve(curve.wrapped)
        if all((cad.Vector(evaluator.Value(a + (b - a) * f)) - point(a + (b - a) * f)).length <= _PATH_TOLERANCE
               for a, b in zip(params, params[1:]) for f in (.25, .5, .75)):
            return curve, point(0.), tangent(0.).normalized()
        count *= 2
    raise ValueError('The requested spiral size cannot be represented within the path tolerance.')
