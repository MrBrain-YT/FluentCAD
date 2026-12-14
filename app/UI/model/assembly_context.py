"""A local, offline datum driven by an explicitly reviewed assembly context."""

from dataclasses import dataclass, replace
from math import isclose
from pathlib import Path
from typing import TYPE_CHECKING

import build123d as cad

if TYPE_CHECKING:
    from UI.model.external_component import ExternalRevision
    from UI.model.feature_graph import Feature, FeatureGraph

CONTEXT_POINT_METHOD = 'assembly_context_point'
_FIELDS = frozenset({
    'method', 'occurrence', 'definition', 'source', 'basename', 'anchor',
    'assembly_point', 'offset', 'angles', 'local_point',
})


def _source_local(point, offset, angles):
    target = cad.Vertex(*point)
    return tuple(target.moved((cad.Pos(*offset) * cad.Rotation(*angles)).inverse()).center())


def replay_context_point(feature):
    """Validate the typed cache and return a native vector; never consult a file."""
    from UI.model.component_graph import valid_component_identity
    from UI.model.external_component import _SHA, _finite_vector, _is_name

    args = feature.parameters
    if (feature.input_id is not None or set(args) != _FIELDS
            or args['method'] != CONTEXT_POINT_METHOD
            or not _is_name(args['basename'])
            or not isinstance(args['source'], str) or _SHA.fullmatch(args['source']) is None
            or not valid_component_identity(args['definition'])
            or not valid_component_identity(args['occurrence'])
            or args['occurrence'] == args['definition']
            or not isinstance(args['anchor'], str) or not 1 <= len(args['anchor']) <= 128
            or not args['anchor'].isprintable()
            or not _finite_vector(args['assembly_point'], 1.e6)
            or not _finite_vector(args['offset'], 1.e6)
            or not _finite_vector(args['angles'], 360.)
            or not _finite_vector(args['local_point'], 4.e6)):
        raise ValueError('Invalid saved assembly context point.')
    expected = _source_local(args['assembly_point'], args['offset'], args['angles'])
    if not all(isclose(a, b, rel_tol=0., abs_tol=1.e-8)
               for a, b in zip(expected, args['local_point'], strict=True)):
        raise ValueError('The saved assembly context point does not match its occurrence frame.')
    return cad.Vector(args['local_point'])


def eligible_assembly_points(graph, key):
    """Only literal points, or native vertices on a previous standalone literal primitive."""
    from UI.model.external_component import _finite_vector
    from UI.model.external_edit_in_place import DIMENSIONS, _valid_dimension

    proven_primitives = set()
    points = {}
    for step in graph.features:
        if step.id == key:
            return points
        if step.suppressed or step.input_id is not None or step.id not in graph.results:
            continue
        args = step.parameters
        if step.kind == 'primitive' and set(args) <= {'type', 'dimensions', 'position', 'operation'}:
            values = args.get('dimensions')
            kind = args.get('type')
            if (isinstance(kind, str) and kind in DIMENSIONS and isinstance(values, list)
                    and len(values) == len(DIMENSIONS[kind]) and all(map(_valid_dimension, values))
                    and _finite_vector(args.get('position', [0, 0, 0]), 1.e6)
                    and args.get('operation', 'new_body') == 'new_body'):
                proven_primitives.add(step.id)
            continue
        if step.kind != 'datum_point' or args.get('method') != 'point' or set(args) != {'method', 'references'}:
            continue
        refs = args['references']
        if not isinstance(refs, list) or len(refs) != 1 or not isinstance(ref := refs[0], dict):
            continue
        if ref.get('kind') == 'coordinates':
            if set(ref) != {'kind', 'point'} or not _finite_vector(ref['point'], 1.e6):
                continue
        elif ref.get('kind') != 'vertex' or not isinstance(ref.get('feature_id'), str) or ref['feature_id'] not in proven_primitives:
            continue
        point = graph.results[step.id]
        if isinstance(point, cad.Vector) and _finite_vector(list(point), 1.e6):
            points[step.id] = (step.name, tuple(point))
    return {}


@dataclass(frozen=True)
class ContextSession:
    path: Path
    stamp: tuple
    source_data: bytes
    parent: 'FeatureGraph'
    key: str
    source: 'FeatureGraph'
    units: str
    saved: 'Feature'
    existing: 'Feature | None' = None

    def stage(self, anchor):
        from UI.model.external_component import prepare_external_update, revision_from_graph
        from UI.model.external_edit_in_place import repack_editable_snapshot
        from UI.model.feature_graph import Feature

        points = eligible_assembly_points(self.parent, self.key)
        if anchor not in points or self.existing is not None and anchor != self.existing.parameters['anchor']:
            raise ValueError('The original assembly reference point is missing or unsupported.')
        _, point = points[anchor]
        args = self.saved.parameters
        local = _source_local(point, args['offset'], args['angles'])
        payload = {name: args[name] for name in ('occurrence', 'definition', 'source', 'basename', 'offset', 'angles')}
        payload.update(method=CONTEXT_POINT_METHOD, anchor=anchor, assembly_point=list(point), local_point=list(local))
        if self.existing is None:
            step = Feature.create('Assembly Context Point', 'datum_point', payload)
            updated = self.source.inserting(len(self.source.features), [step])
        else:
            if payload == self.existing.parameters:
                return None
            step = replace(self.existing, parameters=payload)
            updated = self.source.replacing(step)
        ids = self.source.body_names[self.source.latest_solid_id]
        count = len(ids)
        if (step.id not in updated.results or set(updated.blocked) - set(self.source.blocked)
                or updated.latest_solid_id != self.source.latest_solid_id
                or updated.body_names[updated.latest_solid_id] != ids
                or any(updated.body_material(i) != self.source.body_material(i) for i in range(count))):
            raise ValueError('The updated context would break source geometry or change a source body identity.')
        data = repack_editable_snapshot(self.source_data, self.source, updated, version=69)
        revision = revision_from_graph(self.path.name, data, updated)
        candidate = prepare_external_update(self.parent, self.key, revision)
        before = self.parent.latest_solid.solids()
        after = candidate.latest_solid.solids()
        if (candidate.body_names[self.key] != self.parent.body_names[self.key] or len(before) != len(after)
                or not all(a.is_same(b) for a, b in zip(before[:-count], after[:-count], strict=True))):
            raise ValueError('The context update could not preserve the other assembly bodies.')
        return ContextCandidate(revision, data, candidate, step.id, local)


@dataclass(frozen=True)
class ContextCandidate:
    revision: 'ExternalRevision'
    data: bytes
    graph: 'FeatureGraph'
    point_id: str
    local_point: tuple


def begin_context(parent, key, selected, assembly_path=None, *, refresh=False):
    from UI.model.external_component import _active_external
    from UI.model.external_edit_in_place import read_pinned_source

    saved = _active_external(parent, key)
    path, stamp, _, graph, units, data = read_pinned_source(parent, key, selected, assembly_path)
    existing = [item for item in graph.features if item.kind == 'datum_point'
                and item.parameters.get('method') == CONTEXT_POINT_METHOD]
    if existing:
        if (len(existing) != 1 or any(existing[0].parameters.get(field) != saved.parameters[field]
                                     for field in ('definition', 'occurrence', 'source', 'basename'))):
            raise ValueError('This source has a context for a different assembly occurrence.')
        if not refresh:
            raise ValueError('This source already has a context point. Use Refresh Assembly Context.')
        if existing[0].id not in graph.results:
            raise ValueError('Unsuppress the assembly context point in the source before refreshing it.')
    elif refresh:
        raise ValueError('This source does not contain an assembly context point.')
    return ContextSession(path, stamp, data, parent, key, graph, units, saved, existing[0] if existing else None)
