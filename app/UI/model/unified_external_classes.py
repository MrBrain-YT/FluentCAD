"""Reviewed historical external Unified limits, for cosmetic Thread only."""
from dataclasses import dataclass
import math

from UI.model.unified_class_reference import CIRCULAR_479_REFERENCES, H28_1957, H28_1969, H28_1969_UNCOATED, HistoricalUnifiedReference

from UI.model.unified_numbered_classes import NUMBERED_EXTERNAL_ROWS, NUMBERED_EXTERNAL_CLASSES


UNIFIED_EXTERNAL_CLASS_ARCHIVE = 707
UNIFIED_EXTERNAL_CLASSES = ('1A', '2A', '3A')


@dataclass(frozen=True)
class UnifiedExternalClass:
    major_minimum: float
    major_maximum: float
    pitch_minimum: float
    pitch_maximum: float
    reference: HistoricalUnifiedReference

    def accepts(self, diameter):
        return math.isfinite(diameter) and self.major_minimum - 1.e-6 <= diameter <= self.major_maximum + 1.e-6


# NBS Circular 479 (1949), Tables 4 and 6, nominal engagement.
# https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular479.pdf
# Historical major and pitch limits in inches, ordered (1A, 2A, 3A);
# no limits are interpolated and no modeled groove is derived from these rows.
# Historical 1/2-12 UNC differs from the catalogue’s 1/2-13 UNC.
_ROWS = {
    '1/4-20 UNC': ((.2367, .2489, .2108, .2164), (.2408, .2489, .2127, .2164), (.2419, .2500, .2147, .2175)),
    '5/16-18 UNC': ((.2982, .3113, .2691, .2752), (.3026, .3113, .2712, .2752), (.3038, .3125, .2734, .2764)),
    '3/8-16 UNC': ((.3595, .3737, .3266, .3331), (.3643, .3737, .3287, .3331), (.3656, .3750, .3311, .3344)),
    '7/16-14 UNC': ((.4206, .4361, .3826, .3897), (.4258, .4361, .3850, .3897), (.4272, .4375, .3876, .3911)),
    '9/16-12 UNC': ((.5437, .5609, .4990, .5068), (.5495, .5609, .5016, .5068), (.5511, .5625, .5045, .5084)),
    '5/8-11 UNC': ((.6052, .6234, .5561, .5644), (.6113, .6234, .5589, .5644), (.6129, .6250, .5619, .5660)),
    '3/4-10 UNC': ((.7288, .7482, .6744, .6832), (.7353, .7482, .6773, .6832), (.7371, .7500, .6806, .6850)),
    '7/8-9 UNC': ((.8523, .8731, .7914, .8009), (.8592, .8731, .7946, .8009), (.8611, .8750, .7981, .8028)),
    '1/4-28 UNF': ((.2392, .2490, .2208, .2258), (.2425, .2490, .2225, .2258), (.2435, .2500, .2243, .2268)),
    '5/16-24 UNF': ((.3006, .3114, .2788, .2843), (.3042, .3114, .2806, .2843), (.3053, .3125, .2827, .2854)),
    '3/8-24 UNF': ((.3631, .3739, .3411, .3468), (.3667, .3739, .3430, .3468), (.3678, .3750, .3450, .3479)),
    '7/16-20 UNF': ((.4240, .4362, .3975, .4037), (.4281, .4362, .3995, .4037), (.4294, .4375, .4019, .4050)),
    '1/2-20 UNF': ((.4865, .4987, .4598, .4662), (.4906, .4987, .4619, .4662), (.4919, .5000, .4643, .4675)),
    '9/16-18 UNF': ((.5480, .5611, .5182, .5250), (.5524, .5611, .5205, .5250), (.5538, .5625, .5230, .5264)),
    '5/8-18 UNF': ((.6105, .6236, .5805, .5875), (.6149, .6236, .5828, .5875), (.6163, .6250, .5854, .5889)),
    '3/4-16 UNF': ((.7343, .7485, .7004, .7079), (.7391, .7485, .7029, .7079), (.7406, .7500, .7056, .7094)),
    '7/8-14 UNF': ((.8579, .8734, .8189, .8270), (.8631, .8734, .8216, .8270), (.8647, .8750, .8245, .8286)),
}


# H28 Part I Table III.10 general external values, in inches. Not
# the alternatives for coated threads or unfinished hot-rolled stock.
_H28_ROWS = {
    '1/2-13 UNC': ((.4822, .4985, .4411, .4485), (.4876, .4985, .4435, .4485), (.4891, .5000, .4463, .4500)),
}


def available_unified_external_classes(designation):
    if not isinstance(designation, str):
        return ()
    if designation in NUMBERED_EXTERNAL_ROWS:
        return NUMBERED_EXTERNAL_CLASSES
    return UNIFIED_EXTERNAL_CLASSES if designation in _ROWS or designation in _H28_ROWS else ()


def unified_external_class(designation, tolerance):
    if tolerance not in available_unified_external_classes(designation):
        raise ValueError('Choose a supported Unified external class for this thread size.')
    if designation in NUMBERED_EXTERNAL_ROWS:
        values = NUMBERED_EXTERNAL_ROWS[designation][NUMBERED_EXTERNAL_CLASSES.index(tolerance)]
        reference = H28_1969_UNCOATED if tolerance == '2A' else H28_1969
        return UnifiedExternalClass(*(inch * 25.4 for inch in values), reference)
    index = UNIFIED_EXTERNAL_CLASSES.index(tolerance)
    if designation in _H28_ROWS:
        values = _H28_ROWS[designation][index]
        reference = H28_1957
    else:
        values = _ROWS[designation][index]
        reference = CIRCULAR_479_REFERENCES[False, designation.rsplit(' ', 1)[1]]
    return UnifiedExternalClass(*(inch * 25.4 for inch in values), reference)


def uses_unified_external_class(parameters):
    from UI.model.unified_internal_classes import uses_unified_bore_thread_class

    return (parameters.get('thread_standard') == 'unified_inch' and parameters.get('tolerance') is not None
            and not uses_unified_bore_thread_class(parameters))
