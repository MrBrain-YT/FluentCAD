"""Find contact points for a line drawn toward a circle or circular arc."""
from dataclasses import dataclass

import numpy as np

from UI.model.sketch_preview import arc_points, oval_points
from utils.utils import find_circle_center


@dataclass(frozen=True)
class TangentCurve:
    center: np.ndarray
    radius: float
    names: tuple[str, ...]
    history: bool
    arc: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None

    @classmethod
    def from_tool(cls, tool, names, *, history=False):
        if tool.type == 'circle':
            if tool.center is not None and tool.radius and tool.radius > 1e-6:
                return cls(np.asarray(tool.center), tool.radius, tuple(names), history)
        elif tool.type == 'curve' and len(tool.points) >= 3:
            arc = tuple(np.asarray(point) for point in tool.points[:3])
            try:
                center, radius, _ = find_circle_center(*arc)
            except ValueError:
                return None
            return cls(center, radius, tuple(names), history, arc)
        return None

    def contains_contact(self, point, normal):
        if self.arc is None:
            return True
        start, end, through = self.arc
        chord = end - start
        across = np.cross(normal, chord / np.linalg.norm(chord))
        side = np.copysign(1., np.dot(through - start, across))
        return side * np.dot(point - start, across) >= -1e-7

    def guide(self, frame):
        if self.arc is None:
            return oval_points(self.center, self.radius * frame.u, self.radius * frame.v)
        return arc_points(*self.arc, self.center, np.cross(frame.u, frame.v))


def circle_center_name(tool_index):
    return f'C{tool_index + 1}.center'


def arc_point_names(tool_index):
    return tuple(f'A{tool_index + 1}.P{i}' for i in range(1, 4))


def draft_tangent_curves(tools):
    for index, tool in enumerate(tools):
        if tool.type not in ('circle', 'curve'):
            continue
        names = (circle_center_name(index),) if tool.type == 'circle' else arc_point_names(index)
        curve = TangentCurve.from_tool(tool, names)
        if curve is not None:
            yield curve


def nearest_tangent_contact(raw, frame, overrides, curves, tolerance):
    normal = np.cross(frame.u, frame.v)
    best_distance = tolerance
    best = None
    for curve in curves:
        if abs(np.linalg.norm(raw - curve.center) - curve.radius) >= best_distance:
            continue
        offset = frame.origin - curve.center
        distance = np.linalg.norm(offset)
        if distance <= curve.radius + 1e-9:
            continue
        direction = offset / distance
        cosine = curve.radius / distance
        along = cosine * direction
        across = np.sqrt(1 - cosine**2) * np.cross(normal, direction)
        for radial in (along + across, along - across):
            point = curve.center + curve.radius * radial
            error = np.linalg.norm(point - raw)
            if (error < best_distance and curve.contains_contact(point, normal)
                    and np.linalg.norm(frame.resolved(point, overrides) - point) <= 1e-7):
                best_distance, best = error, (point, curve)
    return best
