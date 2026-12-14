"""Viewport markers for solved relationships, independent from Joint Origin visibility."""

import math

import numpy as np
import pyvista as pv

from UI.model.component_graph import (BALL_JOINT_KIND, CYLINDRICAL_JOINT_KIND, PIN_SLOT_JOINT_KIND,
                                      PLANAR_JOINT_KIND, REVOLUTE_JOINT_KIND, RIGID_GROUP_KIND, SLIDER_JOINT_KIND)
from UI.model.joint_relationships import describe_joint_relationships

JOINT_SYMBOL_PREFIX = 'assembly-joint-symbol-'


def symbol_mesh(row, size):
    """Build a world-space native frame symbol and link distinct endpoint centers."""
    segments = []
    frame = row.endpoints[-1].frame
    center = np.asarray(tuple(frame.origin))
    x, y, z = (np.asarray(tuple(getattr(frame, f'{axis}_dir'))) for axis in 'xyz')

    def loop(points):
        segments.extend(zip(points, (*points[1:], points[0]), strict=True))

    def ring(u, v, radius=.72):
        loop([center + size * radius * (math.cos(a) * u + math.sin(a) * v)
              for a in np.linspace(0., 2. * math.pi, 32, endpoint=False)])

    def slide(axis, wing):
        low, high = center - size * axis, center + size * axis
        segments.append((low, high))
        for cap, sign in ((low, 1.), (high, -1.)):
            tip = cap + size * .28 * sign * axis
            segments.extend((cap, tip + size * .15 * side * wing) for side in (-1., 1.))

    if row.kind in (REVOLUTE_JOINT_KIND, CYLINDRICAL_JOINT_KIND, PIN_SLOT_JOINT_KIND, BALL_JOINT_KIND):
        ring(x, y)
    if row.kind in (SLIDER_JOINT_KIND, CYLINDRICAL_JOINT_KIND):
        slide(z, x)
    elif row.kind == PIN_SLOT_JOINT_KIND:
        station_x = np.asarray(tuple(row.endpoints[0].frame.x_dir))
        slide(station_x, z)
    elif row.kind == PLANAR_JOINT_KIND:
        loop([center + size * (.75 * a * x + .75 * b * y) for a, b in ((1, 1), (-1, 1), (-1, -1), (1, -1))])
        slide(x, y)
        slide(y, x)
    elif row.kind == BALL_JOINT_KIND:
        ring(y, z)
        ring(z, x)
    elif row.kind not in (REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND, CYLINDRICAL_JOINT_KIND):
        loop([center + size * .63 * direction for direction in (x, y, -x, -y)])
        segments.append((center - .7 * size * z, center + .7 * size * z))
    station = np.asarray(tuple(row.endpoints[0].frame.origin))
    for endpoint in row.endpoints[1:]:
        moving = np.asarray(tuple(endpoint.frame.origin))
        if np.linalg.norm(moving - station) > 1.e-7:
            segments.append((station, moving))
        if row.kind == RIGID_GROUP_KIND:
            u, v = np.asarray(tuple(endpoint.frame.x_dir)), np.asarray(tuple(endpoint.frame.y_dir))
            segments.extend(((moving - .4 * size * u, moving + .4 * size * u),
                             (moving - .4 * size * v, moving + .4 * size * v)))
    points = np.asarray(segments, dtype=float).reshape(-1, 3)
    return pv.PolyData(points, lines=np.c_[np.full(len(segments), 2), np.arange(len(points)).reshape(-1, 2)])


class JointSymbols:
    def __init__(self):
        self.intent = set()
        self.rows = {}
        self.actors = {}
        self.graph = self.results = self.plotter = self.highlighted = None

    def sync(self, graph, plotter, *, force=False):
        results = graph.results if graph is not None else None
        if not force and graph is self.graph and results is self.results and plotter is self.plotter:
            return False
        changed = bool(self.actors)
        self.clear_actors()
        self.graph, self.results, self.plotter = graph, results, plotter
        self.rows = describe_joint_relationships(graph)
        for key in self.intent:
            self._paint(key)
        return changed or bool(self.actors)

    def clear_actors(self):
        if self.plotter is not None and not getattr(self.plotter, '_closed', False):
            for key in self.actors:
                self.plotter.remove_actor(f'{JOINT_SYMBOL_PREFIX}{key}', render=False)
        self.actors.clear()
        self.highlighted = None

    def reset(self):
        self.clear_actors()
        self.intent.clear()
        self.rows.clear()
        self.graph = self.results = self.plotter = None

    def _paint(self, key):
        if key in self.actors or self.plotter is None or getattr(self.plotter, '_closed', False):
            return
        row = self.rows.get(key)
        if row is None or not row.endpoints:
            return
        bodies = self.graph.latest_solid.solids()
        scale = max(bodies[index].bounding_box().diagonal for index in row.bodies)
        mesh = symbol_mesh(row, max(.2, min(12., .13 * scale)))
        actor = self.plotter.add_mesh(mesh, name=f'{JOINT_SYMBOL_PREFIX}{key}', line_width=2.5,
                                      color='#62c9ff', pickable=False, reset_camera=False, render=False)
        actor.SetUseBounds(False)
        self.actors[key] = actor

    def set_visible(self, key, visible):
        if visible and key in self.rows and self.rows[key].endpoints:
            self.intent.add(key)
            self._paint(key)
        elif not visible:
            self.intent.discard(key)
            if key in self.actors:
                self.plotter.remove_actor(f'{JOINT_SYMBOL_PREFIX}{key}', render=False)
                self.actors.pop(key)
            if self.highlighted == key:
                self.highlighted = None

    def highlight(self, key):
        if key not in self.actors:
            key = None
        if key == self.highlighted:
            return False
        if actor := self.actors.get(self.highlighted):
            actor.GetProperty().SetColor(.38, .79, 1.)
            actor.GetProperty().SetLineWidth(2.5)
        self.highlighted = key
        if actor := self.actors.get(key):
            actor.GetProperty().SetColor(1., .77, .24)
            actor.GetProperty().SetLineWidth(4.)
        return True
