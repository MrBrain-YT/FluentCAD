"""Driving and reference dimensions for named sketch geometry."""
from dataclasses import replace
import math

import numpy as np

from UI.model.constraints import (ARC_TANGENT_DIMENSIONS, PERPENDICULAR_DIMENSIONS, TANGENT_DIMENSIONS, arc_center_radius, arc_sweep_degrees,
                                  tangent_dimension_geometry,
                                  center_dimension_location, is_joint_constraint, perpendicular_dimension_geometry, slot_dimensions)
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import FeatureGraph
from UI.model.parametric_sketch import bake_released_ellipse_axes, circle_radius_name
from UI.model.document_units import LENGTH_UNITS
from UI.model.sketch_polygon_constraint import POLYGON_DIAMETERS, polygon_diameter_geometry


class DimensionReferenceOffer(ValueError):
    """A prospective driving value can instead be shown as a measurement."""

    def __init__(self, reason, measurement):
        super().__init__(reason)
        self.measurement = measurement


DIMENSION_NAMES = {
    **POLYGON_DIAMETERS,
    **dict.fromkeys(TANGENT_DIMENSIONS, 'Circle tangent distance'),
    **dict.fromkeys(ARC_TANGENT_DIMENSIONS, 'Arc tangent distance'),
    'ellipse_axis_radius': 'Ellipse semi-axis radius',
    'distance': 'Distance', 'center_distance': 'Circle / arc center distance', 'point_line_distance': 'Point to line distance',
    'parallel_line_distance': 'Parallel line distance', 'axis_diameter': 'Centerline diameter', 'horizontal_distance': 'Horizontal distance',
    'vertical_distance': 'Vertical distance', 'angle': 'Angle', 'line_angle': 'Angle',
    'radius': 'Radius', 'diameter': 'Diameter', 'radial_gap': 'Radial gap',
    'arc_radius': 'Radius', 'arc_diameter': 'Diameter',
    'arc_sweep': 'Arc sweep', 'slot_width': 'Slot width', 'slot_length': 'Slot length',
}
LINEAR = ('distance', 'horizontal_distance', 'vertical_distance')
SCALE = {'radius': 1, 'arc_radius': 1, 'diameter': 2, 'arc_diameter': 2}
RADIAL_COUNTERPART = {
    'radius': 'diameter', 'diameter': 'radius',
    'arc_radius': 'arc_diameter', 'arc_diameter': 'arc_radius',
}
RADIAL_REFERENCE_DISPLAY = 'radial_reference_display'
RADIAL_REFERENCE_DISPLAY_ARCHIVE = 600


def radial_display_kind(constraint):
    return constraint.get(RADIAL_REFERENCE_DISPLAY, constraint['kind'])


def validate_radial_reference_display(constraint):
    if RADIAL_REFERENCE_DISPLAY not in constraint:
        return
    kind = constraint['kind']
    if (constraint.get('driven') is not True or not constraint.get('parameter_name')
            or kind not in RADIAL_COUNTERPART
            or constraint[RADIAL_REFERENCE_DISPLAY] != RADIAL_COUNTERPART[kind]):
        raise ValueError('Only a named radial reference can display the opposite radius or diameter.')


def toggle_radial_reference_display(constraint):
    counterpart = RADIAL_COUNTERPART.get(constraint['kind'])
    if counterpart is None or constraint.get('driven') is not True or not constraint.get('parameter_name'):
        raise ValueError('Select a named radius or diameter reference.')
    if RADIAL_REFERENCE_DISPLAY in constraint:
        validate_radial_reference_display(constraint)
        constraint.pop(RADIAL_REFERENCE_DISPLAY)
    else:
        constraint[RADIAL_REFERENCE_DISPLAY] = counterpart


SLOT_DIMENSIONS = {'slot_width', 'slot_length'}
ANGULAR_DIMENSIONS = {'angle', 'line_angle', 'arc_sweep'}
ANGULAR_LABEL_RADIUS = 'angular_label_radius'
ANGULAR_LABEL_RAYS = 'angular_label_rays'
ANGULAR_LABEL_RADIUS_ARCHIVE = 613
ANGULAR_LABEL_ADJACENT = 'angular_label_adjacent'
ANGULAR_ADJACENT_ARCHIVE = 631


def centered_angular_label(dimension):
    return dimension.get('kind') in ANGULAR_DIMENSIONS and dimension.get('centered_angle_label') is True


def uses_relative_angular_placement(dimension):
    # Unplaced angular labels were already drawn on the bisector. On the first
    # drag preserve that style; keep manually placed older labels free.
    return (centered_angular_label(dimension) or dimension.get('kind') in ANGULAR_DIMENSIONS
            and 'placement' not in dimension and dimension.get('centered_angle_label') is not False)


def validate_angular_label_placement(dimension):
    if ANGULAR_LABEL_RADIUS in dimension:
        radius = dimension[ANGULAR_LABEL_RADIUS]
        if (not centered_angular_label(dimension) or type(radius) not in (int, float)
                or not 1.e-8 < radius <= 1.e7):
            raise ValueError('A centered angular label needs a finite positive arc radius.')
    adjacent = dimension.get(ANGULAR_LABEL_ADJACENT) is True
    if ANGULAR_LABEL_ADJACENT in dimension and (not adjacent or ANGULAR_LABEL_RAYS not in dimension):
        raise ValueError('A supplementary angle label needs two explicit adjacent rays.')
    if ANGULAR_LABEL_RAYS in dimension:
        rays = dimension[ANGULAR_LABEL_RAYS]
        if (ANGULAR_LABEL_RADIUS not in dimension or dimension.get('kind') != 'angle'
                or not isinstance(rays, list) or len(rays) != 2
                or any(type(value) is not int or value not in (-1, 1) for value in rays)
                or (adjacent and rays[0] == rays[1])
                or (not adjacent and dimension.get('angle_sector') and rays[0] != rays[1])):
            raise ValueError('Invalid fixed rays for a centered angular label.')


def _angular_label_pivot(dimension, state):
    refs = dimension['entities']
    if dimension['kind'] == 'arc_sweep':
        return arc_center_radius(*(state.points[name] for name in refs[0]))[0]
    if dimension['kind'] == 'line_angle':
        return state.points[refs[0][0]]
    return _angle_geometry(refs, state)[0]


def dimension_placement_data(dimension, state, placement):
    """Move a display-only label without changing the solved angular sector."""
    point = np.asarray(placement, dtype=float)
    if point.shape != (2,) or not np.isfinite(point).all():
        raise ValueError('Dimension placement needs two finite coordinates.')
    updated = {**dimension, 'placement': point.tolist()}
    if uses_relative_angular_placement(dimension):
        updated['centered_angle_label'] = True
        radius = float(np.linalg.norm(point - _angular_label_pivot(dimension, state)))
        # A click exactly at the pivot has no usable radius; keep the prior
        # radius or the natural annotation size instead of storing a zero arc.
        if radius > 1.e-8:
            updated[ANGULAR_LABEL_RADIUS] = radius
            if (ANGULAR_LABEL_RADIUS not in dimension and dimension.get('kind') == 'angle'
                    and not dimension.get('angle_sector') and dimension.get('placement') is not None):
                pivot, _, u, v = _angle_geometry(dimension['entities'], state)
                ray = np.asarray(dimension['placement'], dtype=float) - pivot
                if np.linalg.norm(ray) > 1.e-8:
                    updated[ANGULAR_LABEL_RAYS] = list(_sector_for_pointer(u, v, ray, allow_supplement=False))
        validate_angular_label_placement(updated)
    return updated


def dimension_from_selection(mode, selected, state, *, rim_pick=None, ellipse_pick=None, ellipse_tolerance=0.):
    if not selected:
        return None
    geometry, refs = selected[0]
    if mode in ('auto', 'ellipse_axis_radius') and geometry == 'ellipse':
        if len(selected) != 1 or ellipse_pick is None:
            return None
        center, *axes = refs
        origin = state.points[center]
        cursor = np.asarray(ellipse_pick, dtype=float)
        if cursor.shape != (2,) or not np.isfinite(cursor).all():
            return None
        distance, name, side = min(
            (np.linalg.norm(cursor - origin - sign * state.radii[name] * np.asarray(state.ellipse_axes[name])),
             name, sign) for name in axes for sign in (-1, 1))
        if distance > ellipse_tolerance:
            return None
        return {'kind': 'ellipse_axis_radius', 'entities': [[center, name]],
                'axis_side': side, 'value': float(state.radii[name])}
    if mode == 'circle_tangent_distance':
        if len(selected) != 2 or rim_pick is None:
            return None
        curved = next(((kind, refs) for kind, refs in selected if kind in ('circle', 'arc')), None)
        line = next((list(refs) for kind, refs in selected if kind == 'line'), None)
        if curved is None or line is None:
            return None
        curve_kind, refs = curved
        curve = list(refs)
        direction = _line_direction(state, line)
        normal = np.array([-direction[1], direction[0]])
        pick = np.asarray(rim_pick, dtype=float)
        if pick.shape != (2,) or not np.isfinite(pick).all():
            raise ValueError('Pick a finite point on the circle or arc.')
        center, radius = _radial_geometry('arc_radius' if curve_kind == 'arc' else 'radius', curve, state)
        offset = np.dot(pick - center, normal)
        if abs(offset) <= max(1e-7, radius * .02):
            raise ValueError('Pick the circle or arc rim on one side of the reference line direction.')
        branch = int(np.sign(offset))
        kind = f'{curve_kind}_tangent_' + ('plus' if branch > 0 else 'minus')
        _, _, _, signed = tangent_dimension_geometry(kind, [line, curve], state.points.__getitem__,
                                                            state.radii.__getitem__)
        if abs(signed) <= 1e-7:
            raise ValueError('The selected tangent already touches the reference line.')
        if signed < 0:
            line.reverse()
            kind = f'{curve_kind}_tangent_' + ('minus' if branch > 0 else 'plus')
        return {'kind': kind, 'entities': [line, curve], 'value': abs(signed)}
    if mode == 'center_distance':
        if len(selected) != 2 or any(kind not in ('arc_center', 'point') for kind, _ in selected):
            return None
        centers = [list(refs) if kind == 'arc_center' else refs[0] for kind, refs in selected]
        a, b = (center_dimension_location(ref, state.points.__getitem__) for ref in centers)
        value = float(np.linalg.norm(b - a))
        return {'kind': mode, 'entities': centers, 'value': value} if value > 1e-7 else None
    if mode == 'axis_diameter':
        if len(selected) != 2 or {kind for kind, _ in selected} != {'axis', 'point'}:
            return None
        axis = next(refs for kind, refs in selected if kind == 'axis')
        point = next(refs[0] for kind, refs in selected if kind == 'point')
        return _perpendicular_dimension(mode, state, axis, point)
    if mode == 'auto':
        if len(selected) == 2 and all(kind == 'circle' for kind, _ in selected):
            circles = [list(refs) for _, refs in selected]
            circles.sort(key=lambda refs: state.radii[refs[1]])
            inner, outer = circles
            a, b = (state.points[refs[0]] for refs in circles)
            r, radius = (state.radii[refs[1]] for refs in circles)
            if np.linalg.norm(a - b) > 1e-7 or radius - r <= 1e-7:
                return None
            # This dimension defines radial clearance, not concentricity.
            # The latter remains an independent relation if the centers differ later.
            return {'kind': 'radial_gap', 'entities': [inner, outer], 'value': float(radius - r)}
        if len(selected) == 2 and {kind for kind, _ in selected} == {'point', 'line'}:
            base = next(refs for kind, refs in selected if kind == 'line')
            subject = next(refs[0] for kind, refs in selected if kind == 'point')
            return _perpendicular_dimension('point_line_distance', state, base, subject)
        if len(selected) == 2 and all(kind == 'line' for kind, _ in selected):
            base, subject = (refs for _, refs in selected)
            if frozenset(base) == frozenset(subject):
                return None
            first, second = (_line_direction(state, line) for line in (base, subject))
            if abs(_cross(first, second)) <= 1e-7:
                return _perpendicular_dimension('parallel_line_distance', state, base, list(subject))
            mode = 'angle'
        else:
            mode = {'arc': 'radius', 'circle': 'diameter'}.get(geometry, 'distance')
    if mode in LINEAR:
        if geometry == 'point' and len(selected) == 2 and selected[1][0] == 'point':
            entities = [refs[0], selected[1][1][0]]
        elif geometry == 'line' and len(selected) == 1:
            entities = list(refs)
        else:
            return None
        if entities[0] == entities[1]:
            return None
        a, b = (state.points[name] for name in entities)
        delta = b - a
        value = float(np.linalg.norm(delta) if mode == 'distance' else delta[int(mode == 'vertical_distance')])
        if mode == 'distance' and value < 1e-7:
            return None
    elif mode in ('line_angle', 'arc_sweep'):
        required = 'line' if mode == 'line_angle' else 'arc'
        if len(selected) != 1 or geometry != required:
            return None
        entities = [list(refs)]
        value = measure_dimension({'kind': mode, 'entities': entities}, state)
        return {'kind': mode, 'entities': entities, 'value': value, 'centered_angle_label': True}
    elif mode == 'angle' and len(selected) == 2 and all(kind == 'line' for kind, _ in selected):
        if selected[0] == selected[1]:
            return None
        entities = [list(refs) for _, refs in selected]
        u, v = (_line_direction(state, line) for line in entities)
        value = math.degrees(math.atan2(_cross(u, v), np.dot(u, v)))
    elif mode in ('radius', 'diameter') and geometry in ('arc', 'circle'):
        mode = 'arc_' + mode if geometry == 'arc' else mode
        entities = [list(refs)]
        _, radius = _radial_geometry(mode, refs, state)
        value = radius * SCALE[mode]
    else:
        return None
    return {'kind': mode, 'entities': entities, 'value': value}


def _perpendicular_dimension(kind, state, base, subject):
    base = list(base)
    a, _, normal, b = perpendicular_dimension_geometry(kind, [base, subject], state.points.__getitem__)
    value = float(np.dot(b - a, normal))
    if abs(value) <= 1e-7:
        return None  # Coincidence belongs to its own sketch constraint.
    if value < 0:
        base.reverse()
    return {'kind': kind, 'entities': [base, subject],
            'value': abs(value) * (2 if kind == 'axis_diameter' else 1)}


def _cross(u, v):
    return u[0] * v[1] - u[1] * v[0]


def _line_direction(state, refs):
    direction = state.points[refs[1]] - state.points[refs[0]]
    length = np.linalg.norm(direction)
    if length < 1e-9:
        raise ValueError('Select a nonzero line segment.')
    return direction / length


def _radial_geometry(kind, refs, state):
    if kind.startswith('arc_'):
        return arc_center_radius(*(state.points[name] for name in refs))
    return state.points[refs[0]], state.radii[refs[1]]


def measure_dimension(dimension, state):
    kind, refs = dimension['kind'], dimension['entities']
    if kind in POLYGON_DIAMETERS:
        return polygon_diameter_geometry(kind, [state.points[name] for name in refs[0]])[2]
    if kind == 'radial_gap':
        return abs(float(state.radii[refs[1][1]] - state.radii[refs[0][1]]))
    if kind == 'ellipse_axis_radius':
        return float(state.radii[refs[0][1]])
    if kind in TANGENT_DIMENSIONS:
        _, _, _, signed = tangent_dimension_geometry(
            kind, refs, state.points.__getitem__, state.radii.__getitem__)
        return abs(signed)
    if kind == 'center_distance':
        a, b = (center_dimension_location(ref, state.points.__getitem__) for ref in refs)
        return float(np.linalg.norm(b - a))
    if kind in LINEAR:
        start, end = (state.points[name] for name in refs)
        delta = end - start
        return float(np.linalg.norm(delta) if kind == 'distance' else delta[int(kind == 'vertical_distance')])
    if kind in PERPENDICULAR_DIMENSIONS:
        a, _, normal, b = perpendicular_dimension_geometry(kind, refs, state.points.__getitem__)
        value = float(np.dot(b - a, normal))
        return 2 * abs(value) if kind == 'axis_diameter' else value
    if kind in SCALE:
        _, radius = _radial_geometry(kind, refs[0], state)
        return radius * SCALE[kind]
    if kind in SLOT_DIMENSIONS:
        *_, radius, length = slot_dimensions([state.points[name] for name in refs])
        return 2 * radius + (length if kind == 'slot_length' else 0)
    if kind == 'arc_sweep':
        return arc_sweep_degrees([state.points[name] for name in refs[0]])
    if kind == 'line_angle':
        (line,) = refs
        u, v = (1., 0.), _line_direction(state, line)
    else:
        u, v = (_line_direction(state, line) for line in refs)
    return math.degrees(math.atan2(_cross(u, v), np.dot(u, v)))


def _angle_geometry(refs, state):
    first, second = refs
    a, b = state.points[first[0]], state.points[second[0]]
    u, v = _line_direction(state, first), _line_direction(state, second)
    cross = _cross(u, v)
    pivot = a + (_cross(b - a, v) / cross) * u if abs(cross) > 1e-7 else (a + b) / 2
    size = min(np.linalg.norm(state.points[first[1]] - a), np.linalg.norm(state.points[second[1]] - b))
    return pivot, size, u, v


def _sector_for_pointer(u, v, ray, *, allow_supplement=True):
    """Choose one ray from each line; the smaller arc spans the cursor's sector."""
    pointer = math.atan2(ray[1], ray[0])
    candidates = []
    for i, j in ((1, 1), (-1, -1), (1, -1), (-1, 1)):
        if not allow_supplement and i != j and abs(np.dot(u, v)) > 1e-8:
            continue
        a, b = i * u, j * v
        start = math.atan2(a[1], a[0])
        turn = math.atan2(_cross(a, b), np.dot(a, b))
        separation = ((1 if turn >= 0 else -1) * (pointer - start)) % math.tau
        if separation <= abs(turn) + 1e-9:
            return i, j
        candidates.append((max(np.dot(a, ray), np.dot(b, ray)), i, j))
    return max(candidates, key=lambda candidate: candidate[0])[1:]


def point_pair_dimension_for_placement(dimension, state, placement):
    """Select a sketch-axis projection when the label clears the point pair.

    The two extension lines define a strip for each projection. Inside both
    strips the dimension remains aligned; in the corners the more clearly
    separated side wins, with a neutral diagonal zone. No state is carried
    between samples, so clicking and hovering resolve the same dimension.
    """
    if dimension['kind'] != 'distance':
        return dimension
    a, b = (np.asarray(state.points[name], dtype=float) for name in dimension['entities'])
    cursor = np.asarray(placement, dtype=float)
    if cursor.shape != (2,) or not np.isfinite(cursor).all():
        raise ValueError('Dimension placement must contain two finite coordinates.')
    delta = b - a
    span = np.abs(delta)
    low, high = np.minimum(a, b), np.maximum(a, b)
    outside = np.maximum(0., np.maximum(low - cursor, cursor - high))
    tolerance = max(1e-7, float(max(span)) * 1e-8)
    if outside[1] > max(tolerance, 1.15 * outside[0]) and span[0] > tolerance:
        axis = 0
    elif outside[0] > max(tolerance, 1.15 * outside[1]) and span[1] > tolerance:
        axis = 1
    else:
        return dimension
    # Store a positive default without changing the existing solver's signed
    # axis convention or the behavior of explicitly authored dimensions.
    entities = list(dimension['entities'])
    if delta[axis] < 0:
        entities.reverse()
    return {**dimension, 'kind': LINEAR[axis + 1], 'entities': entities, 'value': float(span[axis])}


def place_dimension(dimension, state, placement):
    """Encode the selected sector in the ordered line references, not the solver."""
    if dimension['kind'] != 'angle':
        if dimension['kind'] in ANGULAR_DIMENSIONS:
            dimension = {**dimension, 'centered_angle_label': True}
        return dimension_placement_data(dimension, state, placement)
    point = np.asarray(placement, dtype=float)
    if point.shape != (2,) or not np.isfinite(point).all():
        raise ValueError('Dimension placement needs two finite coordinates.')
    placed = {**dimension, 'placement': point.tolist()}
    first, second = dimension['entities']
    pivot, _, u, v = _angle_geometry((first, second), state)
    ray = np.asarray(placement) - pivot
    if np.linalg.norm(ray) <= 1e-9 or abs(_cross(u, v)) <= 1e-8:
        return placed
    i, j = _sector_for_pointer(u, v, ray)
    first, second = list(first[::i]), list(second[::j])
    value = math.degrees(math.atan2(i * j * _cross(u, v), i * j * np.dot(u, v)))
    # Preserve selection order so edits still prefer rotating the second line.
    placed.update(entities=[first, second], value=value, angle_sector=True, centered_angle_label=True)
    placed.pop(ANGULAR_LABEL_RAYS, None)
    return dimension_placement_data(placed, state, placement)


def _visual_angle_rays(constraint, pivot, u, v, anchor):
    if centered_angular_label(constraint) and ANGULAR_LABEL_RADIUS in constraint:
        validate_angular_label_placement(constraint)
        return constraint.get(ANGULAR_LABEL_RAYS, (1, 1))
    if anchor is not None and not constraint.get('angle_sector'):
        return _sector_for_pointer(u, v, anchor - pivot, allow_supplement=False)
    return 1, 1


def opposite_angular_label(constraint, state):
    """Reverse both displayed rays, not either signed solver reference."""
    return _angular_sector_label(constraint, state, opposite=True)


def toggle_adjacent_angular_label(constraint, state):
    """Show the supplementary direction by reversing one display ray only."""
    return _angular_sector_label(constraint, state, opposite=False)


def _angular_sector_label(constraint, state, *, opposite):
    if constraint.get('kind') != 'angle':
        raise ValueError('Choose an angle dimension between two lines.')
    pivot, size, u, v = _angle_geometry(constraint['entities'], state)
    if abs(_cross(u, v)) <= 1.e-7:
        raise ValueError('Parallel lines have no distinct opposite angle sector.')
    anchor = constraint.get('placement')
    anchor = None if anchor is None else np.asarray(anchor, dtype=float)
    i, j = _visual_angle_rays(constraint, pivot, u, v, anchor)
    radius = constraint.get(ANGULAR_LABEL_RADIUS)
    if radius is None:
        radius = float(size * .65 if anchor is None else np.linalg.norm(anchor - pivot))
        if radius < 1.e-9:
            radius = float(size * .65)
    i, j = (-i, -j) if opposite else (i, -j)
    first, second = i * u, j * v
    direction = first + second
    center = pivot + radius * direction / np.linalg.norm(direction)
    result = {**constraint, 'placement': center.tolist(), 'centered_angle_label': True,
              ANGULAR_LABEL_RADIUS: radius, ANGULAR_LABEL_RAYS: [i, j]}
    if not opposite:
        if i != j:
            result[ANGULAR_LABEL_ADJACENT] = True
        else:
            result.pop(ANGULAR_LABEL_ADJACENT, None)
    validate_angular_label_placement(result)
    return result


def supplementary_angle(value):
    return 180. - abs(value)


def _supplementary_branch_formula(text, signed_value):
    expression = f'180 - ({text})'
    return expression if signed_value > 0. else f'-({expression})'


def supplementary_editor_text(original, variables, signed_value):
    """Show the user expression in the displayed basis without changing saved CAD data."""
    numeric = f'{supplementary_angle(signed_value):.10g}'
    if not isinstance(original, str):
        return numeric
    original = original.strip()
    try:
        float(original)
    except ValueError:
        pass
    else:
        return numeric
    prefix, suffix = ('180 - (', ')') if signed_value > 0. else ('-(180 - (', '))')
    if original.startswith(prefix) and original.endswith(suffix):
        inner = original[len(prefix):-len(suffix)]
        proposals = (inner,) if _supplementary_branch_formula(inner, signed_value) == original else ()
    else:
        proposals = ()
    fallback = f'180 - ({original})' if signed_value > 0. else f'180 + ({original})'
    for expression in (*proposals, fallback):
        if not expression or len(expression) > 256:
            continue
        try:
            value = evaluate_expression(expression, variables)
        except (ValueError, TypeError):
            continue
        if abs(value - supplementary_angle(signed_value)) <= 2.e-7:
            return expression
    return numeric


def supplementary_angle_input(text, variables, original, *, signed_value, initial):
    """Edit the shown angle while retaining the solver's signed branch."""
    text = text.strip()
    value = evaluate_expression(text, variables)
    if not 1.e-7 < value < 180. - 1.e-7:
        raise ValueError('Enter a supplementary angle strictly between 0° and 180°.')
    if not 1.e-7 < abs(signed_value) < 180. - 1.e-7:
        raise ValueError('Parallel lines do not define an editable supplementary angle.')
    if text == initial:
        return str(original)
    sign = 1 if signed_value > 0 else -1
    try:
        float(text)
    except ValueError:
        return _supplementary_branch_formula(text, signed_value)
    return str(sign * supplementary_angle(value))


def _angular_placement(origin, start, turn, radius, anchor, *, lines=(), centered=False):
    def direction(angle):
        return np.array([math.cos(angle), math.sin(angle)])

    label_angle = start + turn / 2
    if not centered and anchor is not None and np.linalg.norm(anchor - origin) > 1e-9:
        ray = anchor - origin
        pointer = math.atan2(ray[1], ray[0])
        sign = 1 if turn >= 0 else -1
        if (sign * (pointer - start)) % math.tau <= abs(turn) + 1e-9:
            label_angle = pointer
        else:
            label_angle = max((start, start + turn), key=lambda end: np.dot(direction(end), ray))
    angles = start + np.linspace(0, turn, 33)
    arc = origin + radius * np.column_stack((np.cos(angles), np.sin(angles)))
    point = origin + radius * direction(label_angle)
    if anchor is None or centered:
        anchor = point

    def extension(endpoint, segment):
        # The selected edge already marks the ray inside the actual segment.
        a, b = segment
        d = b - a
        nearest = a + d * np.clip(np.dot(endpoint - a, d) / np.dot(d, d), 0., 1.)
        return (nearest, endpoint)

    guides = [extension(arc[index], segment) for index, segment in zip((0, -1), lines)]
    if not guides:
        guides = [(origin, arc[0]), (origin, arc[-1])]
    return anchor, [guides[0], arc, guides[1], (point, anchor)]


def dimension_annotation(constraint, state, variables, unit='mm', *, precision=None):
    """Return label anchor, leader polylines and display value in sketch coordinates."""
    kind, refs = constraint['kind'], constraint['entities']
    placement = constraint.get('placement')
    anchor = np.asarray(placement, dtype=float) if placement is not None else None
    if anchor is not None and (anchor.shape != (2,) or not np.isfinite(anchor).all()):
        raise ValueError('Dimension placement must contain two finite coordinates.')
    if (kind in LINEAR or kind in SLOT_DIMENSIONS or kind in PERPENDICULAR_DIMENSIONS
            or kind in TANGENT_DIMENSIONS or kind in POLYGON_DIAMETERS or kind == 'center_distance'):
        if kind in POLYGON_DIAMETERS:
            center, ray, diameter = polygon_diameter_geometry(kind, [state.points[name] for name in refs[0]])
            if diameter <= 1.e-9:
                raise ValueError('Polygon diameter is undefined for collapsed vertices.')
            a, b, direction = center - ray, center + ray, 2 * ray / diameter
        elif kind in PERPENDICULAR_DIMENSIONS:
            origin, tangent, direction, b = perpendicular_dimension_geometry(
                kind, refs, state.points.__getitem__)
            a = b - direction * np.dot(b - origin, direction)
            if kind == 'axis_diameter':
                center = a
                a = 2 * center - b
                extension_end = b
            elif anchor is not None:
                # Extensions start on actual finite geometry when possible.
                def nearest_on_line(line):
                    start, end = (state.points[name] for name in line)
                    delta = end - start
                    squared = np.dot(delta, delta)
                    return start if squared <= 1e-20 else start + delta * np.clip(
                        np.dot(anchor - start, delta) / squared, 0., 1.)
                a = nearest_on_line(refs[0])
                # Keep the second dimension tip on the measured normal
                # coordinate; the extension can start on the actual edge.
                if kind == 'parallel_line_distance':
                    extension_end = nearest_on_line(refs[1])
                else:
                    extension_end = b
                measurement = np.dot(b - origin, direction)
                b = a + measurement * direction
            else:
                extension_end = b
        elif kind in SLOT_DIMENSIONS:
            a, b, direction, normal, radius, _ = slot_dimensions([state.points[name] for name in refs])
            if kind == 'slot_length':
                a, b = a - direction * radius, b + direction * radius
            else:
                center = (a + b) / 2
                a, b, direction = center - normal * radius, center + normal * radius, normal
        elif kind in TANGENT_DIMENSIONS:
            a, b, direction, _ = tangent_dimension_geometry(
                kind, refs, state.points.__getitem__, state.radii.__getitem__)
        elif kind == 'center_distance':
            a, b = (center_dimension_location(ref, state.points.__getitem__) for ref in refs)
            delta = b - a
            length = np.linalg.norm(delta)
            direction = delta / length if length > 1e-9 else np.array([1., 0.])
        else:
            a, b = (state.points[name] for name in refs)
            direction = _line_direction(state, refs) if kind == 'distance' else (
                np.array([1., 0.]) if kind == 'horizontal_distance' else np.array([0., 1.]))
        perpendicular = np.array([-direction[1], direction[0]])
        mid = (a + b) / 2
        if anchor is None:
            anchor = mid + perpendicular * max(.5, np.linalg.norm(b - a) * .25)
        p, q = (point + perpendicular * np.dot(anchor - point, perpendicular) for point in (a, b))
        # Extend the dimension bar, not the measured geometry, when the
        # label is placed beyond either extension line.
        length = np.dot(q - p, direction)
        along = np.dot(anchor - p, direction)
        if length < 0:
            along, length, direction = -along, -length, -direction
        paths = [(a, p), (p + min(0., along) * direction, p, q,
                          q + max(0., along - length) * direction),
                 (extension_end if kind in PERPENDICULAR_DIMENSIONS else b, q)]
        if kind == 'axis_diameter':
            paths.append((center, (p + q) / 2))
        if kind in POLYGON_DIAMETERS:
            paths.append((center, (p + q) / 2))
        prefix, suffix = ('⌀' if kind == 'axis_diameter' or kind in POLYGON_DIAMETERS else ''), ''
    elif kind == 'radial_gap':
        (a, r), (b, radius) = (_radial_geometry('radius', circle, state) for circle in refs)
        center = (a + b) / 2
        if anchor is None:
            anchor = center + (r + radius) / 2 * np.array([.8, .6])
        radial = anchor - center
        length = np.linalg.norm(radial)
        direction = radial / length if length > 1e-9 else np.array([1., 0.])
        p, q = a + r * direction, b + radius * direction
        # Tips remain on their own circles even if the centers are moved
        # separately. Relocating the label does not affect the radial clearance.
        axis = q - p
        span = np.linalg.norm(axis)
        along = np.dot(anchor - p, axis) / span if span > 1e-9 else 0.
        ray = axis / span if span > 1e-9 else direction
        paths = [(p, p), (p + min(0., along) * ray, p, q,
                          q + max(0., along - span) * ray), (q, q), (p + along * ray, anchor)]
        prefix, suffix = '', ''
    elif kind == 'ellipse_axis_radius':
        center_name, radius_name = refs[0]
        center = state.points[center_name]
        radius = state.radii[radius_name]
        direction = constraint.get('axis_side', 1) * np.asarray(state.ellipse_axes[radius_name])
        tip = center + radius * direction
        if anchor is None:
            anchor = tip + radius * (.3 * direction + .2 * np.array([-direction[1], direction[0]]))
        paths = [(center, tip, anchor)]
        prefix, suffix = 'R', ''
    elif kind in SCALE:
        center, radius = _radial_geometry(kind, refs[0], state)
        if anchor is None:
            anchor = center + radius * np.array([1.35, .75])
        delta = anchor - center
        length = np.linalg.norm(delta)
        direction = delta / length if length > 1e-9 else np.array([1., 0.])
        presentation = radial_display_kind(constraint)
        start = center - radius * direction if SCALE[presentation] == 2 else center
        paths = [(start, center + radius * direction, anchor)]
        prefix, suffix = ('⌀' if SCALE[presentation] == 2 else 'R'), ''
    else:
        if kind == 'arc_sweep':
            start_point, end_point, through = (state.points[name] for name in refs[0])
            pivot, size = arc_center_radius(start_point, end_point, through)
            u, v = (start_point - pivot) / size, (end_point - pivot) / size
        elif kind == 'line_angle':
            first, = refs
            pivot = state.points[first[0]]
            size = np.linalg.norm(state.points[first[1]] - pivot)
            u, v = np.array([1., 0.]), _line_direction(state, first)
        else:
            pivot, size, u, v = _angle_geometry(refs, state)
            i, j = _visual_angle_rays(constraint, pivot, u, v, anchor)
            u, v = i * u, j * v
        cross = _cross(u, v)
        turn = math.radians(measure_dimension(constraint, state)) if kind == 'arc_sweep' else math.atan2(cross, np.dot(u, v))
        start = math.atan2(u[1], u[0])
        centered = centered_angular_label(constraint)
        if centered and ANGULAR_LABEL_RADIUS in constraint:
            validate_angular_label_placement(constraint)
            radius = constraint[ANGULAR_LABEL_RADIUS]
        else:
            radius = np.linalg.norm(anchor - pivot) if anchor is not None else size * .65
        if radius < 1e-9:
            radius, anchor = size * .65, None
        lines = [tuple(state.points[name] for name in line) for line in refs] if kind == 'angle' else ()
        # The pointer chooses the sector and radius. New angular dimensions
        # place their text at the arc center rather than at its pointer ray.
        # Older dimensions with manual placements retain their saved labels.
        anchor, paths = _angular_placement(pivot, start, turn, radius, anchor, lines=lines, centered=centered)
        if kind == 'arc_sweep':
            # Connect the dimension to the actual endpoints of the finite arc,
            # whether the user positions the readout inside or outside it.
            paths[0] = start_point, paths[1][0]
            paths[2] = end_point, paths[1][-1]

        prefix, suffix = '', '°'
    driven = constraint.get('driven', False)
    value = measure_dimension(constraint, state) if driven else constraint['value']
    if isinstance(value, str):
        value = evaluate_expression(value, variables)
    if kind not in ANGULAR_DIMENSIONS:
        value /= LENGTH_UNITS[unit]
        if unit != 'mm':
            suffix = f' {unit}'
    def number_label(number):
        if precision is None:
            return f'{number:.7g}'
        places = precision[int(kind in ANGULAR_DIMENSIONS)]
        formatted = f'{0. if abs(number) < .5 * 10 ** -places else number:.{places}f}'
        return formatted.rstrip('0').rstrip('.') if places else formatted

    named = constraint.get('parameter_name')
    if constraint.get(ANGULAR_LABEL_ADJACENT):
        shown = number_label(supplementary_angle(value))
        label = f'{shown}°'
        if driven:
            # The external name still exports the authored signed solver angle.
            label = f'({label} · {named} = {number_label(value)}°)' if named else f'({label})'
        return anchor, paths, label
    if RADIAL_REFERENCE_DISPLAY in constraint:
        validate_radial_reference_display(constraint)
        shown = SCALE[radial_display_kind(constraint)] / SCALE[kind] * value
        exported_prefix = '⌀' if SCALE[kind] == 2 else 'R'
        label = f'({prefix}{number_label(shown)}{suffix} · {named} = {exported_prefix}{number_label(value)}{suffix})'
    else:
        label = f'{prefix}{number_label(value)}{suffix}'
        if driven:
            label = f'({named} = {label})' if named else f'({label})'
    return anchor, paths, label


def convert_radial_dimension(graph, feature_id, index):
    """Swap R/Ø without changing the solved curve or an expression's meaning."""
    feature = next(item for item in graph.features if item.id == feature_id)
    constraints = feature.parameters.get('constraints', [])
    if not 0 <= index < len(constraints):
        raise ValueError('Select a radial dimension.')
    original = constraints[index]
    kind = RADIAL_COUNTERPART.get(original['kind'])
    if kind is None:
        raise ValueError('Select a radius or diameter dimension.')
    if original.get('parameter_name'):
        # A named reference may drive a later feature. Do not silently double
        # or halve the geometric value that feature consumes.
        raise ValueError('Clear the reference parameter name before switching Radius or Diameter.')
    if original.get('driven') is True:
        # An unnamed reference contributes no equation and exports no scalar.
        # Keep the legacy serialized counterpart and refresh its stored measure
        # from solved geometry, not from the old reference's possibly stale value.
        state = graph.results[feature_id].constraint_status
        value = measure_dimension({**original, 'kind': kind}, state)
        return graph._with_dimension_presentation(feature_id, index, lambda entry: entry.update(kind=kind, value=value))
    value = original['value']
    factor = SCALE[kind] / SCALE[original['kind']]
    if isinstance(value, str):
        expression = f'({value}) * 2' if factor == 2 else f'({value}) / 2'
    else:
        expression = str(float(value) * factor)
    return update_sketch_dimension(graph, feature_id, {**original, 'kind': kind},
                                   expression, index)


def radial_switch_preserves_scene(graph, candidate, feature_id, index):
    """Certify that a conversion only needs to refresh the selected annotation."""
    before, after = graph.results[feature_id], candidate.results[feature_id]
    if before is after:  # Display-only change; the solved sketch is shared.
        return True
    original = graph.feature_step(feature_id).parameters
    replacement = candidate.feature_step(feature_id).parameters
    # Keep a full refresh for sketches with generated/linked geometry or any
    # solver retargeting that rewrites the authored geometry (e.g. joint seeds).
    if set(original) - {'points', 'entities', 'constraints'} or original.keys() != replacement.keys():
        return False
    if any(entity['type'] not in ('point', 'line', 'circle', 'arc') for entity in original['entities']):
        return False
    if any(original[key] != replacement[key] for key in original if key != 'constraints'):
        return False
    old_constraints, new_constraints = original['constraints'], replacement['constraints']
    if (len(old_constraints) != len(new_constraints)
            or any(a != b for i, (a, b) in enumerate(zip(old_constraints, new_constraints)) if i != index)):
        return False
    old_entry, new_entry = old_constraints[index], new_constraints[index]
    if (RADIAL_COUNTERPART.get(old_entry['kind']) != new_entry['kind']
            or {k: v for k, v in old_entry.items() if k not in ('kind', 'value')}
            != {k: v for k, v in new_entry.items() if k not in ('kind', 'value')}):
        return False
    if graph.values_for(feature_id) != candidate.values_for(feature_id):
        return False
    if any(tuple(getattr(before.plane, axis)) != tuple(getattr(after.plane, axis))
           for axis in ('origin', 'x_dir', 'y_dir', 'z_dir')):
        return False
    old, new = before.constraint_status, after.constraint_status
    if old is None or new is None:
        return False
    if any(getattr(old, name) != getattr(new, name) for name in
           ('radii', 'degrees_of_freedom', 'status', 'redundant', 'movable_points', 'movable_radii')):
        return False
    # Deliberately exact: a small but real change in solved geometry must
    # update curve pickers, point actors and all dependent dimension labels.
    return old.points.keys() == new.points.keys() and all(
        np.array_equal(old.points[key], new.points[key]) for key in old.points
    )


def update_sketch_dimension(graph, feature_id, dimension, text, index=None, *, driven=None, parameter_name=None):
    """Return a rebuilt candidate, leaving the current sketch and solid untouched."""
    kind = dimension['kind']
    driven = dimension.get('driven', False) if driven is None else driven
    state = graph.results[feature_id].constraint_status
    if driven:
        stored = measure_dimension(dimension, state)
    else:
        text = text.strip()
        value = evaluate_expression(text, graph.values_for(feature_id))
        if (kind in POLYGON_DIAMETERS or kind in SCALE or kind in SLOT_DIMENSIONS or kind in PERPENDICULAR_DIMENSIONS or kind in TANGENT_DIMENSIONS
                or kind in ('distance', 'radial_gap', 'center_distance', 'ellipse_axis_radius')) and value <= 1e-7:
            raise ValueError('Enter a positive dimension.')
        if kind == 'ellipse_axis_radius' and value <= 1e-6:
            raise ValueError('Enter a positive ellipse semi-axis.')
        if kind == 'angle' and not -180 <= value <= 180:
            raise ValueError('Enter an angle between −180° and 180°.')
        if kind == 'arc_sweep' and not 0 < abs(value) < 360:
            raise ValueError('Enter a non-zero sweep smaller than 360°.')
        try:
            stored = float(text)
        except ValueError:
            stored = text
    features = graph.features
    feature = next(item for item in features if item.id == feature_id)
    constraints = feature.parameters.setdefault('constraints', [])
    entry = {**dimension, 'value': stored}
    entry.pop('driven', None)
    if driven:
        entry['driven'] = True
        previous_name = entry.pop('parameter_name', '')
        name = previous_name if parameter_name is None else parameter_name.strip()
        if name:
            entry['parameter_name'] = name
    releasing = driven and index is not None and not constraints[index].get('driven', False)
    changing_joint = (not driven and (index is None or entry != constraints[index])
                      and any(is_joint_constraint(item['kind']) for item in constraints))
    if kind == 'ellipse_axis_radius' and not driven and (index is None or constraints[index].get('driven')):
        # Replace the authored ellipse-size expression only on the axis the
        # user explicitly made driving; retain the exact size as a safe seed.
        bake_released_ellipse_axes(feature.parameters, state, [{**entry, 'driven': False}])
    if releasing:
        bake_released_ellipse_axes(feature.parameters, state, [constraints[index]])
    if releasing or changing_joint:
        # Seed the solved pose before dropping a driving condition or editing a joint.
        for name, point in state.points.items():
            previous = feature.parameters['points'][name]
            feature.parameters['points'][name] = [
                literal if isinstance(literal, str) else float(position) for literal, position in zip(previous, point)
            ]
        for entity_index, entity in enumerate(feature.parameters['entities']):
            if entity['type'] == 'circle' and not isinstance(entity['radius'], str):
                entity['radius'] = state.radii[circle_radius_name(entity_index)]
    if not driven:
        entry.pop('parameter_name', None)
    if not entry.get('parameter_name'):
        entry.pop(RADIAL_REFERENCE_DISPLAY, None)
    if index is None:
        constraints.append(entry)
    else:
        constraints[index] = entry
    return FeatureGraph((replace(item, parameters=feature.parameters) if item.id == feature_id else item
                         for item in features), graph.parameters, previous=graph)
