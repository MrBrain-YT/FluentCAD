"""Endpoint references and exact tangent previews for three-point arcs."""
from dataclasses import dataclass

import numpy as np

from UI.model.sketch_preview import arc_points, arc_sweep


@dataclass(frozen=True)
class ArcStartSupport:
    points: tuple
    names: tuple[str, ...]
    endpoint: int
    direction: np.ndarray
    history: bool
    center: np.ndarray | None = None

    @property
    def point(self):
        return self.points[self.endpoint]

    def guide(self, normal):
        if self.center is None:
            return self.points
        return arc_points(*self.points, self.center, normal)


def arc_start_supports(lines, curves, normal):
    for line in lines:
        for endpoint, direction in enumerate((-line.direction, line.direction)):
            yield ArcStartSupport(line.points, line.names, endpoint, direction, line.history)
    for curve in curves:
        if curve.arc is None:
            continue
        sweep = arc_sweep(*curve.arc, curve.center, normal)
        for endpoint, sign in enumerate((-np.sign(sweep), np.sign(sweep))):
            radial = curve.arc[endpoint] - curve.center
            direction = sign * np.cross(normal, radial / curve.radius)
            yield ArcStartSupport(curve.arc, curve.names, endpoint, direction, curve.history, curve.center)


def nearest_arc_start(position, supports, tolerance):
    if not supports:
        return ()
    points = np.asarray([support.point for support in supports])
    distances = np.linalg.norm(points - position, axis=1)
    nearest = distances.argmin()
    if distances[nearest] >= tolerance:
        return ()
    # Several entities can share the joint. The third click identifies which tangent to use.
    coincident = np.flatnonzero(np.linalg.norm(points - points[nearest], axis=1) <= 1e-7)
    return tuple(supports[index] for index in coincident)


def tangent_arc_axes(start, end, normal, support):
    chord = end - start
    length = np.linalg.norm(chord)
    across = np.cross(normal, support.direction)
    height = np.dot(chord, across)
    if abs(height) <= 1e-9 * length:
        return None
    center = start + length**2 / (2 * height) * across
    first = start - center
    # Choose the sweep whose derivative leaves the existing endpoint in its outgoing direction.
    second = np.cross(normal, first)
    if np.dot(second, support.direction) < 0:
        second = -second
    sweep = np.arctan2(np.dot(end - center, second), np.dot(end - center, first)) % (2 * np.pi)
    return center, first, second, sweep


def arc_tangent_point(start, end, cursor, normal, supports, tolerance):
    best_distance = tolerance
    best = None
    for support in supports:
        axes = tangent_arc_axes(start, end, normal, support)
        if axes is None:
            continue
        center, first, second, sweep = axes
        angle = np.arctan2(np.dot(cursor - center, second), np.dot(cursor - center, first)) % (2 * np.pi)
        error = abs(np.linalg.norm(cursor - center) - np.linalg.norm(first))
        if error < best_distance and 1e-8 < angle < sweep - 1e-8:
            through = center + np.cos(angle) * first + np.sin(angle) * second
            best_distance, best = error, (through, center, normal, support)
    return best
