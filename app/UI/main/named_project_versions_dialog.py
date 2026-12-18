"""Local versions are immutable snapshots; historical models open as editable copies."""
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path

from UI.main.document_tabs import Document
from UI.main.model_change_review import review_hosted_model_change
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
    return docs, document, Path(document.path), owner.document_fingerprint()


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
        stamp = project_revision(path)
        name, accepted = owner.panel_inputs.getText(owner.window, 'Save Named Version…', 'Version name:')
        if not accepted:
            return False
        destination = archive_version(path, name, stamp, unchanged=unchanged)
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    owner.report_status(tr('Saved local version: {name}').format(name=destination.stem))
    return True


def _pick_version(owner, active, title, prompt):
    docs, document, path, fingerprint = active
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    stamp = project_revision(path)
    versions = list_named_versions(path)
    if not versions:
        owner.report_status(tr('This project has no local named versions.'))
        return None
    choices = {}
    for i, version in enumerate(versions, 1):
        date = datetime.fromtimestamp(version.stamp[3] / 1.e9).strftime('%Y-%m-%d %H:%M')
        choices[f'{i}. {version.name} · {date}'] = version
    label, accepted = owner.panel_inputs.getItem(owner.window, title, prompt, list(choices), 0, False)
    if not accepted:
        return None
    if label not in choices or not _unchanged(owner, docs, document, path, fingerprint):
        raise ValueError('The project or version changed; reopen Named Versions.')
    return choices[label], stamp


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
            details=('Project, selected version, and backup:', (str(path), version.name, backup_name)))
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
