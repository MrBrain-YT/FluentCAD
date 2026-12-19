"""Exact square, triangular and round reliefs shared by two orthogonal bends."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.sheet_base_flange import flange_parameters
from UI.model.sheet_cutout_clearance import distance_to_rectangle, separate_rectangles
from UI.model.sheet_edge_flange import bend_return_solid, existing_base_cutouts, _rectangular_local_bounds
from UI.model.surface_body import patch_planar_profile
from UI.model.transforms import apply_to_body


SHEET_CORNER_RELIEF_KIND = 'sheet_corner_relief'
CORNER_RELIEF_PROFILE = 'relief_profile'
CORNER_BASE_CUTOUTS = 'base_cutouts'
CORNER_Y_LENGTH = 'length_y'
CORNER_RELIEF_CORNERS = ('x-min/y-min', 'x-min/y-max', 'x-max/y-min', 'x-max/y-max')
_KEYS = frozenset(('corner', 'direction', 'radius', 'length', 'setback'))


def corner_relief_parameters(corner, direction, radius, length, setback, *, relief_profile=None, base_cutouts=False, length_y=None):
    if corner not in CORNER_RELIEF_CORNERS or direction not in ('positive', 'negative'):
        raise ValueError('Choose a corner and a direction for the two bends.')
    for value in (radius, length, setback, *((length_y,) if length_y is not None else ())):
        if not (type(value) in (float, int) and math.isfinite(value)
                or type(value) is str and value.strip() and len(value) <= 256):
            raise ValueError('Enter a value or expression for each Corner Relief dimension.')
    if relief_profile not in (None, 'round', 'triangle'):
        raise ValueError('Choose a square, round or triangular corner cutout.')
    if type(base_cutouts) is not bool:
        raise ValueError('Invalid existing cutout settings.')
    values = dict(corner=corner, direction=direction, radius=radius, length=length, setback=setback)
    if relief_profile is not None:
        values[CORNER_RELIEF_PROFILE] = relief_profile
    if base_cutouts:
        values[CORNER_BASE_CUTOUTS] = True
    if length_y is not None:
        values[CORNER_Y_LENGTH] = length_y
    return values


@dataclass(frozen=True)
class CornerReliefLayout:
    """All points and directions are in the source sketch coordinates."""

    corner: tuple
    outward: tuple
    stock: tuple
    outer_stock_z: float
    bend_sign: float
    thickness: float
    radius: float
    length: float
    setback: float
    round_cutout: bool = False
    holes: tuple = ()
    rectangles: tuple = ()
    triangular_cutout: bool = False
    length_y: float | None = None

    @property
    def y_leg(self):
        return self.length if self.length_y is None else self.length_y

    @property
    def cutout_area(self):
        return self.setback ** 2 * (math.pi / 4. if self.round_cutout else .5 if self.triangular_cutout else 1.)


def _check_cutout_clearance(center, outward, setback, profile, holes, polygons):
    """Use actual circles and oriented rectangles, not their screen bounds."""
    tolerance = 1.e-6
    msg = 'An existing cutout intersects or touches the corner relief. Move it or reduce the relief.'
    x, y = center
    sx, sy = outward
    x0, x1 = sorted((x, x - sx * setback))
    y0, y1 = sorted((y, y - sy * setback))
    contour = (((x, y), (x - sx * setback, y), (x, y - sy * setback)) if profile == "triangle"
               else ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
    for cx, cy, radius in holes:
        limit = radius + tolerance
        if profile == 'round':
            separated = math.hypot(cx - x, cy - y) > setback + limit
        else:
            separated = distance_to_rectangle((cx, cy), contour) > limit
        if not separated:
            raise ValueError(msg)
    for polygon in polygons:
        if profile == 'round':
            separated = distance_to_rectangle(center, polygon) > setback + tolerance
        else:
            separated = separate_rectangles(contour, polygon, tolerance)
        if not separated:
            raise ValueError(msg)


def corner_relief_layout(sketch, base_args, args, number, base_number):
    if (set(args) - {CORNER_RELIEF_PROFILE, CORNER_BASE_CUTOUTS, CORNER_Y_LENGTH} != _KEYS
            or CORNER_RELIEF_PROFILE in args and args[CORNER_RELIEF_PROFILE] not in ('round', 'triangle')
            or CORNER_BASE_CUTOUTS in args and args[CORNER_BASE_CUTOUTS] is not True
            or CORNER_Y_LENGTH in args and args[CORNER_Y_LENGTH] is None):
        raise ValueError('Invalid Corner Relief settings.')
    settings = corner_relief_parameters(**args)
    radius, length, setback = (number(settings[k]) for k in ('radius', 'length', 'setback'))
    length_y = number(settings[CORNER_Y_LENGTH]) if CORNER_Y_LENGTH in settings else None
    rule = flange_parameters(base_args['profile_key'], base_args['base_id'], base_args['rule'], base_args['orientation'])
    thickness = base_number(rule['rule']['thickness'])
    profile = patch_planar_profile(sketch, {'profile_key': rule['profile_key']}).face
    bounds = _rectangular_local_bounds(sketch, profile, allow_cutouts=settings.get(CORNER_BASE_CUTOUTS, False))
    x0, x1, y0, y1 = bounds
    if not (1.e-5 <= radius <= 1.e5 and 1.e-5 <= length <= 1.e5 and 1.e-5 <= thickness <= 1.e5
            and (length_y is None or 1.e-5 <= length_y <= 1.e5)
            and 1.e-4 <= setback < min(x1 - x0, y1 - y0) - 1.e-4):
        raise ValueError('Use positive bends and a setback that leaves both flange roots on the sheet.')
    sign_x = 1. if settings['corner'].startswith('x-max') else -1.
    sign_y = 1. if settings['corner'].endswith('y-max') else -1.
    x = x1 if sign_x > 0 else x0
    y = y1 if sign_y > 0 else y0
    relief_profile = settings.get(CORNER_RELIEF_PROFILE)
    holes, rectangles, polygons = existing_base_cutouts(sketch, profile, bounds, 'x-max')
    _check_cutout_clearance((x - x0, y - y0), (sign_x, sign_y), setback, relief_profile, holes, polygons)
    low = {'normal': 0., 'reverse': -thickness, 'center': -.5 * thickness}[rule['orientation']]
    vertical = 1. if settings['direction'] == 'positive' else -1.
    return CornerReliefLayout((x, y), (sign_x, sign_y), (x1 - x0, y1 - y0),
                              low if vertical > 0 else low + thickness,
                              vertical, thickness, radius, length, setback, relief_profile == 'round', holes, rectangles,
                              relief_profile == 'triangle', length_y)


def build_sheet_corner_relief(sketch, base_args, base, args, number, base_number):
    layout = corner_relief_layout(sketch, base_args, args, number, base_number)
    solids = tuple(base.solids())
    if not solids:
        raise ValueError('Corner Relief needs the active flat Base Flange.')
    target = solids[-1]
    frame = sketch.plane
    x, y = layout.corner
    sx, sy = layout.outward
    t, s, r, length = layout.thickness, layout.setback, layout.radius, layout.length
    dz = layout.bend_sign
    z = layout.outer_stock_z
    n = frame.z_dir * dz
    over = max(1.e-5, t * 1.e-4)
    if layout.round_cutout:
        origin = frame.from_local_coords((x, y, z - dz * over))
        cutter = cad.Solid.make_cylinder(s, t + 2. * over, cad.Plane(origin, z_dir=n))
    else:
        points = ((over, -s - over), (over, over), (-s - over, over)) if layout.triangular_cutout else (
            (-s, -s), (over, -s), (over, over), (-s, over))
        start = [frame.from_local_coords((x + sx * u, y + sy * v, z - dz * over)) for u, v in points]
        cutter = cad.Solid.extrude(cad.Face(cad.Wire.make_polygon(start, close=True)), n * (t + 2. * over))
    notched = target.cut(cutter)
    removed_volume = t * layout.cutout_area
    expected_stock = target.volume - removed_volume
    if (not hasattr(notched, 'solids') or len(notched.solids()) != 1 or not notched.is_valid
            or not math.isclose(notched.volume, expected_stock, rel_tol=2.e-8, abs_tol=1.e-9)
            or not math.isclose(target.volume - notched.volume, removed_volume, rel_tol=2.e-6, abs_tol=1.e-9)):
        raise ValueError('The corner cut did not remove the expected profile from the sheet.')

    def along_x(across, rise):
        return frame.from_local_coords((x + sx * across, y, z + dz * rise))

    def along_y(across, rise):
        return frame.from_local_coords((x, y + sy * across, z + dz * rise))

    # From the shared corner travel away along each stock edge by the same
    # setback. Neither the annular sectors nor the tangent legs reach the
    # other edge's root, irrespective of bend direction.
    x_width, y_width = layout.stock
    supports = ((along_x, -sy * frame.y_dir, y_width - s, length),
                (along_y, -sx * frame.x_dir, x_width - s, layout.y_leg))
    current = notched.solids()[0]
    expected = expected_stock
    for point, span, width, leg in supports:
        added = bend_return_solid(point, span, s, width, r, t, math.pi / 2., leg)
        if any(added.distance_to(other) <= 1.e-7 for other in solids[:-1]):
            raise ValueError('A Corner Relief flange touches another body.')
        expected += t * width * (leg + (r + t / 2.) * math.pi / 2.)
        joined = current.fuse(added)
        if (not hasattr(joined, 'solids') or len(joined.solids()) != 1 or not joined.is_valid
                or not math.isclose(joined.volume, expected, rel_tol=2.e-7, abs_tol=1.e-9)):
            raise ValueError('The corner bends did not join the notched sheet as one valid solid.')
        current = joined.solids()[0]

    return apply_to_body(base, len(solids) - 1, lambda _body: current)
