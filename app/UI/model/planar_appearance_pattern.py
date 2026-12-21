"""Validated, model-space procedural appearance on exactly planar faces."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

MAX_PATTERN_TILES = 32
PATTERN_KINDS = ('stripes', 'grid')
PATTERN_KEYS = ('kind', 'pitch_mm', 'angle_deg', 'strength')
PATTERN_OFFSETS = ('offset_x_mm', 'offset_y_mm')
PX_PER_PERIOD = 20
TILE_PADDING = 2
MAX_PATTERN_AXIS_PX = 1024


def validate_planar_pattern(value):
    """Validate pattern pixels/parameters and the optional analytic mapping."""
    if isinstance(value, dict) and 'mapping' in value:
        from UI.model.cylindrical_appearance_pattern import CYLINDER_MAPPING, validate_wrap_options

        from UI.model.round_appearance_pattern import CONE_MAPPING, NEW_ROUND_MAPPINGS

        if value['mapping'] not in (CYLINDER_MAPPING, *NEW_ROUND_MAPPINGS):
            raise ValueError('Invalid face texture mapping.')
        if value['mapping'] == CONE_MAPPING and {'repeat_count', 'across_seam'} & value.keys():
            raise ValueError('A developed cone does not use rectangular seamless repeats.')
        extras = {'mapping', 'repeat_count', 'repeat_count_v', 'across_seam'}
        plain = {key: setting for key, setting in value.items() if key not in extras}
        verified = {**_validate_unmapped_pattern(plain), **{key: value[key] for key in extras & value.keys()}}
        validate_wrap_options(verified)
        return verified
    return _validate_unmapped_pattern(value)


def _validate_unmapped_pattern(value):
    """The texture is procedural; never load paths or user scripts."""
    if isinstance(value, dict) and value.get('kind') == 'image':
        from UI.model.planar_image_pattern import validate_image_pattern

        return validate_image_pattern(value)
    if (not isinstance(value, dict) or not set(PATTERN_KEYS) <= value.keys()
            or set(value) - {*PATTERN_KEYS, *PATTERN_OFFSETS}
            or any(key in value for key in PATTERN_OFFSETS) and not set(PATTERN_OFFSETS) <= value.keys()):
        raise ValueError('Invalid planar appearance pattern.')
    kind = value['kind']
    if not isinstance(kind, str) or kind not in PATTERN_KINDS:
        raise ValueError('Select a supported surface pattern.')
    pitch, angle, strength = (value[key] for key in PATTERN_KEYS[1:])
    if type(pitch) not in (int, float) or not .05 <= pitch <= 1000.:
        raise ValueError('Pattern pitch must be between 0.05 and 1000 mm.')
    if type(angle) not in (int, float) or not -180. <= angle <= 180.:
        raise ValueError('Pattern angle must be between −180° and 180°.')
    if type(strength) is not int or not 1 <= strength <= 100:
        raise ValueError('Pattern contrast must be a whole percentage between 1 and 100.')
    clean = {'kind': kind, 'pitch_mm': float(pitch), 'angle_deg': float(angle), 'strength': strength}
    if 'offset_x_mm' in value:
        offset = tuple(value[key] for key in PATTERN_OFFSETS)
        if any(type(item) not in (int, float) or not -1000. <= item <= 1000. for item in offset):
            raise ValueError('Face pattern offsets must be between −1000 and 1000 mm.')
        if any(offset):
            clean.update(zip(PATTERN_OFFSETS, map(float, offset), strict=True))
    return clean


@dataclass(frozen=True)
class PlanarPatternFrame:
    origin: tuple[float, float, float]
    across: tuple[float, float, float]
    along: tuple[float, float, float]

    def project(self, world_points):
        return (np.asarray(world_points, dtype=np.float64) - self.origin) @ np.array([self.across, self.along]).T


def planar_pattern_frame(face, body):
    """Use analytic plane orientation in body-local axes, not viewport axes."""
    if face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Apply a planar pattern to a flat face.')
    from UI.model.face_appearance import _body_frame

    neutral, _ = _body_frame(body)
    local = face.moved(neutral)
    normal = np.asarray(tuple(local.normal_at()), dtype=np.float64)
    normal /= np.linalg.norm(normal)
    # Choose a body-local axis far from parallel to the face normal. Round
    # only the comparison, so near-ties do not jump after a rigid transform.
    preferred = int(np.argmin(np.round(np.abs(normal), decimals=11)))
    axis = np.eye(3)[preferred]
    across = axis - normal * np.dot(axis, normal)
    across /= np.linalg.norm(across)
    along = np.cross(normal, across)
    transform = cad.Matrix(neutral.inverse().wrapped.Transformation())
    # The native face centre provides a stable rotation anchor even when the
    # same physical face is viewed at a different angle or screen zoom.
    origin = local.center(cad.CenterOf.MASS)
    world_origin = tuple(origin.transform(transform))
    world_across = tuple(cad.Vector(*across).transform(transform, is_direction=True))
    world_along = tuple(cad.Vector(*along).transform(transform, is_direction=True))
    return PlanarPatternFrame(world_origin, world_across, world_along)


@dataclass(frozen=True)
class PatternSampling:
    minimum: tuple[float, float]
    maximum: tuple[float, float]
    resolution: tuple[int, int]

    @property
    def padded_shape(self):
        return tuple(size + 2 * TILE_PADDING for size in self.resolution)

    def local_pixels(self, points):
        lo = np.asarray(self.minimum)
        span = np.asarray(self.maximum) - lo
        return (np.asarray(points) - lo) / span * self.resolution + TILE_PADDING


def plan_pattern_sampling(uv, pattern, *, max_axis=MAX_PATTERN_AXIS_PX):
    """Bound texture memory and fail instead of silently increasing the pitch."""
    uv = np.asarray(uv, dtype=np.float64)
    if uv.ndim != 2 or uv.shape[0] < 3 or uv.shape[1] != 2 or not np.isfinite(uv).all():
        raise ValueError('Pattern projection has no finite planar extent.')
    lower, upper = uv.min(axis=0), uv.max(axis=0)
    size = upper - lower
    if np.min(size) <= 1.e-8 or not np.isfinite(size).all():
        raise ValueError('Pattern projection has no finite planar extent.')
    if pattern['kind'] == 'image':
        from UI.model.planar_image_pattern import image_tile_sampling

        height, px, py = image_tile_sampling(pattern)
        density = max(px / pattern['width_mm'], py / height)
        raw = size * density
    else:
        raw = size / np.array((pattern['pitch_mm'], pattern.get('pitch_y_mm', pattern['pitch_mm']))) * PX_PER_PERIOD
    if not np.isfinite(raw).all() or np.max(raw) > max_axis - 2 * TILE_PADDING:
        if pattern['kind'] == 'image':
            raise ValueError('This face is too large for the chosen image width. Increase the image width.')
        raise ValueError('This face is too large for the chosen pattern pitch. Increase the pitch.')
    return PatternSampling(tuple(lower), tuple(upper), tuple(max(2, math.ceil(a)) for a in raw))


def sample_planar_pattern(plan, settings, *, periodic_x=None):
    """Sample a grayscale albedo motif, including color-safe tile gutters."""
    width, height = plan.padded_shape
    x = (np.arange(width) - TILE_PADDING + .5) / plan.resolution[0]
    y = (np.arange(height) - TILE_PADDING + .5) / plan.resolution[1]
    x = plan.minimum[0] + x * (plan.maximum[0] - plan.minimum[0])
    y = plan.minimum[1] + y * (plan.maximum[1] - plan.minimum[1])
    if settings['kind'] == 'image':
        from UI.model.planar_image_pattern import sample_image_albedo

        return sample_image_albedo(x, y, settings, periodic_x=periodic_x)
    x = x - settings.get('offset_x_mm', 0.)
    y = y - settings.get('offset_y_mm', 0.)
    rad = math.radians(settings['angle_deg'])
    k = math.tau / settings['pitch_mm']
    c, s = math.cos(rad), math.sin(rad)
    u = np.cos(k * (x[None, :] * c + y[:, None] * s))
    value = .5 + .5 * u
    if settings['kind'] == 'grid':
        pitch_y = settings.get('pitch_y_mm', settings['pitch_mm'])
        v = np.cos((math.tau / pitch_y) * (-x[None, :] * s + y[:, None] * c))
        value = value * (.5 + .5 * v)
    strength = settings['strength'] * .006
    return np.rint(255 * (1 - strength * (1 - value))).astype(np.uint8)
