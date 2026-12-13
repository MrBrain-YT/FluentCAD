"""Pattern handle positions reflect actual spacing, quantity and angular modes."""
import math

import numpy as np

from UI.model.sketch_pattern import RECTANGULAR_DEFAULTS, rectangular_direction, rectangular_pattern_layout
from UI.model.sketch_viewport_grips import ViewportDraftGrips, draft_grip, _vector


def rectangular_grips(plane, reference, second, values, origin, screen_size):
    """Distance is measured from the seed, respecting Extent and Symmetric."""
    x_indices, y_indices, dx, dy = rectangular_pattern_layout(values)
    options = values[4:] or RECTANGULAR_DEFAULTS
    u = rectangular_direction(reference)
    v = plane.z_dir.cross(u).normalized() if second is None else rectangular_direction(second)
    if u.cross(v).length < 1e-6:
        return ()
    origin = _vector(origin)
    grips = []
    for i, (axis, indices, increment) in enumerate(((u, x_indices, dx), (v, y_indices, dy))):
        count, other = values[i], values[1 - i]
        distance = values[2 + i]
        symmetric, mode = options[i], options[2 + i]
        name = 'x' if i == 0 else 'y'
        outward_count = max(1, indices.stop - 1)
        gain = outward_count / max(1, count - 1) if mode == 'extent' else outward_count
        vector = _vector(axis)
        signed_length = math.copysign(max(abs(increment * outward_count), screen_size), distance)
        end = origin + vector * signed_length
        if count > 1:
            limit = max(1_000_000., abs(distance))
            grips.append(draft_grip(f'distance_{name}', end, origin, distance, -limit, limit, vector, gain))
        maximum = 100 // other
        minimum = 1 if other > 1 else 2
        step = 2 if symmetric else 1
        if symmetric:
            maximum -= (maximum + 1) % 2
            minimum += (minimum + 1) % 2
        if maximum > minimum:
            # Dragging the count handle uses pixels so the Extent endpoint
            # stays fixed when quantity changes, as it does in the panel.
            grips.append(draft_grip(f'count_{name}', end, origin, count, minimum, maximum, step=step))
    return tuple(grips)


def _rotate(radial, normal, angle):
    radians = math.radians(angle)
    return radial * math.cos(radians) + np.cross(normal, radial) * math.sin(radians)


def circular_grips(plane, center, values, origin, screen_size):
    center = _vector(center)
    normal = _vector(plane.z_dir)
    radial = _vector(origin) - center
    radial -= normal * float(np.dot(normal, radial))
    radius = np.linalg.norm(radial)
    radial = radial / radius if radius > 1e-8 else _vector(plane.x_dir)
    radial *= max(radius, screen_size * 1.5)
    count, angle = values[:2]
    symmetric = values[2] if len(values) == 3 else False
    if not 2 <= count <= 100 or not 0 < abs(angle) <= 360:
        return ()
    if symmetric and (count % 2 == 0 or not 0 < angle < 360):
        return ()
    gain = .5 if symmetric else 1.
    out = angle * gain
    outer = center + _rotate(radial, normal, out)
    count_position = center + _rotate(radial, normal, out if symmetric else out * .5)
    grips = [draft_grip('count', count_position, center, count, 3 if symmetric else 2, 99 if symmetric else 100,
                  step=2 if symmetric else 1)]
    grips.append(draft_grip('sweep', outer, center, angle, .000001 if symmetric else -360.,
                       359.999999 if symmetric else 360., normal, gain))
    return tuple(grips)


class SketchPatternGrips(ViewportDraftGrips):
    def rebuild(self, plane, kind, reference, second, values, seed, slots):
        if self.controls is None:
            return
        size = self.screen_size(seed, plane)
        grips = (rectangular_grips(plane, reference, second, values, seed, size) if kind == 'rectangular'
                 else circular_grips(plane, reference, values, seed, size))
        symbols = {item.key: 'pattern_count' if item.step else
                   'pattern_sweep' if item.key == 'sweep' else 'pattern_distance' for item in grips}
        self.draw(grips, slots, symbols)
