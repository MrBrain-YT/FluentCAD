"""Reviewed multi-body scaling around an exact point and orthonormal frame."""

from copy import deepcopy
import math

import build123d as cad
import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.body_visibility import resolve_body_targets
from UI.model.referenced_move import move_frame
from UI.model.referenced_move_points import anchor_dependency, resolve_move_point
from UI.model.transforms import MAX_PATTERN_BODIES, scale_model

REFERENCED_SCALE = 'referenced_scale'
MAX_SCALE_TARGETS = 24


def scale_dependencies(recipe, *, validated=True):
    if not isinstance(recipe, dict):
        if validated:
            raise ValueError('Invalid referenced Scale.')
        return set()
    frame = recipe.get('frame')
    center = recipe.get('center')
    if not validated:
        values = (frame.get('component') if isinstance(frame, dict) else frame,
                  center.get('source') if isinstance(center, dict) else None)
        return {value for value in values if isinstance(value, str)}
    if set(recipe) != {'frame', 'center', 'factors'}:
        raise ValueError('Invalid referenced Scale.')
    if isinstance(frame, dict):
        frame = frame.get('component') if set(frame) == {'component'} else False
        if not isinstance(frame, str):
            raise ValueError('Choose an active component coordinate system.')
    if frame is not None and (not isinstance(frame, str) or not 1 <= len(frame) <= 256):
        raise ValueError('Choose an available coordinate system.')
    if isinstance(center, dict) and center.get('kind') == 'coordinates':
        if set(center) != {'kind', 'values'} or not isinstance(center['values'], list) or len(center['values']) != 3:
            raise ValueError('Enter three Scale center coordinates.')
        dependencies = set()
    else:
        dependencies = anchor_dependency(center, fixed=True)
    if frame is not None:
        dependencies.add(frame)
    if not isinstance(recipe['factors'], list) or len(recipe['factors']) not in (1, 3):
        raise ValueError('Enter one uniform factor or three independent Scale factors.')
    return dependencies


def scale_geometry(recipe, shape, source, names, results, steps, number):
    scale_dependencies(recipe)
    frame = move_frame(recipe['frame'], source, names, results, steps)
    center = recipe['center']
    if center['kind'] == 'coordinates':
        values = tuple(number(value, 'length') for value in center['values'])
        if any(not math.isfinite(value) or abs(value) > 1e6 for value in values):
            raise ValueError('Enter three finite Scale center coordinates.')
        pivot = frame.from_local_coords(values)
    else:
        pivot, _ = resolve_move_point(center, shape, source, names, results, steps, fixed=True)
    factors = tuple(number(value, 'scalar') for value in recipe['factors'])
    if len(factors) == 1:
        factors *= 3
    if any(not math.isfinite(value) or not 1e-4 <= value <= 1e4 for value in factors):
        raise ValueError('Enter Scale factors from 0.0001 to 10000.')
    return frame, pivot, factors


def _volume(solid):
    # The default OCCT integration can miss nearly 1% on a rational
    # surface after scaling a full circle. Compare adaptive integrals
    # over the B-rep, never its viewport mesh.
    props = GProp_GProps()
    error = BRepGProp.VolumeProperties_s(solid.wrapped, props, 1.e-8, True, False)
    volume = props.Mass()
    if not math.isfinite(error) or not 0. <= error <= 1.e-5 or not math.isfinite(volume) or volume <= 0.:
        raise ValueError('Scale could not verify the transformed solid volume.')
    return volume


def _scaled_body(body, basis, pivot, factors):
    if factors[0] == factors[1] == factors[2]:
        shape = scale_model(body, factors[0], pivot)
    else:
        # x' = c + B D Bᵀ (x-c), where B consists of the three
        # exact axis directions. Positive D preserves orientation.
        linear = basis @ np.diag(factors) @ basis.T
        offset = pivot - linear @ pivot
        matrix = cad.Matrix(np.column_stack((linear, offset)).tolist())
        # Remove viewport triangulation without mutating the source.
        shape = deepcopy(body).transform_geometry(matrix)
    solids = tuple(shape.solids())
    if not shape.is_valid or len(solids) != 1:
        raise ValueError('Scale could not preserve the selected solid as one valid body.')
    result = solids[0]
    expected_volume = _volume(body) * math.prod(factors)
    if not math.isclose(_volume(result), expected_volume, rel_tol=5.e-6, abs_tol=1.e-10):
        raise ValueError('Scale could not verify the transformed solid volume.')
    return result


def build_referenced_scale(identity, args, shape, source, names, results, steps, number):
    if (shape is None or set(args) != {REFERENCED_SCALE, 'body_targets', 'copy'}
            or type(args['copy']) is not bool):
        raise ValueError('Invalid referenced Scale or body selection.')
    stock = tuple(shape.solids())
    indices = resolve_body_targets(args['body_targets'], stock, names)
    copying = args['copy']
    if len(indices) > MAX_SCALE_TARGETS or len(stock) + (len(indices) if copying else 0) > MAX_PATTERN_BODIES:
        raise ValueError('Scale supports up to 24 selected bodies and 100 total solids.')
    if len(stock) != len(names) or len(set(names)) != len(names):
        raise ValueError('Scale requires unambiguous native body identities.')
    if not copying:
        from UI.model.component_ground import guard_grounded_body_move
        from UI.model.component_pin import guard_pinned_body_move

        guard_pinned_body_move(steps, results, names, indices)
        guard_grounded_body_move(steps, results, names, indices)
    basis, center, factors = scale_geometry(args[REFERENCED_SCALE], shape, source, names, results, steps, number)
    if not copying and factors == (1., 1., 1.):
        raise ValueError('Change a Scale factor, or choose Create Copy.')
    matrix = np.asarray([tuple(axis) for axis in (basis.x_dir, basis.y_dir, basis.z_dir)]).T
    pivot = np.asarray(tuple(center))
    scaled = {index: _scaled_body(stock[index], matrix, pivot, factors) for index in indices}
    output = [*stock, *scaled.values()] if copying else [scaled.get(index, body) for index, body in enumerate(stock)]
    solid = cad.Part(output)
    if not solid.is_valid or not all(a.is_same(b) for a, b in zip(solid.solids(), output, strict=True)):
        raise ValueError('Scale could not preserve the reviewed body order.')
    expanded = (*names, *(f'{names[i]}/copy:{identity}' for i in indices)) if copying else tuple(names)
    return solid, expanded
