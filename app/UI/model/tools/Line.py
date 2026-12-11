import numpy as np

from UI.model.sketch_arc_snap import ArcStartSupport, tangent_arc_axes
from UI.model.sketch_line_snap import LinePlacement, line_point_name
from UI.model.sketch_preview import SketchPreview, oval_points
from UI.model.sketch_tangent_snap import arc_point_names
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
        self.arc_preview = SketchPreview(plotter, 'line_tangent_arc_preview')
        self.pointer = None
        self.continuation_from = None
        self.chain_arc = None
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
        self.pointer = None
        self.arc_preview.close(render=False)
        self.reference_preview.close(render=False)
        self.stop_preview()
        self.show_snap_hint()
        self.plotter.disable_picking()
        
    def _shift_midpoint_active(self):
        return bool(getattr(self.sketch_instance, 'shift_modifier_active', lambda: False)())

    def pointer_press(self, position, screen, control):
        """Defer the click until release so a drag can turn it into an arc."""
        frame = self.numeric_input()
        placement = self.placement(position, frame)
        if (frame is not None and np.linalg.norm(position - frame.origin)
                <= self.plotter.camera.parallel_scale * .025):
            # The endpoint can be held again after it was already placed.
            placement = LinePlacement(frame.origin)
        can_arc = (not control and not self._shift_midpoint_active() and not self.precision_values and not self.precision_invalid
                   and not (self.sketch_instance.parametric_graph is None
                            and self.sketch_instance.current_part is not None))
        self.pointer = {
            'position': np.array(position, copy=True),
            'screen': screen,
            'placement': placement,
            'can_arc': can_arc,
            'dragging': False,
        }

    def _pointer_arc(self, state, position):
        if not state['can_arc'] or not self.points:
            return None
        endpoint = state['placement'].point
        adds_segment = np.linalg.norm(endpoint - self.points[-1]) >= 1e-7
        points = (self.points[-1], endpoint) if adds_segment else tuple(self.points[-2:])
        tools = self.sketch_data['sketch_func']
        tool_index = next(index for index, item in enumerate(tools) if item is self)
        if len(points) != 2:
            arc = self.chain_arc
            if arc is None or not any(tool is arc for tool in tools):
                return None
            index = next(index for index, item in enumerate(tools) if item is arc)
            radial = arc.points[1] - arc.center
            tangent = np.cross(self.sketch_instance.active_normal, radial)
            tangent *= arc.chain_direction / np.linalg.norm(tangent)
            support = ArcStartSupport(tuple(arc.points), arc_point_names(index), 1, tangent, False, arc.center)
        else:
            direction = points[1] - points[0]
            length = np.linalg.norm(direction)
            if length <= 1e-7:
                return None
            start_index = len(self.points) - (1 if adds_segment else 2)
            names = tuple(line_point_name(tool_index, index) for index in (start_index, start_index + 1))
            support = ArcStartSupport(points, names, 1, direction / length, False)
        end, _ = self.sketch_instance.get_snapped_pos(position)
        if np.linalg.norm(end - support.point) <= 1e-7:
            return None
        axes = tangent_arc_axes(support.point, end, self.sketch_instance.active_normal, support)
        if axes is None or not .005 <= axes[3] <= 2 * np.pi - .005:
            return None
        return support, np.asarray(end), axes, adds_segment

    def pointer_move(self, position, screen, control):
        state = self.pointer
        if state is None:
            return
        state['can_arc'] &= not control and not self._shift_midpoint_active()
        state['dragging'] |= abs(screen[0] - state['screen'][0]) + abs(screen[1] - state['screen'][1]) >= 7
        if not state['dragging'] or not state['can_arc'] or not self.points:
            self.arc_preview.update(None)
            self.draw_preview(position=position)
            return
        result = self._pointer_arc(state, position)
        arc = None if result is None else oval_points(*result[2][:3], sweep=result[2][3])
        changed = self.arc_preview.update(arc, render=False)
        endpoint = state['placement'].point
        segment = [self.points[-1], endpoint] if np.linalg.norm(endpoint - self.points[-1]) >= 1e-7 else None
        changed |= self.show_preview(segment, 'preview_line_actor', render=False)
        changed |= self.reference_preview.update(None, render=False)
        label = None if result is None else 'tangent_line_arc' if result[0].center is None else 'tangent_arc_arc'
        self.show_snap_hint(position, label)
        if changed:
            self.plotter.render()

    def cancel_arc_drag(self):
        if self.pointer is None:
            return False
        self.pointer = None
        changed = self.arc_preview.update(None, render=False)
        changed |= self.show_preview(None, render=False)
        changed |= self.reference_preview.update(None, render=False)
        self.show_snap_hint()
        if changed:
            self.plotter.render()
        return True

    def pointer_release(self, position, screen, control):
        state = self.pointer
        if state is None:
            return False
        dragged = state['dragging'] or (abs(screen[0] - state['screen'][0])
                                         + abs(screen[1] - state['screen'][1]) >= 7)
        has_support = self.points and (len(self.points) >= 2 or self.chain_arc is not None
                                      or np.linalg.norm(state['placement'].point - self.points[-1]) >= 1e-7)
        attempt = dragged and state['can_arc'] and not control and not self._shift_midpoint_active() and has_support
        result = self._pointer_arc(state, position) if attempt else None
        self.cancel_arc_drag()
        if result is None:
            if attempt:
                self.sketch_instance.status_callback('Choose an arc endpoint away from the start tangent.')
                return False
            return self.place_sketch_point(state['position'])
        support, end, (center, first, second, sweep), adds_segment = result
        if adds_segment and not self.place_sketch_point(state['position']):
            return False

        # Store the arc with the same solver input as the dedicated Tangent Arc
        # tool. A following Line is seeded with an explicit coincident joint.
        from UI.model.tools.TangentArc import TangentArc
        through = center + np.cos(sweep / 2.) * first + np.sin(sweep / 2.) * second
        manager = self.sketch_instance
        arc = TangentArc(self.plotter, self.sketch_data, manager)
        arc.points = [support.point.copy(), end.copy(), through]
        arc.center = center
        arc.arc_start_support, arc.arc_tangent = support, True
        arc.chain_direction = float(np.sign(np.dot(np.cross(first, second), manager.active_normal)))
        arc.is_construction = self.is_construction
        self.stop_drawing()
        tools = self.sketch_data['sketch_func']
        tools.append(arc)
        endpoint = arc_point_names(len(tools) - 1)[1]
        manager.activate_line_mode()
        continuation = manager.active_tool
        continuation.continuation_from = self
        continuation.chain_arc = arc
        continuation.start_from(end, endpoint)
        manager.redraw_sketch_geometry()
        manager.sketch_input_changed(continuation)
        manager.status_callback('Tangent arc placed. Click to continue with a line, or drag for another arc.')
        return True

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
        elif reference_changed:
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
            
