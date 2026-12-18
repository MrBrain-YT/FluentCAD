"""Rigid solid copies at exact arc-length stations of an open sketch path or one full circle."""
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from UI.model.sketch_sweep import sweep_chain, sweep_curves
from UI.model.transforms import MAX_PATTERN_BODIES

PATH_PATTERN_KIND = 'path_pattern'
PATH_DIRECTION_PATTERN_KIND = 'path_direction_pattern'
PATH_PATTERN_KINDS = (PATH_PATTERN_KIND, PATH_DIRECTION_PATTERN_KIND)


def open_path(path, results, reverse=False, *, closed_circle=False):
    if type(reverse) is not bool:
        raise ValueError('Invalid path direction.')
    if (not isinstance(path, list) or not 1 <= len(path) <= 128
            or any(not isinstance(item, list) or len(item) != 2
                   or not all(isinstance(key, str) and key for key in item) for item in path)
            or len({item[0] for item in path}) != 1):
        raise ValueError('Choose one open chain from a named sketch (up to 128 segments).')
    if closed_circle:
        if len(path) != 1 or path[0][0] not in results:
            raise ValueError('Closed Pattern on Path needs one complete sketch circle.')
        reference = tuple(path[0])
        matches = [edge for ref, edge in sweep_curves({reference[0]: results[reference[0]]}) if ref == reference]
        if len(matches) != 1 or matches[0].geom_type != cad.GeomType.CIRCLE or not matches[0].is_closed:
            raise ValueError('Closed Pattern on Path needs one complete sketch circle.')
        original = matches[0]
        desired_origin = original.position_at(1. if reverse else 0.)
        desired_tangent = original.tangent_at(1. if reverse else 0.) * (-1. if reverse else 1.)
        directed = original.reversed() if reverse else original
        wire = cad.Wire([directed])
        radius = BRepAdaptor_Curve(original.wrapped).Circle().Radius()
        if (not wire.is_valid or not wire.is_closed or len(wire.edges()) != 1
                or not math.isfinite(radius) or radius <= 1.e-7
                or not math.isclose(wire.length, math.tau * radius, rel_tol=1.e-8)):
            raise ValueError('Closed Pattern on Path needs one complete sketch circle.')
        if wire.tangent_at(0).dot(desired_tangent) < 0.:
            wire = wire.reversed()
        if ((wire.position_at(0) - desired_origin).length > 1.e-7
                or (wire.tangent_at(0) - desired_tangent).length > 1.e-7):
            raise ValueError('Could not orient the sketch path.')
        return wire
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


def eligible_sketch_paths(features, results, *, include_closed_circles=False):
    """Bounded picker: a named sketch forms an open chain or one opt-in circle."""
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
            if not include_closed_circles:
                continue
            try:
                wire = open_path(path, results, closed_circle=True)
            except (ValueError, RuntimeError):
                continue
        yield feature.name, path, wire


def _path_pattern_stations(wire, quantity, distribution, distance, *, start_fraction=0., symmetric=False):
    if type(quantity) is not int or not 2 <= quantity <= MAX_PATTERN_BODIES:
        raise ValueError('Choose between 2 and 100 total instances, including the original.')
    if not math.isfinite(distance):
        raise ValueError('Pattern distance must be finite.')
    if not math.isfinite(start_fraction) or not 0. <= start_fraction <= 1. or type(symmetric) is not bool:
        raise ValueError('Choose a path start point from 0% to 100%.')
    if symmetric and quantity % 2 == 0:
        raise ValueError('A symmetric path pattern needs an odd count to keep the original in the center.')
    length = wire.length
    anchor = length * start_fraction
    closed = wire.is_closed
    if closed:
        edges = wire.edges()
        if len(edges) != 1 or edges[0].geom_type != cad.GeomType.CIRCLE or not edges[0].is_closed:
            raise ValueError('Closed Pattern on Path needs one complete sketch circle.')
        anchor %= length
    available = min(anchor, length - anchor) * 2. if symmetric else length - anchor
    if closed:
        available = length
    if distribution == 'full_path':
        extent = available
    elif distribution in ('extent', 'spacing'):
        if distance <= 1e-7:
            raise ValueError('Enter a positive pattern distance.')
        extent = distance if distribution == 'extent' else distance * (quantity - 1)
    else:
        raise ValueError('Choose Full path, Extent or Spacing.')
    if available <= 1.e-7:
        raise ValueError('The selected start point leaves no usable length for the pattern.')
    if extent > available + 1e-8 * max(length, 1.):
        if symmetric:
            raise ValueError('The symmetric extent would go past an end of the sketch path.')
        raise ValueError('The last instance would go past the end of the sketch path.')
    origin = wire.position_at(anchor, cad.PositionMode.LENGTH)
    indices = ([slot for n in range(1, quantity // 2 + 1) for slot in (n, -n)]
               if symmetric else range(1, quantity))
    if closed:
        divisor = quantity if distribution == 'full_path' else quantity - 1
        travel = [anchor + extent * slot / divisor for slot in indices]
        offsets = [wire.position_at(station % length, cad.PositionMode.LENGTH) - origin for station in travel]
    else:
        travel = [min(length, max(0., anchor + min(available, extent) * slot / (quantity - 1))) for slot in indices]
        offsets = [wire.position_at(station, cad.PositionMode.LENGTH) - origin for station in travel]
    if any((offset - earlier).length <= 1e-7 for i, offset in enumerate(offsets)
           for earlier in (cad.Vector(0, 0, 0), *offsets[:i])):
        raise ValueError('Two stations land on the same point of the path.')
    return origin, list(zip(travel, offsets))

def path_pattern_translations(wire, quantity, distribution, distance):
    _, stations = _path_pattern_stations(wire, quantity, distribution, distance)
    return [offset for _, offset in stations]


def _rotate_about_normal(vector, axis, angle):
    cosine, sine = math.cos(angle), math.sin(angle)
    return vector * cosine + axis.cross(vector) * sine + axis * (axis.dot(vector) * (1. - cosine))


def _following_frames(wire, origin, stations, *, anchor=0.):
    """Transport a rigid seed frame along one native line or circular arc."""
    edges = list(wire.edges())
    if len(edges) != 1 or edges[0].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE):
        raise ValueError('Path Direction currently needs one straight segment or one open circular arc.')
    edge = edges[0]
    start = wire.tangent_at(anchor, cad.PositionMode.LENGTH)
    if edge.geom_type == cad.GeomType.LINE:
        return [cad.Pos(*offset) for _, offset in stations]
    circle = BRepAdaptor_Curve(edge.wrapped).Circle()
    radius = circle.Radius()
    if not math.isfinite(radius) or radius <= 1.e-7:
        raise ValueError('Could not resolve a nondegenerate tangent frame on the circular path.')
    center = cad.Vector(circle.Location().Coord())
    normal = cad.Vector(circle.Axis().Direction().Coord())
    radial = (origin - center).normalized()
    traverse = normal.dot(radial.cross(start))
    if abs(traverse) < 1. - 1.e-8:
        raise ValueError('Could not resolve a consistent start tangent on the circular path.')
    sign = math.copysign(1., traverse)
    rotations = []
    for station, offset in stations:
        # Circle arc length gives the continuous signed angle even after
        # crossing 180°, without an arbitrary shortest-turn/twist choice.
        angle = sign * (station - anchor) / radius
        expected_radial = (origin + offset - center) / radius
        tangent = wire.tangent_at(station % wire.length if wire.is_closed else station, cad.PositionMode.LENGTH)
        if ((_rotate_about_normal(radial, normal, angle) - expected_radial).length > 1.e-8
                or (_rotate_about_normal(start, normal, angle) - tangent).length > 1.e-8):
            raise ValueError('The circular path tangent or arc-length station is inconsistent.')
        # Maps the seed attachment frame at path start to this station; an
        # off-path seed offset rotates too, preserving the whole rigid group.
        transform = gp_Trsf()
        transform.SetRotation(gp_Ax1(gp_Pnt(*origin), gp_Dir(*normal)), angle)
        transform.SetTranslationPart(gp_Vec(transform.TranslationPart()).Added(gp_Vec(*offset)))
        rotations.append(cad.Location(transform))
    return rotations


def path_instance_locations(wire, quantity, distribution, distance, *, follow=False, start_fraction=0.,
                            symmetric=False):
    """Rigid pose deltas measured from the selected arc-length anchor; the seed stays fixed."""
    origin, stations = _path_pattern_stations(wire, quantity, distribution, distance,
                                               start_fraction=start_fraction, symmetric=symmetric)
    anchor = wire.length * start_fraction
    if wire.is_closed:
        anchor %= wire.length
    return (_following_frames(wire, origin, stations, anchor=anchor) if follow
            else [cad.Pos(*offset) for _, offset in stations])


def build_path_pattern(shape, indices, wire, quantity, distribution, distance, *, follow=False):
    bodies = list(shape.solids())
    if (not indices or len(set(indices)) != len(indices)
            or any(type(index) is not int or not 0 <= index < len(bodies) for index in indices)):
        raise ValueError('Choose one or more bodies to pattern.')
    poses = path_instance_locations(wire, quantity, distribution, distance, follow=follow)
    if len(bodies) + len(indices) * (quantity - 1) > MAX_PATTERN_BODIES:
        raise ValueError('Pattern on Path is limited to 100 resulting bodies.')
    result = cad.Part([*bodies, *(bodies[index].moved(pose) for pose in poses for index in indices)])
    if not result.is_valid:
        raise ValueError('The path pattern did not produce valid solid bodies.')
    return result
