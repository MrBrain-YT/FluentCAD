import numpy as np

from UI.model.sketch_line_snap import LinePlacement
from UI.model.sketch_preview import SketchPreview
from UI.model.types import SkecthObj
from UI.model.sketch_pointer_input import SketchPointerInput

class Line(SkecthObj):
    
    def __init__(self, plotter, sketch_data, sketch_instance):
        super().__init__(
            plotter=plotter,
            sketch_data=sketch_data,
            sketch_instance=sketch_instance,
            render_obj={
                "points" : [],
                "lines" : []
            }
        )
        self.type = "line"
        self.point_snaps = {}
        self.free_placements = set()
        self.reference_preview = SketchPreview(plotter, 'sketch_line_reference', color='#38b6ab', line_width=4)
    
    def create_line(self):
        self.is_drawing = True
        self.track_sketch_click(on_plane=True, allow_control=True)
        self.start_preview(self.draw_preview)
        
    def start_from(self, endpoint, reference):
        """Continue a chain without snapping its already committed endpoint again."""
        self.points.append(np.array(endpoint, copy=True))
        self.point_snaps[0] = LinePlacement(self.points[0], 'coincident', reference)
        actor = self.plotter.add_points(endpoint, point_size=10.0)
        if not self.sketch_instance.sketch_display['points']:
            actor.SetVisibility(False)
        self.render_obj["points"].append(actor)

    def stop_drawing(self, *args):
        self.is_drawing = False
        self.reference_preview.close(render=False)
        self.stop_preview()
        self.show_snap_hint()
        self.plotter.disable_picking()
        
    def numeric_input(self):
        if self.is_drawing and self.points:
            manager = self.sketch_instance
            return SketchPointerInput(self.points[-1], manager.u_axis, manager.v_axis, ('Length', 'Angle'))

    def placement(self, position, frame):
        resolve = getattr(self.sketch_instance, 'get_line_placement', None)
        if resolve is None:
            return LinePlacement(self.sketch_point(position))
        return resolve(position, frame, self.precision_values)

    def draw_preview(self, *args, position=None):
        if not self.is_drawing:
            return
        if position is None:
            position = self.cursor_on_sketch()
        if position is None:
            self.show_snap_hint()
            self.reference_preview.update(None)
            return
        frame = self.numeric_input()
        placement = self.placement(position, frame)
        self.show_snap_hint(position, placement.kind if not self.precision_invalid else None)
        guide = placement.guide if not self.precision_invalid else None
        reference_changed = self.reference_preview.update(guide, render=False)
        if frame is not None:
            callback = getattr(self.sketch_instance, 'sketch_pointer_callback', None)
            if callback is not None:
                callback(self, frame, position, placement.point)
            points = [frame.origin, placement.point] if np.linalg.norm(frame.origin - placement.point) >= 1e-9 else None
            preview_changed = self.show_preview(points, 'preview_line_actor', render=False)
            if reference_changed or preview_changed:
                self.plotter.render()

    def on_click(self, pos):
        if not self.is_drawing: return

        placement = self.placement(pos, self.numeric_input())
        snapped_pos = np.array(placement.point, copy=True)
        if self.points and np.linalg.norm(self.points[-1] - snapped_pos) < 1e-9:
            self.sketch_instance.status_callback('Click a different point to create a segment.')
            return
        if getattr(self.sketch_instance, 'control_modifier_active', lambda: False)():
            self.free_placements.add(len(self.points))
        if placement.kind is not None:
            self.point_snaps[len(self.points)] = placement
        self.show_snap_hint()
        self.reference_preview.update(None, render=False)
        self.show_preview(None, render=False)
        self.render_obj["points"].append(self.plotter.add_points(snapped_pos, point_size=10.0))
        self.points.append(snapped_pos)
        if len(self.points) > 1:
            self.sketch_instance.redraw_sketch_geometry()
            
