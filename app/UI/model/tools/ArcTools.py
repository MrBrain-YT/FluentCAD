"""Circular and elliptical arc tools based on center and axes."""
import numpy as np
from UI.model.types import SkecthObj
from UI.model.tools.Ellipse import Ellipse
from UI.model.sketch_preview import arc_points
from UI.model.sketch_pointer_input import SketchPointerInput


def centered_arc_points(center, start, end, normal):
    center, start, end = (np.asarray(p, dtype=float) for p in (center, start, end))
    normal = np.asarray(normal, dtype=float)
    normal_length = np.linalg.norm(normal)
    if normal_length < 1e-9:
        raise ValueError('Sketch plane has no normal.')
    normal = normal / normal_length
    first = start - center
    first -= np.dot(first, normal) * normal
    radius = np.linalg.norm(first)
    last = end - center
    last -= np.dot(last, normal) * normal
    if radius < 1e-6 or np.linalg.norm(last) < 1e-6:
        raise ValueError('Arc radius and end direction must be non-zero.')
    x_axis = first / radius
    y_axis = np.cross(normal, x_axis)
    angle = np.arctan2(np.dot(last, y_axis), np.dot(last, x_axis)) % (2 * np.pi)
    if angle < 1e-6 or 2 * np.pi - angle < 1e-6:
        raise ValueError('Arc start and end must be different.')
    middle = center + radius * (np.cos(angle / 2) * x_axis + np.sin(angle / 2) * y_axis)
    final = center + radius * (np.cos(angle) * x_axis + np.sin(angle) * y_axis)
    return [center + first, final, middle]


class CenterArc(SkecthObj):
    def __init__(self, plotter, sketch_data, sketch_instance):
        super().__init__(plotter, sketch_data, sketch_instance, {'points': [], 'lines': []})
        self.type = 'curve'
        self.clicks = []
        self.center = None

    def start(self):
        self.is_drawing = True
        self.track_sketch_click()
        self.start_preview(self.draw_preview)
        self.sketch_instance.status_callback('Arc: select center, start, then end (counterclockwise).')

    def numeric_input(self):
        manager = self.sketch_instance
        if not self.is_drawing or not self.clicks:
            return None
        if len(self.clicks) == 1:
            return SketchPointerInput(self.clicks[0], manager.u_axis, manager.v_axis, ('Radius',))
        if len(self.clicks) == 2:
            axis = self.clicks[1] - self.clicks[0]
            length = np.linalg.norm(axis)
            if length > 1e-6:
                axis = axis / length
                return SketchPointerInput(self.clicks[0], axis, np.cross(manager.active_normal, axis), ('Angle',))

    def draw_preview(self, *args, position=None):
        if not self.is_drawing or not self.clicks:
            return
        point = self.preview_point(position)
        if point is None:
            return
        if len(self.clicks) == 1:
            self.show_preview([self.clicks[0], point])
            return
        normal = self.sketch_instance.active_normal
        try:
            start, end, through = centered_arc_points(*self.clicks, point, normal)
        except ValueError:
            self.show_preview(None)
        else:
            self.show_preview(arc_points(start, end, through, self.clicks[0], normal))

    def on_click(self, position):
        if not self.is_drawing:
            return
        point = self.sketch_point(position)
        if len(self.clicks) == 1 and np.linalg.norm(point - self.clicks[0]) < 1e-6:
            return
        self.clicks.append(point)
        if len(self.clicks) < 3:
            return
        try:
            self.points = centered_arc_points(*self.clicks, self.sketch_instance.active_normal)
        except ValueError as exc:
            self.clicks.pop()
            self.sketch_instance.status_callback(str(exc))
            return
        self.center = np.asarray(self.clicks[0])
        self.sketch_instance.redraw_sketch_geometry()
        self.stop_drawing()

    def stop_drawing(self, *args):
        self.is_drawing = False
        self.stop_preview()
        self.plotter.disable_picking()


class EllipseArc(Ellipse):
    def __init__(self, plotter, sketch_data, sketch_instance):
        super().__init__(plotter, sketch_data, sketch_instance)
        self.is_closed = False

    def on_click(self, position):
        if not self.is_drawing:
            return
        point = self.sketch_point(position)
        self.points.append(point)
        if len(self.points) == 3:
            try:
                self.update_ellipse_geometry(*self.points)
            except ValueError as exc:
                self.points.pop()
                self.sketch_instance.status_callback(str(exc))
                return
            self.sketch_instance.status_callback('Ellipse arc: select start and end directions.')
        elif len(self.points) in (4, 5):
            if np.linalg.norm(self.points[-1] - self.center) < 1e-6:
                self.points.pop()
                return
            angle = self.get_local_angle(self.points[-1])
            self.points[-1] = self.point_at_angle(angle)
            if len(self.points) == 4:
                self.start_angle = angle
            else:
                sweep = self.arc_sweep(point)
                if sweep is None:
                    self.points.pop()
                    self.sketch_instance.status_callback('Arc start and end must be different.')
                    return
                self.end_angle = self.start_angle + sweep
                self.sketch_instance.redraw_sketch_geometry()
                self.stop_drawing()

    def point_at_angle(self, angle):
        minor_axis = np.cross(self.sketch_instance.active_normal, self.major_axis_vector)
        return (self.center + self.major_radius * np.cos(angle) * self.major_axis_vector +
                self.minor_radius * np.sin(angle) * minor_axis)
