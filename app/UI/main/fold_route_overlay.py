"""Transient, non-pickable native hinge highlights during texture review."""

import numpy as np
import pyvista as pv


class FoldRouteOverlay:
    ACTOR_NAME = 'texture_fold_route_review'

    def __init__(self, plotter):
        self.plotter = plotter
        self.actor = None
        self.segments = ()

    def show(self, segments):
        segments = tuple(segments)
        if segments == self.segments:
            return
        self._remove()
        if segments:
            points = np.asarray(segments, dtype=np.float64).reshape(-1, 3)
            lines = np.column_stack((np.full(len(segments), 2), np.arange(len(points)).reshape(-1, 2)))
            mesh = pv.PolyData(points, lines=lines.reshape(-1))
            self.actor = self.plotter.add_mesh(
                mesh, name=self.ACTOR_NAME, color='#ffc166', line_width=5, render_lines_as_tubes=True,
                lighting=False, show_scalar_bar=False, reset_camera=False, render=False, pickable=False,
            )
            self.actor.UseBoundsOff()
            self.segments = segments
        self.plotter.render()

    def _remove(self):
        if self.actor is not None:
            self.plotter.remove_actor(self.actor, render=False)
        self.actor = None
        self.segments = ()

    def clear(self):
        if self.actor is not None:
            self._remove()
            self.plotter.render()
