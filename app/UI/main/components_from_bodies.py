"""Preview an ownership-only batch and commit one independent component per body."""
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import component_projection, create_components_from_bodies, root_body_sources


def _suggestions(graph, sources, browser):
    records, _ = component_projection(graph)
    used = {entry.definition.name.casefold() for entry in records.values()}
    result = []
    for index, _ in sources:
        row = browser.object_rows.get(('body', index))
        body = row.text(0) if row is not None else f'Body {index + 1}'
        base = body.strip()[:80].strip() or f'Body {index + 1}'
        name, counter = base, 2
        while name.casefold() in used:
            suffix = f' ({counter})'
            name = base[:80 - len(suffix)] + suffix
            counter += 1
        used.add(name.casefold())
        result.append((index, body, name))
    return result


class ComponentsFromBodiesDialog(QtWidgets.QDialog):
    def __init__(self, suggestions, parent=None, *, translate=None):
        super().__init__(parent)
        tr = translate or (lambda value: value)
        self.entries = None
        self.indices = [index for index, _, _ in suggestions]
        self.setWindowTitle(tr('Create Components from Bodies'))
        self.resize(545, 330)
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(tr(
            'One component per root body. Geometry stays in place and existing Timeline operations are kept.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QtWidgets.QTableWidget(len(suggestions), 2)
        self.table.setHorizontalHeaderLabels((tr('Body'), tr('Component name')))
        self.table.setMinimumWidth(0)
        self.table.setMinimumHeight(130)
        self.table.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Expanding)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        for i, (_, body, name) in enumerate(suggestions):
            item = QtWidgets.QTableWidgetItem(body)
            item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
            self.table.setItem(i, 0, item)
            self.table.setItem(i, 1, QtWidgets.QTableWidgetItem(name))
        layout.addWidget(self.table)
        self.message = QtWidgets.QLabel(tr('Enter a component name of at most 80 printable characters.'))
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Create Components'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.table.itemChanged.connect(self._validate)
        self._validate()

    def _validate(self, *_):
        names = [self.table.item(row, 1).text().strip() for row in range(len(self.indices))]
        valid = all(1 <= len(name) <= 80 and name.isprintable() for name in names)
        self.entries = tuple(zip(self.indices, names, strict=True)) if valid else None
        self.message.setVisible(not valid)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(valid)
        return valid

    def accept(self):
        if self._validate():
            super().accept()


def _browser_indices(browser, key, *, all_root=False):
    if all_root:
        folder = browser.groups['Bodies']
        return tuple(int(key[1]) for i in range(folder.childCount())
                     if (key := folder.child(i).data(0, browser.OBJECT_ROLE)) and key[0] == 'body')
    keys = tuple(browser.selected_object_keys())
    if key is not None and key not in keys:
        keys = (key,)
    return tuple(sorted(index for kind, index in keys if kind == 'body'))


def can_create_components(manager, browser, key=None, *, all_root=False):
    if (manager is None or manager.parametric_graph is None or getattr(manager, 'active_component_occurrence', None) is not None
            or manager.parametric_graph.latest_solid is not manager.current_part):
        return False
    try:
        root_body_sources(manager.parametric_graph, _browser_indices(browser, key, all_root=all_root))
    except ValueError:
        return False
    return True


def open_components_from_bodies(owner, key=None, *, all_root=False):
    if not owner._direct_model_allowed():
        return False
    manager, browser = owner.action_manager, owner.model_browser
    graph = manager.parametric_graph
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    if graph is None or graph.latest_solid is not manager.current_part or manager.active_component_occurrence is not None:
        owner.report_status(translate('Activate Root and select parametric solid bodies first.'))
        return False
    current = owner._model_edit_baseline(manager, graph)
    dialog = None
    try:
        sources = root_body_sources(graph, _browser_indices(browser, key, all_root=all_root))
        dialog = ComponentsFromBodiesDialog(_suggestions(graph, sources, browser), owner.window, translate=translate)
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return False
        if (not owner._direct_model_allowed() or not current()
                or manager.current_part is not graph.latest_solid or manager.active_component_occurrence is not None):
            raise ValueError('The body selection changed. Open Create Components from Bodies again.')
        candidate, definitions = create_components_from_bodies(graph, dialog.entries)
        if manager.install_parametric_graph(candidate, preserve_camera=True) is False:
            return False
        owner.report_status(translate('Created components without moving their bodies.'))
        return bool(definitions)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(translate(str(exc)))
        return False
    finally:
        if dialog is not None:
            dialog.deleteLater()
