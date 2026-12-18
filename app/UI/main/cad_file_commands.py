"""Reviewed STEP import and atomic STEP/STL export for the active document."""
import os
from pathlib import Path
import tempfile

from PySide6 import QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.external_component_commands import _document_context, _translate
from UI.main.model_change_review import review_hosted_model_change
from UI.model.export import export_body
from UI.model.project_insert import append_frozen_solids
from UI.model.solid_operations import import_step_body


def _pin(owner, stale_message):
    manager = owner.action_manager
    context = _document_context(owner)
    graph = context[1]
    revision = graph.to_data() if graph is not None else None
    occurrence = getattr(manager, 'active_component_occurrence', None)

    def verify():
        if (owner.action_manager is not manager or not owner._direct_model_allowed()
                or getattr(manager, 'active_component_occurrence', None) != occurrence
                or any(old is not new for old, new in zip(context, _document_context(owner), strict=True))
                or graph is not None and graph.to_data() != revision):
            raise ValueError(stale_message)

    return manager, context[2], verify


def _source_fingerprint(path):
    state = path.stat()
    if not path.is_file():
        raise ValueError('Choose a regular STEP file.')
    return (state.st_dev, state.st_ino, state.st_size, state.st_mtime_ns, state.st_ctime_ns)


def import_cad_step(owner):
    tr = _translate(owner)
    if not owner._direct_model_allowed() or getattr(owner.action_manager, 'active_component_occurrence', None) is not None:
        owner.report_status(tr('Finish the current operation and activate the root before importing STEP.'))
        return False
    manager, _, verify = _pin(owner, 'The model changed. Reopen Import STEP.')
    title = 'Import STEP'
    filename, _ = QtWidgets.QFileDialog.getOpenFileName(owner.window, tr(title), '', tr('STEP model (*.step *.stp)'))
    if not filename:
        return False
    try:
        verify()
        source = Path(filename).absolute()
        if source.suffix.casefold() not in ('.step', '.stp'):
            raise ValueError('Choose a .step or .stp file.')
        source_revision = _source_fingerprint(source)

        def verify_source():
            if _source_fingerprint(source) != source_revision:
                raise ValueError('The STEP file changed. Choose it again before importing.')

        imported = import_step_body(source)
        verify_source()
        count = len(imported.solids())
        prompt = tr('Insert independent solid bodies from STEP: {count}?').format(count=count)
        explanation = tr('The geometry is copied without a live link or the source feature history.')
        accepted = review_hosted_model_change(
            owner, identity='importStepReview', title=title, prompt=prompt,
            action='Insert Bodies', explanation=explanation, details=('Source file:', (source.name,)))
        if accepted is None:
            accepted = QtWidgets.QMessageBox.question(
                owner.window, tr(title), prompt + '\n' + explanation,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
                QtWidgets.QMessageBox.Cancel) == QtWidgets.QMessageBox.Yes
        if not accepted:
            return False
        verify()
        verify_source()
        append_frozen_solids(manager, imported, tr('Import STEP: {name}').format(name=source.stem)[:128])
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    owner.report_status(tr('Imported STEP bodies: {count}').format(count=count))
    return True


def export_cad_model(owner):
    tr = _translate(owner)
    if not owner._direct_model_allowed():
        owner.report_status(tr('Finish the current operation before exporting the model.'))
        return False
    _, part, verify = _pin(owner, 'The model changed. Reopen Export Model.')
    if part is None or not part.solids():
        owner.report_status(tr('Create a solid body first.'))
        return False
    title, step, stl = 'Export Model', tr('STEP model (*.step *.stp)'), tr('STL mesh (*.stl)')
    filename, chosen = QtWidgets.QFileDialog.getSaveFileName(
        owner.window, tr(title), '', f'{step};;{stl}', options=QtWidgets.QFileDialog.DontConfirmOverwrite)
    if not filename:
        return False
    staged = None
    try:
        verify()
        target = Path(filename).absolute()
        suffix = target.suffix.casefold()
        if not suffix:
            suffix = '.stl' if chosen == stl else '.step'
            target = target.with_suffix(suffix)
        formats = {'.stl': 'stl', '.step': 'step', '.stp': 'step'}
        if suffix not in formats:
            raise ValueError('Choose a .step, .stp, or .stl export filename.')
        unchanged = review_export_targets(owner, (target,), identity='cadExportOverwriteReview', title=title,
                                          prompt='Replace the existing model export?', translate=tr)
        if unchanged is None:
            return False
        verify()
        unchanged()
        with tempfile.NamedTemporaryFile(prefix='.fluentcad-export-', suffix=suffix, dir=target.parent,
                                         delete=False) as temporary:
            staged = Path(temporary.name)
        export_body(part, staged, formats[suffix])
        if not staged.stat().st_size:
            raise OSError('The exported model file is empty.')
        verify()
        unchanged()
        os.replace(staged, target)
        staged = None
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    owner.report_status(tr('Model exported: {name}').format(name=target.name))
    return True
