"""Interactive spline construction on the active sketch plane."""
import numpy as np
from scipy.interpolate import BSpline
from UI.model.constraints import fit_spline
from UI.model.nurbs import nurbs_data, periodic_nurbs_data
from UI.model.types import SkecthObj


PARAMETERS = np.linspace(0., 1., 97)
T = PARAMETERS[:, None]
BEZIER_BASIS = np.hstack(((1 - T)**3, 3 * T * (1 - T)**2, 3 * T**2 * (1 - T), T**3))


class Spline(SkecthObj):
    def __init__(self, plotter, sketch_data, sketch_instance, kind):
        super().__init__(plotter, sketch_data, sketch_instance, {'points':[], 'lines':[]})
        if kind not in ('spline','fit_spline','nurbs','periodic_nurbs'):
            raise ValueError('Unsupported spline type.')
        self.type = kind
        self.degree = 2
        self.weights, self.knots, self.spans = [], [], []

    def start(self):
        self.is_drawing = True
        self.track_sketch_click()
        self.start_preview(self.draw_preview)
        self.sketch_instance.status_callback('Click spline points. Enter finishes; Esc cancels the tool.')

    def draw_preview(self, *args, position=None):
        if not self.is_drawing or not self.points:
            return
        point = self.preview_point(position)
        if point is None:
            return
        points = self.points if np.linalg.norm(point - self.points[-1]) < 1e-6 else [*self.points, point]
        try:
            preview = self.sample_preview(np.asarray(points)) if len(points) > 1 else None
        except ValueError:
            preview = None
        self.show_preview(preview, 'spline_preview')

    def sample_preview(self, points):
        count = len(points)
        if self.type == 'spline':
            return BEZIER_BASIS @ points if count == 4 else points
        if count < 3:
            return points
        if self.type == 'fit_spline':
            return fit_spline(points)(PARAMETERS * (count - 1))
        degree = min(3, count - 1)
        if self.type == 'nurbs':
            points, degree, knots, _ = nurbs_data(points, degree)
        else:
            points, degree, knots, _ = periodic_nurbs_data(points, degree, np.ones(count))
        start, end = knots[degree], knots[-degree - 1]
        return BSpline(knots, points, degree)(start + PARAMETERS * (end - start))

    def sync_parameters(self):
        count = len(self.points)
        if count < 3: return
        self.degree = min(3, count-1)
        self.weights = [1.] * count
        self.knots = [0.]*(self.degree+1) + [i/(count-self.degree) for i in range(1,count-self.degree)] + [1.]*(self.degree+1)
        self.spans = [1.] * count

    def on_click(self, position):
        if not self.is_drawing: return
        point, _ = self.sketch_instance.get_snapped_pos(position)
        if self.points and np.linalg.norm(np.asarray(point)-self.points[-1]) < 1e-6:
            self.sketch_instance.status_callback('Choose a different point.')
            return
        self.points.append(np.asarray(point,dtype=float))
        self.render_obj['points'].append(self.plotter.add_points(point, point_size=10))
        self.sync_parameters()
        minimum = 4 if self.type == 'spline' else 3
        if len(self.points) >= minimum:
            try:
                self.sketch_instance.redraw_sketch_geometry()
            except (ValueError, RuntimeError) as exc:
                self.sketch_instance.status_callback(str(exc))
            if self.type == 'spline' and len(self.points) == 4:
                self.finish_drawing()

    def finish_drawing(self):
        minimum = 4 if self.type == 'spline' else 3
        if len(self.points) < minimum:
            self.sketch_instance.status_callback(f'Spline requires at least {minimum} points.')
            return False
        self.stop_drawing()
        manager = self.sketch_instance
        try:
            if manager.history_edit_id is None:
                manager.promote_current_sketch()
            else:
                manager.flush_history_tools()
            manager.active_tool = None
            manager.status_callback('Spline created. Drag its points or use NURBS parameters.')
            return True
        except Exception as exc:
            manager.status_callback(str(exc))
            return False

    def stop_drawing(self, *args):
        self.is_drawing = False
        self.stop_preview()
        self.plotter.disable_picking()
