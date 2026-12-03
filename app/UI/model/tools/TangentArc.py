"""A circular arc defined by its start tangent and two endpoints."""
import numpy as np

from UI.model.sketch_arc_snap import tangent_arc_axes
from UI.model.sketch_preview import oval_points
from UI.model.tools.Curve import Curve


class TangentArc(Curve):
    kind = 'tangent_arc'

    def supports_at(self, position):
        supports = super().supports_at(position)
        if len(supports) < 2:
            return supports
        normal = self.sketch_instance.active_normal
        return tuple(sorted(supports, key=lambda item: guide_distance(position, item.guide(normal))))

    def placement(self, position):
        manager = self.sketch_instance
        support = self.start_supports[0]
        end_supports = self.supports_at(position)
        end, _ = manager.get_snapped_pos(position)
        if end_supports:
            end = end_supports[0].point
        end = np.asarray(end, dtype=float)
        if np.linalg.norm(end - support.point) < 1e-6:
            return None
        axes = tangent_arc_axes(support.point, end, manager.active_normal, support)
        return (end, axes, end_supports) if axes is not None else None

    def draw_preview_line(self, *args, position=None):
        if not self.is_drawing:
            return
        if not self.points:
            super().draw_preview_line(*args, position=position)
            return
        position = self.cursor_on_sketch() if position is None else position
        placement = self.placement(position) if position is not None else None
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
