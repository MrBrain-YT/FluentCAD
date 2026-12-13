"""Non-destructive preview of a new distance for one existing sketch offset."""
import numpy as np

from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.expressions import evaluate_expression
from UI.model.sketch_offset import change_sketch_offset_distance, offset_curve_id
from UI.model.sketch_offset_grip import OffsetDistanceGrip


class SketchOffsetEditSession:
    command = 'offset_edit'

    def __init__(self, manager, offset_id):
        self.manager = manager
        self.offset_id = offset_id
        self.graph, self.sketch_id = manager.history_edit_graph, manager.history_edit_id
        feature = next((f for f in self.graph.features if f.id == self.sketch_id), None) if self.graph else None
        entry = next((item for item in feature.parameters.get('offsets', ()) if item['id'] == offset_id), None) if feature else None
        if entry is None or self.sketch_id not in self.graph.results:
            raise ValueError('Select a linked sketch offset.')
        self.both_sides = entry.get('both_sides', False)
        self.initial_join = self._last_join = entry.get('join', 'auto')
        self.allow_join = len(entry['sources']) > 1 or bool(entry.get('holes'))
        self.unit = manager.document_units
        authored = self._initial_authored = entry['distance']
        self._initial_distance = (evaluate_expression(authored, self.graph.values_for(self.sketch_id))
                                  if isinstance(authored, str) else float(authored))
        self.initial = (authored if isinstance(authored, str) and not self._literal(authored)
                        else f'{self._initial_distance / LENGTH_UNITS[self.unit]:.12g}')
        # Retain exact initial authored value; the rounded display is not a new edit.
        self.preview_key = None
        self.preview = []
        self.candidate = None
        self.grip = OffsetDistanceGrip(manager, entry, self.graph.results[self.sketch_id])
        self.dragging = False
        self._drag_distance = None
        self.set_drag_text = None
        self._last_text = self.initial

    def _active(self):
        return (self.manager.history_edit_graph is self.graph and self.manager.history_edit_id == self.sketch_id
                and self.manager.sketch_modifier is self)

    def clear_geometry(self):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        self.preview.clear()
        self.candidate = self.preview_key = None

    def clear_preview(self):
        if self.dragging:
            self.dragging = False
            self._drag_distance = None
            self.clear_geometry()
            self.refresh_preview(self._last_text, self._last_join)

    def close(self):
        had_preview = bool(self.preview) or self.grip.actor is not None
        self.dragging = False
        self.clear_geometry()
        self.grip.hide()
        if had_preview:
            self.manager.plotter.render()

    def apply(self):
        if not self._active() or self.set_drag_text is None or not self.grip.hit():
            return False
        self.dragging = True
        self._start_pixel = np.asarray(self.manager.plotter.iren.get_event_position())
        self._drag_distance = None
        return True

    def hover(self):
        if not self.dragging or not self._active():
            return False
        pixels = np.asarray(self.manager.plotter.iren.get_event_position()) - self._start_pixel
        if np.linalg.norm(pixels) < 3.:
            return False
        try:
            distance = self.grip.pointer()
            if self._drag_distance is not None and abs(distance - self._drag_distance) <= 1e-6:
                return True
            sides = self.grip.geometry(distance)
        except (ValueError, RuntimeError) as exc:
            self.manager.status_callback(str(exc))
            return False
        self._drag_distance = distance
        self.clear_geometry()
        manager = self.manager
        for side, groups in sides:
            for group in groups:
                for edge in group:
                    color = '#3d84ca' if side == 'minus' else '#199987'
                    self.preview.append(manager.draw_sketch_edge(edge, color, 4, pickable=False))
        self.grip.show(distance)
        manager.plotter.render()
        manager.status_callback(f'Offset preview: {distance / LENGTH_UNITS[self.unit]:.8g} {self.unit}')
        return True

    def release(self):
        if not self.dragging:
            return False
        valid = self.hover()
        self.dragging = False
        distance, self._drag_distance = self._drag_distance, None
        if not self._active():
            return False
        if not valid or distance is None:
            self.clear_geometry()
            self.refresh_preview(self._last_text, self._last_join)
            return False
        text = f'{distance / LENGTH_UNITS[self.unit]:.12g}'
        # Setting the field requests full dependency validation but does not
        # put the preview in history. Apply remains the one commit point.
        self.set_drag_text(text)
        return True

    @staticmethod
    def _literal(text):
        try:
            evaluate_expression(text)
        except ValueError:
            return False
        return True

    def refresh_preview(self, text, join=None):
        manager = self.manager
        if not self._active():
            self.close()
            manager.status_callback('The sketch changed. Select the offset again.')
            return False
        normalized = text.strip().replace(',', '.')
        join = self.initial_join if join is None else join
        key = normalized, join
        if self.preview_key == key:
            return self.candidate is not None
        self.clear_geometry()
        self.preview_key = key
        self._last_text, self._last_join = text, join
        message = ('Enter a positive distance for both sides.' if self.both_sides else
                   'Enter a signed distance. A negative value offsets to the opposite side.')
        try:
            if not normalized:
                raise ValueError('Enter an offset distance or parameter.')
            literal = self._literal(normalized)
            unchanged = normalized == self.initial.strip().replace(',', '.')
            if unchanged:
                value, authored = self._initial_distance, self._initial_authored
            else:
                authored = length_expression(normalized, self.unit)
                value = evaluate_expression(authored, self.graph.values_for(self.sketch_id))
                if literal:
                    authored = float(value)
            if not unchanged or join != self.initial_join:
                changed = change_sketch_offset_distance(self.graph, self.sketch_id, self.offset_id, authored,
                                                        join=join)
                edges = changed.results[self.sketch_id].offset_edges
                for name, edge in edges:
                    if offset_curve_id(name) == self.offset_id:
                        color = '#3d84ca' if f':{self.offset_id}:minus:' in name else '#199987'
                        self.preview.append(manager.draw_sketch_edge(edge, color, 4, pickable=False))
                message = f'Offset preview: {value / LENGTH_UNITS[self.unit]:.8g} {self.unit}'
                self.candidate = changed
            if literal:
                self.grip.show(value)
            else:
                self.grip.hide()
        except (ValueError, RuntimeError) as exc:
            self.clear_geometry()
            self.grip.hide()
            self.preview_key = key
            message = str(exc)
        manager.plotter.render()
        manager.status_callback(message)
        return self.candidate is not None

    def confirm(self, text, join=None):
        if not self.refresh_preview(text, join) or not self._active():
            return False
        manager, candidate = self.manager, self.candidate
        self.close()
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        manager.set_history_selection([('offset', self.offset_id)], render=False)
        manager.render_history_sketch()
        manager.sketch_activity_callback()
        manager.status_callback('Offset distance updated.')
        return True
