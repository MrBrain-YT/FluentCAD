"""Scene selection and preview for circles tangent to sketch segments."""
from dataclasses import dataclass

import numpy as np

from UI.model.sketch_preview import SketchPreview
from UI.model.sketch_tangent_circle import tangent_circle
from UI.model.tools.Circle import Circle


@dataclass(frozen=True)
class TangentRadiusInput:
    tool: object
    origin: np.ndarray
    fields = ('Radius',)

    def measured(self, position):
        circle = self.tool.circle_at(self.tool.clicks, position)
        return {'Radius': circle[1] if circle is not None else 0.}


class TangentCircle(Circle):
    confirm_preview = True

    def __init__(self, plotter, sketch_data, sketch_instance, references, count, selected=()):
        super().__init__(plotter, sketch_data, sketch_instance)
        self.references = references
        self.count = count
        self.kind = f'circle_tangent_{count}'
        self.clicks = [(reference, (reference.points[0] + reference.points[1]) / 2) for reference in selected]
        self.tangent_lines = ()
        self.guides = [SketchPreview(plotter, f'tangent_circle_support_{index}', color='#38b6ab', line_width=4)
                       for index in range(count)]

    def create_circle(self):
        self.is_drawing = True
        self.track_sketch_click(on_plane=True)
        self.start_preview(self.draw_preview)
        if self.clicks:
            self.draw_preview()

    def can_finish(self):
        return len(self.clicks) == self.count

    def finish_drawing(self):
        if self.can_finish():
            position = self.cursor_on_sketch()
            self.place_sketch_point(self.clicks[-1][1] if position is None else position)

    def numeric_input(self):
        if self.is_drawing and self.count == len(self.clicks) == 2:
            return TangentRadiusInput(self, self.clicks[1][1])
        return None

    def reference_at(self, position):
        manager = self.sketch_instance
        world = manager.get_global_pos_in_sketch(manager.get_local_pos_in_sketch(position))
        chosen = {item.names for item, _ in self.clicks}
        candidates = [reference for reference in self.references if reference.names not in chosen]
        reference = min(candidates, key=lambda item: item.distance_to(world)) if candidates else None
        tolerance = self.plotter.camera.parallel_scale * .025
        return reference if reference is not None and reference.distance_to(world) < tolerance else None

    def circle_at(self, clicks, position, radius=None):
        manager = self.sketch_instance
        local = manager.get_local_pos_in_sketch
        lines = [(local(ref.points[0]), local(ref.points[1]), local(pick)) for ref, pick in clicks]
        result = tangent_circle(lines, local(position), radius)
        return (manager.get_global_pos_in_sketch(result[0]), result[1]) if result is not None else None

    def draw_preview(self, *args, position=None):
        if not self.is_drawing:
            return
        if position is None:
            position = self.cursor_on_sketch()
        clicks = self.clicks
        circle = None
        if position is not None:
            if len(clicks) < self.count:
                reference = self.reference_at(position)
                if reference is not None:
                    clicks = [*clicks, (reference, position)]
                    if self.count == len(clicks) == 3:
                        circle = self.circle_at(clicks, position)
            elif self.count == 2:
                frame = self.numeric_input()
                callback = getattr(self.sketch_instance, 'sketch_pointer_callback', None)
                if callback is not None:
                    callback(self, frame, position, position)
                if not self.precision_invalid:
                    circle = self.circle_at(clicks, position, self.precision_values.get('Radius'))
            else:
                circle = self.circle_at(clicks, position)
        changed = False
        for index, guide in enumerate(self.guides):
            points = clicks[index][0].points if index < len(clicks) else None
            changed |= guide.update(points, render=False)
        if circle is None:
            changed |= self.show_preview(None, render=False)
        else:
            changed |= self.preview_circle(*circle, render=False)
        if changed:
            self.plotter.render()

    def on_click(self, position):
        if not self.is_drawing:
            return
        picks = self.clicks
        if len(picks) < self.count:
            reference = self.reference_at(position)
            if reference is None:
                return
            picks = [*picks, (reference, np.asarray(position, dtype=float))]
            if self.count < 3 or len(picks) < self.count:
                self.clicks = picks
                self.draw_preview(position=position)
                return
        result = self.circle_at(picks, position, self.precision_values.get('Radius'))
        if result is None:
            self.sketch_instance.status_callback('These inputs do not define a tangent circle.')
            return
        self.clicks = picks
        self.tangent_lines = tuple(reference for reference, _ in picks)
        self.center, self.radius = result
        self.points.append(self.center)
        self.sketch_instance.redraw_sketch_geometry()
        self.stop_drawing()

    def stop_drawing(self, *args):
        for guide in self.guides:
            guide.close(render=False)
        super().stop_drawing(*args)
        self.plotter.render()
