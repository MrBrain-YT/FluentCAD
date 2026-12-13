"""Planar fit and control-point spline placement with transient preview geometry."""
import numpy as np
from OCP.Standard import Standard_Failure
from scipy.interpolate import BSpline

from UI.model.constraints import fit_spline
from UI.model.nurbs import nurbs_data
from UI.model.sketch_preview import SketchPreview
from UI.model.tools.Spline import PARAMETERS, Spline


class PlanarSpline(Spline):
    """Keep authored points provisional until the user finishes the curve."""

    MAX_POINTS = 100

    def __init__(self, plotter, sketch_data, manager, kind):
        if kind not in ('fit_spline', 'control_point_spline'):
            raise ValueError('Unsupported planar spline command.')
        super().__init__(plotter, sketch_data, manager, 'nurbs' if kind == 'control_point_spline' else kind)
        self.kind = kind
        self.degree = 5 if self.type == 'nurbs' else 3
        self.fit_closed = False
        self.geometry_ready = False  # The legacy capture and topology paths ignore provisional input.
        self.frame = SketchPreview(plotter, 'spline_control_frame_preview', color='#4ec9bd', line_width=1)
        self.closure = SketchPreview(plotter, 'spline_closure_preview', color='#4ec9bd', point=True)

    @property
    def minimum_points(self):
        return self.degree + 1 if self.type == 'nurbs' else 3

    def can_finish(self):
        return self.minimum_points <= len(self.points) <= self.MAX_POINTS

    def set_degree(self, degree):
        if self.type != 'nurbs' or type(degree) is not int or degree not in (3, 5):
            raise ValueError('Control point splines use degree 3 or 5.')
        if self.is_drawing and degree != self.degree:
            self.degree = degree
            self.draw_preview(position=self.points[-1] if self.points else None)

    def start(self):
        self.is_drawing = True
        self.track_sketch_click(on_plane=True)
        self.start_preview(self.draw_preview)

    def closes_at(self, raw):
        if self.type != 'fit_spline' or not self.can_finish():
            return False
        first = self.points[0]
        if np.linalg.norm(np.asarray(raw) - first) < 1e-8:
            return True
        renderer = self.plotter.renderer
        display = []
        for point in (first, raw):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            display.append(np.asarray(renderer.GetDisplayPoint()[:2]))
        ratio = getattr(self.plotter, 'devicePixelRatioF', lambda: 1.)()
        return np.linalg.norm(display[0] - display[1]) <= 7. * ratio

    def sample_preview(self, points, *, closed=False):
        if len(points) < self.minimum_points:
            return None
        if self.type == 'fit_spline':
            curve = fit_spline(points, closed=closed)
            stations = np.linspace(curve.x[0], curve.x[-1], max(97, 8 * len(points)))
            return curve(stations)
        coords, degree, knots, _ = nurbs_data(points, self.degree)
        return BSpline(knots, coords, degree)(PARAMETERS)

    def draw_preview(self, *args, position=None):
        if not self.is_drawing or not self.points:
            return
        raw = self.cursor_on_sketch() if position is None else position
        if raw is None:
            return
        closed = self.closes_at(raw)
        point = np.asarray(self.preview_point(raw), dtype=float)
        points = self.points
        if not closed and len(points) < self.MAX_POINTS and np.linalg.norm(point - points[-1]) >= 1e-6:
            points = [*points, point]
        try:
            curve = self.sample_preview(np.asarray(points), closed=closed)
        except ValueError:
            curve = None
        changed = self.show_preview(curve, 'spline_preview', render=False)
        frame = np.asarray(points) if self.type == 'nurbs' and len(points) >= 2 else None
        changed = self.frame.update(frame, render=False) or changed
        changed = self.closure.update([self.points[0]] if closed and curve is not None else None,
                                      render=False) or changed
        if changed:
            self.plotter.render()

    def on_click(self, position):
        if not self.is_drawing:
            return
        manager = self.sketch_instance
        if self.closes_at(position):
            self.finish_drawing(closed=True)
            return
        point = np.asarray(self.preview_point(position), dtype=float)
        if not np.isfinite(point).all():
            manager.status_callback('Choose a finite point on the sketch plane.')
            return
        if self.points and np.linalg.norm(point - self.points[-1]) < 1e-6:
            manager.status_callback('Choose a different point.')
            return
        if len(self.points) == self.MAX_POINTS:
            manager.status_callback('Finish the spline before adding more points.')
            return
        self.points.append(point)
        actor = self.plotter.add_points(point, point_size=10, pickable=False, reset_camera=False)
        self.render_obj['points'].append(actor)
        self.draw_preview(position=position)

    def finish_drawing(self, *, closed=False):
        manager = self.sketch_instance
        if not self.is_drawing or not self.can_finish():
            manager.status_callback(f'Spline requires at least {self.minimum_points} points.')
            return False
        if closed and self.type != 'fit_spline':
            return False
        try:
            if self.type == 'nurbs':
                _, _, knots, weights = nurbs_data(self.points, self.degree)
                self.knots, self.weights = knots.tolist(), weights.tolist()
            else:
                fit_spline(self.points, closed=closed)
            self.fit_closed = closed
            self.geometry_ready = True
            if manager.history_edit_id is None:
                manager.promote_current_sketch()
            else:
                manager.flush_history_tools()
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.geometry_ready = self.fit_closed = False
            manager.status_callback(str(exc))
            return False
        self.stop_drawing()
        manager.active_tool = None
        manager.status_callback('Closed fit-point spline created.' if closed else 'Spline created.')
        return True

    def stop_drawing(self, *args):
        self.frame.close(render=False)
        self.closure.close(render=False)
        super().stop_drawing(*args)
        self.plotter.render()
