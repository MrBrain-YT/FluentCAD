"""A circular arc defined by its start tangent and two endpoints."""
from dataclasses import dataclass

import numpy as np

from UI.model.sketch_arc_snap import ArcStartSupport, tangent_arc_axes
from UI.model.sketch_preview import oval_points
from UI.model.tools.Curve import Curve


@dataclass(frozen=True)
class _TangentArcRadiusInput:
    support: ArcStartSupport
    normal: np.ndarray
    fields = ('Radius',)

    @property
    def origin(self):
        return self.support.point

    def measured(self, end):
        axes = self.axes(end)
        return {'Radius': float(np.linalg.norm(axes[1])) if axes is not None else 0.}

    def axes(self, end):
        if np.linalg.norm(np.asarray(end) - self.origin) < 1e-6:
            return None
        return tangent_arc_axes(self.origin, np.asarray(end), self.normal, self.support)


class TangentArc(Curve):
    kind = 'tangent_arc'

    def supports_at(self, position):
        supports = super().supports_at(position)
        if len(supports) < 2:
            return supports
        normal = self.sketch_instance.active_normal
        return tuple(sorted(supports, key=lambda item: guide_distance(position, item.guide(normal))))

    def numeric_input(self):
        if self.is_drawing and len(self.points) == 1 and self.start_supports:
            return _TangentArcRadiusInput(self.start_supports[0], self.sketch_instance.active_normal)
        return None

    def placement(self, position, *, preview=False):
        frame = self.numeric_input()
        if frame is None:
            return None
        end_supports = self.supports_at(position)
        end, _ = self.sketch_instance.get_snapped_pos(position)
        if end_supports:
            end = end_supports[0].point
        end = np.asarray(end, dtype=float)
        if preview:
            callback = getattr(self.sketch_instance, 'sketch_pointer_callback', None)
            if callback is not None:
                callback(self, frame, position, end)
        if self.precision_invalid:
            return None
        axes = frame.axes(end)
        if axes is None:
            return None
        radius = self.precision_values.get('Radius')
        if radius is not None:
            _, first, second, sweep = axes
            scale = radius / np.linalg.norm(first)
            # Scale about the start joint, not the center. This retains the
            # direction, side and sweep indicated by the pointer.
            exact_end = frame.origin + (end - frame.origin) * scale
            if np.linalg.norm(exact_end - end) > 1e-7:
                end_supports = ()
            axes = (frame.origin - first * scale, first * scale, second * scale, sweep)
            end = exact_end
            if not np.all(np.isfinite(end)) or np.linalg.norm(end - frame.origin) < 1e-6:
                return None
        return end, axes, end_supports

    def draw_preview_line(self, *args, position=None):
        if not self.is_drawing:
            return
        if not self.points:
            super().draw_preview_line(*args, position=position)
            return
        position = self.cursor_on_sketch() if position is None else position
        placement = self.placement(position, preview=True) if position is not None else None
        points = None
        if placement is not None:
            center, first, second, sweep = placement[1]
            points = oval_points(center, first, second, sweep=sweep)
        support = self.start_supports[0]
        label = 'tangent_line_arc' if support.center is None else 'tangent_arc_arc'
        self.show_snap_hint(position, label if placement is not None else None)
        changed_guide = self.reference_preview.update(support.guide(self.sketch_instance.active_normal), render=False)
        changed_arc = self.show_preview(points, 'preview_line_actor', render=False)
        if changed_guide or changed_arc:
            self.plotter.render()

    def on_click(self, position):
        if not self.is_drawing:
            return
        if not self.points:
            supports = self.supports_at(position)
            if not supports:
                self.sketch_instance.status_callback('Select the endpoint of a line or circular arc.')
                return
            self.start_supports = (supports[0],)
            start = np.array(self.start_supports[0].point, dtype=float, copy=True)
            self.points.append(start)
            self.render_obj['points'].append(self.plotter.add_points(start, point_size=10.))
            self.show_snap_hint()
            return
        placement = self.placement(position)
        if placement is None:
            self.sketch_instance.status_callback('Choose an endpoint away from the start tangent.')
            return
        end, (center, first, second, sweep), end_supports = placement
        through = center + np.cos(sweep / 2) * first + np.sin(sweep / 2) * second
        self.points.extend((end, through))
        self.center = center
        self.arc_start_support = self.start_supports[0]
        self.arc_tangent = True
        if end_supports:
            tangent = -np.sin(sweep) * first + np.cos(sweep) * second
            compatible = next((support for support in end_supports
                               if abs(np.dot(support.direction, end - center)) <= 1e-7
                               and np.dot(support.direction, tangent) < 0), None)
            self.arc_end_support = compatible or end_supports[0]
            self.arc_end_tangent = compatible is not None
        self.sketch_instance.redraw_sketch_geometry()
        self.stop_drawing()


def guide_distance(point, guide):
    vertices = np.asarray(guide)
    starts = vertices[:-1]
    vectors = vertices[1:] - starts
    offsets = point - starts
    projection = np.einsum('ij,ij->i', offsets, vectors) / np.einsum('ij,ij->i', vectors, vectors)
    nearest = starts + vectors * np.clip(projection, 0, 1)[:, None]
    return np.linalg.norm(point - nearest, axis=1).min()
