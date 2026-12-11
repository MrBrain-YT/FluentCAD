"""Identically oriented solid copies at exact arc-length stations of an open sketch path."""
import math

import build123d as cad

from UI.model.sketch_sweep import sweep_chain, sweep_curves
from UI.model.transforms import MAX_PATTERN_BODIES


def open_path(path, results, reverse=False):
    if type(reverse) is not bool:
        raise ValueError('Invalid path direction.')
    if (not isinstance(path, list) or not 1 <= len(path) <= 128
            or any(not isinstance(item, list) or len(item) != 2
                   or not all(isinstance(key, str) and key for key in item) for item in path)
            or len({item[0] for item in path}) != 1):
        raise ValueError('Choose one open chain from a named sketch (up to 128 segments).')
    try:
        edges = sweep_chain(path, results)
    except ValueError as exc:
        raise ValueError('The sketch path is missing, disconnected or ambiguous.') from exc
    if (edges[0].position_at(0) - edges[-1].position_at(1)).length <= 1e-7:
        raise ValueError('Pattern on Path requires an open sketch path.')
    if reverse:
        edges = [edge.reversed() for edge in reversed(edges)]
    # Use topology-valid connected edges and true wire arc length, not a
    # tessellated polyline or an arbitrary spline parameter.
    wire = cad.Wire(edges)
    if (not wire.is_valid or wire.is_closed or len(wire.edges()) != len(edges)
            or not math.isfinite(wire.length) or wire.length <= 1e-7):
        raise ValueError('The sketch path is invalid or too short.')
    # Wire construction may choose the opposite orientation; honor the
    # selected chain's first endpoint, including over reversed splines.
    if (wire.position_at(0) - edges[0].position_at(0)).length > 1e-7:
        wire = wire.reversed()
    if (wire.position_at(0) - edges[0].position_at(0)).length > 1e-7:
        raise ValueError('Could not orient the sketch path.')
    return wire


def eligible_sketch_paths(features, results):
    """Bounded picker: the named curves of one planar sketch form one open chain."""
    for feature in features:
        if feature.kind != 'planar_sketch':
            continue
        sketch = results.get(feature.id)
        if sketch is None:
            continue
        path = [list(ref) for ref, _ in sweep_curves({feature.id: sketch})]
        try:
            wire = open_path(path, results)
        except (ValueError, RuntimeError):
            continue
        yield feature.name, path, wire


def path_pattern_translations(wire, quantity, distribution, distance):
    if type(quantity) is not int or not 2 <= quantity <= MAX_PATTERN_BODIES:
        raise ValueError('Choose between 2 and 100 total instances, including the original.')
    if not math.isfinite(distance):
        raise ValueError('Pattern distance must be finite.')
    length = wire.length
    if distribution == 'full_path':
        extent = length
    elif distribution in ('extent', 'spacing'):
        if distance <= 1e-7:
            raise ValueError('Enter a positive pattern distance.')
        extent = distance if distribution == 'extent' else distance * (quantity - 1)
    else:
        raise ValueError('Choose Full path, Extent or Spacing.')
    if extent > length + 1e-8 * max(length, 1.):
        raise ValueError('The last instance would go past the end of the sketch path.')
    origin = wire.position_at(0)
    offsets = [wire.position_at(min(length, extent) * slot / (quantity - 1), cad.PositionMode.LENGTH) - origin
               for slot in range(1, quantity)]
    if any((offset - earlier).length <= 1e-7 for i, offset in enumerate(offsets)
           for earlier in (cad.Vector(0, 0, 0), *offsets[:i])):
        raise ValueError('Two stations land on the same point of the path.')
    return offsets


def build_path_pattern(shape, indices, wire, quantity, distribution, distance):
    bodies = list(shape.solids())
    if (not indices or len(set(indices)) != len(indices)
            or any(type(index) is not int or not 0 <= index < len(bodies) for index in indices)):
        raise ValueError('Choose one or more bodies to pattern.')
    if len(bodies) + len(indices) * (quantity - 1) > MAX_PATTERN_BODIES:
        raise ValueError('Pattern on Path is limited to 100 resulting bodies.')
    offsets = path_pattern_translations(wire, quantity, distribution, distance)
    result = cad.Part([*bodies, *(bodies[index].moved(cad.Pos(*delta)) for delta in offsets for index in indices)])
    if not result.is_valid:
        raise ValueError('The path pattern did not produce valid solid bodies.')
    return result
