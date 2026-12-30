"""Class-specific 60° CAD profiles. See docs/thread-tolerance-classes.md for sources.

All public dimensions are diameters in mm. Keep the v1 construction independent
of both the user's machine and the legacy geometry path.
"""
from dataclasses import dataclass
import math

from UI.model.metric_threads import _GRADE_6
from UI.model.thread_library import THREAD_LIBRARIES, thread_definition, unified_thread_class_options
from UI.model.unified_external_classes import unified_external_class
from UI.model.unified_internal_classes import unified_internal_class


CLASS_PROFILE = 'thread_class_profile'
CLASS_PROFILE_V1 = 'iso_un_v1'
THREAD_CLASS_ARCHIVE = 914

# ISO 965-1, tables 1–3. Additional crest widths and deviations (µm).
# P: |es_e|, |es_f|, Td4, TD1 grades 4, 5 and 7. Grade 6 and G/g
# are shared with the existing metric library.
_CREST = {
    .4: (None, 34, 60, 71, 90, None), .45: (None, 35, 63, 80, 100, None),
    .5: (50, 36, 67, 90, 112, 180), .6: (53, 36, 80, 100, 125, 200),
    .7: (56, 38, 90, 112, 140, 224), .8: (60, 38, 95, 125, 160, 250),
    1: (60, 40, 112, 150, 190, 300), 1.25: (63, 42, 132, 170, 212, 335),
    1.5: (67, 45, 150, 190, 236, 375), 1.75: (71, 48, 170, 212, 265, 425),
    2: (71, 52, 180, 236, 300, 475), 2.5: (80, 58, 212, 280, 355, 560),
    3: (85, 63, 236, 315, 400, 630), 3.5: (90, 70, 265, 355, 450, 710),
    4: (95, 75, 300, 375, 475, 750),
}

# ISO 965-1 tables 4–5, indexed by upper diameter boundary and pitch.
# TD2 grades 4, 5, 6, 7 and Td2 grades 4, 5, 6 (µm).
_PITCH = {
    2.8: {.4: (56, 71, 90, None, 42, 53, 67), .45: (60, 75, 95, None, 45, 56, 71)},
    5.6: {.5: (63, 80, 100, 125, 48, 60, 75), .6: (71, 90, 112, 140, 53, 67, 85),
          .7: (75, 95, 118, 150, 56, 71, 90), .8: (80, 100, 125, 160, 60, 75, 95)},
    11.2: {1: (95, 118, 150, 190, 71, 90, 112), 1.25: (100, 125, 160, 200, 75, 95, 118),
           1.5: (112, 140, 180, 224, 85, 106, 132)},
    22.4: {1.25: (112, 140, 180, 224, 85, 106, 132), 1.5: (118, 150, 190, 236, 90, 112, 140),
           1.75: (125, 160, 200, 250, 95, 118, 150), 2: (132, 170, 212, 265, 100, 125, 160),
           2.5: (140, 180, 224, 280, 106, 132, 170)},
    45: {2: (140, 180, 224, 280, 106, 132, 170), 3: (170, 212, 265, 335, 125, 160, 200),
         3.5: (180, 224, 280, 355, 132, 170, 212), 4: (190, 236, 300, 375, 140, 180, 224)},
}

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
        return unified_thread_class_options(designation, internal=internal)
    small = thread_definition(standard, designation).diameter < 3.
    if internal:
        return ('6H', '6G', '4H', '5H') + (() if small else ('7H',))
    return ('6g', '4g6g', '5g6g', '6h', '4h', '6f') + (() if small else ('6e',))


def _metric_profile(thread, tag, internal):
    p, d, h = thread.pitch, thread.diameter, thread.triangle_height
    g, bore6, major6 = _GRADE_6[p]
    e, f, major4, bore4, bore5, bore7 = _CREST[p]
    row = next(table[p] for limit, table in _PITCH.items() if d <= limit)
    grade = int(tag[0])  # In 4g6g the first grade applies to d2 only.
    width = row[grade - 4 if internal else grade] / 1000
    magnitude = {'G': g, 'H': 0, 'g': g, 'h': 0, 'f': f, 'e': e}[tag[1]]
    deviation = magnitude / 1000 if internal else -magnitude / 1000
    basic = d + deviation
    pitch_limit = round(basic - 3 * h / 4, 3)
    if internal:
        low = round(basic - 5 * h / 4, 3)
        high = low + (bore4, bore5, bore6, bore7)[grade - 4] / 1000
        pd_low, pd_high = pitch_limit, pitch_limit + width
        # D has only a lower limit. Leave an additional H/12 clearance
        # on diameter beyond the pitch-centred nominal profile.
        root = round(basic + width / 2 + h / 12, 3)
    else:
        high = basic
        low = high - (major4 if tag == '4h' else major6) / 1000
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


def _unified_profile(thread, tag, internal):
    # Reuse the common published limiting dimensions already in FluentCAD.
    # Do not use the historical modeled root or the 1949 fractional bore.
    name = thread.designation
    if internal:
        limits = unified_internal_class(name, tag)
        low, high = limits.minor_minimum, limits.minor_maximum
        if name in _UN_BORE:
            minimum, maximum = _UN_BORE[name]
            low = minimum * .0254
            if tag != '3B':
                high = maximum * .0254
        root = thread.diameter
    else:
        limits = unified_external_class(name, tag)
        low, high = limits.major_minimum, limits.major_maximum
        # UN reference minor diameter. Apply the printed H/8 truncation
        # to the four-place basic minor diameter before taking allowance.
        height = thread.triangle_height / 25.4
        basic_minor = round(thread.major_inch - 5 * height / 4, 4)
        allowance = thread.diameter - high
        root = (basic_minor - round(height / 8, 4)) * 25.4 - allowance
    pd_low, pd_high = limits.pitch_minimum, limits.pitch_maximum
    if name == '1/4-20 UNC' and tag == '2B':
        pd_high = .2224 * 25.4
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
