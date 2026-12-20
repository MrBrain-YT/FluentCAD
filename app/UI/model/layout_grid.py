"""A bounded world-space grid for the Design viewport, separate from sketch snaps."""
from dataclasses import dataclass
import math

from UI.model.layout_grid_plane import GridFrame, PLANE_FIELD, validate_grid_plane


DEFAULT_LAYOUT_GRID = {'mode': 'adaptive', 'major_mm': 10., 'subdivisions': 5}
MAJOR_MIN = 1.e-4
MAJOR_MAX = 1.e9
MAX_GRID_LINES = 180
SNAP_MIN = 1.e-3
SNAP_MAX = 1.e6


def validate_snap_increment(value):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not SNAP_MIN <= value <= SNAP_MAX:
        raise ValueError('Choose a finite sketch snap increment within the supported range.')
    return float(value)



def validate_layout_grid(value):
    if value is None:
        return DEFAULT_LAYOUT_GRID.copy()
    if not isinstance(value, dict) or set(value) not in (DEFAULT_LAYOUT_GRID.keys(),
                                                          {*DEFAULT_LAYOUT_GRID, PLANE_FIELD}):
        raise ValueError('Invalid layout grid settings.')
    mode, major, minor = value['mode'], value['major_mm'], value['subdivisions']
    if (mode not in ('adaptive', 'fixed') or type(major) not in (int, float)
            or not math.isfinite(major) or not MAJOR_MIN <= major <= MAJOR_MAX
            or type(minor) is not int or not 1 <= minor <= 20):
        raise ValueError('Choose a valid grid mode, spacing and 1 to 20 subdivisions.')
    result = {'mode': mode, 'major_mm': float(major), 'subdivisions': minor}
    if PLANE_FIELD in value:
        result[PLANE_FIELD] = validate_grid_plane(value[PLANE_FIELD])
    return result


def _nice_spacing(target):
    value = max(target, MAJOR_MIN)
    decade = 10. ** math.floor(math.log10(value))
    for multiple in (1, 2, 5, 10):
        if multiple * decade >= value * (1 - 1e-12):
            return multiple * decade
    return 10 * decade


@dataclass(frozen=True)
class GridPlan:
    step: float
    major_every: int
    left: int
    right: int
    bottom: int
    top: int
    frame: GridFrame | None = None

    def segments(self):
        step = self.step
        xmin, xmax, ymin, ymax = (value * step for value in (self.left, self.right, self.bottom, self.top))
        point = self.frame.point if self.frame is not None else lambda x, y: (x, y, 0.)
        for index in range(self.left, self.right + 1):
            x = index * step
            yield point(x, ymin), point(x, ymax), index % self.major_every == 0
        for index in range(self.bottom, self.top + 1):
            y = index * step
            yield point(xmin, y), point(xmax, y), index % self.major_every == 0


def plan_grid(value, center, half_size, pixel_height, *, unit_scale=1., frame=None):
    """Cover legacy world XY bounds or a reviewed grid frame with bounded line count."""
    grid = validate_layout_grid(value)
    limits = (*center, *half_size, pixel_height, unit_scale)
    if not all(math.isfinite(x) for x in limits) or min(*half_size, pixel_height, unit_scale) <= 0:
        return None
    half_width, half_height = half_size
    cx, cy = center
    if max(abs(cx), abs(cy), half_width, half_height) > 1e12:
        return None
    world_per_pixel = 2 * half_height / max(1., pixel_height)
    if grid['mode'] == 'adaptive':
        major = unit_scale * _nice_spacing(world_per_pixel * 72 / unit_scale)
        minor = 5
    else:
        major = grid['major_mm']
        minor = grid['subdivisions']

    budget = max(1, MAX_GRID_LINES - 8 * minor)
    target = max(world_per_pixel * 6, 4 * (half_width + half_height) / budget)
    step = major / minor
    if step < target:
        # Keep visible lines aligned with the user's major spacing rather than
        # putting them between real fixed-grid marks when zoomed far out.
        step = major * max(1, math.ceil(target / major))
        minor = 1

    # Expand in full major bands. Small pans preserve the exact same plan and
    # do not cause any OpenGL mesh churn.
    band = step * minor
    left = (math.floor((cx - 1.3 * half_width) / band) - 1) * minor
    right = (math.ceil((cx + 1.3 * half_width) / band) + 1) * minor
    bottom = (math.floor((cy - 1.3 * half_height) / band) - 1) * minor
    top = (math.ceil((cy + 1.3 * half_height) / band) + 1) * minor
    return GridPlan(step, minor, left, right, bottom, top, frame)
