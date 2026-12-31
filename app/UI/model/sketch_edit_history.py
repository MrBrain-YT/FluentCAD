"""Local history for an open planar sketch, separate from document Undo."""
from copy import copy


_LIMIT = 64


def _drawing_steps(tools):
    """Return completed tools and individual segments of a free polyline."""
    for index, tool in enumerate(tools):
        if tool.type == 'line' and not getattr(tool, 'kind', None):
            for count in range(max(2, len(tool.points) - _LIMIT), len(tool.points)):
                prefix = copy(tool)
                prefix.points = tool.points[:count]
                for field in ('point_snaps', 'placed_precision'):
                    values = getattr(tool, field, {})
                    setattr(prefix, field, {i: value for i, value in values.items() if i < count})
                yield [*tools[:index], prefix]
        if index + 1 < len(tools):
            yield tools[:index + 1]


class SketchEditHistory:
    """Record published drafts only. Render-only candidates never pass here."""

    @property
    def history_edit_graph(self):
        return getattr(self, '_history_edit_graph', None)

    @history_edit_graph.setter
    def history_edit_graph(self, graph):
        previous = self.history_edit_graph
        if graph is None:
            self._sketch_baseline = self._sketch_group_start = None
            self._sketch_group_depth = 0
        else:
            data = graph.to_data()
            if (previous is not None and self.sketch_editing and self.history_edit_id is not None
                    and getattr(self.sketch_modifier, 'stroke_base', None) is None):
                self._record_draft(self._sketch_baseline, data)
            self._sketch_baseline = data
        self._history_edit_graph = graph

    def _record_draft(self, before, after):
        if before is None or before == after or self._sketch_group_depth:
            return
        stack = self._constraint_changes
        if stack:
            previous, last = stack[-1]
            # Some tools explicitly announce their change before publication.
            if last == after and previous == before:
                return
            if last != before:
                stack.clear()
            else:
                before = last
        stack.append((before, after))
        del stack[:-_LIMIT]
        self._constraint_redos.clear()

    def record_sketch_constraint_change(self, candidate, *, before_graph=None):
        before = self._sketch_baseline if before_graph is None else before_graph.to_data()
        self._record_draft(before, candidate.to_data())

    def begin_sketch_undo_group(self):
        if not self._sketch_group_depth:
            self._sketch_group_start = self._sketch_baseline
        self._sketch_group_depth += 1

    def end_sketch_undo_group(self):
        if not self._sketch_group_depth:
            return
        self._sketch_group_depth -= 1
        if not self._sketch_group_depth:
            self._record_draft(self._sketch_group_start, self._sketch_baseline)
            self._sketch_group_start = None

    def _record_drawings(self, sketch, candidate, *, first=False):
        """Split a batch of pending drawing tools into reversible user steps."""
        from UI.model.sketch_capture import capture_sketch

        tools = sketch['sketch_func']
        if not tools:
            if not first:
                self._record_draft(self._sketch_baseline, candidate.to_data())
            return
        if first:
            def initial_state(batch):
                data = candidate.to_data()
                feature = next(f for f in data['features'] if f['id'] == self.history_edit_id)
                definition = capture_sketch({'sketch_func': batch}, self.active_center, self.u_axis, self.v_axis)
                feature['parameters'].update(definition)
                return data

            before = initial_state([])
        else:
            before = self._sketch_baseline
        # A partial batch can lack a reference used by a precision constraint.
        # In that case keep the joined operation as a single valid edit.
        from collections import deque
        for batch in deque(_drawing_steps(tools), maxlen=_LIMIT - 1):
            try:
                partial = (initial_state(batch) if first else
                           self.merged_history_graph(draft={'sketch_func': batch}).to_data())
            except (ValueError, RuntimeError, KeyError, IndexError):
                continue
            self._record_draft(before, partial)
            before = partial
        self._record_draft(before, candidate.to_data())

    def _step_sketch_history(self, *, redo=False):
        if (self._sketch_group_depth or self.history_drag_name is not None
                or self.history_dimension_editor_index is not None or self.history_dimension_drag is not None
                or getattr(self, 'inline_spatial_session', None) is not None
                or getattr(self.sketch_modifier, 'stroke_base', None) is not None):
            return False
        if self.active_tool is not None:
            stop = getattr(self, 'stop_drawing_for_history', None)
            if stop is None:
                return False
            stop()
        if self.sketch_modifier is not None:
            # Repeating pick tools can remain active after a successful edit.
            # Drop their transient preview before swapping the solved geometry.
            if getattr(self.sketch_modifier, 'command', None) not in (
                    'trim', 'constraint', 'extend', 'break', 'offset', 'offset_chain',
                    'fillet', 'chamfer', 'blend', 'dimension'):
                return False
            self.stop_sketch_modifier()
        draft = self.get_current_sketch_data()
        if draft and draft['sketch_func']:
            try:
                self._prepare_named_sketch()
            except (ValueError, RuntimeError) as error:
                self.status_callback(str(error))
                return False
        if not (self._constraint_redos if redo else self._constraint_changes):
            self.status_callback('Nothing to redo.' if redo else 'Nothing to undo.')
            return False
        if not self._restore_constraint_change(redo=redo):
            return False
        self._history_snap_cache = None
        self.sketch_activity_callback()
        return True
