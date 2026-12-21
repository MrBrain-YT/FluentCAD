"""Center/side face roles for the analytic Full Round command."""
from PySide6 import QtCore, QtWidgets

from UI.main.fillet_sets import EdgeSetList
from UI.main.operation_fields import SelectionInput


class FullRoundControls(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, dialog, form):
        super().__init__(dialog)
        self.dialog, self.form = dialog, form
        self.sets = [[None, None, None]]
        self.active_set = 0
        self.tr_text = str
        self.active = 0
        self.note = QtWidgets.QLabel('Select a rectangular center and opposite sides, or a flat ring and its inner and outer cylindrical walls.')
        self.note.setWordWrap(True)
        self.note.setProperty('role', 'muted')
        form.addRow(self.note)
        self.set_list = EdgeSetList('Full Round Fillet', 'Support', dialog, entity='face')
        self.set_list.selection_changed.connect(self.select_set)
        self.set_list.added.connect(self.add_set)
        self.set_list.removed.connect(self.remove_set)
        form.addRow(self.set_list)
        self.inputs = []
        for i, label in enumerate(('Center Face', 'Side Face 1', 'Side Face 2')):
            field = SelectionInput(label.lower(), lambda _checked=False, index=i: self.toggle_pick(index),
                                   lambda _checked=False, index=i: self.clear(index))
            self.inputs.append(field)
            form.addRow(label, field)

    def set_language(self, text):
        self.tr_text = text
        self.set_list.table.setHeaderLabels([text('Selection Set'), text('Type'), text('Support')])
        self.set_list.row_label = lambda n, count: f'{n}: ' + text('{count} faces selected').format(count=count)
        for label, field in zip(('Center Face','Side Face 1','Side Face 2'),self.inputs,strict=True):
            self.form.labelForField(field).setText(text(label))

    @property
    def faces(self):
        return self.sets[self.active_set]

    def select_set(self, index):
        self.active_set = index
        self.active = self.faces.index(None) if None in self.faces else 0
        self.dialog.picking_geometry = True
        self.changed.emit()

    def add_set(self):
        available = next((i for i, group in enumerate(self.sets) if None in group), len(self.sets))
        if available == len(self.sets):
            self.sets.append([None, None, None])
        self.select_set(available)

    def remove_set(self):
        if len(self.sets) > 1:
            del self.sets[self.active_set]
            self.select_set(min(self.active_set, len(self.sets) - 1))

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
        self.form.setRowVisible(self.set_list, visible)
        if visible:
            self.set_list.show_rows([(3 - group.count(None), self.tr_text('Full Round'),
                                      self.tr_text('Ready' if None not in group else 'Choose faces')) for group in self.sets],
                                    self.active_set)
        for i, field in enumerate(self.inputs):
            self.form.setRowVisible(field, visible)
            selected = self.faces[i] is not None
            field.set_selection(self.tr_text('1 selected' if selected else 'Select'), selected,
                                picking=self.active == i and self.dialog.picking_geometry)
