"""Common angular minimizer for finite round point projection."""
import math


def nearest_round_trim_angle(x, y, low, high, full, radius, ambiguous_message):
    """Nearest angular generator for a non-axial point and positive radii."""
    angle = math.atan2(y, x)
    if full:
        return low + (angle - low) % math.tau, 'inside'
    station = low + (angle - low) % math.tau
    # Snap the representation of the same endpoint, not a near gap point.
    station_error = 8. * max(math.ulp(low), math.ulp(high), math.ulp(math.tau))
    if station >= low + math.tau - station_error:
        station = low
    if station <= high + station_error:
        station = min(station, high)
        role = 'start' if station == low else 'end' if station == high else 'inside'
        return station, role

    # Compare only the angular term of squared distance. Axial height
    # contributes the same term for either boundary. Use dot products so
    # a large common height does not erase the difference by cancellation.
    start_dot = x * math.cos(low) + y * math.sin(low)
    end_dot = x * math.cos(high) + y * math.sin(high)
    if abs(start_dot - end_dot) <= max(2.e-12, 4.e-11 * max(radius, math.hypot(x, y))):
        raise ValueError(ambiguous_message)
    return (low, 'start') if start_dot > end_dot else (high, 'end')
