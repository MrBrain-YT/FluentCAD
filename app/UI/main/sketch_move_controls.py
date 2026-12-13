"""Feed planar gizmo motion through the same fields as numeric Move / Copy."""
from PySide6 import QtCore


class SketchMoveControls:
    def __init__(self, panel, x, y, angle, copy, manager):
        self.panel = panel
        self.x, self.y, self.angle, self.copy = x, y, angle, copy
        self.manager = manager
        self._exact = {}
        self.fields = {'move_x': (x,), 'move_y': (y,), 'free': (x, y), 'rotation': (angle,)}
        for field in (x, y):
            field.set_length_unit(manager.document_units)

    def set_variables(self):
        graph = self.manager.history_edit_graph
        variables = graph.values_for(self.manager.history_edit_id)
        for field in (self.x, self.y, self.angle):
            if variables != field.variables:
                parameter = field.stored_expression() or field.value()
                field.load_parameter(parameter, variables)

    def _value(self, field):
        if field in self._exact:
            shown, authored = self._exact[field]
            if field.value() == shown and field.stored_expression() is None:
                return authored
            self._exact.pop(field)
        return field.value()

    def values(self):
        return (self._value(self.x), self._value(self.y)), self.angle.value(), self.copy.isChecked()

    def can_drag(self, key):
        return all(field.stored_expression() is None for field in self.fields[key])

    def set_drag_value(self, key, value, *, refresh=True, exact=False):
        if not self.can_drag(key):
            return False
        fields = self.fields[key]
        values = value if key == 'free' else (value,)
        rounded = [min(field.maximum(), max(field.minimum(), round(item, field.decimals())))
                   for field, item in zip(fields, values)]
        before = tuple(self._value(field) for field in fields)
        blockers = [QtCore.QSignalBlocker(field) for field in fields]
        for field, number, original in zip(fields, rounded, values):
            field.setValue(number)
            if exact:
                self._exact[field] = number, float(original)
            else:
                self._exact.pop(field, None)
        del blockers
        changed = tuple(self._value(field) for field in fields) != before
        if refresh and changed:
            self.panel.refresh()
        return changed

    @staticmethod
    def drag_hint(key):
        return {
            'free': 'Drag to move freely on the sketch plane.',
            'move_x': 'Drag along the sketch X direction.',
            'move_y': 'Drag along the sketch Y direction.',
            'rotation': 'Drag around the current pivot to rotate the selection.',
        }[key]
