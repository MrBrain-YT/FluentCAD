"""Reviewed numbered UNC/UNF sizes from NBS H28 (1969), Table 2.21.

Columns are inches. Preserve the printed three-place 2B bore limits where
applicable, rather than silently substituting the neighbouring 3B limits.
The 2A rows are the usual uncoated limits, not the additive-finish alternative.
"""
NUMBERED_CLASS_ARCHIVE = 893
NUMBERED_EXTERNAL_CLASSES = ('2A', '3A')
NUMBERED_INTERNAL_CLASSES = ('2B', '3B')

# External major minimum, maximum, pitch minimum, maximum (2A then 3A).
NUMBERED_EXTERNAL_ROWS = {
    '#4-40 UNC': ((.1061, .1112, .0925, .0950), (.1069, .1120, .0939, .0958)),
    '#4-48 UNF': ((.1068, .1113, .0954, .0978), (.1075, .1120, .0967, .0985)),
    '#6-32 UNC': ((.1312, .1372, .1141, .1169), (.1320, .1380, .1156, .1177)),
    '#6-40 UNF': ((.1321, .1372, .1184, .1210), (.1329, .1380, .1198, .1218)),
    '#8-32 UNC': ((.1571, .1631, .1399, .1428), (.1580, .1640, .1415, .1437)),
    '#8-36 UNF': ((.1577, .1632, .1424, .1452), (.1585, .1640, .1439, .1460)),
    '#10-24 UNC': ((.1818, .1890, .1586, .1619), (.1828, .1900, .1604, .1629)),
    '#10-32 UNF': ((.1831, .1891, .1658, .1688), (.1840, .1900, .1674, .1697)),
    '#12-24 UNC': ((.2078, .2150, .1845, .1879), (.2088, .2160, .1863, .1889)),
    '#12-28 UNF': ((.2085, .2150, .1886, .1918), (.2095, .2160, .1904, .1928)),
}

# Internal minor minimum, maximum, pitch minimum, maximum (2B then 3B).
NUMBERED_INTERNAL_ROWS = {
    '#4-40 UNC': ((.0849, .0939, .0958, .0991), (.0849, .0939, .0958, .0982)),
    '#4-48 UNF': ((.0894, .0968, .0985, .1016), (.0894, .0968, .0985, .1008)),
    '#6-32 UNC': ((.104, .114, .1177, .1214), (.1040, .1140, .1177, .1204)),
    '#6-40 UNF': ((.111, .119, .1218, .1252), (.1110, .1186, .1218, .1243)),
    '#8-32 UNC': ((.130, .139, .1437, .1475), (.1300, .1389, .1437, .1465)),
    '#8-36 UNF': ((.134, .142, .1460, .1496), (.1340, .1416, .1460, .1487)),
    '#10-24 UNC': ((.145, .156, .1629, .1672), (.1450, .1555, .1629, .1661)),
    '#10-32 UNF': ((.156, .164, .1697, .1736), (.1560, .1641, .1697, .1726)),
    '#12-24 UNC': ((.171, .181, .1889, .1933), (.1710, .1807, .1889, .1922)),
    '#12-28 UNF': ((.177, .186, .1928, .1970), (.1770, .1857, .1928, .1959)),
}


def uses_numbered_unified_class(parameters, *, hole=False):
    standard = parameters.get('tap_standard' if hole else 'thread_standard')
    designation = parameters.get('designation')
    return (standard == 'unified_inch' and isinstance(designation, str)
            and designation in NUMBERED_EXTERNAL_ROWS and parameters.get('tolerance') is not None)
