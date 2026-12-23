"""Staged dimension editing of a reviewed native external part."""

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

import build123d as cad

from UI.model.external_component import (
    ExternalRevision, _active_external, prepare_external_update, read_source_bytes,
    require_same_source, revision_from_graph, validated_selection,
)
from UI.model.feature_graph import FeatureGraph, feature_dependencies, sketch_profile_index
from UI.model.parametric_sketch import ParametricSketch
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

_PRISM_FIELDS = frozenset({
    'distance', 'operation', 'offset', 'taper', 'symmetric', 'second_distance', 'second_extent',
    'second_taper', 'extent', 'reverse', 'distance_measurement', 'profile_index', 'profile_count', 'profile_key',
    'profile_witness', 'along_sketch_normal',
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
class SourceDimensionRecipe:
    feature_id: str
    fields: tuple
    values: tuple
    sketch_id: str | None = None
    depth_sign: float = 1.
    volume_per_mm: float = 0.
    protected_datums: tuple = ()

    def edited_step(self, graph, values):
        step = graph.feature_step(self.feature_id)
        if step is None:
            raise ValueError('The reviewed source feature is no longer available.')
        change = ({'dimensions': list(values)} if self.sketch_id is None
                  else {'distance': self.depth_sign * values[0]})
        if self.sketch_id is not None and len(values) == 2:
            change['second_distance'] = values[1]
        return replace(step, parameters={**step.parameters, **change})

    def verify(self, original, updated, values):
        if (updated.latest_solid_id != self.feature_id or updated.blocked
                or updated.latest_solid is None or not updated.latest_solid.is_valid
                or len(updated.latest_solid.solids()) != 1
                or updated.body_names.get(self.feature_id) != original.body_names.get(self.feature_id)
                or updated.body_material(0) != original.body_material(0)):
            raise ValueError('The dimension edit did not preserve the source body identity and material.')
        if self.sketch_id is not None and (
                updated.results.get(self.sketch_id) is not original.results[self.sketch_id]
                or not math.isclose(updated.latest_solid.volume, self.volume_per_mm * sum(values),
                                    rel_tol=1.e-8, abs_tol=1.e-10)):
            raise ValueError('The edited extrusion did not preserve its source profile and reviewed depth.')
        for identity in self.protected_datums:
            old_value = _datum_signature(original.results.get(identity))
            new_value = _datum_signature(updated.results.get(identity))
            old_step = original.feature_step(identity)
            if old_value is None or old_value != new_value or old_step != updated.feature_step(identity):
                raise ValueError('The dimension edit would change an existing assembly context reference.')



@dataclass(frozen=True)
class ExternalEdit:
    path: Path
    stamp: tuple
    digest: str
    parent_graph: FeatureGraph
    key: str
    graph: FeatureGraph
    recipe: SourceDimensionRecipe
    units: str
    source_data: bytes

    @property
    def fields(self):
        return self.recipe.fields

    @property
    def dimensions(self):
        return self.recipe.values

    def stage(self, dimensions):
        dimensions = tuple(dimensions)
        if len(dimensions) != len(self.fields) or not all(_valid_dimension(item) for item in dimensions):
            raise ValueError('Enter finite source dimensions within the supported range.')
        if dimensions == self.dimensions:
            return None
        updated = self.graph.replacing(self.recipe.edited_step(self.graph, dimensions))
        self.recipe.verify(self.graph, updated, dimensions)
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


def _root_primitive(graph, step):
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
    return SourceDimensionRecipe(step.id, fields, tuple(dims))


def _root_prism(graph, steps):
    if (len(steps) != 3 or any(step.suppressed for step in steps)
            or graph.latest_solid_id != steps[-1].id
            or steps[-1].input_id != steps[1].id or steps[1].input_id != steps[0].id):
        raise ValueError('Edit in Place needs a single root primitive or one sketch-based Extrude.')
    return reviewed_native_prism(graph, steps[-1])


def reviewed_native_prism(graph, feature):
    # One literal, untapered Extrude from a saved root sketch, with fixed trims.
    # This also identifies a stable parent body for local assembly context.
    profile = graph.feature_step(feature.input_id)
    plane = graph.feature_step(profile.input_id) if profile is not None else None
    body = graph.results.get(feature.id)
    args = feature.parameters
    if (feature.kind != 'extrude' or feature.suppressed or profile is None or profile.suppressed
            or profile.kind != 'planar_sketch' or plane is None or plane.suppressed
            or plane.kind != 'datum_plane' or feature_dependencies(plane)
            or feature_dependencies(profile) != {plane.id}
            or body is None or len(body.solids()) != 1 or not body.is_valid
            or set(args) - _PRISM_FIELDS or args.get('operation', 'new_body') != 'new_body'
            or args.get('extent', 'distance') != 'distance' or args.get('second_extent') not in (None, 'distance')
            or type(args.get('offset', 0)) not in (int, float) or not -1.e6 <= args.get('offset', 0) <= 1.e6
            or any(type(args.get(key, 0)) not in (float, int) or args.get(key, 0) != 0
                   for key in ('taper', 'second_taper'))
            or any(type(args.get(key, False)) is not bool for key in ('reverse', 'symmetric', 'along_sketch_normal'))):
        raise ValueError('Edit in Place needs a single untapered root Extrude with fixed distance and no dependent operations.')
    raw = args.get('distance')
    symmetric = args.get('symmetric', False)
    measurement = args.get('distance_measurement', 'half')
    opposite = args.get('second_distance')
    two_sides = opposite is not None
    if (type(raw) not in (float, int) or not _valid_dimension(abs(raw))
            or (symmetric or two_sides) and raw < 0
            or measurement not in ('half', 'whole') or not symmetric and measurement != 'half'):
        raise ValueError('The source Extrude needs a signed literal distance or positive two-sided lengths.')
    if (two_sides and (symmetric or not _valid_dimension(opposite))
            or not two_sides and args.get('second_extent') is not None):
        raise ValueError('The source Extrude needs one positive literal depth per independent side.')
    sketch = graph.results.get(profile.id)
    if not isinstance(sketch, ParametricSketch):
        raise ValueError('The source Extrude needs its original saved sketch profile.')
    index = sketch_profile_index(sketch, args)
    key = sketch.profile_keys[index]
    if not isinstance(key, str) or not key or args.get('profile_key', key) != key:
        raise ValueError('The source Extrude needs one unambiguous original profile.')
    scale = 2 if symmetric and measurement == 'half' else 1
    area_per_depth = sketch.profiles[index].area * scale
    values = (raw, opposite) if two_sides else (abs(raw),)
    if (not math.isfinite(area_per_depth) or area_per_depth <= 0
            or not math.isclose(body.volume, area_per_depth * sum(values), rel_tol=1.e-8, abs_tol=1.e-10)):
        raise ValueError('The source Extrude does not match the reviewed profile and distance.')
    if two_sides:
        captions = ('First extrusion depth', 'Opposite extrusion depth')
    elif symmetric:
        captions = ('Symmetric half-length' if measurement == 'half' else 'Symmetric total length',)
    else:
        captions = ('Extrusion depth',)
    return SourceDimensionRecipe(feature.id, captions, values, profile.id, math.copysign(1., raw), area_per_depth)


def _datum_signature(value):
    if isinstance(value, cad.Vector):
        return ('point', tuple(value))
    if isinstance(value, cad.Plane):
        return ('plane', tuple(value.origin), tuple(value.x_dir), tuple(value.z_dir))
    if isinstance(value, cad.Axis):
        return ('axis', tuple(value.position), tuple(value.direction))
    return None


def _review_context_tail(graph, steps, placement):
    from UI.model.assembly_context import (CONTEXT_AXIS_METHOD, CONTEXT_PLANE_METHOD, CONTEXT_POINT_METHOD,
                                          MAX_CONTEXT_POINTS)

    kinds = {'datum_point': CONTEXT_POINT_METHOD, 'datum_plane': CONTEXT_PLANE_METHOD,
             'datum_axis': CONTEXT_AXIS_METHOD}
    if len(steps) > MAX_CONTEXT_POINTS:
        raise ValueError('The source has more than eight saved assembly context references.')
    seen = set()
    for step in steps:
        args = step.parameters
        if (step.kind not in kinds or args.get('method') != kinds[step.kind] or step.suppressed
                or step.input_id is not None or _datum_signature(graph.results.get(step.id)) is None):
            raise ValueError('Edit in Place cannot keep other source operations after the edited solid.')
        anchor = args.get('anchor')
        if not isinstance(anchor, str) or anchor in seen:
            raise ValueError('The saved assembly context references are ambiguous.')
        if any(args.get(field) != placement.get(field) for field in ('source', 'basename', 'definition', 'occurrence')):
            raise ValueError('The saved context belongs to a different assembly occurrence.')
        seen.add(anchor)
    return tuple(step.id for step in steps)


def _review_recipe(graph, placement):
    features = graph.features
    index = next((i for i, step in enumerate(features) if step.id == graph.latest_solid_id), None)
    if graph.blocked or index is None:
        raise ValueError('Edit in Place requires a valid source solid without blocked operations.')
    solid_steps, later_steps = features[:index + 1], features[index + 1:]
    protected = _review_context_tail(graph, later_steps, placement)
    recipe = _root_primitive(graph, solid_steps[0]) if len(solid_steps) == 1 else _root_prism(graph, solid_steps)
    return replace(recipe, protected_datums=protected)


def validate_editable_snapshot(data, *, validate_history=True):
    with _snapshot_archive(BytesIO(data)) as (manifest, _, archive):
        if (set(manifest) - _KNOWN_FIELDS or manifest.get('has_current', True) is not True
                or not isinstance(manifest.get('feature_graph'), dict)
                or set(manifest['feature_graph']) - {'version', 'parameters', 'features', 'parameter_annotations',
                                                      'body_materials', 'design_intent'}):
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
    recipe = _review_recipe(graph, _active_external(parent_graph, key).parameters)
    return ExternalEdit(path, stamp, digest, parent_graph, key, graph, recipe, units, data)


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
