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
IDENTITY = (1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0.)


def _rigid_pose(pose):
    if (not isinstance(pose, list) or len(pose) != 12
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in pose)):
        return False
    x, y, z = (pose[i:i + 3] for i in (0, 4, 8))
    for row in (x, y, z):
        if abs(sum(v * v for v in row) - 1.) > 1.e-8:
            return False
    # The third axis must complete a right-handed orthonormal basis.
    cross = (x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2], x[0] * y[1] - x[1] * y[0])
    return (abs(sum(a * b for a, b in zip(x, y))) <= 1.e-8
            and all(abs(a - b) <= 1.e-8 for a, b in zip(cross, z)))


def _validate_tree(nodes, part_count, kind):
    if not isinstance(nodes, list) or not nodes:
        if nodes == [] and kind == 'f3d' and part_count == 1:
            return
        raise ValueError('Missing component occurrences.')
    parents, labels, used, repeated = set(), {}, set(), set()
    for index, node in enumerate(nodes):
        part, parent, label = node['part'], node['parent'], node['name']
        if parent is not None:
            if type(parent) is not int or not 0 <= parent < index:
                raise ValueError('Invalid component parent.')
            parents.add(parent)
        if part is not None and (type(part) is not int or not 0 <= part < part_count):
            raise ValueError('Invalid component part.')
        if not _rigid_pose(node['pose_mm']):
            raise ValueError('Invalid rigid component placement.')
        if (not isinstance(label, str) or not 1 <= len(label) <= 96 or label.strip(' .') != label
                or any(not c.isalnum() and c not in ' ._()-' for c in label)):
            raise ValueError('Invalid component label.')
        if part in labels:
            if label != labels[part]:
                raise ValueError('Inconsistent component labels.')
            repeated.add(part)
        else:
            if label.casefold() in used:
                raise ValueError('Duplicate component label.')
            used.add(label.casefold())
            if part is not None:
                labels[part] = label
    if len(labels) != part_count:
        raise ValueError('Unreferenced STEP file.')
    for index, node in enumerate(nodes):
        if index in parents and node['part'] in repeated:
            raise ValueError('A shared part cannot own a subassembly.')
        if index not in parents and node['part'] is None:
            raise ValueError('Empty component occurrence.')


def _read_job(directory):
    job = json.loads((directory / 'job.json').read_text(encoding='utf-8'))
    kind = job['format']
    if job['schema'] != 2 or kind not in ('f3d', 'f3z') or job['cloud_consent'] is not (kind == 'f3z'):
        raise ValueError('Invalid job or missing cloud consent. Prepare a new job in FluentCAD.')
    parts = job['parts']
    if not isinstance(parts, list) or not parts:
        raise ValueError('Invalid number of STEP files.')
    nodes = job['occurrences']
    _validate_tree(nodes, len(parts), kind)
    inputs = []
    for number, item in enumerate(parts, 1):
        # Neither input nor export paths come from the job.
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
    return kind, inputs, nodes, job['language'] == 'ru'


def _design(document):
    if not document or not document.isActive or document.isSaved:
        raise RuntimeError('Expected a new active Fusion document.')
    design = adsk.fusion.Design.cast(document.products.itemByProductType('DesignProductType'))
    if not design:
        raise RuntimeError('The new document does not contain a Fusion design.')
    return design


def _check_solids(root, volumes, name):
    actual = []
    for node in [root, *root.allOccurrences]:
        if node is not root and node.isReferencedComponent:
            raise RuntimeError('Unexpected external reference in the STEP import.')
        for body in node.bRepBodies:
            if not body.isSolid:
                raise RuntimeError(f'Open surface in {name}. Check the source solids.')
            # Fusion reports cm³. Allow for approximate BRepBody.volume calculations.
            actual.append(body.volume * 1000)
    if len(actual) != len(volumes) or any(
            not math.isclose(a, b, rel_tol=0.02) for a, b in zip(sorted(actual), sorted(volumes))):
        raise RuntimeError(f'Solid count or volumes differ after import of {name}.')


def _step_options(app, path):
    options = app.importManager.createSTEPImportOptions(str(path))
    if not options:
        raise RuntimeError(f'Cannot read {path.name}.')
    return options


def _import_step(app, path, volumes):
    document = app.importManager.importToNewDocument(_step_options(app, path))
    design = _design(document)
    _check_solids(design.rootComponent, volumes, path.name)
    return document, design


def _matrix(pose):
    matrix = adsk.core.Matrix3D.create()
    if not matrix:
        raise RuntimeError('Cannot create a placement matrix.')
    for i, value in enumerate(pose):
        row, column = divmod(i, 4)
        # Only the translation column changes units (STEP mm to API cm).
        if not matrix.setCell(row, column, value / 10. if column == 3 else value):
            raise RuntimeError('Cannot set the component placement.')
    return matrix


def _check_placement(occurrence, pose):
    actual = occurrence.transform2
    for i, expected in enumerate(pose):
        row, column = divmod(i, 4)
        value = actual.getCell(row, column)
        if column == 3:
            value *= 10.
        if not math.isclose(value, expected, abs_tol=1.e-6 if column == 3 else 1.e-8, rel_tol=0.):
            raise RuntimeError('Fusion changed a component placement.')


def _check_link(link, child, pose):
    if not link or not link.isReferencedComponent or link.documentReference.dataFile.id != child.id:
        raise RuntimeError('Fusion could not create an external component reference.')
    _check_placement(link, pose)


def _populate(app, document, root, inputs, nodes, children=None, progress=None):
    """Build the tree in parent order. Only leaf definitions may be shared."""
    parents = {node['parent'] for node in nodes}
    components, definitions, links = {}, {}, []

    def insert_link(collection, child, pose):
        link = collection.addByInsert(child, _matrix(pose), True)
        _check_link(link, child, pose)
        links.append((link, child, pose))

    for index, node in enumerate(nodes):
        if progress is not None:
            _check_progress(app, progress)
        if not document.isActive:
            raise RuntimeError('The active assembly changed.')
        part, pose = node['part'], node['pose_mm']
        parent = root if node['parent'] is None else components[node['parent']]
        collection = parent.occurrences
        before = collection.count
        if children is not None and index not in parents:
            insert_link(collection, children[part], pose)
        elif part in definitions:
            source = definitions[part]
            occurrence = collection.addExistingComponent(source, _matrix(pose))
            if not occurrence or occurrence.isReferencedComponent or occurrence.component != source:
                raise RuntimeError('Fusion could not reuse the local component.')
            _check_placement(occurrence, pose)
        else:
            occurrence = collection.addNewComponent(_matrix(pose))
            if not occurrence or occurrence.isReferencedComponent:
                raise RuntimeError('Fusion could not create the local component.')
            component = components[index] = occurrence.component
            if part is not None:
                if children is None:
                    path, volumes = inputs[part]
                    if not app.importManager.importToTarget(_step_options(app, path), component):
                        raise RuntimeError(f'Cannot import {path.name} into the component.')
                    _check_solids(component, volumes, path.name)
                    definitions[part] = component
                else:
                    # A grouping node may also have its own geometry. Its external
                    # document is in this frame, separate from the nested children.
                    insert_link(component.occurrences, children[part], IDENTITY)
            component.name = node['name']
            _check_placement(occurrence, pose)
        if collection.count != before + 1:
            raise RuntimeError('Unexpected occurrence count after insertion.')
    return links


def _export_f3d(app, inputs, nodes, russian):
    chooser = app.userInterface.createFileDialog()
    chooser.title = 'Новый локальный файл F3D' if russian else 'New local F3D file'
    chooser.filter = 'Autodesk Fusion Archive (*.f3d)'
    script_folder = inputs[0][0].parent
    chooser.initialDirectory = str(script_folder.parent)
    chooser.initialFilename = script_folder.name + '.f3d'
    if chooser.showSave() != adsk.core.DialogResults.DialogOK:
        return
    target = Path(chooser.filename)
    if not target.suffix:
        target = target.with_suffix('.f3d')
    if target.suffix.lower() != '.f3d' or not target.is_absolute() or target.exists() or target.is_symlink():
        raise ValueError('Choose a new local file with the .f3d extension.')
    if nodes:
        document = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        design = _design(document)
        _populate(app, document, design.rootComponent, inputs, nodes)
        volumes = [v for node in nodes if node['part'] is not None for v in inputs[node['part']][1]]
        _check_solids(design.rootComponent, volumes, 'F3D')
    else:
        document, design = _import_step(app, *inputs[0])
    if not document.isActive or document.isSaved:
        raise RuntimeError('The new local design changed.')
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


def _build_assembly(app, inputs, nodes, folder, prefix, progress):
    children = []
    labels = {node['part']: node['name'] for node in nodes}
    for index, source in enumerate(inputs, 1):
        _check_progress(app, progress)
        document, _ = _import_step(app, *source)
        name = f'{prefix}_Part_{index:04d}_{labels[index - 1]}'
        child = _save_new(app, document, name, folder, progress)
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
    expected = {child.id for child in children}
    if len(expected) != len(children) or parent.id in expected:
        raise RuntimeError('Expected distinct Fusion documents for the assembly and its parts.')
    links = _populate(app, assembly, design.rootComponent, inputs, nodes, children, progress)
    _check_progress(app, progress)
    if (not assembly.isActive or design.rootComponent.occurrences.count != sum(n['parent'] is None for n in nodes)
            or not assembly.save('FluentCAD external components')):
        raise RuntimeError('Failed to save the linked assembly.')
    result = _wait_for_save(app, assembly, folder, progress, expected)
    if result.id != parent.id or assembly.isModified:
        raise RuntimeError('The saved assembly changed. Check its references in Fusion.')
    # childReferences is a set of documents. A lost or displaced repeated
    # occurrence can leave that set unchanged while the save is being processed.
    for link, child, pose in links:
        _check_link(link, child, pose)
    return result.name


def _prepare_f3z(app, inputs, nodes, russian):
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
    count = sum(node['part'] is not None for node in nodes)
    prompt = inputs[0][0].parent.name + '\n' + (
        f'Сохранить сборку {prefix} и детали ({len(inputs)}) в облаке Autodesk?\n'
        f'Внешних вхождений — {count}. Передаются имена компонентов.\n{destination}\n'
        'Файлы останутся в проекте даже при остановке. Для согласия введите F3Z.' if russian else
        f'Save assembly {prefix} and {len(inputs)} linked designs to Autodesk cloud storage?\n'
        f'{count} external occurrences. Component names are included.\n{destination}\n'
        'Files remain in the project even if interrupted. Type F3Z to consent.')
    answer, cancelled = app.userInterface.inputBox(prompt, TITLE, '')
    if cancelled or answer.strip() != 'F3Z':
        return
    progress = app.userInterface.createProgressDialog()
    progress.isCancelButtonShown = True
    if not progress.show(TITLE, 'Autodesk Fusion · %v / %m', 0, len(inputs) + 2):
        raise RuntimeError('Cannot display Fusion save progress.')
    try:
        name = _build_assembly(app, inputs, nodes, folder, prefix, progress)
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
        kind, inputs, nodes, russian = _read_job(Path(__file__).resolve().parent)
        if kind == 'f3d':
            message = _export_f3d(app, inputs, nodes, russian)
        else:
            message = _prepare_f3z(app, inputs, nodes, russian)
        if message:
            app.userInterface.messageBox(message, TITLE)
    except Exception as error:
        app.userInterface.messageBox(f'Export stopped.\n{error}', TITLE)
