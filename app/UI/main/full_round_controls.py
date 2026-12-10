"""Center/side face roles for the analytic Full Round command."""
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import SelectionInput


class FullRoundControls(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, dialog, form):
        super().__init__(dialog)
        self.dialog, self.form = dialog, form
        self.faces = [None, None, None]
        self.active = 0
        self.note = QtWidgets.QLabel('Supports one rectangular box. Select the center and two opposite side faces.')
        self.note.setWordWrap(True)
        self.note.setProperty('role', 'muted')
        form.addRow(self.note)
        self.inputs = []
        for i, label in enumerate(('Center Face', 'Side Face 1', 'Side Face 2')):
            field = SelectionInput(label.lower(), lambda _checked=False, index=i: self.toggle_pick(index),
                                   lambda _checked=False, index=i: self.clear(index))
            self.inputs.append(field)
            form.addRow(label, field)

    def toggle_pick(self, index):
        self.dialog.picking_geometry = (self.active != index or not self.dialog.picking_geometry
                                        or self.faces[index] is None)
        self.active = index
        self.changed.emit()

    def clear(self, index):
        self.faces[index] = None
        self.active = index
        self.dialog.picking_geometry = True
        self.changed.emit()

    def pick(self, index):
        slot = self.active
        if index == self.faces[slot]:
            self.clear(slot)
            return
        if index in self.faces:
            self.dialog.message.setText('This face is already used by another field.')
            return
        self.faces[slot] = index
        if None in self.faces:
            self.active = self.faces.index(None)
        else:
            self.dialog.picking_geometry = False
        self.changed.emit()

    def update_fields(self, visible):
        self.form.setRowVisible(self.note, visible)
        for i, field in enumerate(self.inputs):
            self.form.setRowVisible(field, visible)
            selected = self.faces[i] is not None
            field.set_selection('1 selected' if selected else 'Select', selected,
                                picking=self.active == i and self.dialog.picking_geometry)
