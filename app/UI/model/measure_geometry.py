"""Model-space measurement for actual OCC faces, edges, points and solids."""

from dataclasses import dataclass, replace
import math

import build123d as cad

from UI.model.mass_properties import reported_solid_volume
from UI.model.surface_reporting import reported_edge_length, reported_face_area, reported_face_loop_length


@dataclass(frozen=True)
class GeometryQuantity:
    key: str
    value: float
    unit: str


@dataclass(frozen=True)
class PairMeasurement:
    distance_mm: float
    first_point: tuple[float, float, float]
    second_point: tuple[float, float, float]
    angle_deg: float | None = None
    xyz_delta_mm: tuple[float, float, float] | None = None
    center_distance_mm: float | None = None
    center_points: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
    delta_axes: tuple[tuple[float, float, float], ...] | None = None
    angle_rays: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
    angle_extent_mm: float = 0.


def geometry_quantities(shape):
    """Report only quantities valid for the selected topology."""
    if isinstance(shape, cad.Vertex):
        point = tuple(shape.center())
        return tuple(GeometryQuantity(axis, float(value), 'length') for axis, value in zip('XYZ', point))
    if isinstance(shape, cad.Edge):
        rows = [GeometryQuantity('length', reported_edge_length(shape), 'length')]
        if shape.geom_type == cad.GeomType.CIRCLE:
            radius = float(shape.radius)
            rows.extend([GeometryQuantity('radius', radius, 'length'),
                         GeometryQuantity('diameter', radius * 2, 'length')])
        return tuple(rows)
    if isinstance(shape, cad.Face):
        rows = [GeometryQuantity('area', reported_face_area(shape), 'area'),
                GeometryQuantity('loop_length', reported_face_loop_length(shape), 'length')]
        if shape.geom_type == cad.GeomType.CYLINDER:
            radius = float(shape.radius)
            rows.extend([GeometryQuantity('radius', radius, 'length'),
                         GeometryQuantity('diameter', radius * 2, 'length')])
        return tuple(rows)
    solids = list(shape.solids()) if hasattr(shape, 'solids') else ()
    if solids:
        bounds = shape.bounding_box().size
        rows = [GeometryQuantity('volume', math.fsum(reported_solid_volume(body) for body in solids), 'volume'),
                GeometryQuantity('area', math.fsum(reported_face_area(face) for face in shape.faces()), 'area')]
        rows.extend(GeometryQuantity(f'size_{axis}', float(value), 'length')
                    for axis, value in zip('xyz', tuple(bounds)))
        return tuple(rows)
    raise ValueError('Choose a vertex, edge, face, or solid body to measure.')


def _oriented_axis(shape):
    if isinstance(shape, cad.Face) and shape.geom_type == cad.GeomType.PLANE:
        return 'plane', tuple(shape.normal_at())
    if isinstance(shape, cad.Edge) and shape.geom_type == cad.GeomType.LINE:
        return 'edge', tuple(shape.tangent_at(0.5))
    return None


def _angle_geometry(first, second):
    a, b = _oriented_axis(first), _oriented_axis(second)
    if a is None or b is None:
        return None, None
    a_length, b_length = math.hypot(*a[1]), math.hypot(*b[1])
    if not min(a_length, b_length) or not all(map(math.isfinite, (a_length, b_length))):
        return None, None
    left = tuple(x / a_length for x in a[1])
    right = tuple(x / b_length for x in b[1])
    dot = sum(x * y for x, y in zip(left, right, strict=True))
    cosine = min(1., abs(dot))
    # Plane normals and straight edge directions are not oriented by the
    # selection order; report the smaller angle between the geometric loci.
    if a[0] == b[0]:
        if dot < 0:
            right = tuple(-x for x in right)
        return math.degrees(math.acos(cosine)), (left, right)
    normal, edge = (left, right) if a[0] == 'plane' else (right, left)
    signed = sum(x * y for x, y in zip(normal, edge, strict=True))
    in_plane = tuple(x - signed * y for x, y in zip(edge, normal, strict=True))
    tangent_length = math.hypot(*in_plane)
    if tangent_length <= 1.e-10:
        # A perpendicular line has no unique projection direction in the
        # plane. Choose one well-conditioned in-plane ray for the 90° glyph.
        axis = min(range(3), key=lambda index: abs(normal[index]))
        in_plane = tuple(float(i == axis) - normal[axis] * x for i, x in enumerate(normal))
        tangent_length = math.hypot(*in_plane)
    tangent = tuple(x / tangent_length for x in in_plane)
    return math.degrees(math.asin(cosine)), (tangent, edge)


def _center_distance(first, second):
    if not any(isinstance(shape, cad.Edge) for shape in (first, second)):
        return None, None
    centers = []
    for shape in (first, second):
        if isinstance(shape, cad.Vertex):
            centers.append(tuple(shape.center()))
        elif isinstance(shape, cad.Edge) and shape.geom_type == cad.GeomType.CIRCLE:
            centers.append(tuple(shape.arc_center))
        else:
            return None, None
    return math.dist(*centers), tuple(centers)


def measure_pair(first, second):
    """Exact minimum distance, two closest points, and applicable secondary data."""
    distance, a, b = first.distance_to_with_closest_points(second)
    points = tuple(float(value) for value in a), tuple(float(value) for value in b)
    if not math.isfinite(distance) or not all(math.isfinite(value) for point in points for value in point):
        raise ValueError('A finite minimum distance could not be calculated.')
    delta = (tuple(q - p for p, q in zip(*points))
             if isinstance(first, cad.Vertex) and isinstance(second, cad.Vertex) else None)
    center_distance, centers = _center_distance(first, second)
    angle, rays = _angle_geometry(first, second)
    angle_extent = 0.
    if rays is not None:
        extents = [float(shape.bounding_box().diagonal) for shape in (first, second)]
        angle_extent = min(extents) if all(math.isfinite(x) and x > 0. for x in extents) else 0.
    return PairMeasurement(float(distance), *points, angle, delta, center_distance, centers,
                           angle_rays=rays, angle_extent_mm=angle_extent)


def express_delta_in_frame(world_measurement, plane):
    """Re-express the existing point pair without re-running a CAD measurement."""
    if world_measurement is None or world_measurement.xyz_delta_mm is None or plane is None:
        return world_measurement
    axes = tuple(tuple(axis) for axis in (plane.x_dir, plane.y_dir, plane.z_dir))
    world_delta = tuple(q - p for p, q in zip(world_measurement.first_point, world_measurement.second_point))
    delta = tuple(sum(value * component for value, component in zip(world_delta, axis)) for axis in axes)
    if not all(math.isfinite(value) for value in delta):
        raise ValueError('The selected coordinate system cannot express a finite XYZ delta.')
    return replace(world_measurement, xyz_delta_mm=delta, delta_axes=axes)


def format_geometry_quantity(quantity, unit, decimals):
    """Format world millimeters using the correct linear, square or cubic scale."""
    from UI.model.document_units import LENGTH_UNITS

    if type(decimals) is not int or not 0 <= decimals <= 8:
        raise ValueError('Choose a display precision between 0 and 8 decimal places.')
    if quantity.unit == 'angle':
        value, suffix = quantity.value, '°'
    else:
        if unit not in LENGTH_UNITS:
            raise ValueError('Choose a supported measurement unit.')
        power, raised = {'length': (1, ''), 'area': (2, '²'), 'volume': (3, '³')}[quantity.unit]
        value, suffix = quantity.value / LENGTH_UNITS[unit] ** power, f' {unit}{raised}'
    if abs(value) < .5 * 10 ** -decimals:
        value = 0.
    return f'{value:.{decimals}f}{suffix}'
