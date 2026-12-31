"""Non-parametric solid transforms; each function leaves its input unchanged."""
from copy import copy as copy_shape
from copy import deepcopy

import numpy as np
import build123d as cad

MAX_PATTERN_BODIES = 100


def _vector(value, label):
    vector = np.asarray(value, dtype=float)
    if vector.shape != (3,) or not np.isfinite(vector).all():
        raise ValueError(f'{label} must contain three finite coordinates.')
    return vector


def _require_solid(shape):
    if shape is None or not shape.solids() or not shape.is_valid:
        raise ValueError('Create a valid solid body first.')


def _copies(shapes):
    solids = [solid for shape in shapes for solid in shape.solids()]
    if not solids or len(solids) > MAX_PATTERN_BODIES:
        raise ValueError(f'The result must contain 1 to {MAX_PATTERN_BODIES} bodies.')
    result = cad.Part(solids)
    if not result.is_valid:
        raise ValueError('The resulting bodies are invalid.')
    return result


def _move_placement(translation, rotation, pivot):
    translation = _vector(translation, 'Translation')
    rotation = _vector(rotation, 'Rotation')
    pivot = _vector(pivot, 'Pivot')
    return cad.Pos(*(pivot + translation)) * cad.Rot(*rotation) * cad.Pos(*(-pivot))


def move_copy(shape, translation=(0, 0, 0), rotation=(0, 0, 0), pivot=(0, 0, 0), copy=False):
    _require_solid(shape)
    transformed = copy_shape(shape).move(_move_placement(translation, rotation, pivot))
    return _copies([shape, transformed]) if copy else transformed


def move_copy_bodies(shape, indices, translation=(0, 0, 0), rotation=(0, 0, 0), pivot=(0, 0, 0), copy=False):
    """Move a subset about a shared pivot, keeping other solids and their order."""
    return place_bodies(shape, indices, _move_placement(translation, rotation, pivot), copy=copy)


def place_bodies(shape, indices, placement, *, copy=False):
    """Apply a native rigid TopLoc placement without reordering any source solids."""
    _require_solid(shape)
    bodies = list(shape.solids())
    indices = tuple(indices)
    if (not indices or any(type(index) is not int or not 0 <= index < len(bodies) for index in indices)
            or len(set(indices)) != len(indices)):
        raise ValueError('Select one or more valid bodies to move or copy.')
    if not isinstance(placement, cad.Location):
        raise ValueError('Body placement requires a rigid CAD Location.')
    if copy:
        output = [*bodies, *(copy_shape(bodies[index]).move(placement) for index in sorted(indices))]
    else:
        output = bodies
        for index in indices:
            output[index] = copy_shape(output[index]).move(placement)
    return _copies(output)


def place_body_groups(shape, placements):
    """Apply several independent world rigid transforms in one compound rebuild."""
    _require_solid(shape)
    bodies = list(shape.solids())
    if (not isinstance(placements, dict) or not placements
            or any(type(index) is not int or not 0 <= index < len(bodies)
                   or not isinstance(transform, cad.Location) for index, transform in placements.items())):
        raise ValueError('Each independent placement needs a valid body and rigid CAD Location.')
    for index, transform in placements.items():
        bodies[index] = copy_shape(bodies[index]).move(transform)
    return _copies(bodies)


def scale_model(shape, factor, center=(0, 0, 0), copy=False):
    _require_solid(shape)
    center = _vector(center, 'Scale center')
    if np.ndim(factor) == 0:
        factors = np.full(3, float(factor))
    else:
        factors = _vector(factor, 'Scale factors')
    if not np.isfinite(factors).all() or np.any(factors <= 1e-6):
        raise ValueError('Scale factors must be positive and finite.')
    if np.all(factors == factors[0]):
        transformed = shape.moved(cad.Pos(*(-center))).scale(float(factors[0])).moved(cad.Pos(*center))
    else:
        # General affine B-rep transformation: preserve the center in world
        # coordinates, including when a body already carries a local placement.
        offset = center * (1 - factors)
        matrix = cad.Matrix([[factors[0], 0, 0, offset[0]],
                             [0, factors[1], 0, offset[1]],
                             [0, 0, factors[2], offset[2]]])
        # Strip the viewport triangulation without mutating the source solid.
        # OCCT 7.8 can otherwise return invalid solids from GTransform.
        transformed = deepcopy(shape).transform_geometry(matrix)
        _require_solid(transformed)
    return _copies([shape, transformed]) if copy else transformed


def mirror_model(shape, base, offset=0, copy=True):
    _require_solid(shape)
    normals = {'XY': (0, 0, 1), 'XZ': (0, 1, 0), 'YZ': (1, 0, 0)}
    if not np.isfinite(offset):
        raise ValueError('Choose a finite mirror plane offset.')
    if isinstance(base, cad.Plane):
        plane = cad.Plane(base.origin + base.z_dir * offset, x_dir=base.x_dir, z_dir=base.z_dir)
    elif isinstance(base, str) and base in normals:
        normal = np.asarray(normals[base], dtype=float)
        plane = cad.Plane(origin=tuple(normal * offset), z_dir=tuple(normal))
    else:
        raise ValueError('Choose a valid mirror plane.')
    transformed = shape.mirror(plane)
    return _copies([shape, transformed]) if copy else transformed


def rectangular_axis_slots(quantity, distance, *, extent=False, symmetric=False):
    """Return (stable signed slot, offset) on one normalized direction."""
    if type(quantity) is not int or quantity < 1:
        raise ValueError('Pattern counts must be positive whole numbers.')
    if not np.isfinite(distance):
        raise ValueError('Pattern distances must be finite.')
    if quantity == 1:
        return [(0, 0.)]
    if abs(distance) < 1e-9:
        raise ValueError('Pattern distance must be non-zero for repeated directions.')
    if symmetric and quantity % 2 == 0:
        raise ValueError('A symmetric direction needs an odd count to keep the original in the center.')
    step = distance / (quantity - 1) if extent else distance
    if symmetric:
        step = abs(step)  # A symmetric span has no positive side preference.
        indices = [0, *(slot for index in range(1, quantity // 2 + 1) for slot in (index, -index))]
    else:
        indices = range(quantity)
    return [(slot, slot * step) for slot in indices]


def rectangular_options(parameters, number):
    """Read a legacy Spacing or explicit Extent value independently for each axis."""
    distances, extents, symmetries = [], [], []
    for axis in 'xy':
        spacing_key, extent_key = 'spacing_' + axis, 'extent_' + axis
        extent = extent_key in parameters
        if extent and spacing_key in parameters:
            raise ValueError('Choose either Spacing or Extent for each pattern direction.')
        distances.append(number(parameters[extent_key if extent else spacing_key]))
        extents.append(extent)
        symmetric = parameters.get('symmetric_' + axis, False)
        if type(symmetric) is not bool:
            raise ValueError('Invalid symmetric pattern setting.')
        symmetries.append(symmetric)
    return (*distances, {'extent_x': extents[0], 'extent_y': extents[1],
                         'symmetric_x': symmetries[0], 'symmetric_y': symmetries[1]})


def rectangular_slots(count_x, count_y, distance_x, distance_y, direction_x=(1., 0., 0.), direction_y=(0., 1., 0.),
                      *, extent_x=False, extent_y=False, symmetric_x=False, symmetric_y=False):
    """Independent distance conventions and a stable slot index for each copy."""
    slots_x = rectangular_axis_slots(count_x, distance_x, extent=extent_x, symmetric=symmetric_x)
    slots_y = rectangular_axis_slots(count_y, distance_y, extent=extent_y, symmetric=symmetric_y)
    first = _vector(direction_x, 'First pattern direction')
    second = _vector(direction_y, 'Second pattern direction')
    norm_first, norm_second = np.linalg.norm(first), np.linalg.norm(second)
    if min(norm_first, norm_second) <= 1e-12:
        raise ValueError('Pattern directions must be non-zero.')
    first, second = first / norm_first, second / norm_second
    if count_x > 1 and count_y > 1 and np.linalg.norm(np.cross(first, second)) <= 1e-8:
        raise ValueError('The two active pattern directions cannot be parallel.')
    return [(f'{i},{j}', cad.Pos(*(x * first + y * second)))
            for i, x in slots_x for j, y in slots_y]


def rectangular_pattern(shape, count_x, count_y, distance_x, distance_y,
                        direction_x=(1., 0., 0.), direction_y=(0., 1., 0.),
                        *, extent_x=False, extent_y=False, symmetric_x=False, symmetric_y=False):
    _require_solid(shape)
    if type(count_x) is not int or type(count_y) is not int or min(count_x, count_y) < 1:
        raise ValueError('Pattern counts must be positive whole numbers.')
    if count_x * count_y * len(shape.solids()) > MAX_PATTERN_BODIES:
        raise ValueError(f'Pattern is limited to {MAX_PATTERN_BODIES} bodies.')
    slots = rectangular_slots(count_x, count_y, distance_x, distance_y, direction_x, direction_y,
                              extent_x=extent_x, extent_y=extent_y, symmetric_x=symmetric_x, symmetric_y=symmetric_y)
    return _copies([shape.moved(placement) for _, placement in slots])


def circular_pattern(shape, count, angle, axis='Z', center=(0, 0, 0)):
    _require_solid(shape)
    directions = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}
    if (not isinstance(axis, cad.Axis) and (not isinstance(axis, str) or axis not in directions)
            or type(count) is not int or count < 2):
        raise ValueError('Choose a valid axis and at least two instances.')
    if count * len(shape.solids()) > MAX_PATTERN_BODIES:
        raise ValueError(f'Pattern is limited to {MAX_PATTERN_BODIES} bodies.')
    if not np.isfinite(angle) or abs(angle) < 1e-9 or abs(angle) > 360:
        raise ValueError('Pattern angle must be non-zero and no more than 360 degrees.')
    # A full turn distributes instances without repeating the first one.
    denominator = count if np.isclose(abs(angle), 360) else count - 1
    pattern_axis = axis if isinstance(axis, cad.Axis) else cad.Axis(
        tuple(_vector(center, 'Pattern center')), directions[axis])
    return _copies([shape.rotate(pattern_axis, float(angle) * index / denominator)
                    for index in range(count)])


def body_index_for_face(shape, face_index):
    _require_solid(shape)
    faces = list(shape.faces())
    if type(face_index) is not int or not 0 <= face_index < len(faces):
        return None
    face = faces[face_index]
    matches = [index for index, body in enumerate(shape.solids())
               if any(candidate.is_same(face) for candidate in body.faces())]
    # Shared topology is ambiguous; never guess which body to modify.
    return matches[0] if len(matches) == 1 else None


def bodies_for_faces(shape, indices):
    """Resolve a set of face owners in one pass over the unchanged solid."""
    indices = tuple(indices)
    if len(indices) == 1:
        return {body_index_for_face(shape, indices[0])}
    _require_solid(shape)
    faces = list(shape.faces())
    owners = set()
    wanted = {}
    for i in indices:
        if type(i) is not int or not 0 <= i < len(faces):
            owners.add(None)
        else:
            wanted.setdefault(hash(faces[i].wrapped), []).append((faces[i], set()))
    for index, body in enumerate(shape.solids()):
        for candidate in body.faces():
            for face, matches in wanted.get(hash(candidate.wrapped), ()):
                if candidate.is_same(face):
                    matches.add(index)
    for bucket in wanted.values():
        for _, matches in bucket:
            owners.add(next(iter(matches)) if len(matches) == 1 else None)
    return owners


def apply_to_body(shape, body_index, operation):
    _require_solid(shape)
    solids = list(shape.solids())
    if type(body_index) is not int or not 0 <= body_index < len(solids):
        raise ValueError('Select a body by clicking one of its faces.')
    changed = operation(solids[body_index])
    if changed is None or not changed.solids() or not changed.is_valid:
        raise ValueError('The operation did not produce a valid body.')
    result_solids = solids[:body_index] + list(changed.solids()) + solids[body_index + 1:]
    if len(result_solids) > MAX_PATTERN_BODIES:
        raise ValueError(f'The result is limited to {MAX_PATTERN_BODIES} bodies.')
    result = cad.Part(result_solids)
    if not result.is_valid:
        raise ValueError('The resulting model is invalid.')
    return result
