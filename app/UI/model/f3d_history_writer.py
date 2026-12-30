"""Direct desktop F3D authoring for supported local feature histories.

Solid designs start from the graph. A sketch-only design starts from an empty document.
No installed modeller or external script participates in the export.
"""

from base64 import b64decode
import json
from pathlib import Path
import re
from struct import error as StructError
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile
from zlib import decompress

from UI.model.f3d_container import _ASSET, _DESIGN, _entry, _material
from UI.model.fusion_f3d import _check_bodies
from UI.model.fusion_history import history_plan


def _write_sketch(frame, profile, names, constraints, target):
    from UI.model.f3d_sketch import write_sketch

    root = Path(sys._MEIPASS) if hasattr(sys, '_MEIPASS') else Path(__file__).resolve().parents[3]
    empty = root / 'integrations/fusion_archive/Sketch.layout'
    parts = json.loads(decompress(empty.read_bytes()))
    filled = {key: b64decode(part['layout'], validate=True) for key, part in parts.items()}
    meta, bulk = _DESIGN + 'MetaStream.dat', _DESIGN + 'BulkStream.dat'
    filled[meta], filled[bulk] = write_sketch(filled[meta], filled[bulk], frame, profile, constraints, names)
    filled[bulk], material, package = _material(filled[bulk], sketch_only=True)
    ids = set()
    for path in ('Manifest.dat', _ASSET + 'Manifest.dat'):
        ids.update(re.findall(rb'(?:[\da-f-]\0){36}', filled[path]))
    if len(ids) != 5:
        raise ValueError('Invalid Fusion document layout.')
    for previous in ids:
        new = str(uuid4()).encode('utf-16le')
        for path, blob in filled.items():
            filled[path] = blob.replace(previous, new)
    folders = (_ASSET, *(_ASSET + name + '/' for name in (
        'ProteinAssets.BlobParts', 'Images.BlobParts', 'Breps.BlobParts', 'DesignConfigurationTable.BlobParts',
        'OGS.BlobFolder', 'FusionDesignSegmentType1', 'FusionACTSegmentType1', 'Previews')))
    with ZipFile(target, 'x') as out:
        for folder in folders:
            out.writestr(_entry(folder, directory=True), b'')
        out.writestr(_entry(material), package.read_bytes())
        for path, data in filled.items():
            out.writestr(_entry(path), data)


def _names(steps):
    result = []
    used = set()
    for step in steps:
        label = step['name']
        if not label or any(ord(char) < 32 for char in label):
            raise ValueError('Invalid Fusion operation name.')
        name = label
        number = 0
        while name.casefold() in used:
            number += 1
            name = f'{label} ({number})'
        used.add(name.casefold())
        result.append(name)
    return result


def _series(graph):
    if graph.latest_solid is None:
        return False
    for f in graph.features:
        p = f.parameters
        if (f.kind in ('fillet', 'loft', 'revolve', 'rectangular_pattern', 'circular_pattern', 'feature_pattern')
                or (f.kind == 'datum_plane' and 'face' in p)
                or (f.kind in ('primitive', 'extrude') and p.get('operation', 'new_body') != 'new_body')
                or (f.kind == 'planar_sketch' and any(e['type'] in ('spline', 'ellipse')
                                                      for e in p.get('entities', ())))):
            return True
    return False


def history_issues(graph, russian=False):
    """Return known incompatibilities for the dialog and for unattended export."""
    if graph is None:
        return ''
    issues = []
    series = _series(graph)
    for index, feature in enumerate(graph.features, 1):
        args = feature.parameters
        reason = None
        if feature.suppressed:
            reason = 'подавленная операция' if russian else 'suppressed feature'
        elif feature.kind == 'datum_plane':
            if 'face' in args and not series:
                reason = 'опора на грань' if russian else 'face support'
            elif (plane := graph.results.get(feature.id)) is not None:
                if sum(abs(v) > 1e-9 for v in plane.z_dir) != 1:
                    reason = 'наклонная плоскость' if russian else 'inclined plane'
        elif feature.kind in ('primitive', 'extrude'):
            operation = args.get('operation', 'new_body')
            if operation != 'new_body' and (not series or operation not in ('join', 'cut', 'intersect')):
                reason = ({'cut': 'вырез', 'join': 'объединение', 'intersect': 'пересечение'}.get(operation, operation)
                          if russian else operation)
            elif feature.kind == 'primitive' and args.get('type') not in ('box', 'cylinder'):
                kind = args.get('type', 'primitive')
                reason = ({'sphere': 'сфера', 'cone': 'конус', 'torus': 'тор'}.get(kind, kind)
                          if russian else kind)
        elif series and feature.kind in ('fillet', 'loft', 'revolve', 'rectangular_pattern', 'circular_pattern', 'feature_pattern'):
            continue
        elif feature.kind not in ('datum_plane', 'rectangle_sketch', 'planar_sketch'):
            reason = 'скругление' if russian and feature.kind == 'fillet' else feature.kind
        if reason:
            issues.append(f'{index}. {feature.name} — {reason}')
    if issues:
        title = ('Эти шаги пока нельзя записать в редактируемую историю F3D.' if russian else
                 'These steps cannot yet be saved in editable F3D history.')
        return '\n'.join([title, *issues])
    return ''


def export_history_f3d(part, file_path, *, graph, russian=False, verify_source=None):
    """Build and check a native history before replacing the selected destination."""
    from UI.model.f3d_timeline import verify_timeline

    target = Path(file_path).absolute()
    if target.suffix.lower() != '.f3d' or target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError('Выберите файл .f3d.' if russian else 'Choose an .f3d file.')
    if issues := history_issues(graph, russian):
        raise ValueError(issues)
    plan = history_plan(graph, multiple_bodies=True)
    source = graph.latest_solid
    solids = tuple(source.solids()) if source is not None else ()
    if part is not source:
        _check_bodies(solids, tuple(part.solids()) if part is not None else (), russian)
    series = _series(graph)
    if series:
        from UI.model.f3d_series import expand_primitives
        graph, plan = expand_primitives(graph, plan)
    names = _names(plan['steps'])
    kinds = [s['kind'] for s in plan['steps']]
    with TemporaryDirectory(prefix='.fluentcad-history-', dir=target.parent) as temp:
        staged = Path(temp) / 'design.f3d'
        try:
            if not solids and kinds == ['datum_plane', 'planar_sketch']:
                plane, profile = plan['steps']
                frame = plane['frame']
                if 'axis' not in frame or plan['parameters']:
                    raise ValueError('An independent sketch needs a principal or parallel plane with numeric dimensions.')
                constraints = graph.feature_step(profile['id']).parameters.get('constraints', ())
                _write_sketch(frame, profile, names, constraints, staged)
            elif series:
                from UI.model.f3d_series import compile_series
                kinds, names = compile_series(graph, plan, names, solids, staged, russian)
            else:
                from UI.model.f3d_compile import compile_history
                kinds, names = compile_history(graph, plan, names, solids, staged, russian)
            if verify_timeline(staged, kinds) != names:
                raise ValueError('F3D feature names changed during export.')
        except (IndexError, KeyError, TypeError, OverflowError, StructError) as exc:
            raise ValueError('Не удалось проверить записи истории F3D.' if russian else
                             'Could not verify the F3D history records.') from exc
        if verify_source is not None:
            verify_source()
        return staged.replace(target)
