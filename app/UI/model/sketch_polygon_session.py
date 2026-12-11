"""Viewport workflow for adding one removable regular-polygon constraint."""

from UI.model.sketch_constraint_session import SketchConstraintSession
from UI.model.sketch_polygon_constraint import IncompletePolygon, polygon_constraint


class PolygonConstraintSession(SketchConstraintSession):
    def __init__(self, manager):
        super().__init__(manager, 'polygon')

    def preselect(self, points, actors):
        super().preselect(points, actors)
        try:
            self._entry(target for target, _edge in self.selected)
        except IncompletePolygon:
            pass
        except ValueError as exc:
            self.clear_preview()
            self.selected.clear()
            self.manager.status_callback(str(exc))

    def _entry(self, targets):
        state = self.manager.history_edit_graph.results[self.manager.history_edit_id].constraint_status
        return polygon_constraint((target.refs for target in targets), state.points)

    def _ordered_targets(self, targets):
        if any(target.kind != 'line' for target in targets):
            return None
        try:
            self._entry(targets)
        except ValueError:
            return None
        return targets

    def prompt(self):
        if self.has_complete_selection():
            return 'Polygon: click or press Enter to apply the preview.'
        return 'Polygon: select the straight sides of one closed loop.'

    def apply(self):
        if not self.has_complete_selection():
            state = self.manager.history_edit_graph.results[self.manager.history_edit_id].constraint_status
            picked = self._pick(state) if state is not None else None
            if picked is not None:
                targets = [target for target, _ in self.selected] + [picked[0]]
                try:
                    self._entry(targets)
                except IncompletePolygon:
                    pass
                except ValueError as exc:
                    self.clear_preview()
                    self.selected.clear()
                    self.manager.status_callback(str(exc))
                    return False
        return super().apply()
