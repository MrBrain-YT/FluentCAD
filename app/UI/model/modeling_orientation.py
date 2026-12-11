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


def to_world(vector, orientation):
    """Map the historical Z-up camera basis to the document's world axes."""
    x, y, z = vector
    return (x, z, -y) if orientation == 'Y up' else (x, y, z)


def from_world(vector, orientation):
    x, y, z = vector
    return (x, -z, y) if orientation == 'Y up' else (x, y, z)


def world_up(orientation):
    return to_world((0, 0, 1), orientation)


def view_up_for_direction(outward, orientation):
    x, y, _ = from_world(outward, orientation)
    return to_world((0, 0, 1) if x or y else (0, 1, 0), orientation)


def standard_axes(name, orientation):
    if name not in _STANDARD_AXES:
        raise ValueError('Unknown standard view.')
    return tuple(to_world(vector, orientation) for vector in _STANDARD_AXES[name])


def view_isometric(plotter, orientation, *, render=True):
    if orientation == DEFAULT_MODELING_ORIENTATION:
        if render:
            plotter.view_isometric()
        else:
            plotter.view_isometric(render=False)
    else:
        vector, up = standard_axes('isometric', orientation)
        plotter.view_vector(vector, viewup=up, render=render)
