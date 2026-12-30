"""Write a standalone Fusion Base Feature from world-space OCCT solid bodies."""

import json
from math import isclose, isfinite
import os
from pathlib import Path
from struct import error as StructError
import subprocess
import sys
from tempfile import TemporaryDirectory

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

from UI.model.f3d_asm import UnsupportedGeometry
from UI.model.f3d_container import package_design
from UI.model.f3d_validation import validate_f3d


def _executable():
    root = Path(sys._MEIPASS) if hasattr(sys, '_MEIPASS') else Path(__file__).resolve().parents[3] / 'build'
    return root / 'cadmpeg' / ('cadmpeg.exe' if os.name == 'nt' else 'cadmpeg')


def _convert(folder, source, output, russian):
    codec = _executable()
    if not codec.is_file():
        if hasattr(sys, '_MEIPASS'):
            raise RuntimeError('В сборке отсутствует модуль экспорта F3D.' if russian else
                               'The F3D exporter is missing from this build.')
        raise RuntimeError('Подготовьте модуль F3D командой python scripts/prepare_f3d.py' if russian else
                           'Prepare the F3D exporter with python scripts/prepare_f3d.py')
    env = os.environ.copy()
    # Do not inject PyInstaller's libraries into an independent CLI.
    if hasattr(sys, '_MEIPASS') and sys.platform == 'linux':
        if 'LD_LIBRARY_PATH_ORIG' in env:
            env['LD_LIBRARY_PATH'] = env['LD_LIBRARY_PATH_ORIG']
        else:
            env.pop('LD_LIBRARY_PATH', None)
    try:
        result = subprocess.run(
            [str(codec), 'convert', source, '-o', output, '--full-decode', '--reject-empty',
             '--reject-errors', '--reject-lossy', '--reject-lossy-floor', 'error'],
            cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError('Превышено время экспорта F3D.' if russian else 'F3D export timed out.') from exc
    if result.returncode or not (folder / output).is_file() or not (folder / output).stat().st_size:
        details = result.stderr.decode('utf-8', 'replace').strip().splitlines()
        message = ('Модуль F3D не смог преобразовать геометрию.' if russian else
                   'The F3D exporter could not convert this geometry.')
        raise RuntimeError(message + ('\n' + details[-1][:400] if details else ''))


def _base_feature(document, count):
    """Give CADIR v11 a single imported state so the writer emits a Design and browser.

    A bare BREP conversion only carries an unreferenced geometry blob. A stored
    feature associates every current body with the design's root definition.
    """
    products = document['model']['product_definitions']
    bodies = document['geometry']['bodies']
    regions = document['geometry']['regions']
    if (document['ir_version'] != '11' or document['units']['length'] != 'millimeter'
            or len(products) != 1 or len(bodies) != 1 or bodies[0]['kind'] != 'solid'
            or products[0]['bodies'] != [bodies[0]['id']] or len(regions) != count
            or any(region['body'] != bodies[0]['id'] for region in regions)):
        raise ValueError('F3D requires a complete millimeter solid model.')
    product = products[0]
    # The BREP reader groups the compound into a single multi-region body.
    # Keep cavities (all shells of one region) together and separate the solids.
    for i, region in enumerate(regions[1:], 2):
        body_id = f'fcad:model:body#{i}'
        bodies.append({'id': body_id, 'kind': 'solid'})
        region['body'] = body_id
        product['bodies'].append(body_id)
    root = 'fcad:design:container#1'
    feature = 'fcad:design:feature#1'
    member = {'kind': 'feature', 'value': feature}
    state = {'at': {'kind': 'after', 'value': member}, 'bodies': product['bodies'], 'poses': [], 'status': 'current'}
    design = document['design']
    design['scopes'] = [{
        'definition': product['id'], 'roots': [root], 'active_arrangements': [],
        'occurrences': {}, 'current': [state], 'unproduced': [],
    }]
    design['containers'] = [{'kind': 'ordered', 'value': {
        'id': root, 'kind': 'timeline', 'members': [member], 'folders': [], 'rollback': {'kind': 'end'},
    }}]
    imported = {'tessellations': [], 'origin': {'kind': 'imported'}, 'native_options': {}, 'source_settings': {}}
    design['features'] = [{
        'id': feature, 'name': 'FluentCAD', 'definition': {'operation': {'kind': 'stored', 'value': imported}},
    }]


def _signature(solid):
    box = solid.bounding_box()
    coords = (*box.min, *box.max, *solid.center())
    volume, area = solid.volume, solid.area
    if not solid.is_valid or volume <= 0 or area <= 0 or not all(map(isfinite, (volume, area, *coords))):
        raise ValueError('Invalid solid in F3D export.')
    return volume, area, coords


def _matches(a, b):
    return (isclose(a[0], b[0], rel_tol=1e-6, abs_tol=1e-8)
            and isclose(a[1], b[1], rel_tol=1e-6, abs_tol=1e-8)
            and all(abs(x - y) <= 1e-4 for x, y in zip(a[2], b[2], strict=True)))


def _integrated_area(solid):
    """Recheck analytic versus rational surface areas by adaptive integration."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    area = GProp_GProps()
    error = BRepGProp.SurfaceProperties_s(solid.wrapped, area, 1.e-10)
    if not isfinite(error) or abs(error) >= 1.e-7 or not isfinite(area.Mass()) or area.Mass() <= 0:
        raise ValueError('F3D area integration did not converge.')
    return area.Mass()


def _check_bodies(original, restored, russian):
    """STEP readback can reorder the solids. Match each occurrence exactly once."""
    message = ('При проверке F3D изменилось число, форма или положение тел. Файл не сохранён.' if russian else
               'F3D verification found a changed body count, shape or position. The file was not saved.')
    if len(original) != len(restored):
        raise ValueError(message)
    remaining = [(_signature(solid), solid) for solid in restored]
    for solid in original:
        source = _signature(solid)
        for i, (candidate, _) in enumerate(remaining):
            if _matches(source, candidate):
                remaining.pop(i)
                break
        else:
            # The fixed surface quadrature can disagree for the same
            # curved trim in STEP and ASM. Recheck only the area, after
            # volume, centroid and bounding box have all matched.
            integrated = None
            for i, (candidate, other) in enumerate(remaining):
                if not _matches(source, (candidate[0], source[1], candidate[2])):
                    continue
                if integrated is None:
                    integrated = _integrated_area(solid)
                if isclose(integrated, _integrated_area(other), rel_tol=1.e-6, abs_tol=1.e-8):
                    remaining.pop(i)
                    break
            else:
                raise ValueError(message)


_SURFACES = {cad.GeomType.PLANE, cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.SPHERE, cad.GeomType.TORUS}
_CURVES = {cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE}


def _write_design(folder, solids, russian):
    unsupported = ('Эта геометрия пока не поддерживается в F3D. Экспортируйте модель в STEP.' if russian else
                   'This geometry is not supported in F3D yet. Export the model as STEP.')
    for solid in solids:
        if (any(face.geom_type not in _SURFACES for face in solid.faces())
                or any(edge.geom_type not in _CURVES for edge in solid.edges())):
            raise ValueError(unsupported)
    # A compound may contain touching parts that share a topological edge.
    # Give each body its own edges and vertices before assigning ASM owners.
    bodies = [cad.Solid.cast(BRepBuilderAPI_Copy(solid.wrapped, True, False).Shape()) for solid in solids]
    shape = cad.Compound(bodies)
    if not cad.export_brep(shape, folder / 'model.brep'):
        raise RuntimeError('Failed to write the F3D solid geometry.')
    _convert(folder, 'model.brep', 'model.cadir', russian)
    try:
        with (folder / 'model.cadir').open(encoding='utf-8') as stream:
            document = json.load(stream)
        _base_feature(document, len(solids))
        with (folder / 'design.cadir').open('w', encoding='utf-8') as stream:
            json.dump(document, stream, allow_nan=False, separators=(',', ':'))
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError('Invalid F3D conversion data.') from exc
    del document
    _convert(folder, 'design.cadir', 'raw.f3d', russian)
    validate_f3d(folder / 'raw.f3d')
    staged = folder / 'design.f3d'
    try:
        package_design(folder / 'raw.f3d', staged)
    except UnsupportedGeometry as exc:
        raise ValueError(unsupported) from exc
    except (StructError, IndexError, KeyError, OverflowError) as exc:
        raise ValueError('Не удалось проверить структуру F3D.' if russian else
                         'Could not verify the F3D structure.') from exc
    validate_f3d(staged, exported=True)
    _convert(folder, 'design.f3d', 'check.step', russian)
    _check_bodies(solids, cad.import_step(folder / 'check.step').solids(), russian)
    return staged


def export_f3d(part, file_path, *, graph=None, russian=False, verify_source=None):
    """Publish only a checked .f3d. Linked occurrences become independent solids."""
    target = Path(file_path).absolute()
    if target.suffix.lower() != '.f3d' or target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError('Выберите файл .f3d.' if russian else 'Choose an .f3d file.')
    solids = tuple(part.solids()) if part is not None else ()
    if not solids:
        raise ValueError('Сначала создайте твёрдое тело.' if russian else 'Create a solid body first.')
    with TemporaryDirectory(prefix='.fluentcad-f3d-', dir=target.parent) as temp:
        staged = _write_design(Path(temp), solids, russian)
        if verify_source is not None:
            verify_source()
        return staged.replace(target)
