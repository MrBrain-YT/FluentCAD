"""ISO 261 metric diameters and pitches, expressed in millimeters."""
from dataclasses import dataclass
from math import sqrt

from UI.model.metric_thread_limits import GRADE_6


@dataclass(frozen=True)
class MetricThread:
    diameter: float
    pitch: float
    coarse: bool

    @property
    def designation(self):
        return f'M{self.diameter:g}x{self.pitch:g}'

    @property
    def label(self):
        series = 'coarse' if self.coarse else 'fine'
        return f'M{self.diameter:g} × {self.pitch:g} · {series}'

    @property
    def triangle_height(self):
        return sqrt(3) * self.pitch / 2

    def blank_range(self, internal, tolerance=None):
        if tolerance is not None:
            deviation, internal_width, external_width = GRADE_6[self.pitch]
            self.thread_deviation(internal, tolerance)
            if internal:
                minimum = self.diameter - 5 * self.triangle_height / 4
                minimum += deviation / 1000 if tolerance == '6G' else 0.
                return minimum, minimum + internal_width / 1000
            maximum = self.diameter - (deviation / 1000 if tolerance == '6g' else 0.)
            return maximum - external_width / 1000, maximum
        pitch_diameter = self.diameter - 3 * self.triangle_height / 4
        if internal:
            return self.diameter - 5 * self.triangle_height / 4, pitch_diameter
        return pitch_diameter, self.diameter

    def legacy_classes(self, internal):
        if self.diameter <= 1.4:
            return () if internal else ('6h',)
        if internal:
            return ('6H', '6G') if GRADE_6[self.pitch][1] is not None else ()
        return ('6g', '6h')

    def thread_deviation(self, internal, tolerance):
        if tolerance is None:
            return 0.
        if tolerance not in self.legacy_classes(internal):
            raise ValueError('Choose a tolerance class for the selected internal or external thread.')
        allowance = GRADE_6[self.pitch][0] / 1000
        return allowance if tolerance == '6G' else -allowance if tolerance == '6g' else 0.

    def cutting_depth(self, diameter, internal, tolerance=None):
        minimum, maximum = self.blank_range(internal, tolerance)
        if not minimum - 1e-6 <= diameter <= maximum + 1e-6:
            label = 'hole' if internal else 'shaft'
            raise ValueError(f'{self.designation} needs a {label} diameter between {minimum:.3f} and '
                             f'{maximum:.3f} mm. The selected cylinder is {diameter:.3f} mm.')
        root = self.diameter if internal else self.diameter - 17 * self.triangle_height / 12
        root += self.thread_deviation(internal, tolerance)
        return abs(root - diameter) / 2


# ISO 261:1998 table 2. Coarse pitch is a series, not necessarily
# the largest pitch in a size group. Several sizes have fine pitches only.
COARSE = ((1, .25), (1.1, .25), (1.2, .25), (1.4, .3), (1.6, .35), (1.8, .35),
          (2, .4), (2.2, .45), (2.5, .45), (3, .5), (3.5, .6), (4, .7), (4.5, .75),
          (5, .8), (6, 1), (7, 1), (8, 1.25), (9, 1.25), (10, 1.5), (11, 1.5),
          (12, 1.75), (14, 2), (16, 2), (18, 2.5), (20, 2.5), (22, 2.5), (24, 3),
          (27, 3), (30, 3.5), (33, 3.5), (36, 4), (39, 4), (42, 4.5), (45, 4.5),
          (48, 5), (52, 5), (56, 5.5), (60, 5.5), (64, 6), (68, 6))
_FINE_DIAMETERS = {
    .2: (1, 1.1, 1.2, 1.4, 1.6, 1.8),
    .25: (2, 2.2),
    .35: (2.5, 3, 3.5),
    .5: (4, 4.5, 5, 5.5),
    .75: (6, 7, 8, 9, 10, 11),
    1: (8, 9, 10, 11, 12, 14, 15, 16, 17, 18, 20, 22, 24, 25, 27, 28, 30),
    1.25: (10, 12, 14),  # M14×1.25 is for spark plugs.
    1.5: (12, 14, 15, 16, 17, 18, 20, 22, 24, 25, 26, 27, 28, 30, 32, 33, 35, 36, 38, 39,
          40, 42, 45, 48, 50, 52, 55, 56, 58, 60, 62, 64, 65, 68, 70, 72, 75, 76, 80),
    2: (18, 20, 22, 24, 25, 27, 28, 30, 32, 33, 36, 39, 40, 42, 45, 48, 50, 52, 55, 56, 58,
        60, 62, 64, 65, 68, 70, 72, 75, 76, 78, 80, 82, *range(85, 151, 5)),
    3: (30, 33, 36, 39, 40, 42, 45, 48, 50, 52, 55, 56, 58, 60, 62, 64, 65, 68,
        70, 72, 75, 76, 80, *range(85, 251, 5)),
    4: (42, 45, 48, 52, 55, 56, 58, 60, 62, 64, 65, 68, 70, 72, 75, 76, 80, *range(85, 301, 5)),
    6: (70, 72, 76, 80, *range(85, 301, 5)),
    8: (125, *range(130, 301, 10)),
}
FINE = tuple((d, p) for p, diameters in _FINE_DIAMETERS.items() for d in diameters)

_PRESETS = [MetricThread(diameter, pitch, coarse) for coarse, series in ((True, COARSE), (False, FINE))
            for diameter, pitch in series]
METRIC_THREADS = {preset.designation: preset
                  for preset in sorted(_PRESETS, key=lambda item: (item.diameter, not item.coarse, -item.pitch))}


def metric_thread(designation):
    if not isinstance(designation, str) or designation not in METRIC_THREADS:
        raise ValueError('Choose a supported metric thread designation.')
    return METRIC_THREADS[designation]


def matching_thread(diameter, internal):
    def rank(preset):
        matching_diameter = preset.diameter - preset.pitch if internal else preset.diameter
        return round(abs(diameter - matching_diameter), 9), not preset.coarse

    candidates = []
    for preset in METRIC_THREADS.values():
        minimum, maximum = preset.blank_range(internal)
        if minimum - 1e-6 <= diameter <= maximum + 1e-6:
            candidates.append(preset)
    return min(candidates, key=rank, default=None)
