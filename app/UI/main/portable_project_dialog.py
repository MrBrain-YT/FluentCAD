"""Explicit File menu export/open for native, transport-independent packages."""

from pathlib import Path

from PySide6 import QtWidgets

from UI.main.model_change_review import review_hosted_model_change
from UI.main.project_access_mode import project_access
from UI.model.portable_project import (
    PACKAGE_SUFFIX, export_package, review_export, review_import, unpack_package, validate_pin,
)


def _review(owner, tr, *, title, identity, prompt, explanation, action, rows):
    accepted = review_hosted_model_change(owner, identity=identity, title=title, prompt=prompt,
                                          explanation=explanation, action=action,
                                          details=(tr('Package documents'), rows), project_review=True)
    if accepted is None:
        accepted = QtWidgets.QMessageBox.question(owner.window, title, prompt + '\n' + explanation + '\n'
                                                   + '\n'.join(rows), QtWidgets.QMessageBox.Yes |
                                                   QtWidgets.QMessageBox.Cancel,
                                                   QtWidgets.QMessageBox.Cancel) == QtWidgets.QMessageBox.Yes
    return accepted


def export_current_package(owner):
    docs = owner.documents
    if not docs.can_switch() or not owner._direct_model_allowed():
        return False
    mode = project_access(owner)
    document = docs.current
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if mode.offline is not None:
        return mode.panel.export_offline_package(document.path)
    docs.refresh()
    if document.path is None or document.dirty:
        owner.report_status(tr('Save the current project before creating a portable package.'))
        return False
    path = Path(document.path)
    fingerprint = owner.document_fingerprint()
    title = tr('Export FluentCAD Package…')

    def current():
        return (project_access(owner) == mode and owner.documents is docs and docs.current is document and document.path is not None
                and Path(document.path) == path and not document.dirty and docs.can_switch()
                and owner._direct_model_allowed() and owner.document_fingerprint() == fingerprint)

    try:
        reviewed = review_export(path)
        if document.file_revision is not None and reviewed.stamp != document.file_revision:
            raise ValueError('This file changed on disk. Reopen it before exporting a package.')
        selections = {}
        for pin in reviewed.pins:
            filename, _ = QtWidgets.QFileDialog.getOpenFileName(
                owner.window, tr('Choose pinned revision {name} ({digest})').format(name=pin.name, digest=pin.digest[:12]),
                str(path.parent / pin.name), tr('FluentCAD model (*.fcad)'))
            if not filename or not current():
                return False
            chosen = Path(filename)
            selections[pin] = chosen, validate_pin(chosen, pin)
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            owner.window, title, str(path.with_suffix(PACKAGE_SUFFIX)), tr('FluentCAD package (*.fcadpack)'),
            options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
        if not filename or not current():
            return False
        target = Path(filename)
        if target.suffix.lower() != PACKAGE_SUFFIX:
            target = target.with_name(target.name + PACKAGE_SUFFIX)
        rows = [path.name, *(f'{pin.name} · {pin.digest[:12]}' for pin in reviewed.pins)]
        if not _review(owner, tr, title=title, identity='exportNativePackageReview',
                       prompt=tr('Package the saved project and these exact linked revisions?'),
                       explanation=tr('The package keeps the native Timeline and does not overwrite any file.'),
                       action=tr('Export Package'), rows=rows):
            return False
        if not current():
            return False
        written = export_package(reviewed, selections, target, current)
        owner.report_status(tr('FluentCAD package saved: {name}').format(name=written.name))
        return True
    except FileExistsError:
        owner.report_status(tr('The package file already exists. Choose a new filename.'))
    except (OSError, ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
    return False


def open_project_package(owner):
    docs = owner.documents
    if not docs.can_switch() or not owner._direct_model_allowed():
        return False
    mode = project_access(owner)
    document = docs.current
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if mode.offline is not None:
        return mode.panel.import_offline_package()
    title = tr('Open FluentCAD Package…')
    fingerprint = owner.document_fingerprint()

    def current():
        return (project_access(owner) == mode and owner.documents is docs and docs.current is document and docs.can_switch()
                and owner._direct_model_allowed() and owner.document_fingerprint() == fingerprint)

    try:
        filename, _ = QtWidgets.QFileDialog.getOpenFileName(owner.window, title, '',
                                                          tr('FluentCAD package (*.fcadpack)'))
        if not filename or not current():
            return False
        reviewed = review_import(Path(filename))
        target = QtWidgets.QFileDialog.getExistingDirectory(owner.window, tr('Choose extraction folder'),
                                                           str(reviewed.package.parent))
        if not target or not current():
            return False
        rows = [reviewed.project, *(f'{pin.name} · {pin.digest[:12]}' for pin in reviewed.pins)]
        if not _review(owner, tr, title=title, identity='openNativePackageReview',
                       prompt=tr('Extract and open this FluentCAD project?'),
                       explanation=tr('Files go into a new folder. Linked revisions are kept separately in Sources.'),
                       action=tr('Extract and Open'), rows=rows):
            return False
        if not current():
            return False
        extracted = unpack_package(reviewed, Path(target), current)
        if not current():
            owner.report_status(tr('Package extracted; the project could not be opened automatically.'))
            return False
        result = docs.open_file(path=str(extracted))
        if result:
            owner.report_status(tr('Opened packaged project: {name}').format(name=extracted.name))
        else:
            owner.report_status(tr('Package extracted; the project could not be opened automatically.'))
        return result
    except (OSError, ValueError, RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
