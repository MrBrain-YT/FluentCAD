"""Solve dimensions and relations between named points of a spatial sketch."""
import math

import numpy as np
from scipy.optimize import least_squares


ARITY = {'fixed': 1, 'coincident': 2, 'distance': 2, 'x_distance': 2, 'y_distance': 2, 'z_distance': 2,
         'along_x': 2, 'along_y': 2, 'along_z': 2, 'parallel': 4, 'perpendicular': 4, 'angle': 4}
DIMENSIONS = {'distance', 'x_distance', 'y_distance', 'z_distance', 'angle'}


def _direction(vector):
    length = max(np.linalg.norm(vector), 1.e-10)
    return vector / length


def _measure(kind, points):
    delta = points[1] - points[0]
    if kind == 'distance':
        return float(np.linalg.norm(delta))
    if kind == 'angle':
        other = points[3] - points[2]
        return math.degrees(math.atan2(np.linalg.norm(np.cross(delta, other)), np.dot(delta, other)))
    return float(delta['xyz'.index(kind[0])])


def solve_spatial_constraints(points, linked, constraints, number):
    if not isinstance(constraints, list) or len(constraints) > 500:
        raise ValueError('A 3D sketch can contain up to 500 dimensions and constraints.')
    fixed = {name: points[name] for name in linked}
    equations, measurements = [], []
    for constraint in constraints:
        kind = constraint.get('kind')
        refs = constraint.get('points')
        if (kind not in ARITY or not isinstance(refs, list) or len(refs) != ARITY[kind]
                or any(name not in points for name in refs)
                or len(refs) >= 2 and refs[0] == refs[1] or len(refs) == 4 and refs[2] == refs[3]):
            raise ValueError('A 3D dimension or constraint has a missing or repeated point.')
        if constraint.get('driven'):
            if kind not in DIMENSIONS:
                raise ValueError('Only a dimension can be marked as a reference.')
            measurements.append((kind, refs))
            continue
        value = None
        if kind == 'fixed':
            name, = refs
            coords = constraint.get('value', points[name])
            if len(coords) != 3:
                raise ValueError('A fixed 3D point needs three coordinates.')
            target = np.array([number(coord) for coord in coords], dtype=float)
            if name in fixed and np.linalg.norm(target - fixed[name]) > 1.e-7:
                raise ValueError('A fixed point conflicts with a linked vertex or another fixed point.')
            fixed[name] = target
        else:
            if kind in DIMENSIONS:
                value = number(constraint['value'])
                if kind == 'distance' and value <= 0 or kind == 'angle' and not 0 < value < 180:
                    raise ValueError('Enter a positive distance or an angle between 0° and 180°.')
            equations.append((kind, refs, value))
    anchors = {refs[0] for _, refs, _ in equations}
    variables = [name for name in points if name not in fixed and any(name in refs for _, refs, _ in equations)]
    starts = np.array([points[name] for name in variables], dtype=float).reshape(-1)
    scale = np.repeat([10. if name in anchors else 1. for name in variables], 3)

    def unpack(values):
        return {**points, **fixed, **dict(zip(variables, values.reshape(-1, 3)))}

    def residual(values):
        positions = unpack(values)
        errors = []
        for kind, refs, value in equations:
            locations = [positions[name] for name in refs]
            delta = locations[1] - locations[0]
            if kind == 'coincident':
                errors.extend(delta)
            elif kind.startswith('along_'):
                axis = 'xyz'.index(kind[-1])
                errors.extend(np.delete(delta, axis))
            elif kind in DIMENSIONS:
                errors.append(_measure(kind, locations) - value)
            else:
                other = _direction(locations[3] - locations[2])
                unit = _direction(delta)
                if kind == 'parallel':
                    errors.extend(np.cross(unit, other))
                else:
                    errors.append(np.dot(unit, other))
        return np.array(errors)

    if variables:
        def weighted(values):
            return np.concatenate((residual(values), (values - starts) * scale * 1.e-6))

        solution = least_squares(weighted, starts, method='trf', max_nfev=150,
                                 ftol=1.e-10, xtol=1.e-10, gtol=1.e-10).x
    else:
        solution = starts
    if np.max(np.abs(residual(solution)), initial=0.) > 1.e-5:
        raise ValueError('The 3D sketch dimensions and constraints conflict.')
    solved = unpack(solution)
    for kind, refs, _ in equations:
        if kind in ('parallel', 'perpendicular', 'angle'):
            if any(np.linalg.norm(solved[refs[i + 1]] - solved[refs[i]]) < 1.e-7 for i in (0, 2)):
                raise ValueError('An angular constraint has a zero-length segment.')
    return solved, tuple(_measure(kind, [solved[name] for name in refs]) for kind, refs in measurements)
