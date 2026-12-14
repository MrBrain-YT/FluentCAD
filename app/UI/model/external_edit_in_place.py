"""Staged, non-associative dimension editing of one external source primitive."""

from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from UI.model.external_component import (
    ExternalRevision, _active_external, prepare_external_update, read_source_bytes,
    require_same_source, revision_from_graph, validated_selection,
)
from UI.model.feature_graph import FeatureGraph
from UI.model.snapshot import MAX_GRAPH_HISTORY, _snapshot_archive, _write_shape, load_snapshot


DIMENSIONS = {
    'box': ('Length', 'Width', 'Height'),
    'cylinder': ('Radius', 'Height'),
    'sphere': ('Radius',),
}
_MIN = 0.00001
_MAX = 100000.0
_KNOWN_FIELDS = frozenset({
    'format', 'version', 'undo', 'redo', 'planes', 'timeline', 'units',
    'visibility', 'view', 'feature_graph', 'graph_history', 'has_current',
})


class SourceChanged(ValueError):
    """The selected pinned file cannot be safely replaced."""


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode, info.st_nlink)


def _file_stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise SourceChanged('Edit in Place requires a regular source without file aliases.')
    return _stamp(info)


@dataclass(frozen=True)
class ExternalEdit:
    path: Path
    stamp: tuple
    digest: str
    parent_graph: FeatureGraph
    key: str
    graph: FeatureGraph
    fields: tuple
    dimensions: tuple
    units: str
    source_data: bytes

    def stage(self, dimensions):
        dimensions = tuple(dimensions)
        if len(dimensions) != len(self.fields) or not all(_valid_dimension(item) for item in dimensions):
            raise ValueError('Enter finite source dimensions within the supported range.')
        if dimensions == self.dimensions:
            return None
        step = self.graph.features[0]
        updated = self.graph.replacing(replace(step, parameters={**step.parameters, 'dimensions': list(dimensions)}))
        if (updated.latest_solid_id != step.id or updated.blocked or
                updated.body_names[step.id] != self.graph.body_names[step.id] or
                updated.body_material(0) != self.graph.body_material(0)):
            raise ValueError('The dimension edit did not preserve the source body identity and material.')
        candidate_data = repack_editable_snapshot(self.source_data, self.graph, updated)
        revision = revision_from_graph(self.path.name, candidate_data, updated)
        candidate = prepare_external_update(self.parent_graph, self.key, revision)
        before = self.parent_graph.latest_solid.solids()
        after = candidate.latest_solid.solids()
        if (candidate.body_names[self.key] != self.parent_graph.body_names[self.key] or len(before) != len(after)
                or not all(a.is_same(b) for a, b in zip(before[:-1], after[:-1], strict=True))):
            raise ValueError('The edited source could not preserve the other assembly bodies.')
        return ExternalEditCandidate(revision, candidate_data, candidate, dimensions)


@dataclass(frozen=True)
class ExternalEditCandidate:
    revision: ExternalRevision
    data: bytes
    graph: FeatureGraph
    dimensions: tuple


def _valid_dimension(value):
    return type(value) in (int, float) and _MIN <= value <= _MAX


def _root_primitive(graph):
    steps = graph.features
    if len(steps) != 1 or graph.blocked:
        raise ValueError('Edit in Place currently requires one root Box, Cylinder or Sphere.')
    step = steps[0]
    args = step.parameters
    fields = DIMENSIONS.get(args.get('type')) if isinstance(args.get('type'), str) else None
    dims = args.get('dimensions')
    position = args.get('position', [0., 0., 0.])
    if (step.kind != 'primitive' or step.input_id is not None or step.suppressed or fields is None
            or set(args) - {'type', 'dimensions', 'position', 'operation'} or args.get('operation', 'new_body') != 'new_body'
            or not isinstance(dims, list) or len(dims) != len(fields) or not all(map(_valid_dimension, dims))
            or not isinstance(position, list) or len(position) != 3
            or not all(type(value) in (int, float) and -1.e6 <= value <= 1.e6 for value in position)
            or graph.latest_solid is None or len(graph.latest_solid.solids()) != 1):
        raise ValueError('Edit in Place currently requires one root Box, Cylinder or Sphere with literal dimensions.')
    return fields, tuple(dims)


def validate_editable_snapshot(data, *, validate_history=True):
    with _snapshot_archive(BytesIO(data)) as (manifest, _, archive):
        if (set(manifest) - _KNOWN_FIELDS or manifest.get('has_current', True) is not True
                or not isinstance(manifest.get('feature_graph'), dict)
                or set(manifest['feature_graph']) - {'version', 'parameters', 'features', 'parameter_annotations',
                                                      'body_materials'}):
            raise ValueError('This source contains snapshot data not supported by Edit in Place.')
        undo, redo = manifest.get('undo'), manifest.get('redo')
        if not isinstance(undo, list) or redo != []:
            raise ValueError('Save the source without pending redo steps before editing it in place.')
        expected = {'current.brep', 'manifest.json', *(f'undo/{i}.brep' for i, flag in enumerate(undo) if flag is True)}
        if set(archive.namelist()) != expected:
            raise ValueError('The source contains unsupported snapshot attachments.')
    metadata = load_snapshot(
        BytesIO(data), include_planes=True, include_timeline=True, include_feature_graph=True,
        include_visibility=True, include_units=True, include_view=True)
    current, _, _, _, _, graph, _, units, _ = metadata
    if validate_history:
        from UI.model.snapshot import validate_graph_history

        history = validate_graph_history(manifest.get('graph_history'))
        if history['redo'] or len(history['undo']) >= MAX_GRAPH_HISTORY:
            raise ValueError('The source has pending redo steps or its undo history is full.')
    if current is None or not current.is_valid or graph.latest_solid is None:
        raise ValueError('The source snapshot does not contain a valid current solid.')
    stored, rebuilt = current.solids(), graph.latest_solid.solids()
    if not stored or len(stored) != len(rebuilt):
        raise ValueError('The source geometry does not agree with its Timeline.')
    for recorded, replayed in zip(stored, rebuilt, strict=True):
        recorded_box, replayed_box = recorded.bounding_box(), replayed.bounding_box()
        if (not math.isclose(recorded.volume, replayed.volume, rel_tol=1.e-8, abs_tol=1.e-12)
                or (recorded.center() - replayed.center()).length > 1.e-7
                or any((a - b).length > 1.e-7 for a, b in ((recorded_box.min, replayed_box.min),
                                                          (recorded_box.max, replayed_box.max)))):
            raise ValueError('The source geometry does not agree with its Timeline.')
    return graph, units


def read_pinned_source(parent_graph, key, selected, assembly_path=None):
    saved = _active_external(parent_graph, key)
    if parent_graph.latest_solid_id != key or parent_graph.features[-1].id != key:
        raise ValueError('Edit in Place requires the last active external step with no later Timeline steps.')
    path = validated_selection(selected, assembly_path)
    stamp = _file_stamp(path)
    if not stamp[5] & stat.S_IWUSR:
        raise ValueError('The selected source is read-only.')
    data = read_source_bytes(path)
    if stamp != _file_stamp(path):
        raise SourceChanged('The source changed while it was being read.')
    digest = sha256(data).hexdigest()
    if digest != saved.parameters['revision']:
        raise SourceChanged('Choose the exact pinned source revision or update the assembly first.')
    graph, units = validate_editable_snapshot(data)
    revision = revision_from_graph(path.name, data, graph)
    require_same_source(saved, revision)
    return path, stamp, digest, graph, units, data


def begin_external_edit(parent_graph, key, selected, assembly_path=None):
    path, stamp, digest, graph, units, data = read_pinned_source(parent_graph, key, selected, assembly_path)
    fields, dimensions = _root_primitive(graph)
    return ExternalEdit(path, stamp, digest, parent_graph, key, graph, fields, dimensions, units, data)


def repack_editable_snapshot(data, graph, updated, *, version=None):
    with _snapshot_archive(BytesIO(data)) as (manifest, read, archive):
        if version is not None:
            manifest['version'] = max(manifest['version'], version)
        manifest['feature_graph'] = updated.to_data()
        history = manifest.get('graph_history') or {'undo': [], 'redo': []}
        manifest['graph_history'] = {'undo': [*history['undo'], graph.to_data()], 'redo': []}
        output = BytesIO()
        with ZipFile(output, 'w', ZIP_DEFLATED) as result:
            for name in archive.namelist():
                if name == 'manifest.json':
                    value = json.dumps(manifest, ensure_ascii=False).encode('utf-8')
                elif name == 'current.brep':
                    value = _write_shape(updated.latest_solid)
                else:
                    value = read(name)
                result.writestr(name, value)
    packed = output.getvalue()
    # Reparse exact bytes before these are offered for disk write.
    validated, _ = validate_editable_snapshot(packed, validate_history=False)
    if validated.to_data() != updated.to_data():
        raise ValueError('The staged source does not round-trip as the reviewed graph.')
    return packed


def save_reviewed_source(edit, candidate):
    """Write only the reviewed source, not the parent project or any graph path."""
    if (candidate is None or candidate.graph.feature_step(edit.key).parameters['revision'] != candidate.revision.revision
            or sha256(candidate.data).hexdigest() != candidate.revision.revision):
        raise ValueError('The staged source revision no longer matches the reviewed assembly update.')
    temp = None
    try:
        with NamedTemporaryFile(dir=edit.path.parent, prefix='.fluentcad-edit-', suffix='.tmp', delete=False) as stream:
            temp = Path(stream.name)
            stream.write(candidate.data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, stat.S_IMODE(edit.stamp[5]))
        # Compare identity, metadata and bytes immediately before the same-directory atomic replace.
        if (validated_selection(edit.path) != edit.path or _file_stamp(edit.path) != edit.stamp
                or read_source_bytes(edit.path) != edit.source_data or _file_stamp(edit.path) != edit.stamp):
            raise SourceChanged('The source changed since preview. Nothing was written; reopen Edit in Place.')
        os.replace(temp, edit.path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
