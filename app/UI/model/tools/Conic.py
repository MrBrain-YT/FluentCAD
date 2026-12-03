"""Draw a conic from its endpoints, control vertex and rho."""
from dataclasses import dataclass

import numpy as np

from UI.model.sketch_conic import CONIC_KNOTS, conic_samples, conic_weight
from UI.model.types import SkecthObj


@dataclass(frozen=True)
class ConicRhoInput:
    origin: np.ndarray
    direction: np.ndarray
    fields = ('Rho',)

    def measured(self, position):
        rho = np.dot(position - self.origin, self.direction) / np.dot(self.direction, self.direction)
        return {'Rho': float(np.clip(rho, .01, .99))}


class Conic(SkecthObj):
    type = 'nurbs'
    kind = 'conic'
    degree = 2
    knots = CONIC_KNOTS
    confirm_preview = True

    def __init__(self, plotter, sketch_data, sketch_instance):
        super().__init__(plotter, sketch_data, sketch_instance, {'points': [], 'lines': []})
        self.clicks = []
        self.weights = []
        self.rho = None
        self.rho_expression = None

    def start(self):
        self.is_drawing = True
        self.track_sketch_click(on_plane=True)
        self.start_preview(self.draw_preview)

    def numeric_input(self):
        if self.is_drawing and len(self.clicks) == 3:
            start, end, vertex = self.clicks
            midpoint = (start + end) / 2
            return ConicRhoInput(midpoint, vertex - midpoint)
        return None

    @staticmethod
    def valid_vertex(start, end, vertex):
        return np.linalg.norm(np.cross(end - start, vertex - start)) > 1e-6 * np.linalg.norm(end - start)

    def draw_preview(self, *args, position=None):
        if not self.is_drawing or not self.clicks:
            return
        position = self.cursor_on_sketch() if position is None else position
        if position is None:
            return
        snapped, _ = self.sketch_instance.get_snapped_pos(position)
        points = None
        if len(self.clicks) == 1:
            points = [self.clicks[0], snapped]
        elif len(self.clicks) == 2:
            start, end = self.clicks
            if self.valid_vertex(start, end, snapped):
                points = conic_samples(start, snapped, end, .5)
        else:
            start, end, vertex = self.clicks
            frame = self.numeric_input()
            callback = getattr(self.sketch_instance, 'sketch_pointer_callback', None)
            if callback is not None:
                callback(self, frame, position, position)
            rho = self.precision_values.get('Rho', frame.measured(position)['Rho'])
            points = conic_samples(start, vertex, end, rho)
        self.show_preview(points, 'conic_preview')

    def on_click(self, position):
        if not self.is_drawing:
            return
        frame = self.numeric_input()
        if frame is not None:
            start, end, vertex = self.clicks
            rho = self.precision_values.get('Rho', frame.measured(position)['Rho'])
            self.rho = rho
            self.weights = [1., conic_weight(rho), 1.]
            self.rho_expression = self.precision_expressions.get('Rho')
            self.points.extend((start, vertex, end))
            self.sketch_instance.redraw_sketch_geometry()
            self.stop_drawing()
            return
        snapped, _ = self.sketch_instance.get_snapped_pos(position)
        snapped = np.asarray(snapped, dtype=float)
        if len(self.clicks) == 1 and np.linalg.norm(snapped - self.clicks[0]) < 1e-6:
            return
        if len(self.clicks) == 2 and not self.valid_vertex(*self.clicks, snapped):
            self.sketch_instance.status_callback('Choose a vertex outside the endpoint chord.')
            return
        self.clicks.append(snapped)
        self.render_obj['points'].append(self.plotter.add_points(snapped, point_size=10., reset_camera=False))

    def finish_drawing(self):
        position = self.cursor_on_sketch()
        if self.numeric_input() is not None and position is not None:
            self.place_sketch_point(position)

    def stop_drawing(self, *args):
        self.is_drawing = False
        self.stop_preview()
        self.plotter.disable_picking()
