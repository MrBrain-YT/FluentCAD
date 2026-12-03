import pyvista as pv
import numpy as np
from UI.model.types import SkecthObj
from UI.model.sketch_preview import oval_points
from UI.model.sketch_pointer_input import SketchPointerInput


def ellipse_axes(center, major_point, minor_point, normal):
    major = major_point - center
    cross = np.cross(normal, major)
    cross_length = np.linalg.norm(cross)
    if np.linalg.norm(major) < 1e-6 or cross_length < 1e-6:
        raise ValueError('Ellipse axes must have non-zero lengths.')
    minor_direction = cross / cross_length
    minor_radius = abs(np.dot(minor_point - center, minor_direction))
    if minor_radius < 1e-6:
        raise ValueError('Ellipse axes must have non-zero lengths.')
    return major, minor_radius * minor_direction


class Ellipse(SkecthObj):
    def __init__(self, plotter, sketch_data, sketch_instance):
        super().__init__(
            plotter=plotter,
            sketch_data=sketch_data,
            sketch_instance=sketch_instance,
            render_obj={
                "points": [],
                "lines": []
            }
        )
        self.type = "ellipse"
        self.center = None
        self.major_radius = None
        self.minor_radius = None
        self.major_axis_vector = None
        self.start_angle = 0.0
        self.end_angle = 2 * np.pi
        self.is_closed = True

    def create_arc(self):
        self.is_drawing = True
        self.track_sketch_click()
        self.start_preview(self.draw_preview)

    def numeric_input(self):
        manager = self.sketch_instance
        if not self.is_drawing:
            return None
        if len(self.points) == 1:
            return SketchPointerInput(self.points[0], manager.u_axis, manager.v_axis, ('Major radius', 'Angle'))
        if len(self.points) == 2:
            axis = self.points[1] - self.points[0]
            length = np.linalg.norm(axis)
            if length > 1e-6:
                axis = axis / length
                return SketchPointerInput(self.points[0], axis, np.cross(manager.active_normal, axis), ('Minor radius',))

    def draw_preview(self, *args, position=None):
        if not self.is_drawing or not self.points:
            return
        point = self.preview_point(position)
        if point is None:
            return
        center = self.points[0]
        if len(self.points) == 1:
            self.show_preview([center, point])
            return
        normal = self.sketch_instance.active_normal
        if len(self.points) == 2:
            try:
                major, minor = ellipse_axes(center, self.points[1], point, normal)
            except ValueError:
                self.show_preview(None)
                return
        else:
            major = self.major_radius * self.major_axis_vector
            minor = self.minor_radius * np.cross(normal, self.major_axis_vector)
        if len(self.points) == 4 and not self.is_closed:
            sweep = self.arc_sweep(point)
            points = oval_points(center, major, minor, self.start_angle, sweep) if sweep is not None else None
        else:
            points = oval_points(center, major, minor)
        self.show_preview(points)

    def on_click(self, pos):
        if not self.is_drawing: 
            return
        snapped_pos = self.sketch_point(pos)
        if len(self.points) == 1 and np.linalg.norm(snapped_pos - self.points[0]) < 1e-6:
            return
        
        self.points.append(snapped_pos)
        if len(self.points) == 1:
            self.render_obj["points"].append(self.plotter.add_points(snapped_pos, point_size=10.0))

        if len(self.points) == 3:
            try:
                self.update_ellipse_geometry(*self.points)
            except ValueError as exc:
                self.points.pop()
                self.sketch_instance.status_callback(str(exc))
                return
            self.sketch_instance.redraw_sketch_geometry()
            self.stop_drawing()

    def update_ellipse_geometry(self, center, p_major, p_minor):
        major, minor = ellipse_axes(center, p_major, p_minor, self.sketch_instance.active_normal)
        self.center = np.array(center)
        self.major_radius = np.linalg.norm(major)
        self.minor_radius = np.linalg.norm(minor)
        self.major_axis_vector = major / self.major_radius

    def arc_sweep(self, point):
        if np.linalg.norm(point - self.center) < 1e-6:
            return None
        sweep = (self.get_local_angle(point) - self.start_angle) % (2 * np.pi)
        return sweep if 1e-6 <= sweep <= 2 * np.pi - 1e-6 else None

    def create_arc_mesh(self, name=None, color="blue"):
        """Создает эллипс (замкнутый или дугу)"""
        if self.center is None or self.major_radius is None:
            return
        
        start = self.start_angle
        end = self.end_angle
        
        # Определяем разрешение
        resolution = max(64, int(self.major_radius * 50))
        
        if self.is_closed:
            # Замкнутый эллипс
            t = np.linspace(0, 2 * np.pi, resolution)
        else:
            # Дуга эллипса
            if end <= start:
                end += 2 * np.pi
            t = np.linspace(start, end, resolution)

        # Параметрическое уравнение эллипса
        x = self.major_radius * np.cos(t)
        y = self.minor_radius * np.sin(t)
        z = np.zeros_like(x)
        local_points = np.column_stack((x, y, z))

        # Матрица поворота для преобразования из локальной СК в мировую
        z_axis = np.array(self.sketch_instance.active_normal)
        x_axis = self.major_axis_vector
        y_axis = np.cross(z_axis, x_axis)
        
        rot_mat = np.eye(3)
        rot_mat[:, 0] = x_axis
        rot_mat[:, 1] = y_axis
        rot_mat[:, 2] = z_axis
        
        # Преобразуем точки в мировую СК
        world_points = (rot_mat @ local_points.T).T + self.center
        
        # Создаем линию
        poly = pv.PolyData()
        poly.points = world_points
        
        num_points = len(world_points)
        
        if self.is_closed:
            # Для замкнутой линии добавляем индекс первой точки в конец
            cells = np.arange(0, num_points, dtype=np.int_)
            cells = np.append(cells, 0)  # Замыкаем линию
            cells = np.insert(cells, 0, num_points + 1)  # +1 для замыкания
        else:
            # Для незамкнутой дуги
            cells = np.arange(0, num_points, dtype=np.int_)
            cells = np.insert(cells, 0, num_points)
        
        poly.lines = cells
        
        actor = self.plotter.add_mesh(
            poly, 
            color=color, 
            line_width=2,
            name=name
        )
        
        if name is None:
            self.render_obj["lines"] = [actor]

    def stop_drawing(self, *args):
        self.is_drawing = False
        self.stop_preview()
        self.plotter.disable_picking()
        
    def get_local_angle(self, point_3d):
        """Переводит 3D точку в локальный параметрический угол t эллипса."""
        vec = np.array(point_3d) - self.center
        z_axis = np.array(self.sketch_instance.active_normal)
        x_axis = self.major_axis_vector
        y_axis = np.cross(z_axis, x_axis)

        # Проекция вектора на локальные оси X и Y
        x = np.dot(vec, x_axis)
        y = np.dot(vec, y_axis)

        # В эллипсе x = a*cos(t), y = b*sin(t)
        # Поэтому t = atan2(y/b, x/a)
        angle = np.arctan2(y / self.minor_radius, x / self.major_radius)
        return angle % (2 * np.pi)    
    
    def set_arc_from_intersections(self, intersection_point1, intersection_point2, is_major_arc=False):
        """
        Устанавливает дугу эллипса между двумя точками пересечения.
        
        Args:
            intersection_point1: первая точка пересечения
            intersection_point2: вторая точка пересечения
            is_major_arc: если True, рисует большую дугу, иначе меньшую
        """
        if self.center is None or self.major_radius is None:
            return
        
        # self.is_closed = False
        
        # Получаем углы для точек пересечения
        angle1 = self.get_local_angle(intersection_point1)
        angle2 = self.get_local_angle(intersection_point2)
        
        # Нормализуем углы
        if angle2 < angle1:
            angle2 += 2 * np.pi
        
        # Определяем какую дугу рисовать
        # arc_length = angle2 - angle1
        
        if is_major_arc:
            # Рисуем большую дугу (идем в обратную сторону)
            self.start_angle = angle2
            self.end_angle = angle1 + 2 * np.pi
        else:
            # Рисуем меньшую дугу
            self.start_angle = angle1
            self.end_angle = angle2
