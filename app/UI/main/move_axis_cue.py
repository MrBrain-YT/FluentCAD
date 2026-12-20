"""Nonpickable line and positive rotation direction for reviewed Move axes."""

import numpy as np
import pyvista as pv


class MoveAxisCue:
    def __init__(self, manager):
        self.manager = manager
        self.actor = None
        self.key = None

    def show(self, axis, shape, reverse):
        point = np.asarray(tuple(axis.position))
        direction = np.asarray(tuple(axis.direction)) * (-1. if reverse else 1.)
        bounds = shape.bounding_box()
        midpoint = np.asarray(tuple((bounds.min + bounds.max) / 2))
        span = np.clip(bounds.diagonal * .28, 2., 1e5)
        # Keep the direction marker near the model even for an axis defined
        # by a distant datum point on the very same infinite support line.
        center = point + direction * np.dot(midpoint - point, direction)
        key = tuple(center), tuple(direction), float(span)
        if key == self.key:
            return
        self.clear()
        normal = np.eye(3)[np.argmin(np.abs(direction))]
        normal = np.cross(direction, normal)
        normal /= np.linalg.norm(normal)
        tail, tip = center - direction * span, center + direction * span
        stem = tip - direction * (span * .21)
        left, right = stem + normal * (span * .12), stem - normal * (span * .12)
        mesh = pv.lines_from_points(np.array([tail, tip, left, tip, right]))
        self.actor = self.manager._highlight_geometry(mesh, '#f2a832', width=3)
        self.key = key

    def clear(self):
        if self.actor is not None:
            self.manager.highlight_renderer.RemoveActor(self.actor)
            self.actor = None
        self.key = None
