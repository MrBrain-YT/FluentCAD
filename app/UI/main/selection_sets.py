"""Persist groups of project objects selected together in the viewport."""
from PySide6 import QtWidgets


class SelectionSets:
    def __init__(self, owner):
        self.owner = owner
        self.sets = {}

    def _records(self, keys):
        graph = self.owner.action_manager.parametric_graph
        bodies = graph.body_names.get(graph.latest_solid_id, ()) if graph else ()
        for kind, value in sorted(keys, key=lambda key: (key[0], str(key[1]))):
            if kind == 'body' and value < len(bodies) and bodies[value] is not None:
                yield ['body_name', bodies[value]]
            else:
                yield [kind, value]

    def save_selected(self):
        owner = self.owner
        keys = owner.action_manager.project_selection.keys()
        if not keys:
            owner.report_status('Select bodies, sketches or planes to save a selection set.')
            return
        label, accepted = owner.panel_inputs.getText(owner.window, 'New Selection Set', 'Set name')
        label = label.strip()
        if not accepted or not 1 <= len(label) <= 80:
            return
        if label not in self.sets and len(self.sets) >= 100:
            owner.report_status('A document can contain up to 100 selection sets.')
            return
        if label in self.sets and QtWidgets.QMessageBox.question(owner.window, 'Replace Selection Set',
                f'Replace {label}?') != QtWidgets.QMessageBox.Yes:
            return
        self.sets[label] = list(self._records(keys))
        self.refresh()

    def update(self, name):
        owner = self.owner
        manager = owner.action_manager
        if name not in self.sets or (manager.interaction_locked or manager.sketch_editing
                                     or manager.selecting_sketch_plane):
            return False
        records = list(self._records(manager.project_selection.keys()))
        if not records or records == self.sets[name]:
            return False
        self.sets[name] = records
        self.refresh()
        owner.report_status(f'Updated selection set: {name}')
        return True

    def select(self, name):
        owner = self.owner
        graph = owner.action_manager.parametric_graph
        bodies = graph.body_names.get(graph.latest_solid_id, ()) if graph else ()
        saved = self.sets.get(name, [])
        keys = []
        for kind, value in saved:
            if kind == 'body_name' and bodies.count(value) == 1:
                kind, value = 'body', bodies.index(value)
            if (kind, value) in owner.model_browser.object_rows:
                keys.append((kind, value))
        if keys:
            owner.select_project_objects(keys)
        if len(keys) != len(saved):
            owner.report_status(f'{len(saved) - len(keys)} saved objects are unavailable in this model.')

    def manage(self):
        owner = self.owner
        if not self.sets:
            owner.report_status('This document has no selection sets.')
            return
        names = list(self.sets)
        label, accepted = owner.panel_inputs.getItem(owner.window, 'Manage Selection Sets', 'Set', names, editable=False)
        if not accepted:
            return
        dialog = QtWidgets.QDialog(owner.window)
        dialog.setWindowTitle('Edit Selection Set')
        layout = QtWidgets.QFormLayout(dialog)
        field = QtWidgets.QLineEdit(label)
        delete = QtWidgets.QCheckBox('Remove this set')
        layout.addRow('Name', field)
        layout.addRow(delete)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if owner.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
            return
        updated = field.text().strip()
        if delete.isChecked():
            del self.sets[label]
        elif updated != label and 1 <= len(updated) <= 80 and updated not in self.sets:
            self.sets[updated] = self.sets.pop(label)
        self.refresh()

    def refresh(self):
        self.owner.model_browser.set_selection_sets(self.sets)
        if hasattr(self.owner, 'documents'):
            self.owner.documents.refresh()
