"""Prepare local, self-contained script folders for the Autodesk Fusion host."""

from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from UI.model.component_graph import component_occurrence_projection
from UI.model.export import save_step_solids


def archive_groups(part, graph=None):
    """Group world-space solids by occurrence, with one file per unowned body."""
    count = len(part.solids()) if part is not None else 0
    if not count:
        return ()
    names, occurrences = (), {}
    if graph is not None and graph.latest_solid is part:
        names = graph.body_names.get(graph.latest_solid_id, ())
        if len(names) == count:
            _, _, occurrences = component_occurrence_projection(graph)
    counts = Counter(names)
    groups = {}
    for index in range(count):
        name = names[index] if occurrences else None
        owner = occurrences.get(name) if name and counts[name] == 1 else None
        groups.setdefault(owner or index, []).append(index)
    return tuple(tuple(group) for group in groups.values())


def _script_source():
    root = Path(sys._MEIPASS) if hasattr(sys, '_MEIPASS') else Path(__file__).resolve().parents[3]
    return root / 'integrations' / 'fusion_archive' / 'FluentCADArchive.py'


def prepare_fusion_archive(part, directory, format_name, *, graph=None, cloud_consent=False,
                           russian=False, verify_source=None):
    """Publish a new job only after every STEP and the source review have passed."""
    if format_name not in ('f3d', 'f3z'):
        raise ValueError('Choose F3D or F3Z.')
    distributed = format_name == 'f3z'
    if distributed and cloud_consent is not True:
        raise ValueError('F3Z requires explicit consent to cloud storage in Autodesk Fusion.')
    solids = tuple(part.solids()) if part is not None else ()
    if not solids:
        raise ValueError('Create a solid body first.')
    groups = archive_groups(part, graph) if distributed else (tuple(range(len(solids))),)
    folder = Path(directory).absolute()
    identity = uuid4()
    name = f'FluentCAD_{format_name.upper()}_{identity.hex[:12]}'
    manifest = {
        'autodeskProduct': 'Fusion', 'type': 'script', 'id': str(identity),
        'author': 'FluentCAD', 'version': '1.0', 'supportedOS': 'windows',
        'description': {'': 'Import solid geometry from the adjacent FluentCAD STEP files.'},
    }
    job = {
        'schema': 1, 'format': format_name, 'cloud_consent': distributed,
        'language': 'ru' if russian else 'en', 'parts': [],
    }
    with TemporaryDirectory(prefix='.fluentcad-fusion-', dir=folder) as temp:
        staged = Path(temp) / name
        staged.mkdir()
        (staged / f'{name}.py').write_bytes(_script_source().read_bytes())
        (staged / f'{name}.manifest').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        for number, indices in enumerate(groups, 1):
            step = save_step_solids(part, staged / f'part_{number:04d}.step', indices)
            with step.open('rb') as stream:
                digest = file_digest(stream, 'sha256').hexdigest()
            job['parts'].append({'sha256': digest, 'volumes_mm3': [solids[i].volume for i in indices]})
        (staged / 'job.json').write_text(json.dumps(job, allow_nan=False, indent=2), encoding='utf-8')
        if verify_source is not None:
            verify_source()
        destination = folder / name
        if destination.exists():
            raise FileExistsError(destination)
        return staged.rename(destination)
