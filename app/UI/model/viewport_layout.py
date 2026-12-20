"""Pure geometry and camera defaults for single- and multi-viewport rendering."""
from dataclasses import dataclass
import math

from UI.model.document_view import validate_camera
from UI.model.layout_grid import validate_layout_grid
from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, to_world
from UI.model.view_projection import project_camera


@dataclass(frozen=True)
class ViewportPane:
    key: str
    bounds: tuple[float, float, float, float]
    default_axes: tuple[tuple, tuple] | None = None

    def contains(self, point):
        """Use half-open bounds so shared dividers have exactly one owner."""
        x, y = point
        x0, y0, x1, y1 = self.bounds
        return x0 <= x < x1 and y0 <= y < y1


_MAIN = ViewportPane('model', (0., 0., 1., 1.))
_QUAD = (
    ViewportPane('top', (0., .5, .5, 1.), ((0., 0., 1.), (0., 1., 0.))),
    ViewportPane('model', (.5, .5, 1., 1.)),
    ViewportPane('front', (0., 0., .5, .5), ((0., -1., 0.), (0., 0., 1.))),
    ViewportPane('right', (.5, 0., 1., .5), ((1., 0., 0.), (0., 0., 1.))),
)
_VIEWPORTS = {'single': (_MAIN,), 'quad': _QUAD}


def viewport_panes(layout):
    if not isinstance(layout, str) or layout not in _VIEWPORTS:
        raise ValueError('Invalid viewport layout.')
    return _VIEWPORTS[layout]


def viewport_pixel(point, logical_size, framebuffer_size):
    """Qt top-left logical coordinates to VTK bottom-left framebuffer pixels."""
    x, y = point
    logical_width, logical_height = logical_size
    pixel_width, pixel_height = framebuffer_size
    if (logical_width <= 0 or logical_height <= 0 or pixel_width <= 0 or pixel_height <= 0
            or not 0 <= x < logical_width or not 0 <= y < logical_height):
        return None
    col = min(pixel_width - 1, math.floor(x * pixel_width / logical_width))
    row = min(pixel_height - 1, math.floor(y * pixel_height / logical_height))
    return col, pixel_height - 1 - row


def viewport_at_pixel(layout, pixel, framebuffer_size):
    panes = viewport_panes(layout)
    if pixel is None:
        return None
    x, y = pixel
    width, height = framebuffer_size
    if not 0 <= x < width or not 0 <= y < height:
        return None
    point = (x + .5) / width, (y + .5) / height
    return next((pane for pane in panes if pane.contains(point)), None)


def viewport_camera_defaults(layout, model_camera, *, aspect=1., horizontal_angle=False,
                             modeling_orientation=DEFAULT_MODELING_ORIENTATION, cube_front=0):
    """Copy the model pose and seed fixed views at the same focal plane scale."""
    model = validate_camera(model_camera)
    result = {}
    for pane in viewport_panes(layout):
        if pane.default_axes is None:
            result[pane.key] = validate_camera(model)
            continue
        pose = project_camera(model, True, aspect=aspect, horizontal_angle=horizontal_angle)
        direction, up = (to_world(vector, modeling_orientation, cube_front) for vector in pane.default_axes)
        center = pose['focal']
        distance = math.dist(pose['position'], center)
        pose.update(position=[value + axis * distance for value, axis in zip(center, direction)], up=list(up))
        result[pane.key] = pose
    return result


def validate_pane_grids(settings):
    keys = tuple(pane.key for pane in _QUAD)
    if not isinstance(settings, dict) or set(settings) - set(keys):
        raise ValueError('Invalid grid overrides for multiple views.')
    result = {}
    for key in keys:
        if key not in settings:
            continue
        row = settings[key]
        if (not isinstance(row, dict) or set(row) != {'visible', 'settings'} or
                type(row['visible']) is not bool or not isinstance(row['settings'], dict)):
            raise ValueError('Invalid grid overrides for multiple views.')
        result[key] = {'visible': row['visible'], 'settings': validate_layout_grid(row['settings'])}
    return result


def validate_viewport_settings(settings):
    if settings is None or settings == {}:
        return {}
    required = {'layout', 'active', 'poses'}
    if (not isinstance(settings, dict) or required - set(settings)
            or set(settings) - (required | {'synchronized', 'styles', 'hybrid', 'pane_grids'})
            or settings['layout'] != 'quad'):
        raise ValueError('Invalid multi-viewport settings.')
    keys = [pane.key for pane in _QUAD]
    if (settings['active'] not in keys or not isinstance(settings['poses'], dict)
            or set(settings['poses']) != set(keys)):
        raise ValueError('Invalid multi-viewport camera settings.')
    synchronized = settings.get('synchronized', False)
    if type(synchronized) is not bool:
        raise ValueError('Invalid viewport synchronization setting.')
    value = {'layout': 'quad', 'active': settings['active'],
             'poses': {key: validate_camera(settings['poses'][key]) for key in keys}}
    if synchronized:
        value['synchronized'] = True
    if 'styles' in settings or 'hybrid' in settings:
        from UI.model.viewport_display_state import validate_pane_display
        styles, hybrid = validate_pane_display(settings.get('styles', {}), settings.get('hybrid', []))
        if 'styles' in settings:
            value['styles'] = styles
        if 'hybrid' in settings:
            value['hybrid'] = hybrid
    if 'pane_grids' in settings and (grids := validate_pane_grids(settings['pane_grids'])):
        value['pane_grids'] = grids
    return value
