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
        cursor = list(a)
        for index, (key, color) in enumerate(_DELTA):
            before = tuple(cursor)
            cursor[index] = b[index]
            after = tuple(cursor)
            if before != after:
                parts.append(MeasurementSegment(key, before, after, color))
    return tuple(parts)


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
        self.last = None

    def clear(self, *, render=True):
        changed = self._remove_snap_points()
        changed = self._clear_measurement() or changed
        if render and changed:
            self.plotter.render()

    def _clear_measurement(self):
        changed = self._remove_hover() or bool(self.actors) or self.label is not None
        if self.label is not None:
            self.plotter.renderer.RemoveViewProp(self.label)
            self.label = None
        for actor in self.actors.values():
            self.plotter.remove_actor(actor, render=False)
        self.actors.clear()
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
            opacity=(.24 if hover else .38) if target.kind in ('body', 'face') else 1.,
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

    def emphasize(self, key):
        change = False
        for name, actor in self.actors.items():
            if name not in ('minimum', 'center_distance', 'dx', 'dy', 'dz'):
                continue
            prop = actor.GetProperty()
            width = 5. if key == name else 3.
            if prop.GetLineWidth() != width:
                prop.SetLineWidth(width)
                change = True
        if change:
            self.plotter.render()
