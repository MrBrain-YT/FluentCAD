"""Offline native planar sketches selected from an explicitly reviewed .fcad source."""

from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
from io import BytesIO
import json
import math

import build123d as cad

from UI.model.component_graph import COMPONENT_KINDS, DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND
from UI.model.derive_solid import DERIVED_KINDS, _DIGEST, _filename, _text
from UI.model.external_component import read_source_bytes, validated_selection
from UI.model.derive_parameters import (
    PARAMETER_LINKS, PARAMETER_PIN_KIND, insert_parameter_links, parameter_rows, source_parameters, update_parameter_links,
    validate_revision_dependencies,
)
from UI.model.parametric_sketch import ParametricSketch, build_sketch, circle_radius_name

DERIVE_SKETCH_KIND = 'derive_planar_sketch'
_MAX_CACHE_BYTES = 512 * 1024
_MAX_SKETCHES = 32
_FRAME_FIELDS = {'origin', 'x_dir', 'normal'}
_DEF_FIELDS = {'entities', 'points', 'constraints'}
_ENTITY_FIELDS = {
    'line': {'type', 'points', 'centerline', 'construction'},
    'arc': {'type', 'points', 'construction'},
    'circle': {'type', 'center', 'radius', 'construction'},
}
_CONSTRAINT_FIELDS = {'kind', 'entities', 'value', 'placement', 'driven'}
_CONSTRAINTS = frozenset({
    'coincident', 'horizontal', 'vertical', 'parallel', 'perpendicular', 'equal', 'equal_radius', 'fixed',
    'midpoint', 'point_on_line', 'point_on_circle', 'concentric', 'collinear', 'symmetric',
    'distance', 'distance_x', 'distance_y', 'angle', 'radius', 'diameter', 'tangent_line_circle',
    'equal_length', 'tangent_circle_circle',
})


def _numeric_literal(value):
    if type(value) not in (int, float) or not -1.e6 <= value <= 1.e6:
        raise ValueError('Derived sketches currently require finite literal coordinates and dimensions.')
    return float(value)


def _point_2d(value, names=()):
    if isinstance(value, str) and value in names:
        return
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError('A derived sketch point must be a named point or two literal coordinates.')
    for coordinate in value:
        _numeric_literal(coordinate)


def _frame(plane):
    return {'origin': list(plane.origin), 'x_dir': list(plane.x_dir), 'normal': list(plane.z_dir)}


def _plane(frame):
    if not isinstance(frame, dict) or set(frame) != _FRAME_FIELDS:
        raise ValueError('Invalid derived sketch plane.')
    vectors = {}
    for key, value in frame.items():
        if not isinstance(value, list) or len(value) != 3:
            raise ValueError('Invalid derived sketch plane vector.')
        vectors[key] = cad.Vector(*map(_numeric_literal, value))
    x, normal = vectors['x_dir'], vectors['normal']
    if abs(x.length - 1.) > 1.e-8 or abs(normal.length - 1.) > 1.e-8 or abs(x.dot(normal)) > 1.e-8:
        raise ValueError('Derived sketch plane axes must form an orthonormal frame.')
    return cad.Plane(origin=vectors['origin'], x_dir=x, z_dir=normal)


def _validate_definition(definition):
    if not isinstance(definition, dict) or not {'entities'} <= definition.keys() <= _DEF_FIELDS:
        raise ValueError('Derived sketches do not yet support projected, patterned or externally driven geometry.')
    points = definition.get('points', {})
    if not isinstance(points, dict) or len(points) > 512 or any(not _text(key, 128) for key in points):
        raise ValueError('Invalid derived sketch point table.')
    for point in points.values():
        _point_2d(point)
    entities = definition['entities']
    if not isinstance(entities, list) or not 1 <= len(entities) <= 256:
        raise ValueError('Choose a sketch with 1 to 256 supported entities.')
    for entity in entities:
        kind = entity.get('type') if isinstance(entity, dict) else None
        if not isinstance(kind, str) or kind not in _ENTITY_FIELDS or set(entity) - _ENTITY_FIELDS[kind]:
            raise ValueError('Derived sketch supports native lines, circular arcs and circles.')
        for flag in ('construction', 'centerline'):
            if flag in entity and type(entity[flag]) is not bool:
                raise ValueError('Invalid derived sketch construction flag.')
        if kind == 'circle':
            _point_2d(entity.get('center'), points)
            if _numeric_literal(entity.get('radius')) <= 1.e-6:
                raise ValueError('Derived circles require a positive radius.')
        else:
            values = entity.get('points')
            if (not isinstance(values, list) or len(values) < 2 or len(values) > 256
                    or kind == 'arc' and len(values) != 3):
                raise ValueError('Invalid derived line or arc vertex count.')
            for value in values:
                _point_2d(value, points)
    constraints = definition.get('constraints', [])
    if not isinstance(constraints, list) or len(constraints) > 512:
        raise ValueError('Invalid derived sketch constraints.')
    for item in constraints:
        kind = item.get('kind') if isinstance(item, dict) else None
        if (not isinstance(kind, str) or kind not in _CONSTRAINTS or set(item) - _CONSTRAINT_FIELDS
                or not isinstance(item.get('entities'), list) or type(item.get('driven', False)) is not bool):
            raise ValueError('This source sketch constraint is not supported by Derive.')
        if item.get('value') is not None:
            if kind == 'fixed':
                _point_2d(item['value'])
            else:
                _numeric_literal(item['value'])
        if 'placement' in item:
            _point_2d(item['placement'])
    if len(json.dumps(definition, ensure_ascii=False).encode('utf-8')) > _MAX_CACHE_BYTES:
        raise ValueError('The derived sketch exceeds the 512 KiB cache limit.')
    return definition



def materialize_derive_definition(definition, values):
    """Freeze only numeric fields of the supported native closed-sketch grammar.

    Source identifiers, relation references and entity ordering are untouched.
    A named circle with a radius expression implicitly drives that solver
    radius in the source; preserve that exact relation when replacing its
    expression by its resolved number. Arbitrary projected geometry or
    parameters scoped to another operation are deliberately not inferred.
    """
    from UI.model.expressions import evaluate_expression, expression_dependencies

    if not isinstance(definition, dict) or not {'entities'} <= definition.keys() <= _DEF_FIELDS:
        raise ValueError('Derived sketches do not yet support projected, patterned or externally driven geometry.')
    result = deepcopy(definition)
    points = result.get('points', {})
    if not isinstance(points, dict) or len(points) > 512:
        raise ValueError('Invalid derived sketch point table.')

    def numeric(value):
        if isinstance(value, str):
            if expression_dependencies(value) - values.keys():
                raise ValueError('Derived sketch expressions must refer only to source user parameters.')
            value = evaluate_expression(value, values)
        return _numeric_literal(value)

    def coordinates(value, *, references=False):
        if references and isinstance(value, str) and value in points:
            return value
        if not isinstance(value, list) or len(value) != 2:
            raise ValueError('A derived sketch needs two finite local coordinates.')
        return [numeric(item) for item in value]

    for name in points:
        points[name] = coordinates(points[name])
    entities = result['entities']
    if not isinstance(entities, list) or not 1 <= len(entities) <= 256:
        raise ValueError('Choose a sketch with 1 to 256 supported entities.')
    implicit = []
    for index, entity in enumerate(entities):
        kind = entity.get('type') if isinstance(entity, dict) else None
        if not isinstance(kind, str) or kind not in _ENTITY_FIELDS or set(entity) - _ENTITY_FIELDS[kind]:
            raise ValueError('Derived sketch supports native lines, circular arcs and circles.')
        if kind == 'circle':
            authored = entity.get('radius')
            entity['center'] = coordinates(entity.get('center'), references=True)
            entity['radius'] = numeric(authored)
            if isinstance(authored, str) and points:
                center = entity['center']
                if not isinstance(center, str):
                    raise ValueError('A parameterized constrained circle needs a named center.')
                implicit.append({'kind': 'radius', 'entities': [[center, circle_radius_name(index)]],
                                 'value': entity['radius']})
        else:
            vertices = entity.get('points')
            if not isinstance(vertices, list) or not 2 <= len(vertices) <= 256:
                raise ValueError('Invalid derived line or arc vertex count.')
            entity['points'] = [coordinates(point, references=True) for point in vertices]
    constraints = result.get('constraints', [])
    if not isinstance(constraints, list) or len(constraints) + len(implicit) > 512:
        raise ValueError('Invalid derived sketch constraints.')
    for item in constraints:
        kind = item.get('kind') if isinstance(item, dict) else None
        if not isinstance(kind, str) or kind not in _CONSTRAINTS or set(item) - _CONSTRAINT_FIELDS:
            raise ValueError('This source sketch constraint is not supported by Derive.')
        if item.get('value') is not None:
            item['value'] = coordinates(item['value']) if kind == 'fixed' else numeric(item['value'])
        if 'placement' in item:
            item['placement'] = coordinates(item['placement'])
    if implicit:
        result['constraints'] = implicit + constraints
    return _validate_definition(result)


def _check_materialized_curves(actual, source):
    """Match every supported source curve, including construction tools."""
    first, second = actual.projectable_curves, source.projectable_curves
    if tuple(name for name, _ in first) != tuple(name for name, _ in second):
        raise ValueError('The derived sketch could not preserve named native curves.')
    for (_, a), (_, b) in zip(first, second, strict=True):
        if a.geom_type != b.geom_type or not math.isclose(a.length, b.length, rel_tol=1.e-9, abs_tol=1.e-8):
            raise ValueError('The derived sketch could not preserve native curve lengths.')
        for part, other in ((a, b), (b, a)):
            for position in (0., .125, .25, .375, .5, .625, .75, .875, 1.):
                if other.distance_to(cad.Vertex(*part.position_at(position))) > 1.e-7:
                    raise ValueError('The derived sketch could not preserve exact curve geometry.')
    a, b = actual.constraint_status, source.constraint_status
    if (a is None) != (b is None):
        raise ValueError('The derived sketch could not preserve its solver context.')
    if a is not None:
        if (a.points.keys() != b.points.keys() or a.radii.keys() != b.radii.keys()
                or a.degrees_of_freedom != b.degrees_of_freedom or a.status != b.status):
            raise ValueError('The derived sketch could not preserve its solver degrees of freedom.')
        for name, point in a.points.items():
            if math.dist(point, b.points[name]) > 1.e-7:
                raise ValueError('The derived sketch could not preserve solved point positions.')
        for name, value in a.radii.items():
            if not math.isclose(value, b.radii[name], rel_tol=1.e-9, abs_tol=1.e-8):
                raise ValueError('The derived sketch could not preserve solved radii.')

def _build(frame, definition):
    shape = build_sketch(_plane(frame), definition['entities'], _numeric_literal,
                         definition.get('points'), definition.get('constraints'))
    if (not shape.profiles or len(shape.profiles) != len(shape.profile_keys)
            or any(not isinstance(key, str) or not key for key in shape.profile_keys)
            or len(set(shape.profile_keys)) != len(shape.profile_keys)
            or any(not face.is_valid or not math.isfinite(face.area) or face.area <= 0 for face in shape.profiles)):
        raise ValueError('Derived sketches currently need unambiguous closed native profiles.')
    return shape


def _check_geometry(a, b):
    if a.profile_keys != b.profile_keys:
        raise ValueError('The derived sketch could not preserve exact profile identities.')
    for actual, expected in zip(a.profiles, b.profiles, strict=True):
        if (len(actual.inner_wires()) != len(expected.inner_wires())
                or not math.isclose(actual.area, expected.area, rel_tol=1.e-8, abs_tol=1.e-8)
                or (actual.center() - expected.center()).length > 1.e-7):
            raise ValueError('The derived sketch could not preserve exact profile geometry.')


@dataclass(frozen=True)
class DeriveSketchEntry:
    identity: str
    name: str
    frame: dict
    definition: dict
    profile_keys: tuple[str, ...]
    profile_area: float


@dataclass(frozen=True)
class DeriveSketchSource:
    basename: str
    revision: str
    sketches: tuple[DeriveSketchEntry, ...]
    unsupported: int = 0
    user_parameters: tuple = ()

    def selected(self, key):
        for sketch in self.sketches:
            if sketch.identity == key:
                return sketch
        raise ValueError('The selected source revision does not contain the same eligible sketch identity.')


def read_derive_sketch_source(path, destination_path=None):
    from UI.model.feature_graph import FeatureGraph
    from UI.model.snapshot import _snapshot_archive

    source = validated_selection(path, destination_path)
    data = read_source_bytes(source)
    with _snapshot_archive(BytesIO(data)) as (manifest, _, _archive):
        graph_data = manifest.get('feature_graph')
        if (not isinstance(graph_data, dict) or not isinstance(graph_data.get('features'), list)
                or manifest.get('sketch_draft') or manifest.get('meshes')):
            raise ValueError('Choose a saved parametric project with finished planar sketches.')
        excluded = (*COMPONENT_KINDS, EXTERNAL_KIND, DETACHED_KIND, LINKED_KIND, *DERIVED_KINDS, DERIVE_SKETCH_KIND, PARAMETER_PIN_KIND)
        if any(isinstance(step, dict) and step.get('kind') in excluded for step in graph_data['features']):
            raise ValueError('Derived Sketch currently requires a source without components or other derived links.')
        graph = FeatureGraph.from_data(graph_data)
    from UI.model.feature_graph import resolve_parameters

    values = resolve_parameters(graph.parameters)
    entries, unsupported = [], 0
    candidates = [step for step in graph.features if step.kind == 'planar_sketch']
    if len(candidates) > _MAX_SKETCHES:
        raise ValueError('Choose a source containing at most 32 planar sketches.')
    for step in candidates:
        actual = graph.results.get(step.id)
        if not isinstance(actual, ParametricSketch) or not _text(step.name, 128) or not _text(step.id, 128):
            unsupported += 1
            continue
        frame = _frame(actual.plane)
        try:
            try:
                definition = _validate_definition(step.parameters)
                materialized = False
            except ValueError:
                definition = materialize_derive_definition(step.parameters, values)
                materialized = True
            reconstructed = _build(frame, definition)
            _check_geometry(reconstructed, actual)
            if materialized:
                _check_materialized_curves(reconstructed, actual)
        except (ValueError, RuntimeError, KeyError, TypeError):
            unsupported += 1
            continue
        entries.append(DeriveSketchEntry(step.id, step.name, frame, definition, actual.profile_keys,
                                         sum(face.area for face in actual.profiles)))
    if not entries:
        raise ValueError('No eligible closed sketches with supported lines, arcs or circles were found.')
    return DeriveSketchSource(source.name, sha256(data).hexdigest(), tuple(entries), unsupported, source_parameters(graph))


def derive_sketch_arguments(feature):
    args = feature.parameters
    if (feature.input_id is not None or set(args) - {PARAMETER_LINKS} != {'basename', 'revision', 'source_sketch', 'frame', 'definition'}
            or not _filename(args['basename']) or not isinstance(args['revision'], str)
            or not _DIGEST.fullmatch(args['revision']) or not _text(args['source_sketch'], 128)):
        raise ValueError('Invalid derived sketch identity or revision.')
    parameter_rows(args)
    _plane(args['frame'])
    _validate_definition(args['definition'])
    return args


def same_derived_sketch_geometry(new, old):
    if (new.kind != DERIVE_SKETCH_KIND or old.kind != DERIVE_SKETCH_KIND
            or (new.id, new.input_id, new.suppressed) != (old.id, old.input_id, old.suppressed)):
        return False
    return all(new.parameters[key] == old.parameters[key] for key in ('source_sketch', 'frame', 'definition'))


def build_derive_sketch(feature):
    args = derive_sketch_arguments(feature)
    return _build(args['frame'], args['definition'])


def _arguments(source, item):
    return {'basename': source.basename, 'revision': source.revision, 'source_sketch': item.identity,
            'frame': deepcopy(item.frame), 'definition': deepcopy(item.definition)}


def prepare_derive_sketch_insert(graph, source, identity, parameter_selections=()):
    from UI.model.feature_graph import Feature

    item = source.selected(identity)
    metadata, parameters = insert_parameter_links(graph, source, parameter_selections)
    step = Feature.create(item.name, DERIVE_SKETCH_KIND, {**_arguments(source, item), **metadata})
    candidate = graph.inserting(len(graph.features), [step], parameters=parameters)
    if not isinstance(candidate.results.get(step.id), ParametricSketch):
        raise ValueError('Could not insert the selected derived sketch.')
    if candidate.results[step.id].profile_keys != item.profile_keys:
        raise ValueError('The derived sketch could not preserve exact profile identities.')
    return candidate, step.id


def active_derive_sketch(graph, identity):
    step = graph.feature_step(identity)
    if step is None or step.kind != DERIVE_SKETCH_KIND or step.id not in graph.results:
        raise ValueError('Choose an active linked derived sketch.')
    return step


def prepare_derive_sketch_update(graph, identity, source):
    step = active_derive_sketch(graph, identity)
    saved = derive_sketch_arguments(step)
    if source.basename != saved['basename']:
        raise ValueError('Choose a revision of the original Derived Sketch source.')
    selected = source.selected(saved['source_sketch'])
    if source.revision == saved['revision']:
        return graph
    if selected.profile_keys != graph.results[identity].profile_keys:
        raise ValueError('Source profile topology changed. Insert it separately so existing operations keep their profiles.')
    from UI.model.feature_graph import FeatureGraph

    metadata, parameters = update_parameter_links(graph, saved, source)
    replacement = replace(step, parameters={**_arguments(source, selected), **metadata})
    candidate = FeatureGraph([replacement if feature.id == identity else feature for feature in graph.features],
                             parameters, previous=graph)
    if (identity not in candidate.results or set(candidate.blocked) - set(graph.blocked)
            or candidate.body_names.get(candidate.latest_solid_id) != graph.body_names.get(graph.latest_solid_id)):
        raise ValueError('This sketch revision would invalidate a dependent Timeline operation.')
    validate_revision_dependencies(graph, candidate)
    return candidate


def prepare_derive_sketch_break(graph, identity):
    from UI.model.feature_graph import Feature, FeatureGraph

    step = active_derive_sketch(graph, identity)
    args = derive_sketch_arguments(step)
    plane = Feature.create('Detached Sketch Plane', 'datum_plane', deepcopy(args['frame']))
    sketch = replace(step, kind='planar_sketch', input_id=plane.id, parameters=deepcopy(args['definition']))
    features = [feature for entry in graph.features for feature in ((plane, sketch) if entry.id == identity else (entry,))]
    candidate = FeatureGraph(features, graph.parameters, previous=graph)
    if (identity not in candidate.results or set(candidate.blocked) - set(graph.blocked)
            or candidate.body_names.get(candidate.latest_solid_id) != graph.body_names.get(graph.latest_solid_id)):
        raise ValueError('Break Link would invalidate a dependent operation.')
    _check_geometry(candidate.results[identity], graph.results[identity])
    before, after = graph.latest_solid, candidate.latest_solid
    if before is not None and (after is None or len(before.solids()) != len(after.solids())
                               or any(not math.isclose(a.volume, b.volume, rel_tol=1.e-8, abs_tol=1.e-9)
                                      or (a.center() - b.center()).length > 1.e-7
                                      for a, b in zip(before.solids(), after.solids(), strict=True))):
        raise ValueError('Break Link would change the existing solid geometry.')
    return candidate
