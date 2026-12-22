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
CORNER_Y_SETBACK = 'setback_y'
ASYMMETRIC_RELIEF_ARCHIVE = 349
CORNER_BEND_SETTINGS = 'bend_settings'
CORNER_RELIEF_CORNERS = ('x-min/y-min', 'x-min/y-max', 'x-max/y-min', 'x-max/y-max')
_KEYS = frozenset(('corner', 'direction', 'radius', 'length', 'setback'))


def corner_relief_parameters(corner, direction, radius, length, setback, *, relief_profile=None, base_cutouts=False,
                             length_y=None, bend_settings=None, setback_y=None):
    if corner not in CORNER_RELIEF_CORNERS or direction not in ('positive', 'negative'):
        raise ValueError('Choose a corner and a direction for the two bends.')
    for value in (radius, length, setback, *(value for value in (length_y, setback_y) if value is not None)):
        if not (type(value) in (float, int) and math.isfinite(value)
                or type(value) is str and value.strip() and len(value) <= 256):
            raise ValueError('Enter a value or expression for each Corner Relief dimension.')
    if bend_settings is not None:
        if (not isinstance(bend_settings, dict) or set(bend_settings) != {'radius_y', 'angle_x', 'angle_y', 'direction_y'}
                or bend_settings['direction_y'] not in ('positive', 'negative')
                or any(not (type(value) in (float, int) and math.isfinite(value)
                           or type(value) is str and value.strip() and len(value) <= 256)
                       for key, value in bend_settings.items() if key != 'direction_y')):
            raise ValueError('Enter an independent radius, angle and direction for the corner bends.')
    if relief_profile not in (None, 'round', 'triangle'):
        raise ValueError('Choose a square, round or triangular corner cutout.')
    if setback_y is not None and relief_profile == 'round':
        raise ValueError('Independent corner setbacks require a rectangular or triangular cutout.')
    if type(base_cutouts) is not bool:
        raise ValueError('Invalid existing cutout settings.')
    values = dict(corner=corner, direction=direction, radius=radius, length=length, setback=setback)
    if relief_profile is not None:
        values[CORNER_RELIEF_PROFILE] = relief_profile
    if base_cutouts:
        values[CORNER_BASE_CUTOUTS] = True
    if length_y is not None:
        values[CORNER_Y_LENGTH] = length_y
    if setback_y is not None:
        values[CORNER_Y_SETBACK] = setback_y
    if bend_settings is not None:
        values[CORNER_BEND_SETTINGS] = dict(bend_settings)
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
    bends: tuple = ()
    setback_y: float | None = None

    @property
    def forming_bends(self):
        if self.bends:
            return self.bends
        return ((self.radius, 90., self.bend_sign), (self.radius, 90., self.bend_sign))

    @property
    def y_leg(self):
        return self.length if self.length_y is None else self.length_y

    @property
    def y_setback(self):
        return self.setback if self.setback_y is None else self.setback_y

    @property
    def cutout_area(self):
        return self.setback * self.y_setback * (math.pi / 4. if self.round_cutout else .5 if self.triangular_cutout else 1.)


def _check_cutout_clearance(center, outward, setback, y_setback, profile, holes, polygons):
    """Use actual circles and oriented rectangles, not their screen bounds."""
    tolerance = 1.e-6
    msg = 'An existing cutout intersects or touches the corner relief. Move it or reduce the relief.'
    x, y = center
    sx, sy = outward
    x0, x1 = sorted((x, x - sx * setback))
    y0, y1 = sorted((y, y - sy * y_setback))
    contour = (((x, y), (x - sx * setback, y), (x, y - sy * y_setback)) if profile == "triangle"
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
    if (set(args) - {CORNER_RELIEF_PROFILE, CORNER_BASE_CUTOUTS, CORNER_Y_LENGTH, CORNER_BEND_SETTINGS, CORNER_Y_SETBACK} != _KEYS
            or CORNER_RELIEF_PROFILE in args and args[CORNER_RELIEF_PROFILE] not in ('round', 'triangle')
            or CORNER_BASE_CUTOUTS in args and args[CORNER_BASE_CUTOUTS] is not True
            or CORNER_Y_LENGTH in args and args[CORNER_Y_LENGTH] is None
            or CORNER_Y_SETBACK in args and args[CORNER_Y_SETBACK] is None
            or CORNER_BEND_SETTINGS in args and args[CORNER_BEND_SETTINGS] is None):
        raise ValueError('Invalid Corner Relief settings.')
    settings = corner_relief_parameters(**args)
    radius, length, setback = (number(settings[k]) for k in ('radius', 'length', 'setback'))
    length_y = number(settings[CORNER_Y_LENGTH]) if CORNER_Y_LENGTH in settings else None
    setback_y = number(settings[CORNER_Y_SETBACK]) if CORNER_Y_SETBACK in settings else setback
    rule = flange_parameters(base_args['profile_key'], base_args['base_id'], base_args['rule'], base_args['orientation'])
    thickness = base_number(rule['rule']['thickness'])
    profile = patch_planar_profile(sketch, {'profile_key': rule['profile_key']}).face
    bounds = _rectangular_local_bounds(sketch, profile, allow_cutouts=settings.get(CORNER_BASE_CUTOUTS, False))
    x0, x1, y0, y1 = bounds
    if not (1.e-5 <= radius <= 1.e5 and 1.e-5 <= length <= 1.e5 and 1.e-5 <= thickness <= 1.e5
            and (length_y is None or 1.e-5 <= length_y <= 1.e5)
            and 1.e-4 <= setback < x1 - x0 - 1.e-4
            and 1.e-4 <= setback_y < y1 - y0 - 1.e-4):
        raise ValueError('Use positive bends and a setback that leaves both flange roots on the sheet.')
    sign_x = 1. if settings['corner'].startswith('x-max') else -1.
    sign_y = 1. if settings['corner'].endswith('y-max') else -1.
    x = x1 if sign_x > 0 else x0
    y = y1 if sign_y > 0 else y0
    relief_profile = settings.get(CORNER_RELIEF_PROFILE)
    holes, rectangles, polygons = existing_base_cutouts(sketch, profile, bounds, 'x-max')
    _check_cutout_clearance((x - x0, y - y0), (sign_x, sign_y), setback, setback_y, relief_profile, holes, polygons)
    low = {'normal': 0., 'reverse': -thickness, 'center': -.5 * thickness}[rule['orientation']]
    vertical = 1. if settings['direction'] == 'positive' else -1.
    bends = ()
    if (independent := settings.get(CORNER_BEND_SETTINGS)) is not None:
        radius_y, angle_x, angle_y = (number(independent[key]) for key in ('radius_y', 'angle_x', 'angle_y'))
        if not (1.e-5 <= radius_y <= 1.e5 and 1. <= angle_x <= 90. and 1. <= angle_y <= 90.):
            raise ValueError('Use positive radii and corner bend angles from 1 to 90°.')
        bends = ((radius, angle_x, vertical),
                 (radius_y, angle_y, 1. if independent['direction_y'] == 'positive' else -1.))
    return CornerReliefLayout((x, y), (sign_x, sign_y), (x1 - x0, y1 - y0),
                              low if vertical > 0 else low + thickness,
                              vertical, thickness, radius, length, setback, relief_profile == 'round', holes, rectangles,
                              relief_profile == 'triangle', length_y, bends,
                              setback_y if CORNER_Y_SETBACK in settings else None)


def build_sheet_corner_relief(sketch, base_args, base, args, number, base_number):
    from UI.model.sheet_perimeter_relief import PERIMETER_RELIEF, build_perimeter_relief

    if PERIMETER_RELIEF in args:
        return build_perimeter_relief(sketch, base_args, base, args, number, base_number)
    layout = corner_relief_layout(sketch, base_args, args, number, base_number)
    solids = tuple(base.solids())
    if not solids:
        raise ValueError('Corner Relief needs the active flat Base Flange.')
    target = solids[-1]
    frame = sketch.plane
    x, y = layout.corner
    sx, sy = layout.outward
    t, s, length = layout.thickness, layout.setback, layout.length
    ys = layout.y_setback
    dz = layout.bend_sign
    z = layout.outer_stock_z
    n = frame.z_dir * dz
    over = max(1.e-5, t * 1.e-4)
    if layout.round_cutout:
        origin = frame.from_local_coords((x, y, z - dz * over))
        cutter = cad.Solid.make_cylinder(s, t + 2. * over, cad.Plane(origin, z_dir=n))
    else:
        points = ((over, -ys * (1. + over / s)), (over, over),
                  (-s * (1. + over / ys), over)) if layout.triangular_cutout else (
            (-s, -ys), (over, -ys), (over, over), (-s, over))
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

    _, _, dy = layout.forming_bends[1]
    z_y = z if dy == dz else z + dz * t

    def along_y(across, rise):
        return frame.from_local_coords((x, y + sy * across, z_y + dy * rise))

    # From the shared corner travel away along each stock edge by the respective
    # setback. Neither the annular sectors nor the tangent legs reach the
    # other edge's root, irrespective of bend direction.
    x_width, y_width = layout.stock
    supports = ((along_x, -sy * frame.y_dir, y_width - ys, length, ys),
                (along_y, -sx * frame.x_dir, x_width - s, layout.y_leg, s))
    current = notched.solids()[0]
    expected = expected_stock
    prior_added = None
    for (point, span, width, leg, root_start), (radius, angle, _) in zip(supports, layout.forming_bends, strict=True):
        theta = math.radians(angle)
        added = bend_return_solid(point, span, root_start, width, radius, t, theta, leg)
        if any(added.distance_to(other) <= 1.e-7 for other in solids[:-1]):
            raise ValueError('A Corner Relief flange touches another body.')
        if prior_added is not None and added.distance_to(prior_added) <= 1.e-7:
            raise ValueError('The corner flange returns touch or overlap.')
        prior_added = added
        expected += t * width * (leg + (radius + t / 2.) * theta)
        joined = current.fuse(added)
        if (not hasattr(joined, 'solids') or len(joined.solids()) != 1 or not joined.is_valid
                or not math.isclose(joined.volume, expected, rel_tol=2.e-7, abs_tol=1.e-9)):
            raise ValueError('The corner bends did not join the notched sheet as one valid solid.')
        current = joined.solids()[0]

    return apply_to_body(base, len(solids) - 1, lambda _body: current)
