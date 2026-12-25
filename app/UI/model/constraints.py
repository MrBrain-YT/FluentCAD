"""Numerical constraint engine for independent 2-D sketch geometry.

This module does not mutate UI objects; callers must explicitly apply a successful result.
"""
from dataclasses import dataclass, field
import math
import numpy as np
from scipy.optimize import least_squares
from scipy.interpolate import CubicSpline
from UI.model.expressions import evaluate_expression
from UI.model.sketch_polygon_constraint import (
    POLYGON_DIAMETERS, polygon_diameter_geometry, validate_polygon_diameter_links,
)


AXIAL_DIMENSIONS = {'horizontal_distance': 0, 'vertical_distance': 1}
PERPENDICULAR_DIMENSIONS = {'point_line_distance', 'parallel_line_distance', 'axis_diameter'}
ARC_TANGENT_DIMENSIONS = {'arc_tangent_minus': -1, 'arc_tangent_plus': 1}
TANGENT_DIMENSIONS = {'circle_tangent_minus': -1, 'circle_tangent_plus': 1, **ARC_TANGENT_DIMENSIONS}
DRIVING_DIMENSIONS = {*POLYGON_DIAMETERS, *AXIAL_DIMENSIONS, *PERPENDICULAR_DIMENSIONS, *TANGENT_DIMENSIONS, 'distance', 'angle', 'line_angle', 'radius', 'diameter',
                      'arc_radius', 'arc_diameter', 'arc_sweep', 'slot_width', 'slot_length', 'radial_gap', 'center_distance', 'ellipse_axis_radius'}


def is_joint_constraint(kind):
    return kind in ('coincident', 'arc_center_point') or kind.startswith('tangent_')


class SketchConstraintConflict(ValueError):
    """The candidate's geometric constraints could not be satisfied."""


@dataclass(frozen=True)
class Constraint:
    kind: str
    entities: tuple
    value: object = None
    driven: bool = False


@dataclass(frozen=True)
class SolveResult:
    points: dict
    radii: dict
    degrees_of_freedom: int
    status: str
    residual: float
    redundant: bool
    movable_points: frozenset = frozenset()
    conflicts: tuple = ()
    movable_radii: frozenset = frozenset()
    ellipse_axes: dict = field(default_factory=dict)

    point_directions: dict = field(default_factory=dict)


def _local_point_directions(indices, row_space):
    """Project two local coordinate directions into the solver nullspace."""
    result = {}
    for name,i in indices.items():
        local = row_space[:,i:i+2]
        projected = np.eye(2) - local.T @ local
        values, axes = np.linalg.eigh(projected)
        free = np.flatnonzero(values > 1.e-6)
        if len(free) == 2:
            result[name] = ((1.,0.),(0.,1.))
        elif len(free) == 1:
            vector = axes[:,free[0]]
            pivot = int(np.argmax(np.abs(vector)))
            if vector[pivot] < 0:
                vector = -vector
            result[name] = ((float(vector[0]),float(vector[1])),)
    return result


def arc_center_radius(start, end, middle):
    """Circumcenter of a three-point arc; reject collinear or coincident points."""
    a, b, m = (np.asarray(v, dtype=float) for v in (start, end, middle))
    u, v = b - a, m - a
    determinant = u[0] * v[1] - u[1] * v[0]
    scale = max(np.linalg.norm(u), np.linalg.norm(v), 1e-12)
    if abs(determinant) < 1e-12 * scale * scale:
        raise ValueError('Arc points must be distinct and non-collinear.')
    rhs_u, rhs_v = np.dot(u, u) / 2, np.dot(v, v) / 2
    center = a + np.array([(rhs_u * v[1] - rhs_v * u[1]) / determinant,
                           (u[0] * rhs_v - v[0] * rhs_u) / determinant])
    return center, float(np.linalg.norm(center - a))


def center_dimension_location(ref, point):
    """Named sketch point or exact circumcenter of a native circular arc."""
    if isinstance(ref, str):
        return point(ref)
    a, b, m = (point(name) for name in ref)
    u, v = b - a, m - a
    scale = max(np.linalg.norm(u), np.linalg.norm(v), 1e-12)
    if abs(u[0] * v[1] - u[1] * v[0]) <= 1e-7 * scale**2:
        raise ValueError('This arc is too shallow to dimension its center reliably.')
    return arc_center_radius(a, b, m)[0]


def arc_sweep_degrees(points):
    center, _ = arc_center_radius(*points)
    start, end, through = (math.degrees(math.atan2(y, x)) for x, y in (point - center for point in points))
    sweep = (end - start) % 360
    return sweep if (through - start) % 360 <= sweep else sweep - 360


def slot_dimensions(points):
    start, end, width_point = map(np.asarray, points)
    length = float(np.linalg.norm(end - start))
    if length <= 1e-10:
        raise ValueError('The slot needs two distinct centers.')
    direction = (end - start) / length
    normal = np.array([-direction[1], direction[0]])
    radius = abs(float(np.dot(normal, width_point - start)))
    return start, end, direction, normal, radius, length


def perpendicular_dimension_geometry(kind, entities, point):
    """Return reference origin, tangent, signed normal, and measured endpoint.

    For a line pair the second segment's midpoint is the measurement station.
    It continues to define a location if later edits rotate an unconstrained
    member; the distance dimension never adds an orientation equation.
    """
    base, subject = entities
    a, b = map(point, base)
    delta = b - a
    length = np.linalg.norm(delta)
    if length <= 1e-10:
        raise ValueError('A perpendicular dimension requires a nonzero reference line.')
    tangent = delta / length
    normal = np.array([-tangent[1], tangent[0]])
    end = (point(subject[0]) + point(subject[1])) / 2 if kind == 'parallel_line_distance' else point(subject)
    return a, tangent, normal, end


def arc_span_penalty(contact, start, end, through):
    chord = (end - start) / np.linalg.norm(end - start)
    side = math.copysign(1., chord[0] * (through - start)[1] - chord[1] * (through - start)[0])
    offset = chord[0] * (contact - start)[1] - chord[1] * (contact - start)[0]
    return max(0., -side * offset)


def tangent_dimension_geometry(kind, entities, point, radius, *, require_span=True):
    """Exact contact on the saved tangent branch and its foot on the reference line."""
    base, curve_ref = entities
    a, b = map(point, base)
    delta = b - a
    length = np.linalg.norm(delta)
    if length <= 1e-10:
        raise ValueError('The tangent distance needs a nonzero reference line.')
    direction = delta / length
    normal = np.array([-direction[1], direction[0]])
    if kind in ARC_TANGENT_DIMENSIONS:
        points = tuple(map(point, curve_ref))
        center, size = arc_center_radius(*points)
    else:
        center, size = point(curve_ref[0]), radius(curve_ref[1])
    contact = center + TANGENT_DIMENSIONS[kind] * size * normal
    if kind in ARC_TANGENT_DIMENSIONS and require_span and arc_span_penalty(contact, *points) > 1e-7:
        raise ValueError('The selected tangent does not touch the visible arc span.')
    distance = float(np.dot(contact - a, normal))
    return contact - distance * normal, contact, normal, distance


def _radial_gap_seed(start, indices, constraints, target):
    """Prefer changing the outer radius; keep both centers and fixed sizes."""
    candidate = start.copy()
    protected = {constraint.entities[0][1] for constraint in constraints if constraint.kind in ('radius', 'diameter')}
    protected.update(name for constraint in constraints if constraint.kind == 'fixed_curve'
                     for name in constraint.entities[0] if name in indices)
    for c in constraints:
        if c.kind != 'radial_gap':
            continue
        inner, outer = (circle[1] for circle in c.entities)
        gap = target(c)
        if outer not in protected:
            candidate[indices[outer]] = candidate[indices[inner]] + gap
        elif inner not in protected and candidate[indices[outer]] - gap > 1e-9:
            candidate[indices[inner]] = candidate[indices[outer]] - gap
    return candidate


def _dimension_seed(initial, point_indices, constraints, target, *, axial_anchor=None,
                    held_points=(), radius_indices=None):
    """Suggest a size change that keeps the geometry's position and orientation."""
    values = initial.copy()
    fixed = ({constraint.entities[0] for constraint in constraints if constraint.kind in ('fixed', 'coincident_origin')}
             | {ref for constraint in constraints if constraint.kind == 'fixed_curve'
                for ref in constraint.entities[0] if ref in point_indices}
             | set(held_points))
    oriented = {frozenset(constraint.entities[0]) for constraint in constraints
                if constraint.kind in ('horizontal', 'vertical')}

    def point(name):
        index = point_indices[name]
        return values[index:index + 2]

    for constraint in constraints:
        kind, entities = constraint.kind, constraint.entities
        if kind in POLYGON_DIAMETERS:
            refs, = entities
            held = fixed.intersection(refs)
            if len(held) > 1:
                continue
            locations = [point(name) for name in refs]
            center, _, diameter = polygon_diameter_geometry(kind, locations)
            value = target(constraint)
            if diameter <= 1.e-12 or value <= 0.:
                continue
            pivot = point(next(iter(held))).copy() if held else center
            for name in refs:
                if name not in held:
                    location = point(name)
                    location[:] = pivot + (location - pivot) * (value / diameter)
        elif kind == 'distance' or kind in AXIAL_DIMENSIONS:
            first, second = entities
            a, b = point(first), point(second)
            if first in fixed and second in fixed:
                continue
            axis = AXIAL_DIMENSIONS.get(kind)
            delta, value = b - a, target(constraint)
            if axis is None:
                length = np.linalg.norm(delta)
                if length <= 1e-12 or value <= 0:
                    continue
                change = delta * (value / length - 1)
            else:
                change = np.zeros(2)
                change[axis] = value - delta[axis]
            if first in fixed or (axis is not None and axial_anchor == 0 and second not in fixed):
                b += change
            elif second in fixed or (axis is not None and axial_anchor == 1):
                a -= change
            else:
                a -= change / 2
                b += change / 2
        elif kind in TANGENT_DIMENSIONS and radius_indices is not None:
            base, curve_ref = entities
            curve_points = curve_ref if kind in ARC_TANGENT_DIMENSIONS else curve_ref[:1]
            _, _, normal, distance = tangent_dimension_geometry(
                kind, entities, point, lambda name: values[radius_indices[name]], require_span=False)
            delta = normal * (target(constraint) - distance)
            if not set(curve_points) & (fixed | set(base)):
                for name in curve_points:
                    point(name)[:] += delta
            elif not set(base) & (fixed | set(curve_points)):
                for name in base:
                    point(name)[:] -= delta
        elif kind == 'center_distance':
            first, second = entities
            a, b = (center_dimension_location(ref, point) for ref in entities)
            direction = b - a
            length = np.linalg.norm(direction)
            if length <= 1e-9:
                continue
            groups = [{ref} if isinstance(ref, str) else set(ref) for ref in (first, second)]
            delta = direction * (target(constraint) / length - 1)
            # Resize by translating the second operand if possible, keeping
            # every selected arc's exact start/end/through shape.
            if not groups[1] & (fixed | groups[0]):
                for name in groups[1]:
                    point(name)[:] += delta
            elif not groups[0] & (fixed | groups[1]):
                for name in groups[0]:
                    point(name)[:] -= delta
        elif kind in PERPENDICULAR_DIMENSIONS:
            base, subject = entities
            moving = set(subject) if kind == 'parallel_line_distance' else {subject}
            origin, _, normal, end = perpendicular_dimension_geometry(kind, entities, point)
            size = target(constraint) / (2 if kind == 'axis_diameter' else 1)
            delta = normal * (size - np.dot(end - origin, normal))
            if not (moving & (fixed | set(base))):
                for name in sorted(moving):
                    point(name)[:] += delta
            elif not (set(base) & (fixed | moving)):
                for name in base:
                    point(name)[:] -= delta
        elif kind == 'line_angle':
            first, second = entities[0]
            if first in fixed and second in fixed:
                continue
            a, b = point(first), point(second)
            length = np.linalg.norm(b - a)
            angle = math.radians(math.remainder(target(constraint), 360))
            delta = length * np.array([math.cos(angle), math.sin(angle)])
            if second in fixed:
                a[:] = b - delta
            else:
                b[:] = a + delta
        elif kind == 'angle':
            first, second = entities
            shared = set(first) & set(second)
            if len(shared) > 1:
                continue
            a, b = (point(line[1]) - point(line[0]) for line in (first, second))
            current = math.atan2(a[0] * b[1] - a[1] * b[0], np.dot(a, b))
            turn = math.radians(target(constraint)) - current
            for moving, rotation in ((second, turn), (first, -turn)):
                anchors = shared | (fixed & set(moving))
                if len(anchors) > 1 or frozenset(moving) in oriented:
                    continue
                pivot = point(next(iter(anchors))).copy() if anchors else (point(moving[0]) + point(moving[1])) / 2
                cos, sin = math.cos(rotation), math.sin(rotation)
                matrix = np.array([[cos, -sin], [sin, cos]])
                for name in moving:
                    if name not in anchors:
                        location = point(name)
                        location[:] = pivot + matrix @ (location - pivot)
                break
        elif kind in ('arc_radius', 'arc_diameter'):
            names = entities[0]
            radius = target(constraint) / (2 if kind == 'arc_diameter' else 1)
            if radius <= 0 or fixed.intersection(names):
                continue
            points = [point(name) for name in names]
            center, current = arc_center_radius(*points)
            for location in points:
                location[:] = center + (location - center) * (radius / current)
    return values


def _solve_with_orthogonal_coordinates(residual, start, bounds, constraints, point_indices, target, tolerance):
    measured, perpendicular = set(), set()
    for constraint in constraints:
        axis = AXIAL_DIMENSIONS.get(constraint.kind)
        if axis is not None:
            measured.update(point_indices[name] + axis for name in constraint.entities)
            perpendicular.update(point_indices[name] + 1 - axis for name in constraint.entities)
    held = sorted(perpendicular)
    if not held or np.max(np.abs(residual(start))) <= tolerance:
        return None
    shared = sorted(perpendicular & measured)
    if shared:
        # When both dimensions exist, keep the position implied by the other
        # dimension instead of restoring its coordinates to the raw sketch.
        try:
            posed = _dimension_seed(start, point_indices, constraints, target)
            candidate = start.copy()
            candidate[shared] = posed[shared]
            if np.max(np.abs(residual(candidate))) <= tolerance:
                return candidate
        except ValueError:
            held = sorted(perpendicular - measured)
            if not held:
                return None
        else:
            start = candidate
    for anchor in (0, 1):
        try:
            candidate = _dimension_seed(start, point_indices, constraints, target, axial_anchor=anchor)
            candidate[held] = start[held]
            if np.max(np.abs(residual(candidate))) <= tolerance:
                return candidate
        except ValueError:
            continue  # Moving a point can invalidate other geometry.
    free = np.ones(len(start), dtype=bool)
    free[held] = False
    return _solve_free_coordinates(residual, start, bounds, free, tolerance)


def _solve_free_coordinates(residual, start, bounds, free, tolerance):
    if not free.any():
        return None

    def with_held_coordinates(values):
        candidate = start.copy()
        candidate[free] = values
        return candidate

    try:
        if np.max(np.abs(residual(start))) <= tolerance:
            return start
        solution = least_squares(lambda values: residual(with_held_coordinates(values)), start[free],
                                 bounds=tuple(bound[free] for bound in bounds), method='dogbox',
                                 xtol=1e-12, ftol=1e-12, gtol=1e-12, max_nfev=2000)
        candidate = with_held_coordinates(solution.x)
        if np.max(np.abs(residual(candidate))) <= tolerance:
            return candidate
    except ValueError:
        pass  # Holding these coordinates can make other geometry invalid.
    return None


def _solve_dimensioned_geometry(residual, initial, start, bounds, constraints, pmap, rmap, target, tolerance):
    if not any(is_joint_constraint(c.kind) for c in constraints):
        return None
    movable = np.zeros(len(initial), dtype=bool)
    for constraint in constraints:
        kind = constraint.kind
        if kind not in DRIVING_DIMENSIONS or np.max(np.abs(residual(initial, (constraint,)))) <= tolerance:
            continue
        axis = AXIAL_DIMENSIONS.get(kind)
        for entity in constraint.entities:
            names = (entity,) if isinstance(entity, str) else entity
            for name in names:
                if name in pmap:
                    index = pmap[name]
                    if axis is None:
                        movable[index:index + 2] = True
                    else:
                        movable[index + axis] = True
                elif name in rmap:
                    movable[rmap[name]] = True
    if not movable.any() or movable.all():
        return None
    candidate = initial.copy()
    candidate[movable] = start[movable]
    joints = set()
    for constraint in constraints:
        if constraint.kind == 'coincident':
            first, second = constraint.entities
            for name, neighbour in ((first, second), (second, first)):
                point, other = pmap[name], pmap[neighbour]
                if movable[point:point + 2].any() and not movable[other:other + 2].any():
                    joints.add(name)
    if joints:
        try:
            seeded = _dimension_seed(initial, pmap, constraints, target, held_points=joints, radius_indices=rmap)
            seeded[~movable] = initial[~movable]
            if np.max(np.abs(residual(seeded))) <= tolerance:
                return seeded
        except ValueError:
            pass  # The joint can require motion when the dimension changes.
    return _solve_free_coordinates(residual, candidate, bounds, movable, tolerance)


def ellipse_contact(center, major, minor, rotation, parameter):
    """Point, unit tangent and curvature vector of a rotated ellipse (angles in degrees)."""
    if major <= 1e-6 or minor <= 1e-6:
        raise ValueError('Ellipse radii must be positive.')
    angle, t = math.radians(rotation), math.radians(parameter)
    matrix = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
    ct, st = math.cos(t), math.sin(t)
    point = np.asarray(center, dtype=float) + matrix @ np.array([major * ct, minor * st])
    first = matrix @ np.array([-major * st, minor * ct])
    second = matrix @ np.array([-major * ct, -minor * st])
    speed = np.linalg.norm(first)
    tangent = first / speed
    curvature = (second - tangent * np.dot(second, tangent)) / speed**2
    return point, tangent, curvature


def spline_endpoint(points, end):
    if len(points) != 4 or end not in (0, 1):
        raise ValueError('Cubic spline requires four control points and an endpoint.')
    p = np.asarray(points, dtype=float)
    if end == 0:
        point, first, second = p[0], 3 * (p[1] - p[0]), 6 * (p[0] - 2*p[1] + p[2])
    else:
        point, first, second = p[3], 3 * (p[3] - p[2]), 6 * (p[3] - 2*p[2] + p[1])
    speed = np.linalg.norm(first)
    if speed < 1e-9: raise ValueError('Spline endpoint tangent must be non-zero.')
    tangent = first / speed
    return point, tangent, (second - tangent * np.dot(second, tangent)) / speed**2


def fit_spline(points, parameters=None, end_tangents=None, *, closed=False, period=None):
    """Interpolate authored points with explicit open or periodic boundary conditions."""
    points = np.asarray(points, dtype=float)
    if points.ndim != 2 or len(points) < 3 or not np.isfinite(points).all():
        raise ValueError('Fit spline requires at least three finite points.')
    if any(np.linalg.norm(b - a) < 1e-9 for a, b in zip(points, points[1:])):
        raise ValueError('Adjacent fit points must be distinct.')
    t = np.arange(len(points)) if parameters is None else np.asarray(parameters, dtype=float)
    if (t.shape != (len(points),) or not np.isfinite(t).all() or t[0] != 0
            or t[-1] > 99 or np.any(np.diff(t) <= 1e-9)):
        raise ValueError('Fit spline parameters must increase strictly from zero.')
    if period is not None and (not closed or parameters is None or type(period) not in (int, float)
                               or not np.isfinite(period) or not t[-1] + 1e-9 < period <= 198.):
        raise ValueError('The period must follow the last station of a closed fit spline.')
    if closed:
        if end_tangents is not None:
            raise ValueError('A closed fit spline cannot retain endpoint tangent handles.')
        if np.linalg.norm(points[-1] - points[0]) < 1e-9:
            raise ValueError('Closing a fit spline requires distinct first and last points.')
        closing_step = (t[-1] - t[0]) / (len(t) - 1)
        finish = t[-1] + closing_step if period is None else period
        return CubicSpline(np.append(t, finish), np.vstack((points, points[0])),
                           axis=0, bc_type='periodic')
    boundary = 'not-a-knot'
    if end_tangents is not None:
        if not isinstance(end_tangents, (list, tuple)) or len(end_tangents) != 2:
            raise ValueError('Fit spline requires two endpoint tangent slots.')
        boundary = []
        for value in end_tangents:
            if value is None:
                boundary.append('not-a-knot')
                continue
            derivative = np.asarray(value, dtype=float)
            if (derivative.shape != (points.shape[1],) or not np.isfinite(derivative).all()
                    or not 1e-8 < np.linalg.norm(derivative) < 1e7):
                raise ValueError('A tangent handle needs a finite, non-zero length.')
            boundary.append((1, derivative))
    return CubicSpline(t, points, axis=0, bc_type=boundary)


def fit_spline_endpoint(points, end, parameters=None, end_tangents=None, *, closed=False, period=None):
    curve = fit_spline(points, parameters, end_tangents, closed=closed, period=period)
    t = curve.x[0 if end == 0 else -1]
    point, first, second = curve(t), curve(t, 1), curve(t, 2)
    speed = np.linalg.norm(first)
    if speed < 1e-9: raise ValueError('Spline endpoint tangent must be non-zero.')
    tangent = first / speed
    return point, tangent, (second - tangent * np.dot(second, tangent)) / speed**2


def slot_contact(points, component, t):
    start, end, width = (np.asarray(v, dtype=float) for v in points)
    axis = end - start
    length = np.linalg.norm(axis)
    if length < 1e-9: raise ValueError('Slot axis must be non-zero.')
    axis /= length
    normal = np.array([-axis[1], axis[0]])
    r = abs(np.dot(width - start, normal))
    if r < 1e-6: raise ValueError('Slot width must be non-zero.')
    if not 0 <= t <= 1: raise ValueError('Slot contact parameter must be between 0 and 1.')
    if component in ('left', 'right'):
        sign = 1 if component == 'left' else -1
        return start + t * (end - start) + sign*r*normal, axis, np.zeros(2)
    angle = math.pi*t
    if component == 'end_cap':
        radial = math.cos(angle)*normal + math.sin(angle)*axis
        tangent = -math.sin(angle)*normal + math.cos(angle)*axis
        return end + r*radial, tangent, -radial/r
    if component == 'start_cap':
        radial = -math.cos(angle)*normal - math.sin(angle)*axis
        tangent = math.sin(angle)*normal - math.cos(angle)*axis
        return start + r*radial, tangent, -radial/r
    raise ValueError('Unknown slot component.')


def composite_slot_contact(points, radius, component, t):
    if not component.startswith('segment:'):
        raise ValueError('Choose a composite slot segment.')
    try:
        _, index, part = component.split(':')
        index = int(index)
        if not 0 <= index < len(points) - 1: raise ValueError('Invalid segment index.')
        start, end = (np.asarray(p, dtype=float) for p in points[index:index + 2])
    except (ValueError, TypeError) as exc:
        raise ValueError('Invalid composite slot segment.') from exc
    direction = end - start
    length = np.linalg.norm(direction)
    if length < 1e-9 or radius <= 1e-6: raise ValueError('Invalid composite slot geometry.')
    normal = np.array([-direction[1], direction[0]]) / length
    return slot_contact([start, end, start + radius * normal], part, t)


def solve_constraints(points, radii, constraints, parameters=None, tolerance=1e-7):
    """Solve point coordinates and circle radii; report conflicts without changing inputs.

    Line entities are pairs of point names; circles are (center point, radius name).
    Angles are in degrees. Fixed values are captured explicitly as (x, y).
    """
    point_names, radius_names = list(points), list(radii)
    if set(point_names) & set(radius_names):
        raise ValueError('Point and radius names must be distinct.')
    coords = [np.asarray(points[name], dtype=float) for name in point_names]
    if any(p.shape != (2,) or not np.isfinite(p).all() for p in coords):
        raise ValueError('Every sketch point must have two finite coordinates.')
    initial_radii = [float(radii[name]) for name in radius_names]
    if any(not math.isfinite(r) or r <= 0 for r in initial_radii):
        raise ValueError('Circle radii must be positive and finite.')
    x0 = np.asarray([v for p in coords for v in p] + initial_radii, dtype=float)
    if not len(x0):
        raise ValueError('The sketch has no variables.')
    pmap = {name: i * 2 for i, name in enumerate(point_names)}
    rmap = {name: 2 * len(point_names) + i for i, name in enumerate(radius_names)}
    parameters = parameters or {}
    active = [c for c in constraints if not c.driven]
    if any(c.kind in POLYGON_DIAMETERS for c in constraints):
        validate_polygon_diameter_links(constraints, pmap)

    def target(c):
        value = evaluate_expression(c.value, parameters) if isinstance(c.value, str) else float(c.value)
        if not math.isfinite(value):
            raise ValueError('Constraint value must be finite.')
        return value

    sliding = [c for c in active if c.kind in ('point_sliding_spline', 'point_sliding_ellipse')]
    stations = {}
    periods = []
    if sliding:
        from UI.model.sketch_point_curve import initial_station, sliding_position_function
        if len(sliding) > 128:
            raise ValueError('A sketch supports up to 128 sliding curve attachments.')
        seeds = []
        fixed_positions = {c.entities[0]: c.value for c in active if c.kind == 'fixed'}
        for c in sliding:
            if len(c.entities) != 2 or not isinstance(c.entities[0], str) or c.entities[0] not in points:
                raise ValueError('Choose a named point and a native curve for this attachment.')
            name, spline = c.entities
            bias = target(c) if c.value is not None else .5
            if not 0 <= bias <= 1:
                raise ValueError('Invalid initial spline attachment station.')
            evaluate, breaks = sliding_position_function(spline, points.__getitem__, radii.__getitem__)
            index = len(x0) + len(seeds)
            stations[id(c)] = index
            seed = initial_station(evaluate, breaks, fixed_positions.get(name, points[name]), bias)
            seeds.append(seed)
            if (spline[0] == 'ellipse' and abs(spline[-1] - spline[-2] - 360.) <= 1e-9
                    or spline[0] == 'edited_fit' and spline[1].get('fit_closed')):
                periods.append((index, seed))
        x0 = np.r_[x0, seeds]
    radius_end = 2 * len(point_names) + len(radius_names)

    def residual(x, selected=active):
        result = []
        def p(name):
            if name not in pmap: raise ValueError(f'Unknown point: {name}')
            i = pmap[name]
            return x[i:i + 2]
        def line(entity):
            a, b = entity
            return p(a), p(b)
        def direction(entity):
            a, b = line(entity)
            v = b - a
            norm = np.linalg.norm(v)
            if norm < 1e-12: raise ValueError('A constrained line has zero length.')
            return v / norm
        def circle(entity):
            if len(entity) == 3:
                # A trimmed circle can retain a circular relation on its arc's support.
                return arc(entity)
            center, radius = entity
            if radius not in rmap: raise ValueError(f'Unknown radius: {radius}')
            return p(center), x[rmap[radius]]
        def arc(entity):
            if len(entity) != 3: raise ValueError('Arc requires three named points.')
            return arc_center_radius(*(p(name) for name in entity))
        def arc_end(entity, endpoint):
            if endpoint not in entity[:2]: raise ValueError('Choose an arc endpoint.')
            center, radius = arc(entity)
            return p(endpoint), center, radius
        def spline_end(entity, endpoint):
            if entity and entity[0] == '@fit_edited':
                from UI.model.sketch_fit_geometry import local_fit_curve

                definition = entity[1]
                names = definition['points']
                if definition.get('fit_closed') or endpoint not in (names[0], names[-1]):
                    raise ValueError('Choose a distinct end of an open fit-point spline.')
                curve = local_fit_curve([p(name) for name in names], definition)
                station = curve.x[0 if endpoint == names[0] else -1]
                point, first, second = curve(station), curve(station, 1), curve(station, 2)
                speed2 = float(first @ first)
                if speed2 <= 1e-16 or not np.isfinite(speed2):
                    raise ValueError('The selected fitted endpoint has no stable direction.')
                tangent = first / np.sqrt(speed2)
                return point, tangent, (second - tangent * np.dot(second, tangent)) / speed2
            fitted = bool(entity and entity[0] == '@fit')
            rational = bool(entity and entity[0] == '@nurbs')
            names = entity[4:] if rational else (entity[1:] if fitted else entity)
            if rational:
                from UI.model.nurbs import nurbs_contact
                if endpoint not in (names[0], names[-1]): raise ValueError('Choose a NURBS endpoint.')
                return nurbs_contact([p(name) for name in names], entity[1], entity[2], entity[3],
                                     0 if endpoint == names[0] else 1)
            if (fitted and len(names) < 3) or (not fitted and len(names) != 4) or endpoint not in (names[0], names[-1]):
                raise ValueError('Choose a valid spline endpoint.')
            values = [p(name) for name in names]
            return (fit_spline_endpoint if fitted else spline_endpoint)(values, 0 if endpoint == names[0] else 1)
        def contact_slot(entity, component, parameter, require_curvature=False):
            if entity and entity[0] == '@composite_path_slot':
                from UI.model.composite_slot import composite_contact
                segments = [(kind, [p(name) for name in names], degree, knots, weights)
                            for kind, names, degree, knots, weights in entity[2]]
                result = composite_contact(segments, entity[1], component, parameter)
                if require_curvature and component.startswith('segment:'):
                    _, index, side = component.split(':')
                    index = int(index)
                    segment = segments[index]
                    if segment[0] == 'nurbs' and 0 < parameter < 1:
                        degree, knots = segment[2], np.asarray(segment[3])
                        normalized = (knots - knots[degree]) / (knots[-degree-1] - knots[degree])
                        if np.min(np.abs(normalized - parameter)) < 1e-9:
                            eps = min(1e-8, parameter / 2, (1-parameter) / 2)
                            before = composite_contact(segments, entity[1], component, parameter-eps)
                            after = composite_contact(segments, entity[1], component, parameter+eps)
                            if np.linalg.norm(before[2]-after[2]) > 1e-5 * max(1., np.linalg.norm(before[2]), np.linalg.norm(after[2])):
                                raise ValueError('Curvature is discontinuous at this composite path knot.')
                    other = index - 1 if parameter == 0 else index + 1 if parameter == 1 else -1
                    if 0 <= other < len(segments):
                        other_t = 1 if parameter == 0 else 0
                        neighbor = composite_contact(segments, entity[1], f'segment:{other}:{side}', other_t)
                        if np.linalg.norm(result[2] - neighbor[2]) > 1e-5 * max(1., np.linalg.norm(result[2]), np.linalg.norm(neighbor[2])):
                            raise ValueError('Curvature is discontinuous at this composite path joint.')
                return result
            if entity and entity[0] == '@spline_slot':
                from UI.model.spline_slot import spline_slot_contact
                points = [p(name) for name in entity[6:]]
                result = spline_slot_contact(points, entity[1], component, parameter, entity[2], entity[3], entity[4], entity[5])
                if entity[2] == 'nurbs' and component in ('left', 'right') and 0 < parameter < 1:
                    knots, degree = np.asarray(entity[4]), entity[3]
                    normalized = (knots - knots[degree]) / (knots[-degree-1] - knots[degree])
                    if np.min(np.abs(normalized - parameter)) < 1e-9:
                        eps = min(1e-8, parameter / 2, (1 - parameter) / 2)
                        left = spline_slot_contact(points, entity[1], component, parameter - eps, entity[2], degree, entity[4], entity[5])
                        right = spline_slot_contact(points, entity[1], component, parameter + eps, entity[2], degree, entity[4], entity[5])
                        if np.linalg.norm(left[1] - right[1]) > 1e-5:
                            raise ValueError('Tangent is discontinuous at this slot path knot.')
                        if require_curvature and np.linalg.norm(left[2] - right[2]) > 1e-5 * max(1., np.linalg.norm(left[2]), np.linalg.norm(right[2])):
                            raise ValueError('Curvature is discontinuous at this slot path knot.')
                return result
            if entity and entity[0] == '@arc_slot':
                from UI.model.arc_slot import arc_slot_contact
                return arc_slot_contact([p(name) for name in entity[2:]], entity[1], component, parameter)
            if entity and entity[0] == '@polyline_slot':
                return composite_slot_contact([p(name) for name in entity[2:]], entity[1], component, parameter)
            return slot_contact([p(name) for name in entity], component, parameter)
        def cross(a, b): return a[0] * b[1] - a[1] * b[0]
        def arc_side_penalty(point, entity):
            return arc_span_penalty(point, *(p(name) for name in entity))

        def restrict_round_contact(point, entity):
            if len(entity) == 3:
                result.append(arc_side_penalty(point, entity))

        def arc_contact(entity, name):
            point, (center, radius) = p(name), arc(entity)
            if name not in entity[:2]:
                result.append(np.linalg.norm(point - center) - radius)
                restrict_round_contact(point, entity)
            return point, center, radius

        def tangent_at_line_endpoint(segment, contact, center, radius):
            if contact not in segment:
                raise ValueError('Tangency contact must be a line endpoint.')
            radial = p(contact) - center
            return np.linalg.norm(radial) - radius, np.dot(direction(segment), radial / radius)
        def ellipse_reference(ref, parameter):
            _, center, a, b, rotation = ref
            radius = lambda value: x[rmap[value]] if isinstance(value, str) else value
            return ellipse_contact(p(center), radius(a), radius(b), rotation, parameter)

        def typed_ellipse_contact(ref, value):
            # Older direct solver callers pass a center and literal geometry.
            return (ellipse_reference(ref, value) if isinstance(ref, (list, tuple))
                    else ellipse_contact(p(ref), *value))

        def curve_contact(ref, parameter):
            if not 0 <= parameter <= 1: raise ValueError('Curve parameter must be between 0 and 1.')
            kind = ref[0]
            if kind == 'circle':
                center, radius = circle((ref[1], ref[2]))
                return ellipse_contact(center, radius, radius, 0, 360 * parameter)
            if kind == 'ellipse': return ellipse_reference(ref, 360 * parameter)
            names, degree, knots, weights, spans = ref[1:]
            points = [p(name) for name in names]
            if kind in ('line', 'arc'):
                from UI.model.composite_slot import path_contact
                return path_contact((kind, points, degree, knots, weights), parameter)
            if kind == 'periodic_nurbs':
                from UI.model.nurbs import periodic_nurbs_contact
                result = periodic_nurbs_contact(points, degree, weights, parameter, spans)
                breakpoints = np.concatenate(([0.], np.cumsum(spans))) / sum(spans)
                evaluator = lambda t: periodic_nurbs_contact(points, degree, weights, t % 1, spans)
            else:
                from UI.model.spline_slot import spline_path_contact
                result = spline_path_contact(points, parameter, kind, degree, knots, weights)
                breakpoints = ((np.asarray(knots)-knots[degree])/(knots[-degree-1]-knots[degree])) if kind == 'nurbs' else []
                evaluator = lambda t: spline_path_contact(points, t, kind, degree, knots, weights)
            if len(breakpoints) and min(abs(np.asarray(breakpoints)-parameter)) < 1e-9 and (kind == 'periodic_nurbs' or 0 < parameter < 1):
                epsilon = 1e-8
                left, right = evaluator(parameter-epsilon), evaluator(parameter+epsilon)
                if np.linalg.norm(left[1]-right[1]) > 1e-5 or np.linalg.norm(left[2]-right[2]) > 1e-5 * max(1., np.linalg.norm(left[2]), np.linalg.norm(right[2])):
                    raise ValueError('Curve does not have continuous curvature at the selected parameter.')
            return result
        for c in selected:
            e, kind = c.entities, c.kind
            if kind == 'coincident': result.extend(p(e[0]) - p(e[1]))
            elif kind == 'curvature_curves':
                if not isinstance(c.value, (tuple, list)) or len(c.value) != 2:
                    raise ValueError('Two curve parameters are required.')
                point1, tangent1, curvature1 = curve_contact(e[0], float(c.value[0]))
                point2, tangent2, curvature2 = curve_contact(e[1], float(c.value[1]))
                result.extend(point1-point2)
                result.append(cross(tangent1, tangent2))
                result.extend(curvature1-curvature2)
            elif kind == 'composite_path_joint':
                from UI.model.composite_slot import path_contact
                def geometry(segment):
                    curve_kind, names, degree, knots, weights = segment
                    return (curve_kind, [p(name) for name in names], degree, knots, weights)
                a, tangent_a, _ = path_contact(geometry(e[0]), 1)
                b, tangent_b, _ = path_contact(geometry(e[1]), 0)
                result.extend(a-b)
                result.extend(tangent_a-tangent_b)
            elif kind == 'point_on_line':
                origin, end = line(e[1]); u = direction(e[1]); delta = p(e[0]) - origin
                along = np.dot(delta, u)
                result.extend((cross(u, delta), max(-along, 0.), max(along - np.linalg.norm(end - origin), 0.)))
            elif kind == 'point_on_circle':
                center, radius = circle(e[1]); result.append(np.linalg.norm(p(e[0]) - center) - radius)
            elif kind == 'point_on_arc':
                center, radius = arc(e[1])
                point = p(e[0])
                result.extend((np.linalg.norm(point - center) - radius, arc_side_penalty(point, e[1])))
            elif kind == 'point_on_slot':
                position, _, _ = contact_slot(e[1], e[2], target(c))
                result.extend(p(e[0]) - position)
            elif kind in ('point_sliding_spline', 'point_sliding_ellipse'):
                evaluate, _ = sliding_position_function(e[1], p, lambda name: x[rmap[name]])
                result.extend(p(e[0]) - evaluate(x[stations[id(c)]]))
            elif kind == 'point_on_spline':
                from UI.model.spline_slot import spline_path_contact
                ref, parameter = e[1], target(c)
                if ref[0] == '@periodic_nurbs':
                    from UI.model.nurbs import periodic_nurbs_contact
                    position, _, _ = periodic_nurbs_contact([p(name) for name in ref[4:]], ref[1], ref[2], parameter, ref[3])
                elif ref[0] == '@nurbs':
                    position, _, _ = spline_path_contact([p(name) for name in ref[4:]], parameter, 'nurbs', ref[1], ref[2], ref[3])
                elif ref[0] == '@fit':
                    position, _, _ = spline_path_contact([p(name) for name in ref[1:]], parameter, 'fit_spline')
                else:
                    position, _, _ = spline_path_contact([p(name) for name in ref], parameter)
                result.extend(p(e[0]) - position)
            elif kind in POLYGON_DIAMETERS:
                desired = target(c)
                if desired <= 1.e-7:
                    raise ValueError('Enter a positive polygon diameter.')
                _, _, actual = polygon_diameter_geometry(kind, [p(name) for name in e[0]])
                result.append(actual - desired)
            elif kind == 'polygon':
                from UI.model.sketch_polygon_constraint import MAX_POLYGON_SIDES, polygon_residual
                if not 3 <= len(e) <= MAX_POLYGON_SIDES or any(len(side) != 2 or side[0] == side[1] for side in e):
                    raise ValueError('Polygon needs a closed loop of 3 to 128 distinct straight sides.')
                joints = [index for index, (left, right) in enumerate(zip(e, e[1:] + e[:1]))
                          if left[1] != right[0]]
                result.extend(polygon_residual(tuple(line(side) for side in e), joints))
            elif kind in ('horizontal', 'vertical'):
                a, b = line(e[0]); result.append((b - a)[1 if kind == 'horizontal' else 0])
            elif kind in ('parallel', 'perpendicular'):
                a, b = direction(e[0]), direction(e[1])
                result.append(cross(a, b) if kind == 'parallel' else np.dot(a, b))
            elif kind == 'perpendicular_round':
                anchor, _ = line(e[0])
                center, _ = circle(e[1])
                result.append(cross(direction(e[0]), center - anchor))
            elif kind == 'collinear':
                a, b = line(e[0]); c1, d = line(e[1]); u = direction(e[0])
                result.extend((cross(u, c1 - a), cross(u, d - a)))
            elif kind == 'concentric': result.extend(circle(e[0])[0] - circle(e[1])[0])
            elif kind == 'concentric_centers':
                a, b = (p(ref[0]) if len(ref) == 1 else circle(ref)[0] for ref in e)
                result.extend(a - b)
            elif kind == 'equal_length':
                a, b = line(e[0]); c1, d = line(e[1]); result.append(np.linalg.norm(b - a) - np.linalg.norm(d - c1))
            elif kind == 'equal_radius': result.append(circle(e[0])[1] - circle(e[1])[1])
            elif kind == 'midpoint':
                a, b = line(e[1]); result.extend(p(e[0]) - (a + b) / 2)
            elif kind == 'coincident_origin':
                result.extend(p(e[0]))
            elif kind == 'fixed':
                fixed = np.asarray(c.value, dtype=float)
                if fixed.shape != (2,) or not np.isfinite(fixed).all(): raise ValueError('Fixed point requires two finite coordinates.')
                result.extend(p(e[0]) - fixed)
            elif kind == 'fixed_curve':
                refs, = e
                if not 2 <= len(refs) <= 3 or len(refs) != len(c.value):
                    raise ValueError('A fixed curve requires its point coordinates and optional circle radius.')
                for ref, value in zip(refs, c.value):
                    if ref in rmap:
                        radius = float(value)
                        if not math.isfinite(radius) or radius <= 0:
                            raise ValueError('A fixed circle radius must be positive and finite.')
                        result.append(x[rmap[ref]] - radius)
                    else:
                        position = np.asarray(value, dtype=float)
                        if position.shape != (2,) or not np.isfinite(position).all():
                            raise ValueError('A fixed curve point requires two finite coordinates.')
                        result.extend(p(ref) - position)
            elif kind in ('symmetric', 'symmetric_line', 'symmetric_circle'):
                origin, _ = line(e[2])
                u = direction(e[2])
                if kind == 'symmetric_line':
                    pairs = zip(line(e[0]), line(e[1]))
                elif kind == 'symmetric_circle':
                    a, r = circle(e[0])
                    b, s = circle(e[1])
                    result.append(r - s)
                    pairs = ((a, b),)
                else:
                    pairs = ((p(e[0]), p(e[1])),)
                for a, b in pairs:
                    result.extend((cross(u, (a + b) / 2 - origin), np.dot(b - a, u)))
            elif kind == 'distance': result.append(np.linalg.norm(p(e[0]) - p(e[1])) - target(c))
            elif kind in TANGENT_DIMENSIONS:
                _, contact, _, distance = tangent_dimension_geometry(
                    kind, e, p, lambda ref: x[rmap[ref]], require_span=False)
                if kind in ARC_TANGENT_DIMENSIONS:
                    restrict_round_contact(contact, e[1])
                value = target(c)
                if value <= 1e-7:
                    raise ValueError('Enter a positive tangent distance.')
                result.append(distance - value)
            elif kind == 'center_distance':
                a, b = (center_dimension_location(ref, p) for ref in e)
                value = target(c)
                if value <= 1e-7:
                    raise ValueError('Enter a positive center distance.')
                result.append(np.linalg.norm(b - a) - value)
            elif kind in PERPENDICULAR_DIMENSIONS:
                origin, _, normal, end = perpendicular_dimension_geometry(kind, e, p)
                diameter = kind == 'axis_diameter'
                desired = target(c)
                if diameter and desired <= 1e-7:
                    raise ValueError('Enter a positive centerline diameter.')
                value = np.dot(end - origin, normal) * (2 if diameter else 1)
                result.append(value - desired)
            elif kind in ('slot_width', 'slot_length'):
                *_, radius, length = slot_dimensions([p(name) for name in e])
                actual = 2 * radius + (length if kind == 'slot_length' else 0)
                result.append(actual - target(c))
            elif kind in AXIAL_DIMENSIONS:
                axis = AXIAL_DIMENSIONS[kind]
                result.append(p(e[1])[axis] - p(e[0])[axis] - target(c))
            elif kind == 'radial_gap':
                inner, outer = (circle(ref)[1] for ref in e)
                gap = target(c)
                if gap <= 1e-7:
                    raise ValueError('Enter a positive radial gap.')
                result.append(outer - inner - gap)
            elif kind in ('radius', 'diameter', 'ellipse_axis_radius'):
                radius_name = e[0][1]
                if radius_name not in rmap: raise ValueError(f'Unknown radius: {radius_name}')
                r = x[rmap[radius_name]]
                desired = target(c)
                if kind == 'ellipse_axis_radius' and desired <= 1e-6:
                    raise ValueError('Enter a positive ellipse semi-axis.')
                result.append(r * (2 if kind == 'diameter' else 1) - desired)
            elif kind == 'angle':
                a, b = direction(e[0]), direction(e[1]); angle = math.radians(target(c))
                result.extend((np.dot(a, b) - math.cos(angle), cross(a, b) - math.sin(angle)))
            elif kind == 'line_angle':
                u = direction(e[0])
                angle = math.radians(math.remainder(target(c), 360))
                result.extend(u - np.array([math.cos(angle), math.sin(angle)]))
            elif kind == 'tangent_line_circle':
                center, radius = circle(e[1])
                if len(e) == 3:
                    result.extend(tangent_at_line_endpoint(e[0], e[2], center, radius))
                else:
                    origin, _ = line(e[0])
                    result.append(abs(cross(direction(e[0]), center - origin)) - radius)
            elif kind in ('arc_radius', 'arc_diameter'):
                _, radius = arc(e[0]); result.append(radius * (2 if kind == 'arc_diameter' else 1) - target(c))
            elif kind == 'arc_sweep':
                result.append(math.radians(arc_sweep_degrees([p(name) for name in e[0]]) - target(c)))
            elif kind == 'arc_center_point':
                center, _ = arc(e[0]); result.extend(center - p(e[1]))
            elif kind in ('equal_radius_arc_arc', 'concentric_arc_arc'):
                center1, radius1 = arc(e[0]); center2, radius2 = arc(e[1])
                if kind == 'equal_radius_arc_arc': result.append(radius1 - radius2)
                else: result.extend(center1 - center2)
            elif kind in ('equal_radius_arc_circle', 'concentric_arc_circle'):
                center1, radius1 = arc(e[0]); center2, radius2 = circle(e[1])
                if kind == 'equal_radius_arc_circle': result.append(radius1 - radius2)
                else: result.extend(center1 - center2)
            elif kind == 'tangent_line_arc':
                if len(e) == 2:
                    origin, _ = line(e[0]); u = direction(e[0]); center, radius = arc(e[1])
                    contact = origin + np.dot(center - origin, u) * u
                    result.append(np.linalg.norm(contact - center) - radius)
                    restrict_round_contact(contact, e[1])
                elif e[2] in e[0] and e[2] not in e[1][:2]:
                    result.extend(tangent_at_line_endpoint(e[0], e[2], *arc(e[1])))
                    result.append(arc_side_penalty(p(e[2]), e[1]))
                else:
                    origin, end = line(e[0]); u = direction(e[0]); point, center, radius = arc_end(e[1], e[2])
                    along = np.dot(point - origin, u)
                    result.extend((cross(u, point - origin), np.dot(u, (point - center) / radius),
                                   max(-along, 0.), max(along - np.linalg.norm(end - origin), 0.)))
            elif kind in ('tangent_arc_arc', 'curvature_arc_arc'):
                point, center, radius = arc_end(e[0], e[1])
                other, center2, radius2 = arc_end(e[2], e[3])
                result.extend(point - other)
                if kind == 'tangent_arc_arc':
                    result.append(cross((point - center) / radius, (other - center2) / radius2))
                else:
                    result.extend((center - point) / radius**2 - (center2 - other) / radius2**2)
            elif kind in ('tangent_arc_circle', 'curvature_arc_circle'):
                point, center, radius = arc_end(e[0], e[1]); center2, radius2 = circle(e[2])
                result.append(np.linalg.norm(point - center2) - radius2)
                restrict_round_contact(point, e[2])
                if kind == 'tangent_arc_circle':
                    result.append(cross((point - center) / radius, (point - center2) / radius2))
                else:
                    result.extend((center - point) / radius**2 - (center2 - point) / radius2**2)
            elif kind in ('tangent_arc_ellipse', 'curvature_arc_ellipse'):
                point, center, radius = arc_contact(e[0], e[1])
                contact, tangent, curvature = typed_ellipse_contact(e[2], c.value)
                result.extend(point - contact)
                if kind == 'tangent_arc_ellipse':
                    result.append(np.dot((point - center) / radius, tangent))
                else:
                    result.extend((center - point) / radius**2 - curvature)
            elif kind in ('tangent_arc_slot', 'curvature_arc_slot'):
                point, center, radius = arc_contact(e[0], e[1])
                other, tangent, curvature = contact_slot(e[2], e[3], target(c), kind.startswith('curvature_'))
                result.extend(point - other)
                radial = (point - center) / radius
                result.append(np.dot(radial, tangent))
                if kind == 'curvature_arc_slot':
                    result.extend(-radial / radius - curvature)
            elif kind in ('tangent_spline_line', 'curvature_spline_line'):
                point, tangent, curvature = spline_end(e[0], e[1])
                target_end = e[3]
                if target_end not in e[2]:
                    raise ValueError('The selected contact must be a line endpoint.')
                axis = direction(e[2])
                result.extend(point - p(target_end))
                result.append(cross(tangent, axis))
                if kind == 'curvature_spline_line':
                    result.append(cross(axis, curvature))
            elif kind in ('tangent_spline_spline', 'curvature_spline_spline',
                          'tangent_spline_arc', 'curvature_spline_arc',
                          'tangent_spline_slot', 'curvature_spline_slot',
                          'tangent_spline_circle', 'curvature_spline_circle',
                          'tangent_spline_ellipse', 'curvature_spline_ellipse',
                          'tangent_spline_periodic_nurbs', 'curvature_spline_periodic_nurbs'):
                point, tangent, curvature = spline_end(e[0], e[1])
                if kind.endswith('_spline'):
                    other, tangent2, curvature2 = spline_end(e[2], e[3])
                elif kind.endswith('_arc'):
                    other, center2, radius2 = arc_end(e[2], e[3])
                    radial = (other - center2) / radius2
                    tangent2 = np.array([-radial[1], radial[0]])
                    curvature2 = -radial / radius2
                elif kind.endswith('_slot'):
                    other, tangent2, curvature2 = contact_slot(e[2], e[3], target(c), kind.startswith('curvature_'))
                elif kind.endswith('_circle'):
                    circle_center, radius2 = circle(e[2])
                    if c.value is None:
                        radial = point - circle_center
                        distance = np.linalg.norm(radial)
                        if distance <= 1e-12:
                            raise ValueError('Tangency contact must lie away from the circle center.')
                        radial /= distance
                        other = circle_center + radial * radius2
                        tangent2 = np.array([-radial[1], radial[0]])
                        curvature2 = -radial / radius2
                    else:
                        other, tangent2, curvature2 = ellipse_contact(circle_center, radius2, radius2, 0, target(c))
                    restrict_round_contact(other, e[2])
                elif kind.endswith('_periodic_nurbs'):
                    from UI.model.nurbs import periodic_nurbs_contact
                    reference = e[2]
                    if len(reference) < 7 or reference[0] != '@periodic_nurbs':
                        raise ValueError('Choose a periodic NURBS.')
                    controls, degree, weights, spans, parameter = [p(name) for name in reference[4:]], reference[1], reference[2], reference[3], target(c)
                    other, tangent2, curvature2 = periodic_nurbs_contact(controls, degree, weights, parameter, spans)
                    knots = np.concatenate(([0.], np.cumsum(spans))) / sum(spans)
                    if np.min(np.abs(knots - parameter)) < 1e-9:
                        epsilon = 1e-8
                        left = periodic_nurbs_contact(controls, degree, weights, (parameter - epsilon) % 1, spans)
                        right = periodic_nurbs_contact(controls, degree, weights, (parameter + epsilon) % 1, spans)
                        if np.linalg.norm(left[1] - right[1]) > 1e-5:
                            raise ValueError('Tangent is discontinuous at this NURBS knot; choose a different contact point.')
                        if kind.startswith('curvature_') and np.linalg.norm(left[2] - right[2]) > 1e-5 * max(1., np.linalg.norm(left[2]), np.linalg.norm(right[2])):
                            raise ValueError('Curvature is discontinuous at this NURBS knot; choose a different contact point.')
                else:
                    other, tangent2, curvature2 = typed_ellipse_contact(e[2], c.value)
                result.extend(point - other)
                if kind.startswith('tangent_'):
                    result.append(cross(tangent, tangent2))
                else:
                    result.append(cross(tangent, tangent2))
                    result.extend(curvature - curvature2)
            elif kind in ('tangent_circles_external', 'tangent_circles_internal'):
                a, ra = circle(e[0]); b, rb = circle(e[1]);
                delta = b - a
                distance = np.linalg.norm(delta)
                external = kind.endswith('external')
                result.append(distance - (ra + rb if external else abs(ra - rb)))
                if any(len(ref) == 3 for ref in e):
                    if distance <= 1e-12:
                        raise ValueError('Concentric curves have no unique tangency contact.')
                    contact = a + delta / distance * ra * (1 if external or ra >= rb else -1)
                    for ref in e:
                        restrict_round_contact(contact, ref)
            else: raise ValueError(f'Unsupported constraint: {kind}')
        return np.asarray(result, dtype=float)

    # Validate constraints before optimization and avoid mutating supplied data.
    initial_residual = residual(x0)
    if not len(initial_residual):
        return SolveResult(dict(zip(point_names, [p.copy() for p in coords])), dict(radii), len(x0),
                           'underconstrained', 0., False, frozenset(point_names), movable_radii=frozenset(radius_names),
                           point_directions={name: ((1., 0.), (0., 1.)) for name in point_names})
    start = x0
    if np.max(np.abs(initial_residual)) > tolerance and any(
            c.kind in POLYGON_DIAMETERS or c.kind in AXIAL_DIMENSIONS or c.kind in PERPENDICULAR_DIMENSIONS or c.kind in TANGENT_DIMENSIONS or c.kind in ('distance', 'center_distance', 'angle', 'line_angle', 'arc_radius', 'arc_diameter')
            for c in active):
        try:
            proposed = _dimension_seed(x0, pmap, active, target, radius_indices=rmap)
            proposed_error = np.abs(residual(proposed))
        except ValueError:
            pass  # A proposed resize can invalidate adjacent geometry.
        else:
            initial_error = np.abs(initial_residual)
            if np.all(proposed_error <= initial_error + tolerance) and np.any(proposed_error < initial_error - tolerance):
                start = proposed
    if np.max(np.abs(initial_residual)) > tolerance and any(c.kind == 'radial_gap' for c in active):
        proposed = _radial_gap_seed(start, rmap, active, target)
        if np.all(proposed[2 * len(point_names):radius_end] >= 1e-9):
            regular_error, radial_error = np.abs(residual(start)), np.abs(residual(proposed))
            if np.all(radial_error <= regular_error + tolerance) and np.any(radial_error < regular_error - tolerance):
                start = proposed
    lower = np.full(len(x0), -np.inf)
    lower[2 * len(point_names):radius_end] = 1e-9
    lower[radius_end:] = 0.
    for c in active:
        if c.kind == 'ellipse_axis_radius':
            lower[rmap[c.entities[0][1]]] = 1e-6 + 1e-12
    upper = np.full(len(x0), np.inf)
    upper[radius_end:] = 1.
    for index, seed in periods:
        lower[index], upper[index] = seed - .5, seed + .5
    bounds = (lower, upper)
    preferred_solution = None
    if np.max(np.abs(initial_residual)) > tolerance:
        preferred_solution = _solve_dimensioned_geometry(residual, x0, start, bounds, active, pmap, rmap, target, tolerance)
    if preferred_solution is None:
        preferred_solution = _solve_with_orthogonal_coordinates(residual, start, bounds, active, pmap, target, tolerance)
    # Dogbox leaves free coordinates alone when a dimension only changes a
    # radius or one component of a point. TRF can step along those directions.
    # Evaluate the full Jacobian for an accepted partial solve to count the
    # sketch's actual degrees of freedom, without temporary axis preferences.
    solution = least_squares(residual, preferred_solution if preferred_solution is not None else start, bounds=bounds,
                             method='dogbox', xtol=1e-12, ftol=1e-12, gtol=1e-12,
                             max_nfev=1 if preferred_solution is not None else 2000)
    if preferred_solution is None and (not solution.success or np.max(np.abs(residual(solution.x))) > tolerance):
        alternative = least_squares(residual, x0, bounds=bounds,
                                    xtol=1e-12, ftol=1e-12, gtol=1e-12, max_nfev=2000)
        alternative_error = np.max(np.abs(residual(alternative.x)))
        if (alternative.success and alternative_error <= tolerance
                or np.linalg.norm(residual(alternative.x)) < np.linalg.norm(residual(solution.x))):
            solution = alternative
    error = float(np.max(np.abs(residual(solution.x))))
    _, singular, directions = np.linalg.svd(solution.jac, full_matrices=False)
    independent = singular > 1e-7
    rank = int(np.count_nonzero(independent))
    dof = max(0, len(x0) - rank)
    solved = (preferred_solution is not None or solution.success) and error <= tolerance
    if solved:
        for c in active:
            if c.kind == 'polygon':
                first_a, first_b = c.entities[0]
                a, b = pmap[first_a], pmap[first_b]
                if np.linalg.norm(solution.x[a:a + 2] - solution.x[b:b + 2]) <= tolerance:
                    raise ValueError('Polygon sides cannot collapse to zero length.')
    status = ('underconstrained' if dof else 'fully_constrained') if solved else 'conflict'
    values = x0 if status == 'conflict' else solution.x
    solved_points = {name: values[i:i + 2].copy() for name, i in pmap.items()}
    solved_radii = {name: float(values[i]) for name, i in rmap.items()}
    fixed_weights = np.sum(directions[independent] ** 2, axis=0)
    movable = frozenset(name for name, index in pmap.items() if np.min(fixed_weights[index:index + 2]) < 1 - 1e-6)
    conflicts = ()
    if not solved:
        errors = [(float(np.max(np.abs(residual(solution.x, (constraint,))), initial=0.)), index)
                  for index, constraint in enumerate(active)]
        conflicts = tuple(active[index] for magnitude, index in sorted(errors, reverse=True)[:3] if magnitude > tolerance)
    movable_radii = frozenset(name for name, index in rmap.items() if fixed_weights[index] < 1 - 1e-6)
    return SolveResult(solved_points, solved_radii, dof, status, error, len(initial_residual) > rank,
                       movable, conflicts, movable_radii,
                       point_directions=_local_point_directions(pmap,directions[independent]) if solved else {})
