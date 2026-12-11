"""Document-level camera axes; changing conventions never transforms the model."""

DEFAULT_MODELING_ORIENTATION = 'Z up'
MODELING_ORIENTATIONS = (DEFAULT_MODELING_ORIENTATION, 'Y up')

_STANDARD_AXES = {
    'top': ((0, 0, 1), (0, 1, 0)), 'bottom': ((0, 0, -1), (0, 1, 0)),
    'front': ((0, -1, 0), (0, 0, 1)), 'back': ((0, 1, 0), (0, 0, 1)),
    'right': ((1, 0, 0), (0, 0, 1)), 'left': ((-1, 0, 0), (0, 0, 1)),
    'isometric': ((1, 1, 1), (0, 0, 1)),
}


def validate_modeling_orientation(value):
    if not isinstance(value, str) or value not in MODELING_ORIENTATIONS:
        raise ValueError('Invalid modeling orientation.')
    return value


def validate_cube_front(value):
    if type(value) is not int or not 0 <= value <= 3:
        raise ValueError('Invalid ViewCube front direction.')
    return value


def _yaw(vector, turns):
    x, y, z = vector
    return ((x, y, z), (-y, x, z), (-x, -y, z), (y, -x, z))[turns]


def to_world(vector, orientation, front=0):
    """Map canonical cube coordinates through its yaw and document up axis."""
    x, y, z = _yaw(vector, front) if front else vector
    return (x, z, -y) if orientation == 'Y up' else (x, y, z)


def from_world(vector, orientation, front=0):
    x, y, z = vector
    local = (x, -z, y) if orientation == 'Y up' else (x, y, z)
    return _yaw(local, (-front) % 4) if front else local


def world_up(orientation):
    # Custom Front never changes the physical modeling up axis.
    return to_world((0, 0, 1), orientation)


def view_up_for_direction(outward, orientation, front=0):
    x, y, _ = from_world(outward, orientation, front)
    return to_world((0, 0, 1) if x or y else (0, 1, 0), orientation, front)


def standard_axes(name, orientation, front=0):
    if name not in _STANDARD_AXES:
        raise ValueError('Unknown standard view.')
    return tuple(to_world(vector, orientation, front) for vector in _STANDARD_AXES[name])


def front_from_camera(camera, orientation):
    """Return the yaw of an upright, cardinal orthographic side view."""
    if not camera.GetParallelProjection():
        return None
    outward = tuple(-x for x in camera.GetDirectionOfProjection())
    actual_up = camera.GetViewUp()
    if not all(abs(a-b) <= 1e-8 for a, b in zip(actual_up, world_up(orientation))):
        return None
    for turn in range(4):
        direction, _ = standard_axes('front', orientation, turn)
        if all(abs(a-b) <= 1e-8 for a, b in zip(outward, direction)):
            return turn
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
