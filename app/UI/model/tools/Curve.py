from typing import TYPE_CHECKING

import pyvista as pv
import numpy as np
import random

colors = ["red", "yellow", "green", "blue", "darkred"]

from UI.model.types import SkecthObj
from UI.model.sketch_arc_snap import arc_tangent_point
from UI.model.sketch_preview import SketchPreview, arc_points
from UI.model.sketch_pointer_input import ArcRadiusInput
from utils.utils import find_circle_center

if TYPE_CHECKING:
    from UI.model.ActionManager import ActionManager

class Curve(SkecthObj):
    
    def __init__(self, plotter, sketch_data, sketch_instance:"ActionManager"):
        super().__init__(
            plotter=plotter,
            sketch_data=sketch_data,
            sketch_instance=sketch_instance,
            render_obj={
                "points" : [],
                "lines" : []
            }
        )
        self.type = "curve"
        self.center = None
        self.start_supports = ()
        self.arc_start_support = None
        self.arc_tangent = False
        self.reference_preview = SketchPreview(plotter, 'sketch_arc_reference', color='#38b6ab', line_width=4)
    
    def create_curve(self):
        self.is_drawing = True
        self.track_sketch_click(on_plane=True)
        self.start_preview(self.draw_preview_line)
        
    def stop_drawing(self, *args):
        self.is_drawing = False
        self.reference_preview.close()
        self.stop_preview()
        self.show_snap_hint()
        self.plotter.disable_picking()

    def supports_at(self, position):
        resolve = getattr(self.sketch_instance, 'get_arc_start_supports', None)
        return resolve(position) if resolve is not None else ()

    def arc_placement(self, position, snapped):
        start, end = self.points
        if self.start_supports:
            m = self.sketch_instance
            tangent = arc_tangent_point(start, end, position, m.active_normal, self.start_supports,
                                        self.plotter.camera.parallel_scale * .025)
            exact_radius = self.precision_values.get('Radius')
            if tangent is not None and (exact_radius is None or
                                        abs(np.linalg.norm(tangent[1] - start) - exact_radius) <= 1e-7):
                return tangent
        try:
            center, _, normal = find_circle_center(start, snapped, end)
        except ValueError:
            return None
        return snapped, center, normal, None

    def numeric_input(self):
        if not self.is_drawing or len(self.points) != 2:
            return None
        start, end = self.points
        length = np.linalg.norm(end - start)
        normal = getattr(self.sketch_instance, 'active_normal', None)
        if length > 1e-8 and normal is not None:
            axis = np.cross(normal, (end - start) / length)
            return ArcRadiusInput((start + end) / 2, axis, length / 2)

    def draw_preview(self, *, position=None):
        self.draw_preview_line(position=position)

    def draw_preview_line(self, *args, position=None):
        if not self.is_drawing:
            return
        if position is None:
            position = self.cursor_on_sketch()
        if position is None:
            self.reference_preview.update(None)
            self.show_snap_hint()
            return

        guide, label, points = None, None, None
        if not self.points:
            supports = self.supports_at(position)
            if supports:
                guide, label = supports[0], 'coincident'
        else:
            point = self.preview_point(position)
            if point is None:
                self.show_preview(None, 'preview_line_actor')
                return
            point = np.asarray(point, dtype=float)
            start = self.points[0]
            if len(self.points) == 1:
                points = [start, point] if np.linalg.norm(point - start) >= 1e-9 else None
                guide = self.start_supports[0] if self.start_supports else None
            else:
                placement = self.arc_placement(position, point)
                if placement is not None:
                    through, center, normal, guide = placement
                    points = arc_points(start, self.points[1], through, center, normal)
                    if guide is not None:
                        label = 'tangent_line_arc' if guide.center is None else 'tangent_arc_arc'
        self.show_snap_hint(position, label)
        highlight = guide.guide(self.sketch_instance.active_normal) if guide is not None else None
        guide_changed = self.reference_preview.update(highlight, render=False)
        arc_changed = self.show_preview(points, 'preview_line_actor', render=False)
        if guide_changed or arc_changed:
            self.plotter.render()

    def on_click(self, pos):
        if not self.is_drawing:
            return
        snapped = self.sketch_point(pos)
        if snapped is None:
            self.sketch_instance.status_callback('Radius must be at least half the distance between the arc endpoints.')
            return
        snapped = np.asarray(snapped, dtype=float)
        if not self.points:
            self.start_supports = self.supports_at(pos)
            if self.start_supports:
                snapped = np.array(self.start_supports[0].point, dtype=float, copy=True)
        elif len(self.points) == 1:
            if np.linalg.norm(snapped - self.points[0]) < 1e-9:
                return
        else:
            placement = self.arc_placement(pos, snapped)
            if placement is None:
                return
            snapped, self.center, _, support = placement
            self.arc_tangent = support is not None
            self.arc_start_support = support or (self.start_supports[0] if self.start_supports else None)

        self.show_snap_hint()
        self.points.append(snapped)
        self.render_obj["points"].append(self.plotter.add_points(snapped, point_size=10.0))
        if len(self.points) == 3:
            self.sketch_instance.redraw_sketch_geometry()
            self.stop_drawing()
            
    def _build_arc_points(self, point_start, point_end, point_middle, center, resolution):
        """
        Строит точки дуги вручную, гарантируя прохождение через point_middle.
        """
        center = np.array(center)
        p_start  = np.array(point_start)
        p_end    = np.array(point_end)
        p_middle = np.array(point_middle)
        center_arr = np.array(center)

        # Векторы от центра к точкам
        v_start  = p_start  - center_arr
        v_end    = p_end    - center_arr
        v_middle = p_middle - center_arr

        # Нормаль плоскости дуги
        normal = np.cross(v_start, v_end)
        if np.linalg.norm(normal) < 1e-10:
            normal = np.cross(v_start, v_middle)
        normal = normal / np.linalg.norm(normal)

        # Углы точек относительно center в плоскости
        def angle_in_plane(v):
            x = np.dot(v, v_start / np.linalg.norm(v_start))
            y = np.dot(v, np.cross(normal, v_start / np.linalg.norm(v_start)))
            return np.arctan2(y, x)

        angle_start  = 0.0  # по определению
        angle_end    = angle_in_plane(v_end)
        angle_middle = angle_in_plane(v_middle)

        # Нормализуем углы в [0, 2pi]
        def normalize_angle(a):
            return a % (2 * np.pi)

        angle_end    = normalize_angle(angle_end)
        angle_middle = normalize_angle(angle_middle)

        # Проверяем — лежит ли middle между start(0) и end по CCW
        if angle_middle <= angle_end:
            # CCW: от 0 до angle_end, middle внутри
            angles = np.linspace(0, angle_end, resolution)
        else:
            # CW: идём в другую сторону
            angles = np.linspace(0, angle_end - 2 * np.pi, resolution)

        # Строим точки
        radius = np.linalg.norm(v_start)
        e1 = v_start / np.linalg.norm(v_start)
        e2 = np.cross(normal, e1)

        points = np.array([
            center_arr + radius * (np.cos(a) * e1 + np.sin(a) * e2)
            for a in angles
        ])

        return points


    def create_curve_line(self, point_start, point_end, point_middle, invert:bool=False):
        color = random.choice(colors)
        
        center, radius, normal = find_circle_center(
            point_start, point_middle, point_end
        )
        
        if self.center is None:
            self.center = center

        self.middle = point_middle

        if center is None or radius is None or radius < 1e-6:
            print("⚠️ Невозможно построить дугу: точки вырождены или совпадают")
            self.stop_drawing()
            return

        center = np.array(center)
        normal = np.array(normal)
        normal = normal / np.linalg.norm(normal)

        # Векторы
        v_start = np.array(point_start) - center
        v_end   = np.array(point_end) - center
        v_mid   = np.array(point_middle) - center

        radius = np.linalg.norm(v_start)

        # Локальный базис
        e1 = v_start / radius
        e2 = np.cross(normal, e1)

        def angle_of(v):
            x = np.dot(v, e1)
            y = np.dot(v, e2)
            return np.arctan2(y, x)

        a_start = 0.0
        a_end   = angle_of(v_end)
        a_mid   = angle_of(v_mid)

        # Нормализация в [0, 2π)
        def norm_angle(a):
            return a % (2 * np.pi)

        a_end = norm_angle(a_end)
        a_mid = norm_angle(a_mid)

        # Определяем sweep как в _build_arc_points
        if a_mid <= a_end:
            sweep = a_end
        else:
            sweep = a_end - 2 * np.pi

        # ✅ ИНВЕРСИЯ ДУГИ
        if invert:
            if sweep > 0:
                sweep = sweep - 2 * np.pi
            else:
                sweep = sweep + 2 * np.pi

        arc_length = abs(radius * sweep)
        calc_resolution = max(int((arc_length / 0.25) * 64), 3)

        angles = np.linspace(0, sweep, calc_resolution)

        points = np.array([
            center + radius * (
                np.cos(a) * e1 +
                np.sin(a) * e2
            )
            for a in angles
        ])

        if len(points) < 2:
            print("⚠️ Недостаточно точек для построения дуги")
            self.stop_drawing()
            return

        n = len(points)
        lines = np.zeros((n - 1, 3), dtype=int)
        lines[:, 0] = 2
        lines[:, 1] = np.arange(n - 1)
        lines[:, 2] = np.arange(1, n)

        curve = pv.PolyData()
        curve.points = points
        curve.lines = lines

        actor = self.plotter.add_mesh(
            curve,
            color=color,
            line_width=2,
            opacity=1.0
        )

        self.render_obj["lines"].append(actor)
        self.stop_drawing()
            
