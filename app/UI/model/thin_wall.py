"""Planar wall bands built from finite, oriented CAD boundaries."""
import math

import build123d as cad


EXACT_WALL_LOCATIONS = ('center', 'side_1', 'side_2')
_PLANAR_TOLERANCE = 1e-6
_MIN_AREA = 1e-9
_COLLAPSE = 'Wall offsets cross or collapse. Reduce the wall thickness.'


def _wire(shape):
    return shape if isinstance(shape, cad.Wire) else cad.Wire([shape])


def _circular_support(edge):
    if edge.geom_type != cad.GeomType.CIRCLE:
        return None
    center = edge.arc_center
    radius = edge.radius
    if not math.isfinite(radius) or radius <= _PLANAR_TOLERANCE:
        raise ValueError(_COLLAPSE)
    return center, radius


def _single_curve_offset(wire, signed_distance):
    """Emit exact parallel lines, circular arcs or elliptical offsets."""
    edges = wire.edges()
    if len(edges) != 1:
        return None
    edge = edges[0]
    start, end = wire.position_at(0.), wire.position_at(1.)
    tangent = wire.tangent_at(0.)
    left = cad.Vector(-tangent.Y, tangent.X, 0.).normalized()
    if edge.geom_type == cad.GeomType.LINE:
        delta = left * signed_distance
        return _wire(cad.Edge.make_line(start + delta, end + delta))
    if edge.geom_type == cad.GeomType.ELLIPSE:
        from UI.model.sketch_offset_ellipse import offset_ellipse

        if (edge.position_at(0.) - start).length > _PLANAR_TOLERANCE:
            edge = edge.reversed()
        return _wire(offset_ellipse(edge, signed_distance, False, _PLANAR_TOLERANCE))
    if (circle := _circular_support(edge)) is None:
        return None
    center, radius = circle
    outward = (start - center).normalized()
    shifted_radius = radius + signed_distance * left.dot(outward)
    if shifted_radius <= _PLANAR_TOLERANCE:
        raise ValueError(_COLLAPSE)
    ratio = shifted_radius / radius
    midpoint = wire.position_at(.5)
    points = [center + (point - center) * ratio for point in (start, midpoint, end)]
    return _wire(cad.Edge.make_three_point_arc(*points))


def _close_band(first, second, width):
    starts = (first.position_at(0.), first.position_at(1.))
    ends = (second.position_at(0.), second.position_at(1.))
    direct = max((a - b).length for a, b in zip(starts, ends))
    reverse = max((a - b).length for a, b in zip(starts, ends[::-1]))
    if reverse < direct:
        ends = ends[::-1]
    tol = max(_PLANAR_TOLERANCE, width * 1e-6)
    if any(abs((a - b).length - width) > tol for a, b in zip(starts, ends)):
        raise ValueError(_COLLAPSE)
    caps = [cad.Edge.make_line(a, b) for a, b in zip(starts, ends)]
    wires = cad.Wire.combine([*first.edges(), *second.edges(), *caps], tol=tol)
    if len(wires) != 1 or not wires[0].is_closed:
        raise ValueError(_COLLAPSE)
    return cad.Face(wires[0])


def _open_band(wire, width, location):
    distances = {'center': (width / 2, -width / 2), 'side_1': (0., width),
                 'side_2': (0., -width)}[location]
    offsets = []
    for distance in distances:
        if not distance:
            offsets.append(wire)
            continue
        shifted = _single_curve_offset(wire, distance)
        if shifted is None:
            shifted = _wire(wire.offset_2d(abs(distance), side=cad.Side.LEFT if distance > 0 else cad.Side.RIGHT,
                                           closed=False))
        if shifted.is_closed or not shifted.is_valid:
            raise ValueError(_COLLAPSE)
        offsets.append(shifted)
    return _close_band(*offsets, width)


def _closed_offset(wire, distance):
    if not distance:
        return wire
    edges = wire.edges()
    if len(edges) == 1:
        edge = edges[0]
        if (circle := _circular_support(edge)) is not None:
            center, radius = circle
            if radius + distance <= _PLANAR_TOLERANCE:
                raise ValueError(_COLLAPSE)
            return _wire(cad.Edge.make_circle(radius + distance, cad.Plane(origin=center)))
        if edge.geom_type == cad.GeomType.ELLIPSE:
            from UI.model.sketch_offset_ellipse import offset_ellipse

            return _wire(offset_ellipse(edge, distance, True, _PLANAR_TOLERANCE))
    shifted = _wire(wire.offset_2d(distance, kind=cad.Kind.INTERSECTION))
    if not shifted.is_closed or not shifted.is_valid:
        raise ValueError(_COLLAPSE)
    return shifted


def _closed_band(wire, width, location, hole):
    # With a face as input Side 1 points towards the face material. That
    # reverses the signed radial direction at a hole, but not at the outer wire.
    if hole:
        location = {'side_1': 'side_2', 'side_2': 'side_1'}.get(location, location)
    outer_distance, inner_distance = {'center': (width / 2, -width / 2), 'side_1': (0., -width),
                                      'side_2': (width, 0.)}[location]
    outer = _closed_offset(wire, outer_distance)
    inner = _closed_offset(wire, inner_distance)
    outer_face, inner_face = cad.Face(outer), cad.Face(inner)
    if (outer_face.area - inner_face.area <= _MIN_AREA
            or outer.distance_to(inner) < _PLANAR_TOLERANCE
            or outer_face.distance_to(inner) > _PLANAR_TOLERANCE):
        raise ValueError(_COLLAPSE)
    return cad.Face(outer, [inner])


def _check_separation(bands):
    # Two distinct boundaries of one region must remain distinct. Try
    # exact contact only for pairs whose conservative boxes overlap.
    bounds = [face.bounding_box() for face in bands]
    for i, face in enumerate(bands):
        box = bounds[i]
        for j in range(i):
            other = bounds[j]
            if (box.max.X < other.min.X - _PLANAR_TOLERANCE or other.max.X < box.min.X - _PLANAR_TOLERANCE
                    or box.max.Y < other.min.Y - _PLANAR_TOLERANCE or other.max.Y < box.min.Y - _PLANAR_TOLERANCE):
                continue
            if face.distance_to(bands[j]) <= _PLANAR_TOLERANCE:
                raise ValueError('Walls from different boundaries meet. Reduce the wall thickness.')


def wall_profiles(profiles, normal, width, location):
    if not math.isfinite(width) or not _PLANAR_TOLERANCE < width <= 1e6 or location not in EXACT_WALL_LOCATIONS:
        raise ValueError('Set a positive wall thickness and choose its position.')
    result = []
    for source in profiles:
        if isinstance(source, cad.Face):
            if source.geom_type != cad.GeomType.PLANE or abs(source.normal_at().dot(cad.Vector(normal))) < 1 - 1e-8:
                raise ValueError('Thin Extrude needs planar sketch chains.')
            contours = [(source.outer_wire(), False), *((wire, True) for wire in source.inner_wires())]
        else:
            contours = [(_wire(source), False)]
        if len(contours) > 128:
            raise ValueError('Thin Extrude supports up to 128 boundaries per selected region.')
        frame = cad.Plane(contours[0][0].position_at(0.), z_dir=normal)
        bands = []
        for wire, hole in contours:
            local = frame.to_local_coords(wire)
            bounds = local.bounding_box()
            if max(abs(bounds.min.Z), abs(bounds.max.Z)) > _PLANAR_TOLERANCE:
                raise ValueError('Thin Extrude needs planar sketch chains.')
            try:
                band = _closed_band(local, width, location, hole) if local.is_closed else _open_band(local, width, location)
            except (ArithmeticError, IndexError, RuntimeError) as exc:
                raise ValueError(_COLLAPSE) from exc
            if not band.is_valid or band.area <= _MIN_AREA:
                raise ValueError(_COLLAPSE)
            bands.append(band)
        _check_separation(bands)
        result.extend(frame.from_local_coords(band) for band in bands)
    return result
