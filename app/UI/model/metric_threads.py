"""Selected ISO metric diameters and pitches, expressed in millimeters."""
from dataclasses import dataclass
from math import sqrt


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
            deviation, internal_width, external_width = _GRADE_6[self.pitch]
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

    def thread_deviation(self, internal, tolerance):
        if tolerance is None:
            return 0.
        classes = ('6H', '6G') if internal else ('6h', '6g')
        if tolerance not in classes:
            raise ValueError('Choose a tolerance class for the selected internal or external thread.')
        allowance = _GRADE_6[self.pitch][0] / 1000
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


# Selected size and pitch combinations from the ISO 261 plan and the ISO 262 series.
COARSE = ((2, .4), (2.5, .45), (3, .5), (3.5, .6), (4, .7), (5, .8), (6, 1), (7, 1), (8, 1.25),
          (10, 1.5), (12, 1.75), (14, 2), (16, 2), (18, 2.5), (20, 2.5), (22, 2.5), (24, 3),
          (27, 3), (30, 3.5), (33, 3.5), (36, 4), (39, 4))
FINE = ((8, 1), (10, 1.25), (10, 1), (12, 1.5), (12, 1.25), (14, 1.5), (16, 1.5), (18, 2), (18, 1.5),
        (20, 2), (20, 1.5), (22, 2), (22, 1.5), (24, 2), (27, 2), (30, 2), (33, 2), (36, 3), (39, 3))

# ISO 965-1 tables 1–3, fundamental deviation, internal minor width, external major width (µm).
_GRADE_6 = {
    .4: (19, 112, 95), .45: (20, 125, 100), .5: (20, 140, 106), .6: (21, 160, 125),
    .7: (22, 180, 140), .8: (24, 200, 150), 1.: (26, 236, 180), 1.25: (28, 265, 212),
    1.5: (32, 300, 236), 1.75: (34, 335, 265), 2.: (38, 375, 280), 2.5: (42, 450, 335),
    3.: (48, 500, 375), 3.5: (53, 560, 425), 4.: (60, 600, 475),
}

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
