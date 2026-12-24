"""Geometry and references shared by line previews and point placement."""
from dataclasses import dataclass
import math

import numpy as np

from UI.model.sketch_tangent_snap import nearest_tangent_contact


AXIS_SLOPE = math.tan(math.radians(5))
PROJECTED_ORIGIN_COINCIDENT = 'projected_origin_coincident'
PROJECTED_ORIGIN_SNAP_ARCHIVE = 607
POINT_SNAPS = frozenset(('coincident', 'midpoint', PROJECTED_ORIGIN_COINCIDENT))
RELATIVE_DIRECTIONS = frozenset(('parallel', 'perpendicular'))
TANGENCY_SNAPS = frozenset(('tangent_line_circle', 'tangent_line_arc'))


@dataclass(frozen=True)
class LinePlacement:
    point: np.ndarray
    kind: str | None = None
    reference: str | tuple | None = None
    history: bool = False
    guide: tuple[np.ndarray, np.ndarray] | np.ndarray | None = None


@dataclass(frozen=True)
class LineReference:
    points: tuple[np.ndarray, np.ndarray]
    names: tuple[str, str]
    direction: np.ndarray
    length: float
    history: bool

    def distance_to(self, point):
        delta = point - self.points[0]
        along = np.clip(np.dot(delta, self.direction), 0., self.length)
        return np.linalg.norm(delta - along * self.direction)


def line_point_name(tool_index, point_index):
    return f'L{tool_index + 1}.P{point_index + 1}'


def collect_line_snaps(segments, *, history=False):
    targets, references = [], []
    for start, end, names in segments:
        start, end = np.asarray(start), np.asarray(end)
        direction = end - start
        length = np.linalg.norm(direction)
        if length < 1e-9:
            continue
        targets.extend(LinePlacement(point, 'coincident', name, history)
                       for point, name in zip((start, end), names) if isinstance(name, str))
        if all(isinstance(name, str) for name in names):
            names = tuple(names)
            targets.append(LinePlacement((start + end) / 2, 'midpoint', names, history))
            references.append(LineReference((start, end), names, direction / length, length, history))
    return tuple(targets), tuple(references)


def draft_line_segments(tools):
    for index, tool in enumerate(tools):
        if tool.type != 'line':
            continue
        for segment, (start, end) in enumerate(zip(tool.points, tool.points[1:])):
            names = (line_point_name(index, segment), line_point_name(index, segment + 1))
            yield start, end, names


def _relative_direction(raw, motion, frame, references, tolerance, axis_error):
    if not references:
        return None
    tangents = np.asarray([reference.direction for reference in references])
    normals = np.cross(np.cross(frame.u, frame.v), tangents)
    along_tangent = abs(tangents @ motion)
    along_normal = abs(normals @ motion)
    perpendicular = along_normal > along_tangent
    along = np.maximum(along_tangent, along_normal)
    across = np.minimum(along_tangent, along_normal)
    candidates = np.flatnonzero((along > 1e-9) & (across <= tolerance) &
                                (across <= along * AXIS_SLOPE) & (across <= axis_error + 1e-9))
    if not len(candidates):
        return None
    best_error = across[candidates].min()
    closest = candidates[across[candidates] <= best_error + 1e-9]
    index = min(closest, key=lambda i: references[i].distance_to(raw))
    reference = references[index]
    # Keep an equally good global-axis inference unless the cursor is near the source segment.
    if abs(across[index] - axis_error) <= 1e-9 and reference.distance_to(raw) > 2 * tolerance:
        return None
    if perpendicular[index]:
        return normals[index], 'perpendicular', reference
    return tangents[index], 'parallel', reference


def _midpoint_under_segment(raw, references, tolerance, frame, overrides):
    """Use the midpoint of the finite named segment under the pointer."""
    best = None
    for reference in references:
        delta = raw - reference.points[0]
        along = float(np.dot(delta, reference.direction))
        if not 0. <= along <= reference.length:
            continue  # The infinite extension is not a midpoint target.
        perpendicular = delta - along * reference.direction
        squared_distance = float(np.dot(perpendicular, perpendicular))
        if squared_distance >= tolerance**2:
            continue
        point = (reference.points[0] + reference.points[1]) / 2
        if frame is not None and (np.linalg.norm(point - frame.origin) <= 1e-9
                                  or np.linalg.norm(frame.resolved(point, overrides) - point) > 1e-7):
            continue
        rank = (squared_distance, abs(along - reference.length / 2), reference.names)
        if best is None or rank < best[0]:
            best = rank, LinePlacement(point, 'midpoint', reference.names, reference.history, reference.points)
    return None if best is None else best[1]


def resolve_line_placement(raw, base, targets, references, tolerance, frame, overrides, *, curves=(),
                           prefer_midpoint=False):
    if prefer_midpoint:
        target = _midpoint_under_segment(raw, references, tolerance, frame, overrides)
        if target is not None:
            return target
    if targets:
        positions = np.asarray([target.point for target in targets])
        delta = positions - raw
        distances = np.einsum('ij,ij->i', delta, delta)
        if frame is not None:
            relative = positions - frame.origin
            distances[np.einsum('ij,ij->i', relative, relative) < 1e-18] = np.inf
        nearest = distances.argmin()
        if distances[nearest] < tolerance**2:
            target = targets[nearest]
            if frame is None or np.linalg.norm(frame.resolved(target.point, overrides) - target.point) <= 1e-7:
                if target.kind == PROJECTED_ORIGIN_COINCIDENT and any(
                        other.kind == PROJECTED_ORIGIN_COINCIDENT and other.reference != target.reference
                        and abs(math.sqrt(distances[index]) - math.sqrt(distances[nearest])) <= 1e-8
                        for index, other in enumerate(targets) if distances[index] < tolerance**2):
                    return LinePlacement(target.point)
                return target

    if frame is None:
        return LinePlacement(base)
    contact = nearest_tangent_contact(raw, frame, overrides, curves, tolerance) if curves else None
    if contact is not None:
        point, curve = contact
        kind = 'tangent_line_arc' if curve.arc is not None else 'tangent_line_circle'
        return LinePlacement(point, kind, curve.names, curve.history, curve.guide(frame))
    if 'Angle' not in overrides:
        motion = raw - frame.origin
        raw_components = frame.components(raw)
        axis = int(abs(raw_components[1]) > abs(raw_components[0]))
        along, across = raw_components[axis], raw_components[1 - axis]
        inference = None
        axis_error = np.inf
        if abs(along) > 1e-9 and abs(across) <= min(tolerance, abs(along) * AXIS_SLOPE):
            inference = (frame.u, frame.v)[axis], ('horizontal', 'vertical')[axis], None
            axis_error = abs(across)
        relative = _relative_direction(raw, motion, frame, references, tolerance, axis_error)
        if relative is not None:
            inference = relative
        if inference is not None:
            direction, kind, reference = inference
            along = np.dot(motion, direction)
            snapped_along = np.dot(base - frame.origin, direction)
            length = overrides.get('Length', abs(snapped_along) if snapped_along * along > 0 else abs(along))
            if length > 1e-9:
                point = frame.origin + math.copysign(length, along) * direction
                if reference is not None:
                    return LinePlacement(point, kind, reference.names, reference.history, reference.points)
                return LinePlacement(point, kind)
    return LinePlacement(frame.resolved(base, overrides))
