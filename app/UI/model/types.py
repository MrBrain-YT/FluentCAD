from dataclasses import dataclass, field
from typing import Union, TYPE_CHECKING

from pyvistaqt import QtInteractor
import pyvista as pv
from UI.model.sketch_preview import SketchPreview

if TYPE_CHECKING:
    from UI.model.ActionManager import ActionManager

@dataclass
class SkecthObj():
    plotter:Union[QtInteractor, pv.Plotter]
    sketch_data:list
    is_drawing = False
    sketch_instance:'ActionManager'
    render_obj:dict[str, list[pv.Actor]]
    points:list = field(default_factory=list)
    precision_values: dict = field(default_factory=dict, init=False)
    precision_expressions: dict = field(default_factory=dict, init=False)
    placed_precision: dict = field(default_factory=dict, init=False)
    precision_invalid: bool = field(default=False, init=False)

    def start_preview(self, callback):
        iren = getattr(self.plotter, 'iren', None)
        self.preview_observer = iren.add_observer('MouseMoveEvent', callback) if iren is not None else None

    def show_preview(self, points, name='sketch_tool_preview', *, point=False, render=True):
        preview = getattr(self, '_preview', None)
        if preview is None:
            if points is None:
                return False
            self._preview = preview = SketchPreview(self.plotter, name, point=point)
        return preview.update(points, render=render)

    def stop_preview(self):
        observer = getattr(self, 'preview_observer', None)
        if observer is not None:
            self.plotter.iren.remove_observer(observer)
            self.preview_observer = None
        preview = getattr(self, '_preview', None)
        if preview is not None:
            preview.close()
            self._preview = None

    def show_snap_hint(self, point=None, kind=None):
        callback = getattr(self.sketch_instance, 'sketch_snap_hint_callback', None)
        if callback is not None:
            callback(point, kind)

    def numeric_input(self):
        return None

    def sketch_point(self, position):
        snapped, _ = self.sketch_instance.get_snapped_pos(position)
        if not self.precision_values:
            return snapped
        frame = self.numeric_input()
        return frame.resolved(snapped, self.precision_values) if frame else snapped

    def cursor_on_sketch(self):
        project = getattr(self.sketch_instance, '_screen_to_sketch_plane', None)
        try:
            return project() if project is not None else self.plotter.pick_mouse_position()
        except ValueError:
            return None

    def preview_point(self, position=None):
        manager = self.sketch_instance
        if position is None:
            position = self.cursor_on_sketch()
        if position is None:
            return None
        snapped, _ = manager.get_snapped_pos(position)
        frame = self.numeric_input()
        if frame is not None:
            callback = getattr(manager, 'sketch_pointer_callback', None)
            if callback is not None:
                callback(self, frame, position, snapped)
            return frame.resolved(snapped, self.precision_values)
        return snapped

    def place_sketch_point(self, position):
        if self.precision_invalid:
            return False
        before = self.is_drawing, len(getattr(self, 'clicks', self.points))
        self.on_click(position)
        after = self.is_drawing, len(getattr(self, 'clicks', self.points))
        if before == after:
            return False
        if self.precision_values:
            self.placed_precision[after[1] - 1] = self.precision_values | self.precision_expressions
        self.precision_values.clear()
        self.precision_expressions.clear()
        changed = getattr(self.sketch_instance, 'sketch_input_changed', None)
        if changed is not None:
            changed(self)
        return True

    def track_sketch_click(self, *, on_plane=False, allow_control=False):
        def on_click(position):
            control = getattr(self.sketch_instance, 'control_modifier_active', lambda: False)
            if allow_control or not control():
                point = self.cursor_on_sketch() if on_plane else position
                if point is not None:
                    self.place_sketch_point(point)
        self.plotter.track_click_position(callback=on_click, side='left')
