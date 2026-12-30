"""Nominal thread libraries with explicit standards and units."""
from dataclasses import dataclass
from fractions import Fraction
import math

from UI.model.metric_threads import METRIC_THREADS, matching_thread, metric_thread
from UI.model.unified_thread_limits import ADDITIONAL_LIMITS


@dataclass(frozen=True)
class UnifiedThread:
    size: str
    major_inch: float
    tpi: int | float
    family: str

    @property
    def designation(self):
        return f'{self.size}-{self.tpi:g} {self.family}'

    @property
    def label(self):
        return self.designation

    @property
    def diameter(self):
        return self.major_inch * 25.4

    @property
    def pitch(self):
        return 25.4 / self.tpi

    @property
    def triangle_height(self):
        return math.sqrt(3) * self.pitch / 2

    def blank_range(self, internal, tolerance=None):
        if tolerance is not None:
            raise ValueError('Unified inch presets currently use the basic profile only.')
        pitch_diameter = self.diameter - 3 * self.triangle_height / 4
        if internal:
            return self.diameter - 5 * self.triangle_height / 4, pitch_diameter
        return pitch_diameter, self.diameter

    def cutting_depth(self, diameter, internal, tolerance=None):
        minimum, maximum = self.blank_range(internal, tolerance)
        if not minimum - 1e-6 <= diameter <= maximum + 1e-6:
            raise ValueError(f'{self.designation} needs a diameter between {minimum:.3f} and '
                             f'{maximum:.3f} mm on this face.')
        root_diameter = self.diameter if internal else self.diameter - 17 * self.triangle_height / 12
        return abs(root_diameter - diameter) / 2


# Original UNC and UNF series shared with the historical class tables.
_UNIFIED_SIZES = (
    ('#4', .112, 40, 48), ('#6', .138, 32, 40), ('#8', .164, 32, 36),
    ('#10', .190, 24, 32), ('#12', .216, 24, 28),
    ('1/4', .250, 20, 28), ('5/16', .3125, 18, 24), ('3/8', .375, 16, 24),
    ('7/16', .4375, 14, 20), ('1/2', .500, 13, 20), ('9/16', .5625, 12, 18),
    ('5/8', .625, 11, 18), ('3/4', .750, 10, 16), ('7/8', .875, 9, 14),
)
_UNIFIED_ENTRIES = [UnifiedThread(size, diameter, pitch, series)
                    for size, diameter, coarse, fine in _UNIFIED_SIZES
                    for pitch, series in ((coarse, 'UNC'), (fine, 'UNF'))]


def _additional_thread(name):
    # Only parse reviewed table keys, never designations supplied by a project.
    size, spec = name.rsplit('-', 1)
    tpi, family = spec.split()
    if size.startswith('#'):
        diameter = (60 + 13 * int(size[1:])) / 1000
    else:
        diameter = float(sum(Fraction(part) for part in size.split()))
    return UnifiedThread(size, diameter, float(tpi), family)


_UNIFIED_ENTRIES.extend(_additional_thread(key) for key in ADDITIONAL_LIMITS)
UNIFIED_THREADS = {entry.designation: entry for entry in
                   sorted(_UNIFIED_ENTRIES, key=lambda entry: (entry.major_inch, entry.tpi))}

THREAD_LIBRARIES = {'iso_metric': METRIC_THREADS, 'unified_inch': UNIFIED_THREADS}


def thread_definition(standard, designation):
    if standard == 'iso_metric':
        return metric_thread(designation)
    if standard == 'unified_inch' and isinstance(designation, str) and designation in UNIFIED_THREADS:
        return UNIFIED_THREADS[designation]
    raise ValueError('Choose a supported thread standard and designation.')


def group_thread_sizes(standard):
    groups = {}
    for entry in THREAD_LIBRARIES[standard].values():
        size = f'M{entry.diameter:g}' if standard == 'iso_metric' else entry.size
        groups.setdefault(size, []).append(entry)
    return groups


def unified_thread_class_options(designation, *, internal):
    """Historical options only. Modern profiles use thread_classes.class_options."""
    if internal is None:
        return ()
    if internal:
        from UI.model.unified_internal_classes import available_unified_internal_classes

        return available_unified_internal_classes(designation)
    from UI.model.unified_external_classes import available_unified_external_classes

    return available_unified_external_classes(designation)


def unified_cosmetic_blank_range(designation, internal, tolerance):
    if internal:
        from UI.model.unified_internal_classes import unified_internal_class

        limits = unified_internal_class(designation, tolerance)
        return limits.minor_minimum, limits.minor_maximum
    from UI.model.unified_external_classes import unified_external_class

    limits = unified_external_class(designation, tolerance)
    return limits.major_minimum, limits.major_maximum


# A cylinder cannot distinguish pitches at the same nominal diameter.
# Keep the previous choice for equally good matches on existing shafts.
_PREFERRED_FINE = {
    8: (1,), 10: (1, 1.25), 12: (1.25, 1.5), 14: (1.5,), 16: (1.5,),
    18: (1.5, 2), 20: (1.5, 2), 22: (1.5, 2), 24: (2,), 27: (2,),
    30: (2,), 33: (2,), 36: (3,), 39: (3,),
}


def _match_rank(entry, distance):
    if isinstance(entry, UnifiedThread):
        preferred = entry.designation not in ADDITIONAL_LIMITS
    else:
        preferred = entry.coarse or entry.pitch in _PREFERRED_FINE.get(entry.diameter, ())
    return round(abs(distance), 9), not preferred, entry.pitch, entry.designation, entry


def match_library_thread(standard, diameter, internal, *, tolerance=None, thread_class_profile=None):
    if thread_class_profile is not None:
        from UI.model.thread_classes import class_profile

        candidates = []
        for entry in THREAD_LIBRARIES[standard].values():
            try:
                limits = class_profile(standard, entry.designation, tolerance, internal, thread_class_profile)
                limits.crest_for_stock(diameter, entry.diameter)
            except ValueError:
                continue
            ideal = limits.target_crest if internal else entry.diameter
            candidates.append(_match_rank(entry, diameter - ideal))
        return min(candidates)[-1] if candidates else None
    if standard == 'iso_metric' and tolerance is None:
        return matching_thread(diameter, internal)
    groups = THREAD_LIBRARIES[standard]
    candidates = []
    for entry in groups.values():
        if standard == 'unified_inch' and tolerance is not None:
            if tolerance not in unified_thread_class_options(entry.designation, internal=internal):
                continue
            low, high = unified_cosmetic_blank_range(entry.designation, internal, tolerance)
        else:
            if standard == 'iso_metric' and tolerance is not None and tolerance not in entry.legacy_classes(internal):
                continue
            low, high = entry.blank_range(internal, tolerance)
        if low - 1e-6 <= diameter <= high + 1e-6:
            ideal = low if internal else high
            candidates.append(_match_rank(entry, diameter - ideal))
    return min(candidates)[-1] if candidates else None
