"""3D curves owned by a planar sketch, independent of its 2D region solver."""
from dataclasses import replace
import math

import build123d as cad


CURVE_MINIMUM = {'line': 2, 'arc': 3, 'fit_spline': 3}
MAX_SPATIAL_CURVES = 100
MAX_SPATIAL_POINTS = 100


def spatial_curve_edges(kind, points):
    if (kind not in CURVE_MINIMUM or not CURVE_MINIMUM[kind] <= len(points) <= MAX_SPATIAL_POINTS
            or kind == 'arc' and len(points) != 3):
        raise ValueError('Choose a valid number of points for this 3D curve.')
    if any(math.dist(a, b) <= 1e-7 for a, b in zip(points, points[1:])):
        raise ValueError('Adjacent 3D sketch points must be distinct.')
    try:
        if kind == 'line':
            return tuple(cad.Edge.make_line(a, b) for a, b in zip(points, points[1:]))
        if kind == 'arc':
            return (cad.Edge.make_three_point_arc(points[0], points[2], points[1]),)
        return (cad.Edge.make_spline([cad.Vector(point) for point in points]),)
    except (ValueError, RuntimeError) as exc:
        raise ValueError('These points do not form a valid 3D curve.') from exc


def with_inline_spatial_geometry(sketch, records):
    """Build world curves from work-plane coordinates without creating new profiles."""
    if not isinstance(records, list) or len(records) > MAX_SPATIAL_CURVES:
        raise ValueError('A sketch supports up to 100 embedded 3D curves.')
    identifiers, edges, points = set(), [], []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('Invalid embedded 3D curve.')
        key, kind, local = record.get('id'), record.get('kind'), record.get('points')
        if (not isinstance(key, str) or not key or key in identifiers or not isinstance(local, list)
                or not all(isinstance(p, list) and len(p) == 3 and
                           all(type(v) in (int, float) and -1e7 <= v <= 1e7 for v in p) for p in local)):
            raise ValueError('Invalid embedded 3D curve points or identifier.')
        if not isinstance(kind, str):
            raise ValueError('Unknown embedded 3D curve type.')
        identifiers.add(key)
        world = [tuple(sketch.plane.from_local_coords(tuple(point))) for point in local]
        edges.extend((f'inline3d:{key}:{i}', edge) for i, edge in enumerate(spatial_curve_edges(kind, world)))
        points.extend(world)
    return replace(sketch, inline_spatial_edges=tuple(edges), inline_spatial_points=tuple(dict.fromkeys(points)))
