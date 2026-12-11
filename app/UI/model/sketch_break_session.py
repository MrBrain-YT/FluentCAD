"""Viewport preview and undoable sketch Break."""
import numpy as np

from UI.model.sketch_break import break_sketch_segment, split_point


class SketchBreakSession:
    command = 'break'

    def __init__(self, manager):
        self.manager = manager
        self.preview = None
        self.target = None
        self.key = None

    def close(self):
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
            self.manager.plotter.render()
        self.target = self.key = None

    def hover(self):
        manager = self.manager
        try:
            picker = manager._pick_actor(manager.history_segment_actors, tolerance=.006)
            item = manager.history_segment_actors.get(picker.GetActor()) if picker is not None else None
            if item is None:
                self.close()
                return
            index, segment, edge, editable = item
            if not editable:
                raise ValueError('Choose a native straight segment or arc.')
            point = manager.get_local_pos_in_sketch(manager._screen_to_sketch_plane())
            sketch = manager.history_edit_graph.results[manager.history_edit_id]
            projected = split_point(sketch, index, segment, point, edge=edge)
            self.target = index, segment, projected
            key = index, segment, tuple(projected)
            if key == self.key:
                return
            self.key = key
            if self.preview is None:
                self.preview = manager.plotter.add_points(np.zeros((1, 3)), color='#d36821',
                    point_size=13, pickable=False, reset_camera=False, render=False)
            self.preview.SetPosition(*manager.get_global_pos_in_sketch(projected))
            manager.status_callback('Break: click to split into two connected segments.')
            manager.plotter.render()
        except (ValueError, RuntimeError) as exc:
            self.close()
            manager.status_callback(str(exc))

    refresh_preview = hover

    def apply(self):
        self.hover()
        if self.target is None:
            return False
        manager = self.manager
        try:
            candidate, middle = break_sketch_segment(
                manager.history_edit_graph, manager.history_edit_id, *self.target)
        except (ValueError, RuntimeError) as exc:
            manager.status_callback(str(exc))
            return False
        self.close()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.history_selection = ('point', middle)
        manager.render_history_sketch()
        manager.status_callback('Segment split. Continue selecting segments or press Enter to finish.')
        return True
