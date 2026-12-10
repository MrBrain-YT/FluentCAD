"""Selection fields shared by the two face-based Rule Fillet workflows."""
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import SelectionInput
from UI.model.rule_fillet import RULE_FILLET_MODES, rule_fillet_edges


class RuleFilletControls(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, dialog, form):
        super().__init__(dialog)
        self.dialog, self.form = dialog, form
        self.faces = [set(), set()]
        self.active = 0
        self.rule = QtWidgets.QComboBox()
        for title, identity in RULE_FILLET_MODES:
            self.rule.addItem(title, identity)
        self.rule.currentIndexChanged.connect(self.change_rule)
        form.addRow('Rule', self.rule)
        self.inputs = []
        for i in range(2):
            field = SelectionInput(f'faces in set {i + 1}', lambda _checked=False, index=i: self.toggle_pick(index),
                                   lambda _checked=False, index=i: self.clear(index))
            self.inputs.append(field)
            form.addRow(f'Face Set {i + 1}', field)

    @property
    def mode(self):
        return self.rule.currentData()

    def change_rule(self):
        self.active = 0
        self.dialog.picking_geometry = True
        self.changed.emit()

    def clear(self, index):
        self.faces[index].clear()
        self.active = index
        self.dialog.picking_geometry = True
        self.changed.emit()

    def toggle_pick(self, index):
        self.dialog.picking_geometry = (self.active != index or not self.dialog.picking_geometry
                                        or not self.faces[index])
        self.active = index
        self.changed.emit()

    def pick(self, index):
        if self.mode == 'between' and index in self.faces[1 - self.active]:
            self.dialog.message.setText('This face is already in the other set.')
            return
        target = self.faces[self.active]
        target.symmetric_difference_update({index})
        if not target:
            self.dialog.picking_geometry = True
        self.changed.emit()

    def update_fields(self, visible):
        self.form.setRowVisible(self.rule, visible)
        for i, field in enumerate(self.inputs):
            self.form.setRowVisible(field, visible and (not i or self.mode == 'between'))
            count = len(self.faces[i])
            field.set_selection(f'{count} selected' if count else 'Select', bool(count),
                                picking=self.active == i and self.dialog.picking_geometry)

    def geometry(self):
        first, second = self.faces
        return self.mode, tuple(sorted(first)), tuple(sorted(second)) if self.mode == 'between' else ()

    def edges(self):
        return rule_fillet_edges(self.dialog.manager.current_part, *self.geometry())
