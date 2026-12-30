"""Class-specific 60° CAD profiles. See docs/thread-tolerance-classes.md for sources.

All public dimensions are diameters in mm. Keep the v1 construction independent
of both the user's machine and the legacy geometry path.
"""
from dataclasses import dataclass
import math

from UI.model.metric_thread_limits import metric_fields
from UI.model.thread_library import THREAD_LIBRARIES, thread_definition, unified_thread_class_options
from UI.model.unified_external_classes import unified_external_class
from UI.model.unified_internal_classes import unified_internal_class
from UI.model.unified_thread_limits import ADDITIONAL_LIMITS


CLASS_PROFILE = 'thread_class_profile'
CLASS_PROFILE_V1 = 'iso_un_v1'
THREAD_CLASS_ARCHIVE = 914

# Unified general-purpose fractional threads. D1 min (all classes)
# and D1 max (1B/2B) in thousandths of an inch, per published UN limits.
# 3B upper limits retain four places. Do not round Circular 479's values.
_UN_BORE = {
    '1/4-20 UNC': (196, 207), '1/4-28 UNF': (211, 220),
    '5/16-18 UNC': (252, 265), '5/16-24 UNF': (267, 277),
    '3/8-16 UNC': (307, 321), '3/8-24 UNF': (330, 340),
    '7/16-14 UNC': (360, 376), '7/16-20 UNF': (383, 395),
    '1/2-13 UNC': (417, 434), '1/2-20 UNF': (446, 457),
    '9/16-12 UNC': (472, 490), '9/16-18 UNF': (502, 515),
    '5/8-11 UNC': (527, 546), '5/8-18 UNF': (565, 578),
    '3/4-10 UNC': (642, 663), '3/4-16 UNF': (682, 696),
    '7/8-9 UNC': (755, 778), '7/8-14 UNF': (798, 814),
}


@dataclass(frozen=True)
class ClassProfile:
    internal: bool
    pitch: float
    crest_minimum: float
    crest_maximum: float
    pitch_minimum: float
    pitch_maximum: float
    target_crest: float
    target_pitch: float
    target_root: float

    @property
    def root_half(self):
        # Half of the axial groove width at the root. The flanks must
        # cross the pitch cylinder at exactly ±P/4, independently of stock.
        return self.pitch / 4 - abs(self.target_root - self.target_pitch) / (2 * math.sqrt(3))

    def crest_for_stock(self, diameter, nominal):
        # A nominal shaft can be turned down. Never grow a shaft or fill a
        # bore. Keep a smaller shaft / larger bore only inside its tolerance.
        upper = self.crest_maximum if self.internal else nominal
        if (type(diameter) not in (int, float) or not math.isfinite(diameter)
                or not self.crest_minimum - 1.e-6 <= diameter <= upper + 1.e-6):
            raise ValueError(f'Thread stock diameter must be {self.crest_minimum:.4f}–{upper:.4f} mm.')
        return (max if self.internal else min)(diameter, self.target_crest)


def class_options(standard, designation, internal):
    if (type(internal) is not bool or not isinstance(designation, str)
            or not isinstance(standard, str) or designation not in THREAD_LIBRARIES.get(standard, {})):
        return ()
    if standard == 'unified_inch':
        if designation in ADDITIONAL_LIMITS:
            tags = ('1B', '2B', '3B') if internal else ('1A', '2A', '3A')
            return tags if ADDITIONAL_LIMITS[designation].grade_one else tags[1:]
        return unified_thread_class_options(designation, internal=internal)
    return tuple(metric_fields(thread_definition(standard, designation), internal))


def _metric_profile(thread, tag, internal):
    p, d, h = thread.pitch, thread.diameter, thread.triangle_height
    deviation, crest_width, pitch_width = metric_fields(thread, internal)[tag]
    basic = d + deviation / 1000
    width = pitch_width / 1000
    pitch_limit = round(basic - 3 * h / 4, 3)
    if internal:
        low = round(basic - 5 * h / 4, 3)
        high = low + crest_width / 1000
        pd_low, pd_high = pitch_limit, pitch_limit + width
        # D has only a lower limit. Leave an additional H/12 clearance
        # on diameter beyond the pitch-centred nominal profile.
        root = round(basic + width / 2 + h / 12, 3)
    else:
        high = basic
        low = high - crest_width / 1000
        pd_low, pd_high = pitch_limit - width, pitch_limit
        # Flat CAD root between the basic profile boundary and d3 min.
        # This is not a statement about a rolled root radius.
        d1_max = round(basic - 5 * h / 4, 3)
        d3_min = round(basic - 7 * h / 4 - width + p / 4, 3)
        root = (d1_max + d3_min) / 2
    return ClassProfile(internal, p, low, high, pd_low, pd_high, (low + high) / 2,
                        (pd_low + pd_high) / 2, root)


def _inch_midpoint(low, high):
    # UN limits are printed to at most four places in inches.
    units = round(low / 25.4 * 10000) + round(high / 25.4 * 10000)
    return ((units + 1) // 2) * 25.4 / 10000


def _unified_limits(thread, tag, internal):
    # Reuse the common published limiting dimensions already in FluentCAD.
    # Do not use the historical modeled root or the 1949 fractional bore.
    name = thread.designation
    if name in ADDITIONAL_LIMITS:
        return ADDITIONAL_LIMITS[name].limits_mm(thread.major_inch, tag)
    if internal:
        limits = unified_internal_class(name, tag)
        low, high = limits.minor_minimum, limits.minor_maximum
        if name in _UN_BORE:
            minimum, maximum = _UN_BORE[name]
            low = minimum * .0254
            if tag != '3B':
                high = maximum * .0254
    else:
        limits = unified_external_class(name, tag)
        low, high = limits.major_minimum, limits.major_maximum
    pd_low, pd_high = limits.pitch_minimum, limits.pitch_maximum
    if name == '1/4-20 UNC' and tag == '2B':
        pd_high = .2224 * 25.4
    return low, high, pd_low, pd_high


def _unified_profile(thread, tag, internal):
    low, high, pd_low, pd_high = _unified_limits(thread, tag, internal)
    if internal:
        root = thread.diameter
    else:
        # UN reference minor diameter. Apply the printed H/8 truncation
        # to the four-place basic minor diameter before taking allowance.
        height = thread.triangle_height / 25.4
        basic_minor = round(thread.major_inch - 5 * height / 4, 4)
        allowance = thread.diameter - high
        root = (basic_minor - round(height / 8, 4)) * 25.4 - allowance
    return ClassProfile(internal, thread.pitch, low, high, pd_low, pd_high,
                        _inch_midpoint(low, high), _inch_midpoint(pd_low, pd_high), root)


def class_profile(standard, designation, tolerance, internal, recipe=CLASS_PROFILE_V1):
    if recipe != CLASS_PROFILE_V1 or tolerance not in class_options(standard, designation, internal):
        raise ValueError('This class does not match the selected face and designation.')
    thread = thread_definition(standard, designation)
    build = _metric_profile if standard == 'iso_metric' else _unified_profile
    return build(thread, tolerance, internal)


def validate_class_recipe(args, *, hole=False):
    """Validate before any truth-value coercions, including inactive archive nodes."""
    if CLASS_PROFILE not in args:
        return None
    standard = args.get('tap_standard' if hole else 'thread_standard', 'iso_metric')
    name, tag = args.get('designation'), args.get('tolerance')
    if (args[CLASS_PROFILE] != CLASS_PROFILE_V1 or type(args.get('modeled')) is not bool
            or 'legacy_unified_modeled_profile' in args
            or any(type(args[key]) is not bool for key in ('left', 'thread_reverse_start') if key in args)
            or (hole and any(key in args for key in ('taper_tap', 'clearance', 'thread_standard')))
            or (not hole and any(key in args for key in ('tap_standard', 'pitch', 'depth')))
            or not any(tag in class_options(standard, name, side) for side in ((True,) if hole else (True, False)))):
        raise ValueError('Invalid thread class profile.')
    return CLASS_PROFILE_V1
