"""Editable spatial line chains and fitted splines for 3D paths."""
from dataclasses import dataclass, field
from types import SimpleNamespace

import build123d as cad
import numpy as np

from UI.model.parametric_sketch import ParametricSketch


@dataclass(frozen=True)
class SpatialSketch(ParametricSketch):
    spatial_points: tuple = ()
    point_positions: dict = field(default_factory=dict)
    reference_values: tuple = ()


def spatial_point(point, number, results, names):
    if isinstance(point, dict):
        from UI.model.construction_geometry import point_from_selection
        return tuple(point_from_selection(point, results, names))
    if not isinstance(point, list) or len(point) != 3:
        raise ValueError('Each 3D sketch point needs X, Y and Z.')
    return tuple(number(value) for value in point)


def build_spatial_sketch(args, number, results, names):
    groups = args.get('groups', [{'curve': args.get('curve', 'line'), 'points': args.get('points')}])
    if not isinstance(groups, list) or not 1 <= len(groups) <= 100:
        raise ValueError('A 3D sketch needs 1 to 100 curves.')
    tools, entities, spatial_points, identifiers = [], [], [], set()
    coordinates, linked, sections = {}, set(), []
    for group in groups:
        points = group.get('points')
        identifier = group.get('id', '')
        if not isinstance(identifier, str) or identifier in identifiers:
            raise ValueError('3D sketch curves must have unique identifiers.')
        identifiers.add(identifier)
        if not isinstance(points, list) or not 2 <= len(points) <= 100:
            raise ValueError('A 3D sketch curve needs 2 to 100 points.')
        coords = np.array([spatial_point(point, number, results, names) for point in points])
        refs = [f'{identifier}P{index + 1}' for index in range(len(points))]
        handles = group.get('point_ids', refs)
        if (not isinstance(handles, list) or len(handles) != len(points) or len(set(handles)) != len(points)
                or any(not isinstance(name, str) or not name or name in coordinates for name in handles)):
            raise ValueError('3D sketch points must have unique identifiers.')
        coordinates.update(zip(handles, coords))
        linked.update(name for name, point in zip(handles, points) if isinstance(point, dict))
        sections.append((group.get('curve', 'line'), handles))
    from UI.model.spatial_constraints import solve_spatial_constraints
    solved, reference_values = solve_spatial_constraints(coordinates, linked, args.get('constraints', []), number)
    for kind, handles in sections:
        refs = handles
        coords = np.array([solved[name] for name in handles])
        if np.min(np.linalg.norm(np.diff(coords, axis=0), axis=1)) <= 1e-7:
            raise ValueError('Adjacent 3D sketch points must be distinct.')
        spatial_points.extend(map(tuple, coords))
        tool_type = kind
        if kind == 'arc':
            if len(coords) != 3:
                raise ValueError('A spatial arc needs a start, a through point and an end.')
            cad.Edge.make_three_point_arc(*coords)
            coords, refs = coords[[0, 2, 1]], [refs[0], refs[2], refs[1]]
            tool_type = 'curve'
        elif kind not in ('line', 'fit_spline') or kind == 'fit_spline' and len(coords) < 3:
            raise ValueError('A fitted 3D spline needs at least three points.')
        tools.append(SimpleNamespace(type=tool_type, points=coords, is_construction=False))
        entities.append({'type': kind, 'points': refs})
    return SpatialSketch(cad.Plane.XY, (), tools=tuple(tools), entities=tuple(entities),
                         spatial_points=tuple(spatial_points), point_positions=solved, reference_values=reference_values)
