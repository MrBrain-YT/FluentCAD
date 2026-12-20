"""Non-pickable, read-only geometry for Inspect → Measure."""
from dataclasses import dataclass

import numpy as np
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkBillboardTextActor3D


_DELTA = (('dx', '#ee665a'), ('dy', '#5bc783'), ('dz', '#608df0'))
_ENDPOINT = ('#49d4aa', '#f0b869')
_PAIR = '#36b7f4'
_HOVER = '#e9efff'
_CENTER = '#c789ff'
_SNAP = '#ffcb62'


@dataclass(frozen=True)
class MeasurementSegment:
    key: str
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    color: str


def measurement_segments(result, *, xyz_delta):
    if result is None:
        return ()
    a, b = result.first_point, result.second_point
    parts = []
    if not np.allclose(a, b, atol=1e-10, rtol=0.):
        parts.append(MeasurementSegment('minimum', a, b, _PAIR))
    if result.center_points is not None and result.center_distance_mm > 1e-10:
        parts.append(MeasurementSegment('center_distance', *result.center_points, _CENTER))
    if xyz_delta and result.xyz_delta_mm is not None:
        cursor = np.asarray(a, dtype=float)
        axes = result.delta_axes if result.delta_axes is not None else np.eye(3)
        for (key, color), travel, axis in zip(_DELTA, result.xyz_delta_mm, axes, strict=True):
            if abs(travel) <= 1.e-10:
                continue
            before = tuple(cursor)
            cursor = cursor + travel * np.asarray(axis)
            parts.append(MeasurementSegment(key, before, tuple(cursor), color))
    return tuple(parts)


def measurement_angle_arc(result):
    """Return a scale-local angle glyph in the same plane as the measured rays."""
    if result.angle_rays is None or result.angle_deg is None or result.angle_deg <= 1.e-5:
        return None
    radius = result.angle_extent_mm * .22
    if not np.isfinite(radius) or radius <= 1.e-8:
        return None
    first, second = np.asarray(result.angle_rays)
    side = second - np.dot(first, second) * first
    length = np.linalg.norm(side)
    if not np.isfinite(length) or length <= 1.e-10:
        return None
    side /= length
    center = (np.asarray(result.first_point) + np.asarray(result.second_point)) * .5
    angles = np.deg2rad(np.linspace(0., result.angle_deg, 33))
    points = center + radius * (np.cos(angles)[:, None] * first + np.sin(angles)[:, None] * side)
    return center, points


class MeasureOverlay:
    """Own only the disposable props introduced by a measurement panel."""

    def __init__(self, plotter, *, geometry_for=None):
        self.plotter = plotter
        self.actors = {}
        self.geometry_for = geometry_for
        self.hover_actor = None
        self.hover_key = None
        self.snap_actor = None
        self.snap_points = ()
        self.label = None
        self.angle_label = None
        self.angle_arc = None
        self.selection_styles = {}
        self.last = None

    def clear(self, *, render=True):
        changed = self._remove_snap_points()
        changed = self._clear_measurement() or changed
        if render and changed:
            self.plotter.render()

    def _clear_measurement(self):
        changed = self._remove_hover() or bool(self.actors) or self.label is not None
        changed = self._remove_angle_label() or changed
        if self.label is not None:
            self.plotter.renderer.RemoveViewProp(self.label)
            self.label = None
        for actor in self.actors.values():
            self.plotter.remove_actor(actor, render=False)
        self.actors.clear()
        self.selection_styles.clear()
        self.last = None
        return changed

    def _remove_snap_points(self):
        changed = self.snap_actor is not None
        if changed:
            self.plotter.remove_actor(self.snap_actor, render=False)
        self.snap_actor = None
        self.snap_points = ()
        return changed

    def show_snap_points(self, points):
        if points == self.snap_points:
            return
        changed = self._remove_snap_points()
        if points:
            self.snap_actor = self.plotter.add_mesh(
                pv.PolyData(np.asarray(points, dtype=float)), name='measure_snaps', color=_SNAP,
                lighting=False, point_size=.62 * self._point_size(), pickable=False,
                reset_camera=False, render=False)
            self.snap_actor.UseBoundsOff()
            self._bias_overlay(self.snap_actor)
            self.snap_points = points
        if changed or self.snap_actor is not None:
            self.plotter.render()

    def refresh(self, targets, result, *, xyz_delta=True, label_text=None):
        selected = tuple((target.kind, target.identity) if target is not None else None for target in targets)
        signature = selected, result, xyz_delta
        if signature == self.last:
            return self._update_label(result, label_text)
        self._clear_measurement()
        self.last = signature
        for index, target in enumerate(targets):
            if target is not None and target.kind != 'vertex':
                actor = self._draw_target(f'selection_{index}', target, _ENDPOINT[index])
                if actor is not None:
                    self.actors[f'selection_{index}'] = actor
                    prop = actor.GetProperty()
                    self.selection_styles[f'selection_{index}'] = prop.GetOpacity(), prop.GetLineWidth()
        if result is None:
            for index, target in enumerate(targets):
                if target is not None and target.kind == 'vertex':
                    self._draw_point(f'point_{index}', target.identity, _ENDPOINT[index])
        else:
            for index, point in enumerate((result.first_point, result.second_point)):
                self._draw_point(f'point_{index}', point, _ENDPOINT[index])
            if result.center_points is not None:
                for index, point in enumerate(result.center_points):
                    if point not in (result.first_point, result.second_point):
                        self._draw_point(f'center_{index}', point, _CENTER)
            for segment in measurement_segments(result, xyz_delta=xyz_delta):
                actor = self.plotter.add_mesh(
                    pv.Line(segment.start, segment.end), color=segment.color,
                    name=f'measure_{segment.key}', line_width=3., lighting=False,
                    pickable=False, reset_camera=False, render=False)
                actor.UseBoundsOff()
                self.actors[segment.key] = actor
        self._update_label(result, label_text, render=False)
        self.plotter.render()
        return True

    def _update_label(self, result, text, *, render=True):
        if result is None or not text:
            return False
        if self.label is None:
            label = self.label = vtkBillboardTextActor3D()
            label.PickableOff()
            label.UseBoundsOff()
            label.SetDisplayOffset(0, 10)
            prop = label.GetTextProperty()
            prop.SetFontSize(15)
            prop.SetColor(.93, .97, 1.)
            prop.SetBackgroundColor(.10, .15, .20)
            prop.SetBackgroundOpacity(.9)
            prop.SetJustificationToCentered()
            prop.BoldOn()
            label.SetPosition(*(0.5 * (a + b) for a, b in zip(result.first_point, result.second_point)))
            self.plotter.renderer.AddViewProp(label)
        elif self.label.GetInput() == text:
            return False
        self.label.SetInput(text)
        if render:
            self.plotter.render()
        return True

    def _remove_hover(self):
        changed = self.hover_actor is not None
        if changed:
            self.plotter.remove_actor(self.hover_actor, render=False)
        self.hover_actor = self.hover_key = None
        return changed

    def hover(self, target):
        key = (target.kind, target.identity) if target is not None else None
        if key == self.hover_key:
            return False
        changed = self._remove_hover()
        self.hover_key = key
        if target is not None:
            self.hover_actor = self._draw_target('hover', target, _HOVER, hover=True)
            changed = changed or self.hover_actor is not None
        if changed:
            self.plotter.render()
        return changed

    def _draw_target(self, key, target, color, *, hover=False):
        if self.geometry_for is None or (mesh := self.geometry_for(target)) is None or not mesh.n_points:
            return None
        actor = self.plotter.add_mesh(
            mesh, name=f'measure_{key}', color=color, lighting=False,
            opacity=(.24 if hover else .38) if target.kind in ('body', 'face', 'profile') else 1.,
            point_size=self._point_size(), line_width=3. if hover else 4.,
            pickable=False, reset_camera=False, render=False)
        actor.UseBoundsOff()
        self._bias_overlay(actor)
        return actor

    def _point_size(self):
        scale = getattr(self.plotter, 'devicePixelRatioF', None)
        return 13. * max(1., scale() if callable(scale) else 1.)

    @staticmethod
    def _bias_overlay(actor):
        mapper = actor.GetMapper()
        if mapper is None:
            return
        # Flat points honor the depth offset on Windows OpenGL drivers that
        # obscure sphere-rendered points coincident with the CAD surface.
        actor.GetProperty().SetRenderPointsAsSpheres(False)
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-2., -2.)
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-2., -2.)
        mapper.SetRelativeCoincidentTopologyPointOffsetParameter(-24.)

    def _draw_point(self, key, point, color):
        actor = self.plotter.add_mesh(pv.PolyData(np.asarray([point], dtype=float)),
                                      name=f'measure_{key}', color=color, point_size=self._point_size(),
                                      lighting=False,
                                      pickable=False, reset_camera=False, render=False)
        actor.UseBoundsOff()
        self._bias_overlay(actor)
        self.actors[key] = actor

    def _remove_angle_label(self):
        changed = self.angle_label is not None or self.angle_arc is not None
        if self.angle_label is not None:
            self.plotter.renderer.RemoveViewProp(self.angle_label)
            self.angle_label = None
        if self.angle_arc is not None:
            self.plotter.remove_actor(self.angle_arc, render=False)
            self.angle_arc = None
        return changed

    def _emphasize_angle(self, text):
        if not text or self.last is None:
            return self._remove_angle_label()
        _selected, result, _delta = self.last
        if result is None or result.angle_deg is None:
            return self._remove_angle_label()
        if self.angle_label is not None and self.angle_label.GetInput() == text:
            return False
        if self.angle_label is None:
            label = self.angle_label = vtkBillboardTextActor3D()
            label.PickableOff()
            label.UseBoundsOff()
            label.SetDisplayOffset(0, 40 if self.label is not None else 10)
            label.SetPosition(*(0.5 * (a + b) for a, b in zip(result.first_point, result.second_point)))
            if (glyph := measurement_angle_arc(result)) is not None:
                center, points = glyph
                vertex_array = np.vstack((center, points, center))
                lines = np.arange(len(vertex_array) + 1, dtype=np.int64)
                lines[0], lines[1:] = len(vertex_array), np.arange(len(vertex_array), dtype=np.int64)
                mesh = pv.PolyData(vertex_array, lines=lines)
                self.angle_arc = self.plotter.add_mesh(mesh, name='measure_angle_arc', color='#ffdc8c',
                                                       lighting=False, pickable=False, line_width=3.,
                                                       reset_camera=False, render=False)
                self.angle_arc.UseBoundsOff()
                self._bias_overlay(self.angle_arc)
                midpoint = points[len(points) // 2]
                label.SetPosition(*(center + 1.17 * (midpoint - center)))
                label.SetDisplayOffset(0, 7)
            prop = label.GetTextProperty()
            prop.SetFontSize(15)
            prop.SetColor(1., .87, .55)
            prop.SetBackgroundColor(.10, .15, .20)
            prop.SetBackgroundOpacity(.9)
            prop.SetJustificationToCentered()
            prop.BoldOn()
            self.plotter.renderer.AddViewProp(label)
        self.angle_label.SetInput(text)
        return True

    def emphasize(self, key, *, angle_text=None):
        angle = key == 'angle' and angle_text is not None
        change = self._emphasize_angle(angle_text if angle else None)
        for name, actor in self.actors.items():
            if name in self.selection_styles:
                prop = actor.GetProperty()
                opacity, width = self.selection_styles[name]
                desired_opacity = min(1., opacity + .24) if angle else opacity
                desired_width = width + 2. if angle else width
                if prop.GetOpacity() != desired_opacity or prop.GetLineWidth() != desired_width:
                    prop.SetOpacity(desired_opacity)
                    prop.SetLineWidth(desired_width)
                    change = True
                continue
            if name not in ('minimum', 'center_distance', 'dx', 'dy', 'dz'):
                continue
            prop = actor.GetProperty()
            width = 5. if key == name else 3.
            if prop.GetLineWidth() != width:
                prop.SetLineWidth(width)
                change = True
        if change:
            self.plotter.render()
