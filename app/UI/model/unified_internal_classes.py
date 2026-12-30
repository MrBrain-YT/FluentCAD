"""Reviewed legacy Unified internal-thread reference values for cosmetic Hole and Thread."""
from dataclasses import dataclass
import math

from UI.model.unified_class_reference import (
    CIRCULAR_479_REFERENCES, CIRCULAR_479_URL, H28_1957, H28_1957_PROVISIONAL_MINOR, HistoricalUnifiedReference,
    H28_1969, H28_1969_THREE_PLACE,
)

from UI.model.unified_numbered_classes import NUMBERED_INTERNAL_ROWS, NUMBERED_INTERNAL_CLASSES


UNIFIED_INTERNAL_CLASS_ARCHIVE = 706
UNIFIED_BORE_THREAD_ARCHIVE = 709
UNIFIED_INTERNAL_CLASSES = ('1B', '2B', '3B')
UNIFIED_REFERENCE_SOURCE = CIRCULAR_479_URL


@dataclass(frozen=True)
class UnifiedInternalClass:
    """Reference limit record in millimeters, not a modeled thread or gauge."""

    minor_minimum: float
    minor_maximum: float
    pitch_minimum: float
    pitch_maximum: float
    reference: HistoricalUnifiedReference

    def accepts_bore(self, diameter):
        return math.isfinite(diameter) and self.minor_minimum - 1.e-6 <= diameter <= self.minor_maximum + 1.e-6


# NBS Circular 479 (1949), Tables 5 and 7 (printed pages 24 and 27).
# Values are historical internal limits at nominal-diameter engagement.
# Key, minor diameter interval, pitch minimum and maxima for 1B/2B/3B, in inches.
# This deliberately does not extrapolate to other sizes, classes or engagement.
# Historical 1/2-12 UNC differs from the catalogue’s 1/2-13 UNC.
_ROWS = {
    '1/4-20 UNC': (.1959, .2067, .2175, (.2248, .2223, .2211)),
    '5/16-18 UNC': (.2524, .2630, .2764, (.2843, .2817, .2803)),
    '3/8-16 UNC': (.3073, .3182, .3344, (.3429, .3401, .3387)),
    '7/16-14 UNC': (.3602, .3717, .3911, (.4003, .3972, .3957)),
    '9/16-12 UNC': (.4723, .4843, .5084, (.5186, .5152, .5135)),
    '5/8-11 UNC': (.5266, .5391, .5660, (.5767, .5732, .5714)),
    '3/4-10 UNC': (.6417, .6545, .6850, (.6965, .6927, .6907)),
    '7/8-9 UNC': (.7547, .7681, .8028, (.8151, .8110, .8089)),
    '1/4-28 UNF': (.2113, .2190, .2268, (.2333, .2311, .2300)),
    '5/16-24 UNF': (.2674, .2754, .2854, (.2925, .2902, .2890)),
    '3/8-24 UNF': (.3299, .3372, .3479, (.3553, .3528, .3516)),
    '7/16-20 UNF': (.3834, .3916, .4050, (.4131, .4104, .4091)),
    '1/2-20 UNF': (.4459, .4537, .4675, (.4759, .4731, .4717)),
    '9/16-18 UNF': (.5024, .5106, .5264, (.5353, .5323, .5308)),
    '5/8-18 UNF': (.5649, .5730, .5889, (.5980, .5949, .5934)),
    '3/4-16 UNF': (.6823, .6908, .7094, (.7192, .7159, .7143)),
    '7/8-14 UNF': (.7977, .8068, .8286, (.8392, .8356, .8339)),
}


# H28 Part I Table III.10, inches. The 1B and 2B bore limits are
# printed with three places and share the footnote about pending revision.
_H28_ROWS = {
    '1/2-13 UNC': ((.417, .434, .4500, .4597), (.417, .434, .4500, .4565), (.4170, .4284, .4500, .4548)),
}


def available_unified_internal_classes(designation):
    if not isinstance(designation, str):
        return ()
    if designation in NUMBERED_INTERNAL_ROWS:
        return NUMBERED_INTERNAL_CLASSES
    return UNIFIED_INTERNAL_CLASSES if designation in _ROWS or designation in _H28_ROWS else ()


def unified_internal_class(designation, tolerance):
    if tolerance not in available_unified_internal_classes(designation):
        raise ValueError('Choose a supported Unified internal class for this thread size.')
    if designation in NUMBERED_INTERNAL_ROWS:
        values = NUMBERED_INTERNAL_ROWS[designation][NUMBERED_INTERNAL_CLASSES.index(tolerance)]
        reference = (H28_1969_THREE_PLACE if tolerance == '2B' and not designation.startswith('#4-')
                     else H28_1969)
        return UnifiedInternalClass(*(inch * 25.4 for inch in values), reference)
    index = UNIFIED_INTERNAL_CLASSES.index(tolerance)
    if designation in _H28_ROWS:
        values = _H28_ROWS[designation][index]
        reference = H28_1957 if index == 2 else H28_1957_PROVISIONAL_MINOR
    else:
        low, high, pitch, maxima = _ROWS[designation]
        values = low, high, pitch, maxima[index]
        reference = CIRCULAR_479_REFERENCES[True, designation.rsplit(' ', 1)[1]]
    return UnifiedInternalClass(*(inch * 25.4 for inch in values), reference)


def uses_unified_internal_class(parameters):
    return parameters.get('tap_standard') == 'unified_inch' and parameters.get('tolerance') is not None

def uses_unified_bore_thread_class(parameters):
    return (parameters.get('thread_standard') == 'unified_inch'
            and parameters.get('tolerance') in UNIFIED_INTERNAL_CLASSES)
