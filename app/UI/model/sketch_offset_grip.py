"""One exact perpendicular distance grip, independent of the draft commit."""
import math

import build123d as cad
import numpy as np
import pyvista as pv

from UI.model.sketch_offset import build_offset_sides, offset_source_name


class OffsetDistanceGrip:
    def __init__(self, manager, entry, sketch):
        self.manager, self.entry, self.sketch = manager, entry, sketch
        self.edge = self.base = self.normal = None
        self.actor = self.guide = None
        if entry.get('holes') or entry.get('spans') or len(entry['sources']) != 1:
            return
        name, reverse = entry['sources'][0]
        corners = {key for key, _ in sketch.corner_edges}
        candidates = [curve for actor, (index, token, curve, _) in manager.history_segment_actors.items()
                      if actor.GetVisibility() and (
                          (index < 0 and token in corners and token == name) or
                          (index >= 0 and offset_source_name(sketch.entities[index], token) == name))]
        if len(candidates) != 1 or candidates[0].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE):
            return
        self.edge = candidates[0]
        directed = self.edge.reversed() if reverse else self.edge
        self.base = np.asarray(tuple(directed.position_at(.5)))
        if directed.is_closed:
            direction = (directed.position_at(.5) - directed.arc_center).normalized()
        else:
            direction = sketch.plane.z_dir.cross(directed.tangent_at(.5)).normalized()
        self.normal = np.asarray(tuple(direction))

    def show(self, distance):
        if self.edge is None or not math.isfinite(distance):
            self.hide()
            return
        plotter = self.manager.plotter
        tip = self.base + self.normal * distance
        if self.actor is None:
            self.guide = plotter.add_mesh(pv.Line(self.base, tip), color='#c58524', line_width=2,
                                          pickable=False, reset_camera=False, render=False)
            self.actor = plotter.add_points(np.zeros((1, 3)), color='#d36821', point_size=14,
                                            pickable=False, reset_camera=False, render=False)
        else:
            self.guide.mapper.dataset.points = np.asarray([self.base, tip])
        self.actor.SetPosition(*tip)

    def hit(self):
        if self.actor is None:
            return False
        plotter = self.manager.plotter
        renderer = plotter.renderer
        renderer.SetWorldPoint(*self.actor.GetPosition(), 1.)
        renderer.WorldToDisplay()
        position = renderer.GetDisplayPoint()
        if not 0 <= position[2] <= 1:
            return False
        ratio = getattr(plotter, 'devicePixelRatioF', lambda: 1.)()
        return np.linalg.norm(np.asarray(position[:2]) - plotter.iren.get_event_position()) <= 9. * max(1., ratio)

    def pointer(self):
        pointer = self.manager._screen_to_sketch_plane()
        if pointer is None or not np.isfinite(pointer).all():
            raise ValueError('The pointer is not on the sketch plane.')
        signed = float(np.dot(np.asarray(pointer) - self.base, self.normal))
        return abs(signed) if self.entry.get('both_sides') else signed

    def geometry(self, distance):
        name, _ = self.entry['sources'][0]
        return build_offset_sides(self.sketch.plane, {name: self.edge}, self.entry['sources'], distance,
                                  expected_closed=self.entry.get('closed'), join=self.entry.get('join', 'auto'),
                                  both_sides=self.entry.get('both_sides', False),
                                  match_topology=self.entry.get('match_topology', False))

    def hide(self):
        for actor in (self.actor, self.guide):
            if actor is not None:
                self.manager.plotter.remove_actor(actor, render=False)
        self.actor = self.guide = None
