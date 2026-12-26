"""Reviewed legacy Unified internal-thread reference values for cosmetic Hole and Thread."""
from dataclasses import dataclass
import math


UNIFIED_INTERNAL_CLASS_ARCHIVE = 706
UNIFIED_BORE_THREAD_ARCHIVE = 709
UNIFIED_INTERNAL_CLASSES = ('1B', '2B', '3B')
UNIFIED_REFERENCE_SOURCE = 'https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular479.pdf'


@dataclass(frozen=True)
class UnifiedInternalClass:
    """Reference limit record in millimeters, not a modeled thread or gauge."""

    minor_minimum: float
    minor_maximum: float
    pitch_minimum: float
    pitch_maximum: float

    def accepts_bore(self, diameter):
        return math.isfinite(diameter) and self.minor_minimum - 1.e-6 <= diameter <= self.minor_maximum + 1.e-6


# NBS Circular 479 (1949), Tables 5 and 7 (printed pages 24 and 27).
# Values are historical internal limits at nominal-diameter engagement.
# Key, minor diameter interval, pitch minimum and maxima for 1B/2B/3B, in inches.
# This deliberately does not extrapolate to other sizes, classes or engagement.
_ROWS = {
    '1/4-20 UNC': (.1959, .2067, .2175, (.2248, .2223, .2211)),
    '5/16-18 UNC': (.2524, .2630, .2764, (.2843, .2817, .2803)),
    '3/8-16 UNC': (.3073, .3182, .3344, (.3429, .3401, .3387)),
    '1/4-28 UNF': (.2113, .2190, .2268, (.2333, .2311, .2300)),
    '5/16-24 UNF': (.2674, .2754, .2854, (.2925, .2902, .2890)),
    '3/8-24 UNF': (.3299, .3372, .3479, (.3553, .3528, .3516)),
}


def available_unified_internal_classes(designation):
    return UNIFIED_INTERNAL_CLASSES if isinstance(designation, str) and designation in _ROWS else ()


def unified_internal_class(designation, tolerance):
    if tolerance not in available_unified_internal_classes(designation):
        raise ValueError('Choose a supported Unified internal class for this thread size.')
    low, high, pitch, maxima = _ROWS[designation]
    return UnifiedInternalClass(low * 25.4, high * 25.4, pitch * 25.4,
                                maxima[UNIFIED_INTERNAL_CLASSES.index(tolerance)] * 25.4)


def uses_unified_internal_class(parameters):
    return parameters.get('tap_standard') == 'unified_inch' and parameters.get('tolerance') is not None

def uses_unified_bore_thread_class(parameters):
    return (parameters.get('thread_standard') == 'unified_inch'
            and parameters.get('tolerance') in UNIFIED_INTERNAL_CLASSES)
