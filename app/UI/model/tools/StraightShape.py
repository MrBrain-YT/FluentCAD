"""Interactive straight-edged sketch shapes."""
import numpy as np
import pyvista as pv

from UI.model.types import SkecthObj
from UI.model.sketch_pointer_input import POLYGON_DIAMETER_FIELDS, SketchPointerInput


POLYGON_KINDS = ('polygon', 'circumscribed_polygon', 'edge_polygon')


def shape_points(kind, clicks, center, u_axis, v_axis, sides=6):
    """Return a closed polyline in world space, or None for a degenerate shape."""
    local = [np.array([np.dot(p - center, u_axis), np.dot(p - center, v_axis)])
             for p in map(np.asarray, clicks)]
    a, b = local[:2]
    if kind == 'midpoint_line':
        result = [2 * a - b, b]
    elif kind == 'rectangle':
        result = [a, np.array([b[0], a[1]]), b, np.array([a[0], b[1]])]
    elif kind == 'center_rectangle':
        d = b - a
        result = [a - d, a + [-d[0], d[1]], a + d, a + [d[0], -d[1]]]
    elif kind == 'three_point_rectangle':
        edge = b - a
        length = np.linalg.norm(edge)
        if length < 1e-9:
            return None
        perpendicular = np.array([-edge[1], edge[0]]) / length
        height = np.dot(local[2] - a, perpendicular)
        result = [a, b, b + height * perpendicular, a + height * perpendicular]
    elif kind in POLYGON_KINDS:
        if sides < 3:
            raise ValueError('A polygon needs at least three sides.')
        if kind == 'edge_polygon':
            edge = b - a
            length = np.linalg.norm(edge)
            if length < 1e-9:
                return None
            midpoint = (a + b) / 2
            polygon_center = midpoint + np.array([-edge[1], edge[0]]) / (2 * np.tan(np.pi / sides))
            radius_vector = a - polygon_center
        else:
            polygon_center = a
            radius_vector = b - a
        angle = np.arctan2(radius_vector[1], radius_vector[0])
        radius = np.linalg.norm(radius_vector)
        if kind == 'circumscribed_polygon':
            radius /= np.cos(np.pi / sides)
            angle += np.pi / sides
        result = [polygon_center + radius * np.array([np.cos(angle + 2 * np.pi * i / sides),
                                                        np.sin(angle + 2 * np.pi * i / sides)])
                  for i in range(sides)]
    else:
        raise ValueError(kind)
    if any(np.linalg.norm(result[(i + 1) % len(result)] - result[i]) < 1e-9
           for i in range(len(result) if kind != 'midpoint_line' else 1)):
        return None
    if kind != 'midpoint_line':
        result.append(result[0])
    return [center + point[0] * u_axis + point[1] * v_axis for point in result]


class StraightShape(SkecthObj):
    def __init__(self, plotter, sketch_data, sketch_instance, kind, sides=6):
        super().__init__(plotter, sketch_data, sketch_instance, {'points': [], 'lines': []})
        self.type = 'line'
        self.kind = kind
        self.sides = sides
        self.clicks = []
        self.last_preview_position = None

    def start(self):
        self.is_drawing = True
        self.track_sketch_click()
        self.start_preview(self.draw_preview)

    def numeric_input(self):
        if not self.is_drawing or not self.clicks:
            return None
        manager = self.sketch_instance
        u, v = manager.u_axis, manager.v_axis
        if self.kind in POLYGON_DIAMETER_FIELDS:
            display = 'Inscribed diameter' if self.kind == 'circumscribed_polygon' and self.sides % 2 else None
            return SketchPointerInput(self.clicks[0], u, v, (POLYGON_DIAMETER_FIELDS[self.kind],),
                                      scale=2., display_name=display)
        if self.kind == 'edge_polygon':
            return SketchPointerInput(self.clicks[0], u, v, ('Length', 'Angle'))
        if self.kind in ('rectangle', 'center_rectangle'):
            return SketchPointerInput(self.clicks[0], u, v, ('Width', 'Height'),
                                      scale=2 if self.kind == 'center_rectangle' else 1)
        if self.kind == 'three_point_rectangle':
            if len(self.clicks) == 1:
                return SketchPointerInput(self.clicks[0], u, v, ('Width',))
            edge = self.clicks[1] - self.clicks[0]
            direction = edge / np.linalg.norm(edge)
            return SketchPointerInput(self.clicks[0], direction, np.cross(np.cross(u, v), direction), ('Height',))

    def set_sides(self, count):
        if self.kind not in POLYGON_KINDS or not self.is_drawing or type(count) is not int or not 3 <= count <= 128:
            return False
        if self.sides != count:
            changed_diameter_stage = self.kind in POLYGON_DIAMETER_FIELDS and self.sides % 2 != count % 2
            self.sides = count
            if changed_diameter_stage:
                # The arity changes, but the typed diameter still sizes
                # the same circumscribed or inscribed circle.
                callback = getattr(self.sketch_instance, 'sketch_activity_callback', None)
                if callback is not None:
                    callback()
            if self.last_preview_position is not None:
                self.draw_preview(position=self.last_preview_position)
        return True

    def draw_preview(self, *_args, position=None):
        if not self.is_drawing or not self.clicks:
            return
        manager = self.sketch_instance
        raw = self.cursor_on_sketch() if position is None else position
        if raw is None:
            return
        position = self.preview_point(raw)
        if position is None:
            return
        self.last_preview_position = raw
        if self.kind == 'three_point_rectangle' and len(self.clicks) == 1:
            points = [self.clicks[0], position] if np.linalg.norm(position - self.clicks[0]) > 1e-9 else None
        else:
            points = shape_points(self.kind, [*self.clicks, position], manager.active_center,
                                  manager.u_axis, manager.v_axis, self.sides)
        self.show_preview(points, 'straight_shape_preview')

    def on_click(self, position):
        if not self.is_drawing:
            return
        point = self.sketch_point(position)
        if (self.kind == 'three_point_rectangle' and len(self.clicks) == 1
                and np.linalg.norm(point - self.clicks[0]) < 1e-9):
            return
        self.clicks.append(point)
        needed = 3 if self.kind == 'three_point_rectangle' else 2
        if len(self.clicks) < needed:
            return
        m = self.sketch_instance
        points = shape_points(self.kind, self.clicks, m.active_center, m.u_axis, m.v_axis, self.sides)
        if points is None:
            self.clicks.pop()
            return
        self.points = points
        self.sketch_instance.redraw_sketch_geometry()
        self.stop_drawing()

    def stop_drawing(self, *args):
        self.is_drawing = False
        self.stop_preview()
        self.plotter.disable_picking()
