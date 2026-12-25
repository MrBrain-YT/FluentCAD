"""Local coordinates shared by cursor previews and exact sketch placement."""
from dataclasses import dataclass
import math

import numpy as np

POLYGON_DIAMETER_FIELDS = {'polygon': 'Circumdiameter', 'circumscribed_polygon': 'Across flats'}
RADIAL_FIELDS = {'Length', 'Radius', 'Diameter', 'Major radius', *POLYGON_DIAMETER_FIELDS.values()}
TRANSVERSE_FIELDS = {'Height', 'Minor radius', 'Slot width'}


@dataclass(frozen=True)
class SketchPointerInput:
    origin: np.ndarray
    u: np.ndarray
    v: np.ndarray
    fields: tuple[str, ...]
    scale: float = 1.0
    display_name: str | None = None

    def components(self, point):
        vector = np.asarray(point) - self.origin
        return float(np.dot(vector, self.u)), float(np.dot(vector, self.v))

    def measured(self, point):
        x, y = self.components(point)
        if self.fields[0] in RADIAL_FIELDS or self.fields == ('Width',):
            values = (math.hypot(x, y) * self.scale, math.degrees(math.atan2(y, x)))
        elif self.fields == ('Angle',):
            values = (math.degrees(math.atan2(y, x)) % 360,)
        elif self.fields[0] in TRANSVERSE_FIELDS:
            values = (abs(y) * self.scale,)
        else:
            values = (abs(x) * self.scale, abs(y) * self.scale)
        return dict(zip(self.fields, values))

    def resolved(self, point, overrides):
        if not overrides:
            return point
        x, y = self.components(point)
        values = self.measured(point) | overrides
        if self.fields[0] in RADIAL_FIELDS or self.fields == ('Width',) or self.fields == ('Angle',):
            magnitude = (math.hypot(x, y) or 1.) if self.fields == ('Angle',) else values[self.fields[0]] / self.scale
            angle = math.radians(values.get('Angle', math.degrees(math.atan2(y, x))))
            x, y = magnitude * math.cos(angle), magnitude * math.sin(angle)
        elif self.fields[0] in TRANSVERSE_FIELDS:
            y = values[self.fields[0]] / self.scale * (-1 if y < 0 else 1)
        else:
            x = values['Width'] / self.scale * (-1 if x < 0 else 1)
            y = values['Height'] / self.scale * (-1 if y < 0 else 1)
        return self.origin + x * self.u + y * self.v


@dataclass(frozen=True)
class ArcRadiusInput:
    origin: np.ndarray
    axis: np.ndarray
    half_chord: float
    fields = ('Radius',)

    def measured(self, point):
        rise = abs(float(np.dot(np.asarray(point) - self.origin, self.axis)))
        return {'Radius': (self.half_chord**2 + rise**2) / (2 * rise) if rise > 1e-8 else 0.}

    def resolved(self, point, overrides):
        if not overrides:
            return point
        radius = overrides['Radius']
        if radius < self.half_chord:
            return None
        old = float(np.dot(np.asarray(point) - self.origin, self.axis))
        delta = math.sqrt(max(radius**2 - self.half_chord**2, 0.))
        rise = radius + delta if abs(old) > self.half_chord else self.half_chord**2 / (radius + delta)
        return self.origin + math.copysign(rise, old) * self.axis
