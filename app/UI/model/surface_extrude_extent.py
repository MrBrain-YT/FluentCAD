"""Bounded parametric extents normal to the surface-generating sketch."""
import math

from UI.model.surface_extrude_target import read_extrude_target_reference

SURFACE_EXTRUDE_EXTENT = 'native_surface_extrude_extent'
SURFACE_EXTRUDE_EXTENT_ARCHIVE = 464
SURFACE_EXTRUDE_OFFSET_ARCHIVE = 469
SURFACE_EXTRUDE_EXTENT_MODES = ('symmetric', 'two_sides', 'to_object', 'offset_start')
_MIN_TRAVEL = 1.e-7
_MAX_TRAVEL = 1.e8


def _expression(value):
    if type(value) in (int, float):
        return -1.e100 <= value <= 1.e100
    return isinstance(value, str) and 1 <= len(value.strip()) <= 2048


def surface_extrude_extent_record(parameters):
    if SURFACE_EXTRUDE_EXTENT not in parameters:
        return None
    extent = parameters[SURFACE_EXTRUDE_EXTENT]
    if not isinstance(extent, dict) or extent.get('mode') not in SURFACE_EXTRUDE_EXTENT_MODES:
        raise ValueError('Invalid Surface Extrude extent settings.')
    if extent['mode'] == 'to_object':
        if set(extent) != {'mode', 'target'} or 'distance' in parameters:
            raise ValueError('Invalid Surface Extrude target settings.')
        read_extrude_target_reference(extent['target'])
        return extent
    if not _expression(parameters.get('distance')):
        raise ValueError('Invalid Surface Extrude extent settings.')
    if extent['mode'] == 'symmetric':
        valid = set(extent) == {'mode'}
    elif extent['mode'] == 'offset_start':
        valid = set(extent) == {'mode', 'offset'} and _expression(extent['offset'])
    else:
        valid = set(extent) == {'mode', 'opposite'} and _expression(extent['opposite'])
    if not valid:
        raise ValueError('Invalid Surface Extrude extent settings.')
    return extent


def without_surface_extrude_extent(parameters):
    if surface_extrude_extent_record(parameters) is None:
        return parameters
    return {key: value for key, value in parameters.items() if key != SURFACE_EXTRUDE_EXTENT}


def get_surface_extrude_target(parameters):
    extent = surface_extrude_extent_record(parameters)
    return extent['target'] if extent is not None and extent['mode'] == 'to_object' else None


def surface_extrude_distance_key(parameters):
    return {'distance'} if get_surface_extrude_target(parameters) is None else set()


def surface_extrude_span(parameters, number, *, sketch=None, edges=(), target=None):
    """Return a signed start station and signed translation from that station.

    Two-sided variants make one native face per generating edge, not two
    faces that meet at an artificial seam on the sketch plane.
    """
    extent = surface_extrude_extent_record(parameters)
    if extent is not None and extent['mode'] == 'to_object':
        from UI.model.surface_extrude_target import target_surface_span

        return target_surface_span(sketch, edges, extent['target'], target)
    primary = number(parameters['distance'])
    if extent is None:
        if not math.isfinite(primary) or not _MIN_TRAVEL <= abs(primary) <= _MAX_TRAVEL:
            raise ValueError('Surface Extrude distance must be finite and non-zero.')
        return 0., primary
    if extent['mode'] == 'offset_start':
        initial = number(extent['offset'])
        if (not math.isfinite(initial) or abs(initial) > _MAX_TRAVEL or not math.isfinite(primary)
                or not _MIN_TRAVEL <= abs(primary) <= _MAX_TRAVEL or abs(initial + primary) > _MAX_TRAVEL):
            raise ValueError('Offset Surface Extrude needs bounded, distinct start and end stations.')
        return initial, primary
    if extent['mode'] == 'symmetric':
        if not math.isfinite(primary) or not 2. * _MIN_TRAVEL <= primary <= _MAX_TRAVEL:
            raise ValueError('Enter a positive total width for a symmetric Surface Extrude.')
        return -.5 * primary, primary
    opposite = number(extent['opposite'])
    if (not all(math.isfinite(value) and _MIN_TRAVEL <= value <= _MAX_TRAVEL for value in (primary, opposite))
            or primary > _MAX_TRAVEL - opposite):
        raise ValueError('Two-sided Surface Extrude needs positive distances and a bounded total width.')
    return -opposite, primary + opposite
