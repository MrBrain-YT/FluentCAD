"""Review the exact solid scope before opening a STEP destination."""

from dataclasses import dataclass

from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.panel_inputs import run_viewport_tool, viewport_notice
from UI.model.component_graph import root_component_solids
from UI.model.export import save_step_solids, step_output_path


@dataclass(frozen=True)
class StepOccurrence:
    identity: str
    caption: str
    members: tuple[tuple[int, str], ...]

    @property
    def indices(self):
        return tuple(index for index, _ in self.members)


def _occurrence_scope(graph, identity):
    record, members = root_component_solids(graph, identity)
    return StepOccurrence(identity, record.definition.name, members)


class StepExportDialog(QtWidgets.QDialog):
    def __init__(self, names, selection, occurrence, parent=None, *, translate=lambda message: message):
        super().__init__(parent)
        self.setObjectName('stepExportScope')
        self.setWindowTitle(translate('Export STEP'))
        self.translate = translate
        self.occurrence = occurrence
        self.checked = set(selection)
        layout = QtWidgets.QVBoxLayout(self)
        self.scope = QtWidgets.QComboBox()
        self.scope.setObjectName('stepExportScopeMode')
        self.scope.setAccessibleName(translate('STEP export scope'))
        self.scope.addItem(translate('Whole design'), 'design')
        self.scope.addItem(translate('Checked solid bodies'), 'bodies')
        if occurrence is not None:
            self.scope.addItem(translate('Selected component occurrence'), 'component')
        layout.addWidget(self.scope)
        explanation = QtWidgets.QLabel(translate('STEP contains solid CAD geometry in world coordinates (mm), without Timeline.'))
        explanation.setWordWrap(True)
        layout.addWidget(explanation)

        self.bodies = QtWidgets.QListWidget()
        self.bodies.setObjectName('stepExportBodyRows')
        self.bodies.setAccessibleName(translate('Solid bodies for STEP'))
        for index, name in enumerate(names):
            row = QtWidgets.QListWidgetItem(f'{index + 1}. {name}', self.bodies)
            row.setData(QtCore.Qt.UserRole, index)
        layout.addWidget(self.bodies)
        self.summary = QtWidgets.QLabel()
        self.summary.setTextFormat(QtCore.Qt.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.scope.currentIndexChanged.connect(self._sync)
        self.bodies.itemChanged.connect(self._body_check_changed)
        self.scope.setCurrentIndex(2 if occurrence is not None else 1 if selection else 0)
        self._sync()

    def indices(self):
        mode = self.scope.currentData()
        if mode == 'component':
            return self.occurrence.indices
        if mode == 'design':
            return tuple(range(self.bodies.count()))
        return tuple(sorted(self.checked))

    def _body_check_changed(self, row):
        if self.scope.currentData() != 'bodies':
            return
        index = row.data(QtCore.Qt.UserRole)
        if row.checkState() == QtCore.Qt.Checked:
            self.checked.add(index)
        else:
            self.checked.discard(index)
        self._sync()

    def _sync(self, *_):
        mode = self.scope.currentData()
        indices = frozenset(self.indices())
        with QtCore.QSignalBlocker(self.bodies):
            for index in range(self.bodies.count()):
                row = self.bodies.item(index)
                flags = row.flags()
                if mode == 'bodies':
                    row.setFlags(flags | QtCore.Qt.ItemIsUserCheckable)
                    row.setCheckState(QtCore.Qt.Checked if index in indices else QtCore.Qt.Unchecked)
                    row.setHidden(False)
                else:
                    # Keep checked-body picks intact while reviewing another scope.
                    row.setFlags(flags & ~QtCore.Qt.ItemIsUserCheckable)
                    row.setData(QtCore.Qt.CheckStateRole, None)
                    row.setHidden(index not in indices)
        title = self.translate('Solid bodies: {count}').format(count=len(indices))
        if mode == 'component':
            title = self.translate('Occurrence: {name}').format(name=self.occurrence.caption) + '\n' + title
        self.summary.setText(title)
        self.buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(bool(indices))

    def accept(self):
        if self.indices():
            super().accept()


def export_step_command(owner):
    manager = owner.action_manager
    part = manager.current_part
    graph = getattr(manager, 'parametric_graph', None)
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    solids = tuple(part.solids()) if part is not None else ()

    def notify(reason):
        viewport_notice(owner, 'Export STEP', str(reason), warning=True)
        return False

    if not solids:
        return notify('Create a solid body first.')
    if manager.interaction_locked or manager.sketch_editing:
        return notify('Finish the active operation first.')

    keys = tuple(manager.project_selection.keys())
    component_ids = {identity for kind, identity in keys if kind == 'component'}
    if len(component_ids) > 1:
        return notify('Select one component occurrence at a time.')
    chosen = frozenset(index for kind, index in keys
                       if kind == 'body' and type(index) is int and 0 <= index < len(solids))
    occurrence = None
    if component_ids:
        try:
            if graph is None or graph.latest_solid is not part:
                raise ValueError('The selected component no longer matches the source model.')
            occurrence = _occurrence_scope(graph, next(iter(component_ids)))
        except ValueError as exc:
            return notify(exc)

    def verify_source(check_occurrence):
        if (owner.action_manager is not manager or manager.current_part is not part
                or getattr(manager, 'parametric_graph', None) is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                or manager.interaction_locked or manager.sketch_editing):
            raise ValueError('The source model changed. Reopen Export STEP before saving.')
        if check_occurrence and _occurrence_scope(graph, occurrence.identity) != occurrence:
            raise ValueError('The selected component no longer matches the source model.')

    browser = getattr(owner, 'model_browser', None)
    rows = getattr(browser, 'object_rows', {})
    names = [(row.text(0) if (row := rows.get(('body', i))) is not None
              else tr('Body {number}').format(number=i + 1)) for i in range(len(solids))]
    dialog = StepExportDialog(names, chosen, occurrence, owner.window, translate=tr)
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return False
        indices = dialog.indices()
        if not indices:
            return False
        scoped = dialog.scope.currentData() == 'component'
        verify_source(scoped)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(owner.window, tr('Export STEP'), '',
            tr('STEP model (*.step *.stp)'), options=QtWidgets.QFileDialog.DontConfirmOverwrite)
        if not path:
            return False
        verify_source(scoped)
        target = step_output_path(path).absolute()
        unchanged = review_export_targets(owner, (target,), identity='stepExportOverwriteReview',
                                          title='Replace STEP file?', prompt='Replace the selected STEP file?',
                                          translate=tr)
        if unchanged is None:
            return False

        def before_replace():
            verify_source(scoped)
            unchanged()

        before_replace()
        save_step_solids(part, target, indices, before_replace=before_replace)
        message = tr('STEP exported: {name}').format(name=target.name)
        if hasattr(owner, 'report_status'):
            owner.report_status(message)
        else:
            owner.window.statusBar().showMessage(message, 5000)
        return True
    except (ValueError, RuntimeError, OSError) as exc:
        return notify(exc)
    finally:
        dialog.deleteLater()
