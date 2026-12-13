"""Nominal metric bolt and screw clearances, in millimetres."""

# General purpose hole diameters for the supported common nominal sizes,
# ISO 273:1979, fine / medium / coarse series.
CLEARANCE_FITS = ('fine', 'medium', 'coarse')
CLEARANCE_DIAMETERS = {
    'M2': (2.2, 2.4, 2.6),
    'M2.5': (2.7, 2.9, 3.1),
    'M3': (3.2, 3.4, 3.6),
    'M3.5': (3.7, 3.9, 4.2),
    'M4': (4.3, 4.5, 4.8),
    'M5': (5.3, 5.5, 5.8),
    'M6': (6.4, 6.6, 7.0),
    'M7': (7.4, 7.6, 8.0),
    'M8': (8.4, 9.0, 10.0),
    'M10': (10.5, 11.0, 12.0),
    'M12': (13.0, 13.5, 14.5),
    'M14': (15.0, 15.5, 16.5),
    'M16': (17.0, 17.5, 18.5),
    'M18': (19.0, 20.0, 21.0),
    'M20': (21.0, 22.0, 24.0),
    'M22': (23.0, 24.0, 26.0),
    'M24': (25.0, 26.0, 28.0),
}


def clearance_diameter(selection):
    """Use a stable standard, size and fit instead of storing a guessed diameter."""
    if (not isinstance(selection, dict) or set(selection) != {'standard', 'size', 'fit'}
            or selection['standard'] != 'iso273'):
        raise ValueError('Choose a supported clearance hole standard.')
    size, fit = selection['size'], selection['fit']
    if not isinstance(size, str) or size not in CLEARANCE_DIAMETERS:
        raise ValueError('Choose a supported metric fastener size.')
    if not isinstance(fit, str) or fit not in CLEARANCE_FITS:
        raise ValueError('Choose a fine, medium or coarse clearance fit.')
    return CLEARANCE_DIAMETERS[size][CLEARANCE_FITS.index(fit)]
