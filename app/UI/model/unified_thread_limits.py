"""Additional Unified limits for the ISO/UN class recipe, independent of B71.

NBS Handbook H28 (1969), Part I, table 2.21, pp. 2.26–2.37. Units are
0.0001 inch. Use columns 4–6 (uncoated), 8–9, 13–16, not the alternative
hot-rolled minima, root limits for inspection or tap drill recommendations.
"""
from typing import NamedTuple


class UnifiedLimits(NamedTuple):
    allowance: int
    major_min_2a: int
    pitch_min_2a: int
    pitch_min_3a: int
    bore_min: int
    bore_max_2b: int
    bore_max_3b: int
    basic_pitch: int
    pitch_max_2b: int
    pitch_max_3b: int
    # 1A major minimum, 1A pitch minimum, 1B pitch maximum
    grade_one: tuple[int, int, int] | None = None

    def limits_mm(self, nominal_inch, tag):
        if tag.endswith('B'):
            high = self.bore_max_3b if tag == '3B' else self.bore_max_2b
            pd_high = self.pitch_max_3b if tag == '3B' else self.pitch_max_2b
            if tag == '1B':
                pd_high = self.grade_one[2]
            limits = self.bore_min, high, self.basic_pitch, pd_high
        else:
            major = round(nominal_inch * 10000)
            if tag == '3A':
                limits = self.major_min_2a + self.allowance, major, self.pitch_min_3a, self.basic_pitch
            else:
                low, pd_low = self.grade_one[:2] if tag == '1A' else (self.major_min_2a, self.pitch_min_2a)
                limits = low, major - self.allowance, pd_low, self.basic_pitch - self.allowance
        return tuple(value * .00254 for value in limits)


ADDITIONAL_LIMITS = {
    '#0-80 UNF': UnifiedLimits(5, 563, 496, 506, 465, 514, 514, 519, 542, 536),
    '#1-64 UNC': UnifiedLimits(6, 686, 603, 614, 561, 623, 623, 629, 655, 648),
    '#1-72 UNF': UnifiedLimits(6, 689, 615, 626, 580, 635, 635, 640, 665, 659),
    '#2-56 UNC': UnifiedLimits(6, 813, 717, 728, 667, 737, 737, 744, 772, 765),
    '#2-64 UNF': UnifiedLimits(6, 816, 733, 744, 691, 753, 753, 759, 786, 779),
    '#3-48 UNC': UnifiedLimits(7, 938, 825, 838, 764, 845, 845, 855, 885, 877),
    '#3-56 UNF': UnifiedLimits(7, 942, 845, 858, 797, 865, 865, 874, 902, 895),
    '#5-40 UNC': UnifiedLimits(8, 1191, 1054, 1069, 979, 1062, 1062, 1088, 1121, 1113),
    '#5-44 UNF': UnifiedLimits(7, 1195, 1070, 1083, 1004, 1079, 1079, 1102, 1134, 1126),

    '#12-32 UNEF': UnifiedLimits(9, 2091, 1917, 1933, 1820, 1900, 1895, 1957, 1998, 1988),
    '1/4-32 UNEF': UnifiedLimits(10, 2430, 2255, 2273, 2160, 2240, 2229, 2297, 2339, 2328),
    '5/16-32 UNEF': UnifiedLimits(10, 3055, 2880, 2898, 2790, 2860, 2847, 2922, 2964, 2953),
    '3/8-32 UNEF': UnifiedLimits(10, 3680, 3503, 3522, 3410, 3490, 3469, 3547, 3591, 3580),
    '7/16-28 UNEF': UnifiedLimits(11, 4299, 4096, 4116, 3990, 4070, 4051, 4143, 4189, 4178),
    '1/2-28 UNEF': UnifiedLimits(11, 4924, 4720, 4740, 4610, 4700, 4676, 4768, 4816, 4804),
    '9/16-24 UNEF': UnifiedLimits(12, 5541, 5303, 5325, 5170, 5270, 5244, 5354, 5405, 5392),
    '5/8-24 UNEF': UnifiedLimits(12, 6166, 5927, 5949, 5800, 5900, 5869, 5979, 6031, 6018),
    '11/16-24 UNEF': UnifiedLimits(12, 6791, 6552, 6574, 6420, 6520, 6494, 6604, 6656, 6643),
    '3/4-20 UNEF': UnifiedLimits(13, 7406, 7118, 7142, 6960, 7070, 7037, 7175, 7232, 7218),
    '13/16-20 UNEF': UnifiedLimits(13, 8031, 7743, 7767, 7580, 7700, 7662, 7800, 7857, 7843),
    '7/8-20 UNEF': UnifiedLimits(13, 8656, 8368, 8392, 8210, 8320, 8287, 8425, 8482, 8468),
    '15/16-20 UNEF': UnifiedLimits(14, 9280, 8991, 9016, 8830, 8950, 8912, 9050, 9109, 9094),
    '1-20 UNEF': UnifiedLimits(14, 9905, 9616, 9641, 9460, 9570, 9537, 9675, 9734, 9719),
    '1 1/16-18 UNEF': UnifiedLimits(14, 10524, 10203, 10228, 10020, 10150, 10105, 10264, 10326, 10310),
    '1 1/8-18 UNEF': UnifiedLimits(14, 11149, 10828, 10853, 10650, 10780, 10730, 10889, 10951, 10935),
    '1 3/16-18 UNEF': UnifiedLimits(15, 11773, 11450, 11478, 11270, 11400, 11355, 11514, 11577, 11561),
    '1 1/4-18 UNEF': UnifiedLimits(15, 12398, 12075, 12103, 11900, 12030, 11980, 12139, 12202, 12186),
    '1 5/16-18 UNEF': UnifiedLimits(15, 13023, 12700, 12728, 12520, 12650, 12605, 12764, 12827, 12811),
    '1 3/8-18 UNEF': UnifiedLimits(15, 13648, 13325, 13353, 13150, 13280, 13230, 13389, 13452, 13436),
    '1 7/16-18 UNEF': UnifiedLimits(15, 14273, 13949, 13977, 13770, 13900, 13855, 14014, 14079, 14062),
    '1 1/2-18 UNEF': UnifiedLimits(15, 14898, 14574, 14602, 14400, 14520, 14480, 14639, 14704, 14687),
    '1 9/16-18 UNEF': UnifiedLimits(15, 15523, 15199, 15227, 15020, 15150, 15105, 15264, 15329, 15312),
    '1 5/8-18 UNEF': UnifiedLimits(15, 16148, 15824, 15852, 15650, 15780, 15730, 15889, 15954, 15937),
    '1 11/16-18 UNEF': UnifiedLimits(15, 16773, 16448, 16476, 16270, 16400, 16355, 16514, 16580, 16563),

    '1-8 UNC': UnifiedLimits(20, 9830, 9100, 9137, 8650, 8900, 8797, 9188, 9276, 9254, (9755, 9067, 9320)),
    '1-12 UNF': UnifiedLimits(18, 9868, 9382, 9415, 9100, 9280, 9198, 9459, 9535, 9516, (9810, 9353, 9573)),
    '1 1/8-7 UNC': UnifiedLimits(22, 11064, 10228, 10268, 9700, 9980, 9875, 10322, 10416, 10393, (10982, 10191, 10463)),
    '1 1/8-12 UNF': UnifiedLimits(18, 11118, 10631, 10664, 10350, 10530, 10448, 10709, 10787, 10768, (11060, 10601, 10826)),
    '1 1/4-7 UNC': UnifiedLimits(22, 12314, 11476, 11517, 10950, 11230, 11125, 11572, 11668, 11644, (12232, 11439, 11716)),
    '1 1/4-12 UNF': UnifiedLimits(18, 12368, 11879, 11913, 11600, 11780, 11698, 11959, 12039, 12019, (12310, 11849, 12079)),
    '1 3/8-6 UNC': UnifiedLimits(24, 13544, 12563, 12607, 11950, 12250, 12146, 12667, 12771, 12745, (13453, 12523, 12822)),
    '1 3/8-12 UNF': UnifiedLimits(19, 13617, 13127, 13162, 12850, 13030, 12948, 13209, 13291, 13270, (13559, 13096, 13332)),
    '1 1/2-6 UNC': UnifiedLimits(24, 14794, 13812, 13856, 13200, 13500, 13396, 13917, 14022, 13996, (14703, 13772, 14075)),
    '1 1/2-12 UNF': UnifiedLimits(19, 14867, 14376, 14411, 14100, 14280, 14198, 14459, 14542, 14522, (14809, 14344, 14584)),
    '1 3/4-5 UNC': UnifiedLimits(27, 17268, 16085, 16134, 15340, 15680, 15575, 16201, 16317, 16288, (17165, 16040, 16375)),
    '2-4.5 UNC': UnifiedLimits(29, 19751, 18433, 18486, 17590, 17950, 17861, 18557, 18681, 18650, (19641, 18385, 18743)),
    '2 1/4-4.5 UNC': UnifiedLimits(29, 22251, 20931, 20984, 20090, 20450, 20361, 21057, 21183, 21152, (22141, 20882, 21247)),
    '2 1/2-4 UNC': UnifiedLimits(31, 24731, 23241, 23298, 22290, 22670, 22594, 23376, 23511, 23477, (24612, 23190, 23578)),
    '2 3/4-4 UNC': UnifiedLimits(32, 27230, 25739, 25797, 24790, 25170, 25094, 25876, 26013, 25979, (27111, 25686, 26082)),
    '3-4 UNC': UnifiedLimits(32, 29730, 28237, 28296, 27290, 27670, 27594, 28376, 28515, 28480, (29611, 28183, 28585)),
    '3 1/4-4 UNC': UnifiedLimits(33, 32229, 30734, 30794, 29790, 30170, 30094, 30876, 31017, 30982, (32110, 30680, 31088)),
    '3 1/2-4 UNC': UnifiedLimits(33, 34729, 33233, 33293, 32290, 32670, 32594, 33376, 33519, 33484, (34610, 33177, 33591)),
    '3 3/4-4 UNC': UnifiedLimits(34, 37228, 35730, 35792, 34790, 35170, 35094, 35876, 36021, 35985, (37109, 35674, 36094)),
    '4-4 UNC': UnifiedLimits(34, 39728, 38229, 38291, 37290, 37670, 37594, 38376, 38523, 38487, (39609, 38172, 38597)),
}
