"""Autodesk Fusion script. FluentCAD copies this file unchanged beside job.json."""

from hashlib import file_digest
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

import adsk.core
import adsk.fusion


TITLE = 'FluentCAD · Autodesk Fusion'
SAVE_TIMEOUT = 300


def _read_job(directory):
    job = json.loads((directory / 'job.json').read_text(encoding='utf-8'))
    kind = job['format']
    if job['schema'] != 1 or kind not in ('f3d', 'f3z') or job['cloud_consent'] is not (kind == 'f3z'):
        raise ValueError('Invalid job or missing cloud consent. Prepare a new job in FluentCAD.')
    parts = job['parts']
    if not isinstance(parts, list) or not parts or (kind == 'f3d' and len(parts) != 1):
        raise ValueError('Invalid number of STEP files.')
    inputs = []
    for number, item in enumerate(parts, 1):
        # No input paths, cloud names or export paths are accepted from the job.
        path = directory / f'part_{number:04d}.step'
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'Missing local STEP file: {path.name}')
        with path.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != item['sha256']:
                raise ValueError(f'Changed STEP file: {path.name}')
        volumes = item['volumes_mm3']
        if not isinstance(volumes, list) or not volumes or any(
                type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in volumes):
            raise ValueError('Invalid solid volumes.')
        inputs.append((path, volumes))
    return kind, inputs, job['language'] == 'ru'


def _design(document):
    if not document or not document.isActive:
        raise RuntimeError('Expected a new active Fusion document.')
    design = adsk.fusion.Design.cast(document.products.itemByProductType('DesignProductType'))
    if not design:
        raise RuntimeError('The new document does not contain a Fusion design.')
    return design


def _import_step(app, path, volumes):
    manager = app.importManager
    options = manager.createSTEPImportOptions(str(path))
    if not options:
        raise RuntimeError(f'Cannot read {path.name}.')
    document = manager.importToNewDocument(options)
    design = _design(document)
    root = design.rootComponent
    actual = []
    for node in [root, *root.allOccurrences]:
        if node is not root and node.isReferencedComponent:
            raise RuntimeError('Unexpected external reference in the STEP import.')
        for body in node.bRepBodies:
            if not body.isSolid:
                raise RuntimeError(f'Open surface in {path.name}. Check the source solids.')
            # Fusion reports cm³. Allow for approximate BRepBody.volume calculations.
            actual.append(body.volume * 1000)
    if len(actual) != len(volumes) or any(
            not math.isclose(a, b, rel_tol=0.02) for a, b in zip(sorted(actual), sorted(volumes))):
        raise RuntimeError(f'Solid count or volumes differ after import of {path.name}.')
    return document, design


def _export_f3d(app, source, russian):
    chooser = app.userInterface.createFileDialog()
    chooser.title = 'Новый локальный файл F3D' if russian else 'New local F3D file'
    chooser.filter = 'Autodesk Fusion Archive (*.f3d)'
    script_folder = source[0].parent
    chooser.initialDirectory = str(script_folder.parent)
    chooser.initialFilename = script_folder.name + '.f3d'
    if chooser.showSave() != adsk.core.DialogResults.DialogOK:
        return
    target = Path(chooser.filename)
    if not target.suffix:
        target = target.with_suffix('.f3d')
    if target.suffix.lower() != '.f3d' or not target.is_absolute() or target.exists() or target.is_symlink():
        raise ValueError('Choose a new local file with the .f3d extension.')
    _, design = _import_step(app, *source)
    manager = design.exportManager
    # Keep partial output private. Publish the exact file produced by Fusion with
    # its original name and extension. On Windows rename refuses an existing file.
    with TemporaryDirectory(dir=target.parent, prefix='.fluentcad-') as temp:
        output = Path(temp) / target.name
        options = manager.createFusionArchiveExportOptions(str(output))
        if not options or not manager.execute(options) or not output.is_file() or not output.stat().st_size:
            raise RuntimeError('Fusion did not produce the requested F3D archive.')
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        output.rename(target)
    return ('Файл F3D создан.\n' if russian else 'F3D exported.\n') + str(target)


def _check_progress(app, progress):
    adsk.doEvents()
    if progress.wasCancelled:
        raise RuntimeError('Cancelled.')
    if app.isOffLine:
        raise RuntimeError('Fusion is offline.')


def _wait_for_save(app, document, folder, progress, expected=None):
    deadline = time.monotonic() + SAVE_TIMEOUT
    while time.monotonic() < deadline:
        _check_progress(app, progress)
        if not document.isActive:
            raise RuntimeError('The active document changed during the save.')
        data_file = document.dataFile if document.isSaved else None
        if data_file and data_file.isComplete:
            if data_file.parentFolder.id != folder.id:
                raise RuntimeError('The file is outside the confirmed project folder.')
            # The first completed version of the parent can still be the empty
            # assembly. Wait until Fusion reports every expected child.
            if expected is None or {child.id for child in data_file.childReferences} == expected:
                return data_file
        time.sleep(0.1)
    raise TimeoutError('Timed out waiting for Autodesk to process the saved design and references.')


def _save_new(app, document, name, folder, progress):
    _check_progress(app, progress)
    if not document.isActive or document.isSaved or not document.saveAs(name, folder, '', ''):
        raise RuntimeError(f'Fusion could not save the new document {name}.')
    return _wait_for_save(app, document, folder, progress)


def _build_assembly(app, inputs, folder, prefix, progress):
    children = []
    for index, source in enumerate(inputs, 1):
        _check_progress(app, progress)
        document, _ = _import_step(app, *source)
        child = _save_new(app, document, f'{prefix}_Part_{index:04d}', folder, progress)
        children.append(child)
        if document.isModified or not document.close(False):
            raise RuntimeError('Could not close the saved part safely.')
        progress.progressValue = index

    _check_progress(app, progress)
    assembly = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
    design = _design(assembly)
    # A linked insert requires an existing parent in the same project.
    parent = _save_new(app, assembly, prefix, folder, progress)
    progress.progressValue = len(children) + 1
    occurrences = design.rootComponent.occurrences
    expected = {child.id for child in children}
    if len(expected) != len(children) or parent.id in expected:
        raise RuntimeError('Expected distinct Fusion documents for the assembly and its parts.')
    for child in children:
        _check_progress(app, progress)
        if not assembly.isActive:
            raise RuntimeError('The active assembly changed.')
        # World-space placements are already encoded in STEP.
        occurrence = occurrences.addByInsert(child, adsk.core.Matrix3D.create(), True)
        if not occurrence or not occurrence.isReferencedComponent:
            raise RuntimeError('Fusion could not create an external component reference.')
    _check_progress(app, progress)
    if (not assembly.isActive or occurrences.count != len(children)
            or not assembly.save('FluentCAD external components')):
        raise RuntimeError('Failed to save the linked assembly.')
    result = _wait_for_save(app, assembly, folder, progress, expected)
    if result.id != parent.id or assembly.isModified:
        raise RuntimeError('The saved assembly changed. Check its references in Fusion.')
    return result.name


def _prepare_f3z(app, inputs, russian):
    if app.isOffLine:
        raise RuntimeError('F3Z requires an online Autodesk Fusion session.')
    folder = app.data.activeFolder
    if not folder:
        raise RuntimeError('Open the destination project folder in the Fusion Data Panel.')
    project = folder.parentProject
    names = []
    current = folder
    while current and not current.isRoot:
        names.append(current.name)
        current = current.parentFolder
    destination = ' / '.join([project.parentHub.name, project.name, *reversed(names)])
    prefix = 'FluentCAD_' + uuid4().hex[:12]
    prompt = inputs[0][0].parent.name + '\n' + (
        f'Сохранить сборку {prefix} и детали ({len(inputs)}) в облаке Autodesk?\n{destination}\n'
        'Файлы останутся в проекте даже при остановке. Для согласия введите F3Z.' if russian else
        f'Save assembly {prefix} and {len(inputs)} linked designs to Autodesk cloud storage?\n{destination}\n'
        'Files remain in the project even if interrupted. Type F3Z to consent.')
    answer, cancelled = app.userInterface.inputBox(prompt, TITLE, '')
    if cancelled or answer.strip() != 'F3Z':
        return
    progress = app.userInterface.createProgressDialog()
    progress.isCancelButtonShown = True
    if not progress.show(TITLE, 'Autodesk Fusion · %v / %m', 0, len(inputs) + 2):
        raise RuntimeError('Cannot display Fusion save progress.')
    try:
        name = _build_assembly(app, inputs, folder, prefix, progress)
    except Exception as error:
        detail = ('Проверьте уже сохранённые файлы в проекте' if russian else
                  'Check the project for files already saved')
        raise RuntimeError(f'{error}\n{detail}\n{destination}\n{prefix}') from error
    finally:
        progress.hide()
    # ExportManager does not guarantee packaging xrefs. Hand off the verified
    # distributed design to Fusion's own cloud-backed archive export.
    return (f'Сборка {name} сохранена. Архив F3Z ещё не создан.\n'
            'В этой сборке выберите File → Export → Fusion Archive (*.f3z), укажите папку и нажмите Export.'
            if russian else
            f'Assembly {name} saved. The F3Z archive is still pending.\n'
            'In this assembly choose File → Export → Fusion Archive (*.f3z), select a folder and click Export.')


def run(context):
    """Entry point for Utilities > Scripts and Add-Ins, outside command events."""
    app = adsk.core.Application.get()
    try:
        kind, inputs, russian = _read_job(Path(__file__).resolve().parent)
        if kind == 'f3d':
            message = _export_f3d(app, inputs[0], russian)
        else:
            message = _prepare_f3z(app, inputs, russian)
        if message:
            app.userInterface.messageBox(message, TITLE)
    except Exception as error:
        app.userInterface.messageBox(f'Export stopped.\n{error}', TITLE)
