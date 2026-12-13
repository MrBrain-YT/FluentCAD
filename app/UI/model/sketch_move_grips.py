"""Planar Move / Copy arrows and orbit grip, anchored to the transformed pivot."""
import math

import numpy as np
import pyvista as pv

from UI.model.sketch_viewport_grips import ViewportDraftGrips, draft_grip


class SketchMoveGrips(ViewportDraftGrips):
    def rebuild(self, plane, pivot, displacement, angle):
        if self.controls is None:
            return
        origin = np.asarray(tuple(plane.from_local_coords((*pivot, 0.))))
        u, v, n = (np.asarray(tuple(direction)) for direction in (plane.x_dir, plane.y_dir, plane.z_dir))
        dx, dy = displacement
        # The arrows stay in the coordinate frame of X/Y offsets and follow
        # the transformed pivot rather than the old center or the model origin.
        anchor = origin + u * dx + v * dy
        scale = self.screen_size(anchor, plane, 36.)
        world_limit = 1_000_000.
        rotation = math.radians(angle)
        radius = 1.15 * scale
        arc_station = math.radians(47.) + rotation
        rotation_point = lambda t: anchor + (math.cos(t) * u + math.sin(t) * v) * radius
        grips = [
            draft_grip('free', anchor, anchor, (dx, dy), -world_limit, world_limit, (tuple(u), tuple(v))),
            draft_grip('move_x', anchor + u * scale, anchor, dx, -world_limit, world_limit, u),
            draft_grip('move_y', anchor + v * scale, anchor, dy, -world_limit, world_limit, v),
            # No radial guide to the rotation handle: draw only the arc below.
            draft_grip('rotation', rotation_point(arc_station), anchor, angle, -360., 360., n),
        ]
        self.draw(grips, {}, {'free': 'move_plane', 'move_x': 'move_axis_x', 'move_y': 'move_axis_y',
                              'rotation': 'pattern_sweep'},
                  colors={'move_x': '#d9574d', 'move_y': '#46a166', 'rotation': None})
        if 'rotation' in self.grips:
            vertices = np.asarray([rotation_point(t) for t in np.linspace(arc_station - .53, arc_station + .53, 24)])
            arc = pv.PolyData(vertices)
            arc.lines = np.asarray([len(vertices), *range(len(vertices))])
            self.line(arc, '#398ac1')
