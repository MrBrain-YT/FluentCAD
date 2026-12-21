"""Document camera axes. The ViewCube frame never transforms model geometry."""

from functools import lru_cache
from math import hypot, isfinite


DEFAULT_MODELING_ORIENTATION = 'Z up'
MODELING_ORIENTATIONS = (DEFAULT_MODELING_ORIENTATION, 'Y up')
ORIENTED_VIEWCUBE_ARCHIVE_VERSION = 313

_STANDARD_AXES = {
    'top': ((0, 0, 1), (0, 1, 0)), 'bottom': ((0, 0, -1), (0, 1, 0)),
    'front': ((0, -1, 0), (0, 0, 1)), 'back': ((0, 1, 0), (0, 0, 1)),
    'right': ((1, 0, 0), (0, 0, 1)), 'left': ((-1, 0, 0), (0, 0, 1)),
    'isometric': ((1, 1, 1), (0, 0, 1)),
}
_FRAME_TOLERANCE = 1.e-8


def validate_modeling_orientation(value):
    if not isinstance(value, str) or value not in MODELING_ORIENTATIONS:
        raise ValueError('Invalid modeling orientation.')
    return value


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right, strict=True))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _normalized(value):
    length = hypot(*value)
    if not isfinite(length) or length <= 1.e-12:
        raise ValueError('Invalid ViewCube camera axes.')
    return tuple(axis / length for axis in value)


def _same_vector(left, right):
    return all(abs(a - b) <= _FRAME_TOLERANCE for a, b in zip(left, right, strict=True))


def _yaw(vector, turns):
    x, y, z = vector
    return ((x, y, z), (-y, x, z), (-x, -y, z), (y, -x, z))[turns]


def _cardinal_front(outward, up):
    if _same_vector(up, (0, 0, 1)):
        for turn in range(4):
            if _same_vector(outward, _yaw((0, -1, 0), turn)):
                return turn
    return None


def validate_cube_front(value):
    if type(value) is int and 0 <= value <= 3:
        return value
    if not isinstance(value, (list, tuple)) or len(value) != 2 or any(
            not isinstance(axis, (list, tuple)) or len(axis) != 3 for axis in value):
        raise ValueError('Invalid ViewCube front direction.')
    try:
        front, top = (tuple(float(v) if type(v) in (float, int) else float('nan') for v in axis) for axis in value)
    except (ValueError, OverflowError) as exc:
        raise ValueError('Invalid ViewCube camera axes.') from exc
    if (not all(isfinite(x) for x in (*front, *top))
            or abs(hypot(*front) - 1.) > _FRAME_TOLERANCE or abs(hypot(*top) - 1.) > _FRAME_TOLERANCE
            or abs(_dot(front, top)) > _FRAME_TOLERANCE):
        raise ValueError('Invalid ViewCube camera axes.')
    cardinal = _cardinal_front(front, top)
    # Keep cardinal upright views in their original compact format. For a
    # free orientation keep exactly the reviewed vectors for stable storage.
    return cardinal if cardinal is not None else (front, top)


@lru_cache(maxsize=32)
def _axes(front):
    outward, top = front
    outward = _normalized(outward)
    right = _normalized(_cross(top, outward))
    away = tuple(-value for value in outward)
    return right, away, _cross(right, away)


def equivalent_cube_front(left, right):
    if type(left) is int or type(right) is int:
        return left == right
    return _same_vector(left[0], right[0]) and _same_vector(left[1], right[1])


def _world_axes(vector, orientation):
    x, y, z = vector
    return (x, z, -y) if orientation == 'Y up' else (x, y, z)


def _model_axes(vector, orientation):
    x, y, z = vector
    return (x, -z, y) if orientation == 'Y up' else (x, y, z)


def to_world(vector, orientation, front=0):
    """Map canonical cube coordinates through the saved camera basis."""
    if type(front) is int:
        local = _yaw(vector, front) if front else vector
    else:
        local = tuple(_dot(vector, row) for row in zip(*_axes(front), strict=True))
    return _world_axes(local, orientation)


def from_world(vector, orientation, front=0):
    local = _model_axes(vector, orientation)
    if type(front) is int:
        return _yaw(local, (-front) % 4) if front else local
    return tuple(_dot(local, axis) for axis in _axes(front))


def world_up(orientation):
    # Custom ViewCube framing does not change the document modeling up axis.
    return _world_axes((0, 0, 1), orientation)


def view_up_for_direction(outward, orientation, front=0):
    x, y, _ = from_world(outward, orientation, front)
    top_or_bottom = hypot(x, y) <= _FRAME_TOLERANCE
    return to_world((0, 1, 0) if top_or_bottom else (0, 0, 1), orientation, front)


def standard_axes(name, orientation, front=0):
    if name not in _STANDARD_AXES:
        raise ValueError('Unknown standard view.')
    return tuple(to_world(vector, orientation, front) for vector in _STANDARD_AXES[name])


def front_from_camera(camera, orientation, *, align='front'):
    """Capture a valid orthographic camera basis as Front or Top.

    VTK's view-up can be non-orthogonal to the projection vector. Remove its
    view-normal part as a camera would, but reject a collapsed/parallel axis.
    """
    if not camera.GetParallelProjection() or align not in ('front', 'top'):
        return None
    try:
        outward = _normalized(tuple(-x for x in _model_axes(camera.GetDirectionOfProjection(), orientation)))
        approximate_up = _normalized(_model_axes(camera.GetViewUp(), orientation))
        right = _normalized(_cross(approximate_up, outward))
        up = _normalized(_cross(outward, right))
        front, top = (outward, up) if align == 'front' else (tuple(-x for x in up), outward)
        return validate_cube_front((front, top))
    except (TypeError, ValueError, OverflowError):
        return None


def view_isometric(plotter, orientation, *, front=0, render=True):
    if orientation == DEFAULT_MODELING_ORIENTATION and not front:
        if render:
            plotter.view_isometric()
        else:
            plotter.view_isometric(render=False)
    else:
        vector, up = standard_axes('isometric', orientation, front)
        plotter.view_vector(vector, viewup=up, render=render)
