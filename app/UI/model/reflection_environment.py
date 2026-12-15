"""Original linear-light diagnostic environments, independent of CAD material."""
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from UI.model.surface_fields import _normalized


PRESETS = ('studio', 'overcast', 'warm')
LABELS = {'studio': 'Studio Panels', 'overcast': 'Overcast Window', 'warm': 'Warm Workshop'}
# Center directions (root coordinates), angular widths and linear radiances.
# No photographs, external textures, or borrowed environment assets.
_PANELS = {
    'studio': (((.3, -.8, .6), .27, (3.4, 3.2, 2.9)),
               ((-.9, .35, .35), .16, (2.1, 2.5, 3.1)),
               ((.75, .45, .8), .12, (1.7, 1.9, 2.1))),
    'overcast': (((-.2, -.6, .9), .45, (1.8, 2.3, 2.9)),
                 ((.8, .7, .2), .29, (.28, .50, .85)),
                 ((.3, -.1, -.4), .34, (.25, .27, .29))),
    'warm': (((.7, -.6, .4), .35, (3.3, 2.0, 1.0)),
             ((-.65, .25, .9), .22, (.85, 1.6, 2.1)),
             ((-.25, .9, -.1), .19, (2.1, 1.2, .7))),
}


@dataclass(frozen=True)
class EnvironmentSettings:
    preset: str = PRESETS[0]
    rotation: float = 0.
    exposure: float = 0.
    mirror: bool = True
    opacity: float = 1.

    def __post_init__(self):
        if not isinstance(self.preset, str) or self.preset not in PRESETS or type(self.mirror) is not bool:
            raise ValueError('Invalid reflection environment.')
        for flag, low, high in (('rotation', -360., 360.), ('exposure', -4., 4.), ('opacity', 0., 1.)):
            value = getattr(self, flag)
            if type(value) not in (float, int) or not low <= value <= high:
                raise ValueError('Invalid reflection environment setting.')
            object.__setattr__(self, flag, float(value))

    def serialize(self):
        return {key: getattr(self, key) for key in ('preset', 'rotation', 'exposure', 'mirror', 'opacity')}

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict) or set(data) != {'preset', 'rotation', 'exposure', 'mirror', 'opacity'}:
            raise ValueError('Invalid saved reflection environment.')
        return cls(**data)


@lru_cache(maxsize=len(PRESETS))
def environment_panels(preset):
    if preset not in _PANELS:
        raise ValueError('Invalid reflection environment.')
    return tuple((*tuple(map(float, _normalized(direction))), width, rgb)
                 for direction, width, rgb in _PANELS[preset])


def reflected_directions(normals, to_camera):
    normal, toward = _normalized(normals), _normalized(to_camera)
    return 2. * np.sum(normal * toward, axis=-1, keepdims=True) * normal - toward


def studio_radiance(direction, settings):
    """Evaluate a smooth, rotated HDR field at world reflected directions."""
    direction = _normalized(direction)
    x, y, z = np.moveaxis(direction, -1, 0)
    angle = np.radians(settings.rotation)
    c, s = np.cos(angle), np.sin(angle)
    rotated = np.stack((c * x + s * y, -s * x + c * y, z), axis=-1)
    if not settings.mirror:
        # Neutral chrome diagnostic, with no directional environment panels.
        return np.broadcast_to((.39, .41, .44), rotated.shape)
    radiance = np.stack((.11 + .15 * (z + 1.), .12 + .17 * (z + 1.), .14 + .20 * (z + 1.)), axis=-1)
    for nx, ny, nz, width, rgb in environment_panels(settings.preset):
        dot = np.clip(rotated @ np.array((nx, ny, nz)), -1., 1.)
        mask = np.exp((dot - 1.) / width ** 2)
        radiance += mask[..., None] * rgb
    return radiance * 2. ** settings.exposure


def environment_rgb(direction, settings):
    """Tone map smooth original HDR panels to deterministic display RGB."""
    radiance = studio_radiance(direction, settings)
    return np.power(radiance / (1. + radiance), 1. / 2.2)
