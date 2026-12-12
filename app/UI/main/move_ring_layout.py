"""Keep rotation controls independently pickable without moving their pivot."""

import math

import numpy as np


def move_ring_layout(project, center, radius, bases, angles, ratio, previous, active, priority):
    """Offset only crowded visual handles, in their real rotation planes.

    Reserve slightly more than the two 9px hit radii in logical pixels.
    The active arc keeps its press-time offset so mouse delta is unchanged.
    """
    accepted = [(np.asarray(project(center))[:2], 17. * ratio)]
    separation = 20. * ratio
    offsets = {}
    order = list(bases)
    front = active or priority
    if front in bases:
        order.remove(front)
        order.insert(0, front)

    def endpoint(key, offset):
        angle = angles[key] + offset
        u, v = bases[key]
        return np.asarray(project(center + radius * (math.cos(angle) * u + math.sin(angle) * v)))[:2]

    for key in order:
        initial = endpoint(key, 0.)
        def fits(point):
            return all(np.dot(delta := point - other, delta) >= gap ** 2 for other, gap in accepted)

        if key == active:
            offset = previous.get(key, 0.)
            point = endpoint(key, offset) if offset else initial
        elif fits(initial):
            offset, point = 0., initial
        else:
            # Search in the last used direction first to avoid snapping to the
            # opposite side while the other ring passes across this one.
            sign = -1. if previous.get(key, 0.) < 0 else 1.
            offset, point = 0., initial
            for direction in (sign, -sign):
                last = 0.
                for step in range(1, 10):
                    outer = direction * math.radians(step * 12.)
                    candidate = endpoint(key, outer)
                    if fits(candidate):
                        # Refine the first clear interval for a smooth, small shift.
                        for _ in range(8):
                            half = (last + outer) / 2.
                            trial = endpoint(key, half)
                            if fits(trial):
                                outer, candidate = half, trial
                            else:
                                last = half
                        offset, point = outer, candidate
                        break
                    last = outer
                if offset:
                    break
        offsets[key] = offset
        accepted.append((point, separation))
    return offsets
