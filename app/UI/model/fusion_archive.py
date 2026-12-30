"""Plan Fusion exports, dispatch local files and stage distributed assembly jobs."""

from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import file_digest
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

import build123d as cad

from UI.model.component_graph import LINKED_KIND, PARENT_COMPONENT, component_occurrence_projection
from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.component_path_pattern import pose_values
from UI.model.component_rigid_motion import same_world_placement
from UI.model.export import save_step_solids
from UI.model.linked_occurrence import member_name


@dataclass(frozen=True)
class ArchivePart:
    indices: tuple[int, ...]
    frame: cad.Location


@dataclass(frozen=True)
class ArchiveOccurrence:
    name: str
    parent: int | None
    part: int | None
    pose_mm: tuple[float, ...]


@dataclass(frozen=True)
class ArchivePlan:
    body_count: int
    parts: tuple[ArchivePart, ...]
    occurrences: tuple[ArchiveOccurrence, ...]


def _ownership(count, part, graph):
    names, records, owners = (), {}, {}
    if count and graph is not None and graph.latest_solid is part:
        names = graph.body_names.get(graph.latest_solid_id, ())
        if len(names) == count:
            records, _, owners = component_occurrence_projection(graph)
    live = {record.occurrence.identity for record in records.values()}
    counts = Counter(names)
    groups = {}
    for index in range(count):
        name = names[index] if owners else None
        owner = owners.get(name) if name and counts[name] == 1 else None
        groups.setdefault(owner if owner in live else index, []).append(index)
    return records, names, {key: tuple(value) for key, value in groups.items()}


def archive_groups(part, graph=None):
    """Group world-space solids by occurrence before testing for shared parts."""
    count = len(part.solids()) if part is not None else 0
    return tuple(_ownership(count, part, graph)[2].values())


def _unique_label(name, used):
    # Keep Unicode letters and digits, but no paths, control characters or Fusion
    # occurrence separators. File paths and cloud prefixes are generated separately.
    base = ''.join(c if c.isalnum() or c in ' ._()-' else '_' for c in name)[:80].strip(' .') or 'Part'
    label = base
    serial = 1
    while label.casefold() in used:
        serial += 1
        label = f'{base} ({serial})'
    used.add(label.casefold())
    return label


def _same_instance(step, source, indices, frame, names, solids):
    """Prove each local B-rep is the same, independent of body enumeration order."""
    copies = {names[i]: solids[i] for i in indices}
    if len(copies) != len(source.indices):
        return False
    delta = frame * source.frame.inverse()
    for i in source.indices:
        body = solids[i]
        copy = copies.get(member_name(step.id, names[i]))
        if (copy is None or not copy.wrapped.IsPartner(body.wrapped)
                or copy.wrapped.Orientation() != body.wrapped.Orientation()
                or not same_world_placement(delta * body.location, copy.location)):
            return False
    return True


def archive_plan(part, graph=None, *, single_design=False):
    """One local STEP per proven definition. Only retain ancestors of live solids."""
    solids = tuple(part.solids()) if part is not None else ()
    records, names, groups = _ownership(len(solids), part, graph)
    steps = {step.id: step for step in graph.features} if records else {}
    needed = {key for key, record in records.items() if record.occurrence.identity in groups}
    if single_design and solids and not needed:
        return ArchivePlan(len(solids), (ArchivePart(tuple(range(len(solids))), cad.Location()),), ())
    for key in reversed(records):
        if key in needed and (parent := steps[key].parameters.get(PARENT_COMPONENT)) in records:
            needed.add(parent)
    frames = ComponentOriginFrames(graph) if needed else None
    used, parts, nodes = set(), [], []
    positions, indices_by_key = {}, {}
    for key, record in records.items():
        if key not in needed:
            continue
        step = steps[key]
        identity = record.occurrence.identity
        parent = step.parameters.get(PARENT_COMPONENT)
        frame = frames.display_frame(identity) or cad.Location()
        positions[key] = frame
        relative = positions[parent].inverse() * frame if parent in positions else frame
        members = groups.get(identity, ())
        number = None
        if step.kind == LINKED_KIND:
            original = indices_by_key.get(step.parameters['component'])
            if original is not None:
                candidate = nodes[original].part
                if candidate is not None and _same_instance(step, parts[candidate], members, frame, names, solids):
                    number = candidate
                    label = nodes[original].name
        if number is None:
            label = _unique_label(record.definition.name, used)
            if members:
                number = len(parts)
                parts.append(ArchivePart(members, frame))
        indices_by_key[key] = len(nodes)
        nodes.append(ArchiveOccurrence(label, indices_by_key.get(parent), number, pose_values(relative)))

    for index in groups:
        if isinstance(index, int):
            label = _unique_label(f'Body {index + 1}', used)
            nodes.append(ArchiveOccurrence(label, None, len(parts), pose_values(cad.Location())))
            parts.append(ArchivePart((index,), cad.Location()))
    return ArchivePlan(len(solids), tuple(parts), tuple(nodes))


def _script_source():
    root = Path(sys._MEIPASS) if hasattr(sys, '_MEIPASS') else Path(__file__).resolve().parents[3]
    return root / 'integrations' / 'fusion_archive' / 'FluentCADArchive.py'


def prepare_fusion_archive(part, directory, format_name, *, graph=None, cloud_consent=False,
                           russian=False, verify_source=None):
    """Take a file path for F3D and a parent directory for a distributed F3Z job."""
    if format_name == 'f3d':
        from UI.model.fusion_f3d import export_f3d

        return export_f3d(part, directory, graph=graph, russian=russian, verify_source=verify_source)
    return prepare_fusion_script(part, directory, format_name, graph=graph, cloud_consent=cloud_consent,
                                 russian=russian, verify_source=verify_source)


def prepare_fusion_script(part, directory, format_name, *, graph=None, cloud_consent=False,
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
    plan = archive_plan(part, graph, single_design=not distributed)
    folder = Path(directory).absolute()
    identity = uuid4()
    name = f'FluentCAD_{format_name.upper()}_{identity.hex[:12]}'
    manifest = {
        'autodeskProduct': 'Fusion', 'type': 'script', 'id': str(identity),
        'author': 'FluentCAD', 'version': '1.0', 'supportedOS': 'windows',
        'description': {'': 'Import solid geometry from the adjacent FluentCAD STEP files.'},
    }
    job = {
        'schema': 2, 'format': format_name, 'cloud_consent': distributed,
        'language': 'ru' if russian else 'en', 'parts': [],
        'occurrences': [asdict(node) for node in plan.occurrences],
    }
    with TemporaryDirectory(prefix='.fluentcad-fusion-', dir=folder) as temp:
        staged = Path(temp) / name
        staged.mkdir()
        (staged / f'{name}.py').write_bytes(_script_source().read_bytes())
        (staged / f'{name}.manifest').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        for number, definition in enumerate(plan.parts, 1):
            indices = definition.indices
            path = staged / f'part_{number:04d}.step'
            if definition.frame.wrapped.IsIdentity():
                step = save_step_solids(part, path, indices)
            else:
                inverse = definition.frame.inverse()
                local = cad.Compound([solids[i].moved(inverse) for i in indices])
                step = save_step_solids(local, path, range(len(indices)))
            with step.open('rb') as stream:
                digest = file_digest(stream, 'sha256').hexdigest()
            job['parts'].append({'sha256': digest, 'volumes_mm3': [solids[i].volume for i in indices]})
        (staged / 'job.json').write_text(json.dumps(job, allow_nan=False, indent=2), encoding='utf-8')
        if verify_source is not None:
            verify_source()
        destination = folder / name
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        return staged.rename(destination)
