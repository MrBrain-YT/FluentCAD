"""3D curves owned by a planar sketch, independent of its 2D region solver."""
from dataclasses import replace
import math

import build123d as cad

from UI.model.expressions import evaluate_expression, expression_dependencies


CURVE_MINIMUM = {'line': 2, 'arc': 3, 'fit_spline': 3}
MAX_SPATIAL_CURVES = 100
MAX_SPATIAL_POINTS = 100
MAX_SPATIAL_COORDINATE = 1.e7
SPATIAL_COORDINATE_LINKS = 'live_coordinate_expressions'
SPATIAL_COORDINATE_LINK_ARCHIVE = 545


def points_have_coordinate_links(points):
    return any(isinstance(point,list) and any(isinstance(value,str) for value in point)
               for point in points)


def choose_coordinate_link_mode(record):
    if points_have_coordinate_links(record['points']):
        record[SPATIAL_COORDINATE_LINKS] = True
    else:
        record.pop(SPATIAL_COORDINATE_LINKS,None)


def _spatial_coordinate(value, linked, variables):
    if linked and isinstance(value,str):
        names = expression_dependencies(value)
        if not names or names - variables.keys():
            raise ValueError('A linked 3D coordinate needs a numeric user parameter from this document.')
        value = evaluate_expression(value,variables,expected='length')
    if type(value) not in (int,float) or not -MAX_SPATIAL_COORDINATE <= value <= MAX_SPATIAL_COORDINATE:
        raise ValueError('Invalid embedded 3D curve points or identifier.')
    return float(value)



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


def with_inline_spatial_geometry(sketch, records, *, variables=None):
    """Build world curves from work-plane coordinates without creating new profiles."""
    if not isinstance(records, list) or len(records) > MAX_SPATIAL_CURVES:
        raise ValueError('A sketch supports up to 100 embedded 3D curves.')
    identifiers, edges, points = set(), [], []
    variables = {} if variables is None else variables
    for record in records:
        if not isinstance(record, dict):
            raise ValueError('Invalid embedded 3D curve.')
        key, kind, local = record.get('id'), record.get('kind'), record.get('points')
        if (not isinstance(key, str) or not key or key in identifiers or not isinstance(local, list)
                or not all(isinstance(p,list) and len(p)==3 for p in local)):
            raise ValueError('Invalid embedded 3D curve points or identifier.')
        linked = SPATIAL_COORDINATE_LINKS in record
        if linked and record[SPATIAL_COORDINATE_LINKS] is not True:
            raise ValueError('Invalid 3D coordinate link setting.')
        if linked != points_have_coordinate_links(local):
            raise ValueError('A 3D coordinate expression requires an explicit linked curve recipe.')
        if not isinstance(kind, str):
            raise ValueError('Unknown embedded 3D curve type.')
        identifiers.add(key)
        coordinates = (tuple(_spatial_coordinate(value,linked,variables) for value in point) for point in local)
        world = [tuple(sketch.plane.from_local_coords(point)) for point in coordinates]
        edges.extend((f'inline3d:{key}:{i}', edge) for i, edge in enumerate(spatial_curve_edges(kind, world)))
        points.extend(world)
    return replace(sketch, inline_spatial_edges=tuple(edges), inline_spatial_points=tuple(dict.fromkeys(points)))
