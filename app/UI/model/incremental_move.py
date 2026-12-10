"""Model-space increments for pointer drags, never for typed dimensions."""
import math


DEFAULT_MOVE_INCREMENTS = {'enabled': False, 'distance_mm': 1., 'angle_deg': 5.}


def validate_move_increments(value):
    if value is None:
        return DEFAULT_MOVE_INCREMENTS.copy()
    if not isinstance(value, dict) or set(value) != set(DEFAULT_MOVE_INCREMENTS):
        raise ValueError('Invalid move increment settings.')
    enabled, length, angle = (value[key] for key in ('enabled', 'distance_mm', 'angle_deg'))
    if (type(enabled) is not bool
            or type(length) not in (int, float) or not math.isfinite(length) or not .001 <= length <= 1.e6
            or type(angle) not in (int, float) or not math.isfinite(angle) or not .01 <= angle <= 180.):
        raise ValueError('Choose a distance from 0.001 to 1000000 mm and an angle from 0.01 to 180 degrees.')
    return {'enabled': enabled, 'distance_mm': float(length), 'angle_deg': float(angle)}


def incremented_value(initial, delta, settings, *, angular=False):
    """Snap the displacement, not the command's original numeric value."""
    if not settings or not settings['enabled'] or not math.isfinite(delta):
        return initial + delta
    step = settings['angle_deg' if angular else 'distance_mm']
    ticks = math.copysign(math.floor(abs(delta / step) + .5 + 1.e-12), delta)
    return initial + ticks * step
