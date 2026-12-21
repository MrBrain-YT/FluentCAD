"""Persist groups of project objects selected together in the viewport."""
from PySide6 import QtWidgets

from UI.model.shell_region_bookmark import SHELL_REGION_SET_KIND, ShellRegionBookmark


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

    def _active_records(self):
        selection = self.owner.action_manager.project_selection
        if (bookmark := selection.shell_region_bookmark()) is not None:
            return [[SHELL_REGION_SET_KIND, bookmark.to_payload()]]
        return list(self._records(selection.keys()))

    def save_selected(self):
        owner = self.owner
        manager = owner.action_manager
        graph = manager.parametric_graph
        tab = getattr(getattr(owner, 'documents', None), 'current', None)
        records = self._active_records()
        tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
        if not records:
            owner.report_status(tr('Select bodies, surfaces, sketches or planes to save a selection set.'))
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
        if (owner.action_manager is not manager or manager.parametric_graph is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not tab
                or records != self._active_records()):
            owner.report_status(tr('The model or selection changed. Save the selection set again.'))
            return
        self.sets[label] = records
        self.refresh()

    def update(self, name):
        owner = self.owner
        manager = owner.action_manager
        if name not in self.sets or (manager.interaction_locked or manager.sketch_editing
                                     or manager.selecting_sketch_plane):
            return False
        records = self._active_records()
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
        selection = owner.action_manager.project_selection
        if len(saved) == 1 and saved[0][0] == SHELL_REGION_SET_KIND:
            tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
            if not owner._direct_model_allowed():
                return False
            try:
                bookmark = ShellRegionBookmark.from_payload(saved[0][1])
                if not selection.restore_shell_region(bookmark):
                    raise ValueError('Show the saved shell before selecting its region.')
            except (ValueError, RuntimeError) as exc:
                owner.report_status(tr(str(exc)))
                return False
            owner.model_browser.sync_scene_selection()
            return True
        for kind, value in saved:
            if kind == 'body_name' and bodies.count(value) == 1:
                kind, value = 'body', bodies.index(value)
            key = kind, value
            if (owner.model_browser.item_for_object_key(key) is not None
                    and (kind != 'surface_body' or selection.surface_available(value))
                    and (kind != 'mesh' or selection.mesh_available(value))):
                keys.append(key)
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
        if (documents := getattr(self.owner, 'documents', None)) is not None:
            documents.refresh()
