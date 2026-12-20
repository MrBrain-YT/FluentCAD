"""Shared-edge mesh intersections and construction section sketches."""
import math

import numpy as np

from UI.model.document_mesh_cut import DatumCutFrame, _edge_id, _shared_cut_edges
from UI.model.mesh_diagnostics import diagnose_mesh


# World axes match Sketch implicit XY, XZ (normal -Y), and YZ planes.
_AXES = {'XY': (2, (0, 1)), 'XZ': (1, (0, 2)), 'YZ': (0, (1, 2))}
_MAX_SEGMENTS = 2048


def _crossing_edges_on_plane(faces, states):
    """Retain each shared on-plane edge once, only when its faces straddle."""
    same = states == 0  # Exactly two per row, and consistent triangle winding was validated.
    endpoints = np.sort(faces[same].reshape(-1, 2), axis=1)
    signs = states[~same]
    order = np.lexsort((endpoints[:, 1], endpoints[:, 0]))
    endpoints, signs = endpoints[order], signs[order]
    if len(endpoints) % 2 or not np.array_equal(endpoints[::2], endpoints[1::2]):
        raise ValueError('The section plane coincides with an open mesh edge. Move it slightly.')
    return endpoints[::2][signs[::2] != signs[1::2]]


def mesh_section_segments(geometry, plane, offset, cancelled=None):
    """Return independent 2D section segments with exact shared vertices."""
    reference = isinstance(plane, DatumCutFrame)
    if (not reference and (not isinstance(plane, str) or plane not in _AXES)
            or not math.isfinite(float(offset))):
        raise ValueError('Choose a section plane and finite offset.')
    if cancelled is not None and cancelled():
        return None
    offset = float(offset)
    points, faces = geometry.points, geometry.faces
    if reference:
        origin, basis = plane.basis()
        points = (points - origin) @ basis
        axis, uv = 2, (0, 1)
    else:
        axis, uv = _AXES[plane]
    distance = points[:, axis] - offset
    epsilon = max(1.e-10, 64 * np.spacing(max(abs(offset), np.max(np.abs(points[:, axis])), 1.)))
    classes = np.sign(distance).astype(np.int8)
    classes[np.abs(distance) <= epsilon] = 0
    states = classes[faces]
    count_on = (states == 0).sum(axis=1)
    if (count_on == 3).any():
        raise ValueError('The section plane coincides with a mesh face. Move it slightly.')
    crossing = (states.min(axis=1) < 0) & (states.max(axis=1) > 0)
    coplanar_edges = count_on == 2
    if not (crossing.any() or coplanar_edges.any()):
        raise ValueError('Move the section plane so it intersects the mesh.')
    if int(crossing.sum()) > _MAX_SEGMENTS or int(coplanar_edges.sum()) > 2 * _MAX_SEGMENTS:
        raise ValueError('The section exceeds the supported segment limit.')
    report = diagnose_mesh(geometry)
    if (report.non_manifold_edges or report.inconsistent_edges or report.duplicate_faces
            or report.degenerate_faces or report.coincident_vertices):
        raise ValueError('Repair the mesh before extracting its section.')
    if cancelled is not None and cancelled():
        return None
    exact = _crossing_edges_on_plane(faces[coplanar_edges], states[coplanar_edges])
    if len(exact) + int(crossing.sum()) > _MAX_SEGMENTS:
        raise ValueError('The section exceeds the supported segment limit.')
    if not len(exact) and not crossing.any():
        raise ValueError('Move the section plane so it intersects the mesh.')
    relevant, states = faces[crossing], states[crossing]
    edge_ids, extended = _shared_cut_edges(relevant, states, points, axis, offset)
    original = len(points)
    intersections = np.full(relevant.shape, -1, dtype=np.int64)
    for col in range(3):
        on = states[:, col] == 0
        intersections[on, col] = relevant[on, col]
        following = (col + 1) % 3
        span = states[:, col] * states[:, following] == -1
        encoded = _edge_id(relevant[span, col], relevant[span, following], original)
        intersections[span, col] = original + np.searchsorted(edge_ids, encoded)
    mask = intersections >= 0
    if not (mask.sum(axis=1) == 2).all():
        raise ValueError('The section contains an ambiguous triangle.')
    indices = np.concatenate((intersections[mask].reshape(-1, 2), exact))
    # Discard pure touches via the straddle test, not by treating input free edges as intersections.
    unique, counts = np.unique(indices, return_counts=True)
    if (counts > 2).any() or len(np.unique(np.sort(indices, axis=1), axis=0)) != len(indices):
        raise ValueError('The section contains overlapping or branching segments.')
    coords = extended[indices][..., uv]
    if (np.linalg.norm(coords[:, 0] - coords[:, 1], axis=1) <= epsilon).any():
        raise ValueError('A section segment is smaller than the geometry tolerance.')
    return None if cancelled is not None and cancelled() else coords


def _section_paths(segments, tolerance):
    """Join the exact shared vertices and remove redundant collinear subdivisions."""
    points, ids = np.unique(segments.reshape(-1, 2), axis=0, return_inverse=True)
    neighbors = [[] for _ in points]
    for a, b in ids.reshape(-1, 2):
        neighbors[a].append(b)
        neighbors[b].append(a)
    if any(len(values) > 2 for values in neighbors):
        raise ValueError('The section contains overlapping or branching segments.')
    visited = set()
    paths = []
    starts = [idx for idx, row in enumerate(neighbors) if len(row) == 1]
    starts.extend(idx for idx, row in enumerate(neighbors) if len(row) == 2)
    for start in starts:
        if start in visited:
            continue
        path = [start]
        previous = None
        current = start
        while True:
            visited.add(current)
            following = next((v for v in neighbors[current] if v != previous), None)
            if following is None:
                break
            if following == start:
                path.append(start)
                break
            if following in visited:
                raise ValueError('The section contains overlapping or branching segments.')
            path.append(following)
            previous, current = current, following

        def redundant(a, b, c):
            ab, bc = b - a, c - b
            drift = abs(ab[0] * bc[1] - ab[1] * bc[0])
            return np.dot(ab, bc) > 0 and drift <= tolerance * np.linalg.norm(c - a)

        simplified = []
        for point in points[path]:
            while len(simplified) >= 2 and redundant(simplified[-2], simplified[-1], point):
                simplified.pop()
            simplified.append(point)
        if path[0] == path[-1]:
            if len(simplified) > 4 and redundant(simplified[-2], simplified[0], simplified[1]):
                simplified = simplified[1:-1] + [simplified[1]]
            if len(simplified) < 4:
                raise ValueError('The section contains a degenerate closed contour.')
        paths.append(np.asarray(simplified))
    return tuple(paths)


def mesh_section_paths(geometry, plane, offset, cancelled=None):
    segments = mesh_section_segments(geometry, plane, offset, cancelled)
    if segments is None:
        return None
    tolerance = max(1.e-10, 128 * np.spacing(max(1., float(np.abs(segments).max()))))
    paths = _section_paths(segments, tolerance)
    if sum(len(path) - 1 for path in paths) > 128:
        raise ValueError('The section exceeds 128 sketch segments. Try a simpler mesh.')
    return paths


def _section_workplane(plane, offset):
    if isinstance(plane, DatumCutFrame):
        reference_origin, basis = plane.basis()
        normal, x_dir = basis[:, 2], basis[:, 0]
        origin = (reference_origin + normal * float(offset)).tolist()
        normal, x_dir = normal.tolist(), x_dir.tolist()
        default_name = 'Mesh section plane'
    else:
        axis = _AXES[plane][0]
        origin = [0., 0., 0.]
        origin[axis] = float(offset)
        normals = {'XY': [0., 0., 1.], 'XZ': [0., -1., 0.], 'YZ': [1., 0., 0.]}
        normal = normals[plane]
        x_dir = [0., 1., 0.] if plane == 'YZ' else [1., 0., 0.]
        default_name = f'Mesh section plane ({plane})'
    return origin, x_dir, normal, default_name


def mesh_section_world_preview(plane, offset, paths):
    """Map 2D contours onto the same plane used by the persisted sketch."""
    origin, x_dir, normal, _ = _section_workplane(plane, offset)
    basis = np.asarray((x_dir, np.cross(normal, x_dir)))
    return tuple(np.asarray(origin) + path @ basis for path in paths), origin, normal


def mesh_section_features(name, plane, offset, paths, *, plane_name=None, fit=None, requests=()):
    """Frozen section references plus optional editable, endpoint-connected fits."""
    from UI.model.feature_graph import Feature

    origin, x_dir, normal, default_name = _section_workplane(plane, offset)
    datum = Feature.create(plane_name or default_name, 'datum_plane',
                           {'origin': origin, 'normal': normal, 'x_dir': x_dir})
    args = {'entities': [
        {'type': 'line', 'points': array.tolist(), 'construction': True} for array in paths]}
    if requests:
        from UI.model.mesh_section_fit import fit_mesh_section_batch

        if fit is not None:
            raise ValueError('Use either a single section fit or a fit list.')
        entries = fit_mesh_section_batch(paths, requests)
        points = args['points'] = {}

        def point(key, value):
            if key not in points:
                points[key] = list(value)
            elif points[key] != list(value):
                raise ValueError('Joined section fit endpoints no longer match.')
            return key

        for i, entry in enumerate(entries):
            row, fitted = entry.request, entry.fit
            if row.kind == 'circle':
                center = point(f'fit_{i}_center', fitted.points[0])
                args['entities'].append({'type': 'circle', 'center': center, 'radius': fitted.radius})
                continue
            keys = [f'fit_contour_{row.contour}_vertex_{index}' for index in (row.first, row.last)]
            if row.kind == 'spline':
                keys[1:1] = [f'fit_{i}_pole_{k}' for k in range(1, len(fitted.points) - 1)]
                names = [point(key, value) for key, value in zip(keys, fitted.points, strict=True)]
                args['entities'].append({'type': 'nurbs', 'points': names, 'degree': 3,
                                         'knots': list(fitted.knots), 'weights': [1.] * len(names)})
                continue
            if row.kind == 'arc':
                keys.append(f'fit_{i}_mid')
            names = [point(key, value) for key, value in zip(keys, fitted.points, strict=True)]
            args['entities'].append({'type': row.kind, 'points': names})
    elif fit is not None and fit.kind == 'circle':
        center, = fit.points
        args['points'] = {'fit_center': list(center)}
        args['entities'].append({'type': 'circle', 'center': 'fit_center', 'radius': fit.radius})
    elif fit is not None and fit.kind == 'spline':
        names = ['fit_start', *(f'fit_pole_{k}' for k in range(1, len(fit.points) - 1)), 'fit_end']
        args['points'] = {key: list(value) for key, value in zip(names, fit.points, strict=True)}
        args['entities'].append({'type': 'nurbs', 'points': names, 'degree': 3,
                                 'knots': list(fit.knots), 'weights': [1.] * len(names)})
    elif fit is not None:
        names = ('fit_start', 'fit_end') if fit.kind == 'line' else ('fit_start', 'fit_end', 'fit_mid')
        args['points'] = {key: list(point) for key, point in zip(names, fit.points, strict=True)}
        args['entities'].append({'type': fit.kind, 'points': list(names)})
    sketch = Feature.create(name[:128], 'planar_sketch', args, datum.id)
    return datum, sketch
