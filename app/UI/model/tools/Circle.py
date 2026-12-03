from typing import TYPE_CHECKING

import pyvista as pv
import numpy as np
import pprint
import random
from copy import deepcopy

from UI.model.types import SkecthObj
from UI.model.sketch_pointer_input import SketchPointerInput
from UI.model.sketch_preview import oval_points
from utils.utils import distance_3d

if TYPE_CHECKING:
    from UI.model.ActionManager import ActionManager

class Circle(SkecthObj):
    
    def __init__(self, plotter, sketch_data, sketch_instance:"ActionManager", *, diameter=False):
        super().__init__(
            plotter=plotter,
            sketch_data=sketch_data,
            sketch_instance=sketch_instance,
            render_obj={
                "points" : [],
                "lines" : []
            }
        )
        self.type = "circle"
        self.diameter_input = diameter
        self.center = None
        self.radius = None
    
    def create_circle(self):
        self.is_drawing = True
        self.track_sketch_click()
        self.start_preview(self.draw_preview)
        # self.plotter.track_click_position(callback=self.stop_drawing_line, side='right')
        # self.plotter.add_key_event("Delete", self.sketch_instance.delete_selected)
        # self.plotter.add_key_event("esc", self.stop_drawing_line)
        # self.plotter.track_mouse_position()
        # self.plotter.iren.track_mouse_position(callback=self.draw_preview_line)
        
    def stop_drawing(self, *args):
        self.is_drawing = False
        self.stop_preview()
        self.plotter.disable_picking()
        
    def numeric_input(self):
        if type(self) is Circle and self.is_drawing and len(self.points) == 1:
            manager = self.sketch_instance
            label, scale = ('Diameter', 2) if self.diameter_input else ('Radius', 1)
            return SketchPointerInput(self.points[0], manager.u_axis, manager.v_axis, (label,), scale=scale)

    def draw_preview(self, *args, position=None):
        if not self.is_drawing or len(self.points) != 1:
            return
        snapped_pos = self.preview_point(position)
        if snapped_pos is None:
            return
        radius = distance_3d(self.points[0], snapped_pos)
        self.preview_circle(self.points[0], radius)

    def preview_circle(self, center, radius, *, render=True):
        u, v = self.sketch_instance.u_axis, self.sketch_instance.v_axis
        points = oval_points(center, radius * u, radius * v) if radius >= 1e-6 else None
        return self.show_preview(points, 'preview_line_actor', render=render)

    def on_click(self, pos):
        if not self.is_drawing: return
        snapped_pos = self.sketch_point(pos)
        self.points.append(snapped_pos)
        self.render_obj["points"].append(self.plotter.add_points(snapped_pos, point_size=10.0))
        if len(self.points) == 1:
            self.center = snapped_pos
            
        if len(self.points) > 1:
            self.radius = distance_3d(self.points[0], self.points[1])
            if self.radius < 1e-6:
                self.points.pop()
                self.plotter.remove_actor(self.render_obj["points"].pop())
                return
            self.sketch_instance.redraw_sketch_geometry()
            self.stop_drawing()

    def rotation_matrix_from_normals(self, source, target):
        """
        Матрица поворота от source нормали к target нормали
        Формула Родрига
        """
        source = np.array(source, dtype=float)
        target = np.array(target, dtype=float)
        
        # Нормализуем
        source = source / np.linalg.norm(source)
        target = target / np.linalg.norm(target)
        
        # Ось вращения
        v = np.cross(source, target)
        s = np.linalg.norm(v)  # sin угла
        c = np.dot(source, target)  # cos угла
        
        if s < 1e-10:  # векторы параллельны
            if c > 0:
                return np.eye(3)   # одинаковые направления
            else:
                return -np.eye(3)  # противоположные направления
        
        # Кососимметричная матрица
        kmat = np.array([
            [ 0,   -v[2],  v[1]],
            [ v[2],  0,   -v[0]],
            [-v[1],  v[0],  0  ]
        ])
        
        # Формула Родрига: R = I + K + K²*(1-cos)/(sin²)
        R = np.eye(3) + kmat + kmat @ kmat * ((1 - c) / (s ** 2))
        return R
            
    def create_circle_lines(self, center, radius, normal, actor_name:str=None, n_points:int=64):
        """
        Создает окружность как набор отрезков в плоскости скетча.
        
        center: центр окружности (3D точка)
        radius: радиус
        normal: нормаль плоскости скетча (чтобы окружность лежала в ней)
        n_points: количество точек (чем больше, тем глаже)
        """
        self.center = center
        calc_resolution = int((radius / 0.25) * 64)
        circle = pv.Circle(radius=radius, resolution=calc_resolution)
        default_normal = np.array(circle.point_normals[0])  # нормаль pv.Circle
        target_normal  = np.array(normal)
        target_normal  = target_normal / np.linalg.norm(target_normal)
        R = self.rotation_matrix_from_normals(default_normal, target_normal)
        
        T = np.eye(4)
        T[:3, :3] = R
        T[:3,  3] = center
        circle.transform(T, inplace=True)

        boundary = circle.extract_feature_edges(
            boundary_edges=True, 
            non_manifold_edges=False, 
            feature_edges=False, 
            manifold_edges=False
        )
        circle_item = self.plotter.add_mesh(
            boundary, 
            color="blue", 
            line_width=2,      # Make the border thicker
            opacity=1.0        # Fully opaque border
        )
        self.render_obj["lines"].append(circle_item)

        self.stop_drawing()
        
