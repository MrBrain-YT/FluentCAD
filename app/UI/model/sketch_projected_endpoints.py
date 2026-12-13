"""Preserve named endpoint orientation for qualified planar sketch projections."""
from dataclasses import replace
import json

import numpy as np


def oriented_edge_endpoints(edge, anchors):
    """Match exact endpoint positions to the two distinct authored ends.

    Matching is independent of the OCC adaptor's internal or topological
    orientation. Return the native parameters in authored start/end order.
    """
    if edge.is_closed:
        raise ValueError('A closed projected curve has no distinct Blend ends.')
    adaptor = edge.geom_adaptor()
    bounds = adaptor.FirstParameter(), adaptor.LastParameter()
    actual = np.asarray([adaptor.Value(t).Coord() for t in bounds], dtype=float)
    points = np.asarray(anchors, dtype=float)
    if points.shape != (2, 3) or not np.isfinite(points).all() or np.linalg.norm(points[0] - points[1]) <= 2e-6:
        raise ValueError('Projected endpoint anchors must be distinct and finite.')
    direct = np.max(np.linalg.norm(actual - points, axis=1))
    reversed_order = np.max(np.linalg.norm(actual[::-1] - points, axis=1))
    if min(direct, reversed_order) > 1e-6 or abs(direct - reversed_order) <= 1e-7:
        raise ValueError('The projected curve cannot be matched to its named ends.')
    return bounds if direct < reversed_order else bounds[::-1]


def with_projected_endpoints(geometry, link, source, plane):
    """Resolve source-end names every rebuild, not by comparing old positions."""
    from UI.model.sketch_projection_curves import sketch_curve_name

    if (link['operation'] != 'project' or link['kind'] != 'sketch_curve' or 'curve_reference' in link
            or len(geometry.edges) != 1 or geometry.points
            or getattr(source, 'constraint_status', None) is None):
        return geometry
    try:
        key = json.loads(link['curve'])
    except (TypeError, ValueError):
        return geometry
    if not isinstance(key, list) or not key or key[0] not in ('line', 'arc', 'spline', 'fit_spline', 'nurbs'):
        return geometry
    matches = []
    for entity, tool in zip(source.entities, source.tools):
        if (entity.get('type') != key[0] or entity.get('curve_spans') or getattr(tool, 'corner_limits', {})
                or entity.get('fit_closed')):
            continue
        names = entity.get('points', ())
        if len(names) < 2 or not all(isinstance(name, str) for name in names):
            continue
        if key[0] == 'line':
            for segment, (start, end) in enumerate(zip(names, names[1:])):
                if sketch_curve_name(entity, segment) == link['curve']:
                    matches.append((start, end))
        else:
            segment = key[2] if len(key) == 3 else None
            if type(segment) is not int or segment < 0:
                continue
            if key[0] == 'fit_spline':
                if segment + 1 >= len(names):
                    continue
                ends = names[segment:segment + 2]
            elif segment == 0:
                ends = names[0], names[1 if key[0] == 'arc' else -1]
            else:
                continue
            if sketch_curve_name(entity, segment) == link['curve']:
                matches.append(ends)
    if len(matches) != 1:
        return geometry
    solved = source.constraint_status.points
    endpoints = []
    for name in matches[0]:
        if name not in solved:
            return geometry
        world = source.plane.from_local_coords((*solved[name], 0.))
        local = plane.to_local_coords(world)
        endpoints.append(tuple(plane.from_local_coords((local.X, local.Y, 0.))))
    edge_name, edge = geometry.edges[0]
    try:
        oriented_edge_endpoints(edge, endpoints)
    except ValueError:
        return geometry
    return replace(geometry, endpoint_anchors=((edge_name, tuple(endpoints)),))


def freeze_endpoint_anchors(geometry, plane):
    if geometry.spatial:
        return []
    return [[name, [list(tuple(plane.to_local_coords(point))[:2]) for point in anchors]]
            for name, anchors in geometry.endpoint_anchors]


def restore_endpoint_anchors(entries, plane, edges, spatial):
    if entries is None:
        return ()
    if not isinstance(entries, list) or len(entries) > len(edges) or spatial:
        raise ValueError('Invalid projected endpoint anchors.')
    result, known = [], set()
    for entry in entries:
        if (not isinstance(entry, list) or len(entry) != 2 or not isinstance(entry[0], str)
                or entry[0] in known or not isinstance(entry[1], list) or len(entry[1]) != 2):
            raise ValueError('Invalid projected endpoint anchors.')
        name, points = entry
        local = np.asarray(points, dtype=float)
        if local.shape != (2, 2) or not np.isfinite(local).all():
            raise ValueError('Projected endpoint coordinates must be finite.')
        matches = [edge for key, edge in edges if key == name]
        if len(matches) != 1:
            raise ValueError('Projected endpoint anchors reference an unavailable edge.')
        world = tuple(tuple(plane.from_local_coords((*point, 0.))) for point in local)
        oriented_edge_endpoints(matches[0], world)
        known.add(name)
        result.append((name, world))
    return tuple(result)
