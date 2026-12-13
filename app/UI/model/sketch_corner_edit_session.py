"""Preview an edited fillet or chamfer while leaving the active draft intact."""
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_corners import corner_entry, corner_source_name, update_corner_graph


class SketchCornerEditSession:
    command = 'corner_edit'

    def __init__(self, manager, key, inputs, station=None):
        self.manager = manager
        self.graph = manager.history_edit_graph
        self.sketch_id = manager.history_edit_id
        self.key = key
        self.inputs = inputs
        self.station = station
        _, _, entry = corner_entry(self.graph, self.sketch_id, key)
        self.sources = entry['sources']
        self.preview = []
        self.preview_key = None
        self.candidate = None
        self.swapped = False

    def _active(self):
        manager = self.manager
        return (manager.sketch_modifier is self and manager.history_edit_graph is self.graph
                and manager.history_edit_id == self.sketch_id)

    def clear_preview(self):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        self.preview.clear()
        self.candidate = self.preview_key = None

    def close(self):
        visible = bool(self.preview)
        self.clear_preview()
        if visible:
            self.manager.plotter.render()

    def hover(self):
        return None

    def apply(self):
        return False

    def swap_sides(self):
        self.swapped = not self.swapped
        self.refresh_preview()
        return True

    def refresh_preview(self):
        manager = self.manager
        if not self._active():
            self.close()
            manager.status_callback('The sketch changed. Select the corner again.')
            return False
        mode, size, secondary = self.inputs()
        station = self.station() if self.station is not None else None
        token = mode, size, secondary, station, self.swapped
        if token == self.preview_key:
            return self.candidate is not None
        self.clear_preview()
        self.preview_key = token
        text = 'Edit the existing corner. The source curves remain linked.'
        try:
            candidate = update_corner_graph(self.graph, self.sketch_id, self.key,
                                            size=size, mode=mode, secondary=secondary, swap=self.swapped, station=station)
            if candidate is not self.graph:
                sketch = candidate.results[self.sketch_id]
                matching = {}
                for entity, tool in zip(sketch.entities, sketch.tools):
                    for segment, edge in indexed_sketch_edges(tool, tuple(sketch.plane.z_dir)):
                        name = corner_source_name(entity, segment, edge)
                        if name in self.sources:
                            matching[name] = edge
                ordered = self.sources[::-1] if self.swapped and mode != 'equal' else self.sources
                for name, color in zip(ordered, ('#c58524', '#3d84ca')):
                    if name in matching:
                        self.preview.append(manager.draw_sketch_edge(matching[name], color, 4, pickable=False))
                edge = next(edge for name, edge in sketch.corner_edges if name == self.key)
                self.preview.append(manager.draw_sketch_edge(edge, '#199987', 5, pickable=False))
                text = 'Apply to keep the previewed corner.'
                if station is not None:
                    text = f'Radius: {edge.radius:.8g} mm. {text}'
                self.candidate = candidate
        except (ValueError, RuntimeError) as exc:
            self.clear_preview()
            self.preview_key = token
            text = str(exc)
        manager.plotter.render()
        manager.status_callback(text)
        return self.candidate is not None

    def confirm(self):
        if not self.refresh_preview() or not self._active():
            return False
        manager, candidate = self.manager, self.candidate
        self.clear_preview()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.set_history_selection([('corner', self.key)], render=False)
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback('Sketch corner updated.')
        return True
