"""Local versions are immutable snapshots; historical models open as editable copies."""
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.document_tabs import Document
from UI.main.model_change_review import review_hosted_model_change
from UI.main.panel_inputs import run_viewport_tool
from UI.model.named_project_versions import (
    list_named_versions, load_named_version, project_revision, promote_named_version as promote_local,
    save_named_version as archive_version,
)


def _active(owner):
    docs = owner.documents
    if not owner._direct_model_allowed() or not docs.can_switch():
        return None
    docs.refresh()
    document = docs.current
    if document.path is None:
        return None
    panel = getattr(owner, 'data_panel', None)
    if document.shared_output or (panel is not None and panel.is_shared_original(document.path)):
        return None
    return docs, document, Path(document.path), owner.document_fingerprint()


def _active_disk_revision(document, path):
    observed = project_revision(path)
    if document.file_revision is not None and observed != document.file_revision:
        raise ValueError('This file changed on disk. Reopen it before using local versions.')
    return observed


def _unchanged(owner, docs, document, path, fingerprint):
    return (owner.documents is docs and docs.current is document and document.path == str(path)
            and owner._direct_model_allowed() and docs.can_switch()
            and owner.document_fingerprint() == fingerprint)


def save_named_version(owner):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    active = _active(owner)
    if active is None or active[1].dirty:
        owner.report_status(tr('Save and finish the project before using Named Versions.'))
        return False
    docs, document, path, fingerprint = active

    def unchanged():
        return _unchanged(owner, docs, document, path, fingerprint) and not document.dirty

    try:
        stamp = _active_disk_revision(document, path)
        name, accepted = owner.panel_inputs.getText(owner.window, 'Save Named Version…', 'Version name:')
        if not accepted:
            return False
        destination = archive_version(path, name, stamp, unchanged=unchanged)
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    owner.report_status(tr('Saved local version: {name}').format(name=destination.stem))
    return True


class NamedVersionPicker(QtWidgets.QDialog):
    """A read-only local history display. Selection never opens a file."""
    def __init__(self, path, versions, title, prompt, tr, parent=None):
        super().__init__(parent)
        self.setObjectName('localProjectVersionHistory')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr(title))
        self.versions = tuple(versions)
        self.tr_text = tr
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
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.use = buttons.addButton(tr('Select Version'), QtWidgets.QDialogButtonBox.AcceptRole)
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
        if version is None:
            self.details.setText(self.tr_text('Select a version to see its size.') if self.rows.count()
                                 else self.tr_text('No matching versions.'))
            return
        size = QtCore.QLocale().formattedDataSize(version.stamp[2])
        self.details.setText(self.tr_text('Saved snapshot · {size}').format(size=size))

    def accept(self):
        if self.selection is not None:
            super().accept()


def _pick_version(owner, active, title, prompt):
    docs, document, path, fingerprint = active
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    stamp = _active_disk_revision(document, path)
    versions = list_named_versions(path)
    if not versions:
        owner.report_status(tr('This project has no local named versions.'))
        return None
    picker = NamedVersionPicker(path, versions, title, prompt, tr, owner.window)
    try:
        version = picker.selection if run_viewport_tool(owner, picker) == QtWidgets.QDialog.Accepted else None
    finally:
        picker.deleteLater()
    if version is None:
        return None
    if not _unchanged(owner, docs, document, path, fingerprint):
        raise ValueError('The project or version changed; reopen Named Versions.')
    return version, stamp


def open_named_versions(owner):
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    active = _active(owner)
    if active is None:
        owner.report_status(tr('Save and finish the project before using Named Versions.'))
        return False
    docs, document, path, fingerprint = active
    try:
        choice = _pick_version(owner, active, 'Open Named Version…', 'Open a version in a new unsaved tab:')
        if choice is None:
            return False
        version, stamp = choice
        data = load_named_version(path, version, stamp)
        state = owner.document_state_from_snapshot(data)
        if not _unchanged(owner, docs, document, path, fingerprint):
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
    active = _active(owner)
    if active is None or active[1].dirty:
        owner.report_status(tr('Save and finish the project before using Named Versions.'))
        return False
    docs, document, path, fingerprint = active

    def unchanged():
        return _unchanged(owner, docs, document, path, fingerprint) and not document.dirty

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
