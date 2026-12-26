"""Reviewed historical external Unified limits, for cosmetic Thread only."""
from dataclasses import dataclass
import math


UNIFIED_EXTERNAL_CLASS_ARCHIVE = 707
UNIFIED_EXTERNAL_CLASSES = ('1A', '2A', '3A')


@dataclass(frozen=True)
class UnifiedExternalClass:
    major_minimum: float
    major_maximum: float
    pitch_minimum: float
    pitch_maximum: float

    def accepts(self, diameter):
        return math.isfinite(diameter) and self.major_minimum - 1.e-6 <= diameter <= self.major_maximum + 1.e-6


# NBS Circular 479 (1949), Tables 4 and 6, nominal engagement.
# https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular479.pdf
# Historical major and pitch limits in inches, ordered (1A, 2A, 3A);
# no limits are interpolated and no modeled groove is derived from these rows.
_ROWS = {
    '1/4-20 UNC': ((.2367, .2489, .2108, .2164), (.2408, .2489, .2127, .2164), (.2419, .2500, .2147, .2175)),
    '5/16-18 UNC': ((.2982, .3113, .2691, .2752), (.3026, .3113, .2712, .2752), (.3038, .3125, .2734, .2764)),
    '1/4-28 UNF': ((.2392, .2490, .2208, .2258), (.2425, .2490, .2225, .2258), (.2435, .2500, .2243, .2268)),
    '5/16-24 UNF': ((.3006, .3114, .2788, .2843), (.3042, .3114, .2806, .2843), (.3053, .3125, .2827, .2854)),
}


def available_unified_external_classes(designation):
    return UNIFIED_EXTERNAL_CLASSES if isinstance(designation, str) and designation in _ROWS else ()


def unified_external_class(designation, tolerance):
    if tolerance not in available_unified_external_classes(designation):
        raise ValueError('Choose a supported Unified external class for this thread size.')
    return UnifiedExternalClass(*(inch * 25.4 for inch in _ROWS[designation][UNIFIED_EXTERNAL_CLASSES.index(tolerance)]))


def uses_unified_external_class(parameters):
    from UI.model.unified_internal_classes import uses_unified_bore_thread_class

    return (parameters.get('thread_standard') == 'unified_inch' and parameters.get('tolerance') is not None
            and not uses_unified_bore_thread_class(parameters))
