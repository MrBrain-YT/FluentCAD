"""Local versions are immutable snapshots; historical models open as editable copies."""
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.document_tabs import Document
from UI.main.model_change_review import review_hosted_model_change
from UI.main.panel_inputs import run_viewport_tool
from UI.main.project_access_mode import project_access
from UI.model.named_version_comparison import compare_named_version
from UI.model.named_project_versions import (
    list_named_versions, load_named_version, project_revision, promote_named_version as promote_local,
    save_named_version as archive_version,
)


def _active(owner):
    docs = owner.documents
    if not owner._direct_model_allowed() or not docs.can_switch():
        return None
    mode = project_access(owner)
    docs.refresh()
    document = docs.current
    if document.path is None or document.shared_output:
        return None
    path = Path(document.path)
    if mode.offline is not None:
        workspace = mode.workspace(owner)
        if path.parent != workspace.path:
            # Named versions must not add another member to an extracted bundle.
            raise ValueError('Open a stand-alone project in the offline folder to use Named Versions.')
        workspace.project_path(path)
    elif mode.panel is not None and mode.panel.is_shared_original(path):
        return None
    return docs, document, path, owner.document_fingerprint(), mode


def _review_active(owner, tr, *, require_saved=False):
    try:
        active = _active(owner)
        if active is not None and (not require_saved or not active[1].dirty):
            return active
    except (OSError, ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return None
    owner.report_status(tr('Save and finish the project before using Named Versions.'))
    return None


def _active_disk_revision(document, path):
    observed = project_revision(path)
    if document.file_revision is not None and observed != document.file_revision:
        raise ValueError('This file changed on disk. Reopen it before using local versions.')
    return observed


def _still_in_mode(owner, path, mode):
    if project_access(owner) != mode:
        return False
    if mode.offline is None:
        return True
    try:
        workspace = mode.workspace(owner)
        return path.parent == workspace.path and workspace.project_path(path) == path
    except (OSError, ValueError, RuntimeError):
        return False


def _unchanged(owner, docs, document, path, fingerprint, mode):
    return (owner.documents is docs and docs.current is document and document.path == str(path)
            and owner._direct_model_allowed() and docs.can_switch()
            and _still_in_mode(owner, path, mode) and owner.document_fingerprint() == fingerprint)


def save_named_version(owner):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if (active := _review_active(owner, tr, require_saved=True)) is None:
        return False
    docs, document, path, fingerprint, mode = active

    def unchanged():
        return _unchanged(owner, docs, document, path, fingerprint, mode) and not document.dirty

    try:
        stamp = _active_disk_revision(document, path)
        name, accepted = owner.panel_inputs.getText(owner.window, 'Save Named Version…', 'Version name:')
        if not accepted or not unchanged():
            return False
        destination = archive_version(path, name, stamp, unchanged=unchanged)
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    owner.report_status(tr('Saved local version: {name}').format(name=destination.stem))
    return True


class NamedVersionPicker(QtWidgets.QDialog):
    """A read-only local history display. Selection never opens a file."""
    def __init__(self, path, versions, title, prompt, tr, parent=None, *, compare=None):
        super().__init__(parent)
        self.setObjectName('localProjectVersionHistory')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr(title))
        self.versions = tuple(versions)
        self.tr_text = tr
        self.compare = compare
        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QLabel(tr(prompt))
        heading.setWordWrap(True)
        heading.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(heading)
        self.project_path = QtWidgets.QLabel(str(path))
        self.project_path.setTextFormat(QtCore.Qt.PlainText)
        self.project_path.setWordWrap(True)
        self.project_path.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(self.project_path)
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName('filterNamedProjectVersions')
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr('Filter versions by name'))
        self.search.setAccessibleName(tr('Filter versions by name'))
        layout.addWidget(self.search)
        self.rows = QtWidgets.QListWidget()
        self.rows.setAccessibleName(tr('Local Versions'))
        self.rows.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.rows.setMinimumHeight(78)
        self.rows.setMaximumHeight(160)
        layout.addWidget(self.rows)
        self.details = QtWidgets.QLabel()
        self.details.setTextFormat(QtCore.Qt.PlainText)
        self.details.setWordWrap(True)
        layout.addWidget(self.details)
        self.comparison_summary = QtWidgets.QLabel()
        self.comparison_summary.setObjectName('localVersionComparisonSummary')
        self.comparison_summary.setTextFormat(QtCore.Qt.PlainText)
        self.comparison_summary.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.comparison_summary.setWordWrap(True)
        self.comparison_summary.hide()
        layout.addWidget(self.comparison_summary)
        self.comparison_rows = QtWidgets.QListWidget()
        self.comparison_rows.setObjectName('localVersionComparisonRows')
        self.comparison_rows.setAccessibleName(tr('Changed Timeline steps'))
        self.comparison_rows.setMaximumHeight(150)
        self.comparison_rows.hide()
        layout.addWidget(self.comparison_rows)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.use = buttons.addButton(tr('Select Version'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.compare_button = None
        if self.compare is not None:
            self.compare_button = buttons.addButton(tr('Compare with saved project'), QtWidgets.QDialogButtonBox.ActionRole)
            self.compare_button.setObjectName('compareNamedProjectVersion')
            self.compare_button.clicked.connect(self.show_comparison)
        self.use.setAutoDefault(False)
        cancel = buttons.button(QtWidgets.QDialogButtonBox.Cancel)
        cancel.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self.refill)
        self.rows.currentItemChanged.connect(self.update_details)
        self.refill()
        self.search.setFocus()

    def refill(self, *_):
        from unicodedata import normalize

        prior = self.selection
        words = normalize('NFC', self.search.text().casefold()).split()
        with QtCore.QSignalBlocker(self.rows):
            self.rows.clear()
            for index, version in enumerate(self.versions):
                name = normalize('NFC', version.name.casefold())
                if all(word in name for word in words):
                    date = datetime.fromtimestamp(version.stamp[3] / 1.e9).strftime('%Y-%m-%d %H:%M')
                    item = QtWidgets.QListWidgetItem(f'{version.name} · {date}')
                    item.setData(QtCore.Qt.UserRole, index)
                    self.rows.addItem(item)
                    if version is prior:
                        self.rows.setCurrentItem(item)
        self.update_details()

    @property
    def selection(self):
        item = self.rows.currentItem()
        return None if item is None else self.versions[item.data(QtCore.Qt.UserRole)]

    def update_details(self, *_):
        version = self.selection
        self.use.setEnabled(version is not None)
        if self.compare_button is not None:
            self.compare_button.setEnabled(version is not None)
        self.comparison_summary.clear()
        self.comparison_summary.hide()
        self.comparison_rows.clear()
        self.comparison_rows.hide()
        if version is None:
            self.details.setText(self.tr_text('Select a version to see its size.') if self.rows.count()
                                 else self.tr_text('No matching versions.'))
            return
        size = QtCore.QLocale().formattedDataSize(version.stamp[2])
        self.details.setText(self.tr_text('Saved snapshot · {size}').format(size=size))

    def show_comparison(self):
        version = self.selection
        if self.compare is None or version is None:
            return
        tr = self.tr_text
        self.comparison_rows.clear()
        self.comparison_rows.hide()
        try:
            difference = self.compare(version)
        except (OSError, ValueError, RuntimeError) as exc:
            self.comparison_summary.setText(tr(str(exc)))
            self.comparison_summary.show()
            return
        summary = [tr('Compared with the project saved on disk, not unsaved edits.')]
        if difference.steps is not None:
            counts = {key: sum(row.state == key for row in difference.steps) for key in ('added', 'removed', 'edited')}
            summary.append(tr('Since this version: {added} added, {removed} removed, {edited} edited.').format(**counts))
            if difference.order_changed:
                summary.append(tr('The order of shared Timeline steps changed.'))
            summary.append(tr('Changed parameter records: {count}').format(count=difference.parameter_count))
            labels = {'added': 'Added', 'edited': 'Edited', 'removed': 'Removed'}
            for row in difference.steps[:50]:
                def label(step):
                    return tr('Not present') if step is None else f'{step.position}. {step.name}'
                self.comparison_rows.addItem(tr('{change}: {old} → {current}').format(
                    change=tr(labels[row.state]), old=label(row.old), current=label(row.current)))
            if len(difference.steps) > 50:
                summary.append(tr('Showing the first 50 changed steps.'))
            self.comparison_rows.setVisible(bool(difference.steps))
        else:
            summary.append(tr('A saved parametric Timeline is unavailable on one or both sides.'))
        summary.append(tr({'same': 'Stored solid data matches byte for byte.',
                           'different': 'Stored solid data differs.',
                           'absent': 'Neither snapshot has a stored solid.',
                           'not_compared': 'Stored solid data exceeds the comparison limit.'}[difference.shape]))
        categories = [tr(label) for changed, label in ((difference.display_changed, 'View and display settings'),
                      (difference.mesh_records_changed, 'Embedded mesh records'),
                      (difference.references_changed, 'Saved planes or canvas'),
                      (difference.materials_changed, 'Body material assignments')) if changed]
        if categories:
            summary.append(tr('Other changed records: {categories}').format(categories=', '.join(categories)))
        self.comparison_summary.setText('\n'.join(summary))
        self.comparison_summary.show()

    def accept(self):
        if self.selection is not None:
            super().accept()


def _pick_version(owner, active, title, prompt):
    docs, document, path, fingerprint, mode = active
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    stamp = _active_disk_revision(document, path)
    versions = list_named_versions(path)
    if not versions:
        owner.report_status(tr('This project has no local named versions.'))
        return None
    manager = getattr(owner, 'action_manager', None)

    def comparison_context_current():
        panel = getattr(owner.panel_inputs, 'active_dialog', None)
        if panel is None:
            return _unchanged(owner, docs, document, path, fingerprint, mode)
        # A hosted read-only picker intentionally blocks other document actions.
        # It is valid here only when this picker still owns that exact panel.
        return (panel is picker and owner.documents is docs and docs.current is document
                and getattr(owner, 'action_manager', None) is manager and document.path == str(path)
                and _still_in_mode(owner, path, mode) and owner.document_fingerprint() == fingerprint)

    def compare(version):
        if not comparison_context_current():
            raise ValueError('The project or version changed; reopen Named Versions.')
        result = compare_named_version(path, version, stamp)
        if not comparison_context_current():
            raise ValueError('The project or version changed; reopen Named Versions.')
        return result

    picker = NamedVersionPicker(path, versions, title, prompt, tr, owner.window, compare=compare)
    try:
        version = picker.selection if run_viewport_tool(owner, picker) == QtWidgets.QDialog.Accepted else None
    finally:
        picker.deleteLater()
    if version is None:
        return None
    if not _unchanged(owner, docs, document, path, fingerprint, mode):
        raise ValueError('The project or version changed; reopen Named Versions.')
    return version, stamp


def open_named_versions(owner):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if (active := _review_active(owner, tr)) is None:
        return False
    docs, document, path, fingerprint, mode = active
    try:
        choice = _pick_version(owner, active, 'Open Named Version…', 'Open a version in a new unsaved tab:')
        if choice is None:
            return False
        version, stamp = choice
        data = load_named_version(path, version, stamp)
        state = owner.document_state_from_snapshot(data)
        if not _unchanged(owner, docs, document, path, fingerprint, mode):
            raise ValueError('The project or version changed; reopen Named Versions.')
        copy = Document(title=f'{path.stem} · {version.name}', state=state, dirty=True)
        if not docs.add(copy, reuse_blank=False):
            return False
    except (OSError, ValueError, RuntimeError, OverflowError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    owner.report_status(tr('Opened local version as a separate copy: {name}').format(name=version.name))
    return True


def promote_named_version(owner):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if (active := _review_active(owner, tr, require_saved=True)) is None:
        return False
    docs, document, path, fingerprint, mode = active

    def unchanged():
        return _unchanged(owner, docs, document, path, fingerprint, mode) and not document.dirty

    try:
        choice = _pick_version(owner, active, 'Promote Local Version…', 'Choose the version to make current:')
        if choice is None:
            return False
        version, stamp = choice
        date = datetime.now(timezone.utc).strftime('%Y-%m-%d %H-%M-%S UTC')
        backup_name = f'Before promote {date} {uuid4().hex[:8]}'
        accepted = review_hosted_model_change(
            owner, identity='promoteLocalProjectVersion', title='Promote Local Version…',
            prompt='Replace the current saved project with this exact version?',
            explanation='The current saved bytes will be kept as a new named version first.',
            action='Promote Version',
            details=('Project, selected version, and backup:', (str(path), version.name, backup_name)),
            project_review=True)
        if accepted is not True or not unchanged():
            return False
        data, backup = promote_local(path, version, stamp, backup_name, unchanged=unchanged)
    except (OSError, ValueError, RuntimeError, OverflowError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    try:
        state = owner.document_state_from_snapshot(data)
        if not docs.reload_promoted_current(document, state):
            raise RuntimeError('The active tab could not reload the promoted version.')
    except (ValueError, RuntimeError, OSError):
        owner.report_status(tr('Version saved, but the tab could not reload. Close without saving and reopen the project.'))
        return True
    owner.report_status(tr('Promoted {version}; previous project kept as {backup}.').format(
        version=version.name, backup=backup.stem))
    return True
