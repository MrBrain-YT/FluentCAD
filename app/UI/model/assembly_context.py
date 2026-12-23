"""Local, offline datums driven by explicitly reviewed assembly references."""

from dataclasses import dataclass, replace
from math import isclose
from pathlib import Path
from typing import TYPE_CHECKING

import build123d as cad

if TYPE_CHECKING:
    from UI.model.external_component import ExternalRevision
    from UI.model.feature_graph import Feature, FeatureGraph

CONTEXT_POINT_METHOD = 'assembly_context_point'
CONTEXT_PLANE_METHOD = 'assembly_context_plane'
CONTEXT_PLANE_ARCHIVE = 206
CONTEXT_AXIS_METHOD = 'assembly_context_axis'
CONTEXT_AXIS_ARCHIVE = 207
MAX_CONTEXT_POINTS = 8
MULTI_CONTEXT_ARCHIVE = 184
_COMMON = frozenset({'method', 'occurrence', 'definition', 'source', 'basename', 'anchor', 'offset', 'angles'})
_FIELDS = _COMMON | {'assembly_point', 'local_point'}
_PLANE_FIELDS = _COMMON | {'assembly_plane', 'local_plane'}
_AXIS_FIELDS = _COMMON | {'assembly_axis', 'local_axis'}


def _source_local(point, offset, angles):
    target = cad.Vertex(*point)
    return tuple(target.moved((cad.Pos(*offset) * cad.Rotation(*angles)).inverse()).center())


def _valid_context_header(feature, fields, method):
    from UI.model.component_graph import valid_component_identity
    from UI.model.external_component import _SHA, _finite_vector, _is_name

    args = feature.parameters
    return (feature.input_id is None and set(args) == fields and args['method'] == method
            and _is_name(args['basename'])
            and isinstance(args['source'], str) and _SHA.fullmatch(args['source']) is not None
            and valid_component_identity(args['definition']) and valid_component_identity(args['occurrence'])
            and args['occurrence'] != args['definition']
            and isinstance(args['anchor'], str) and 1 <= len(args['anchor']) <= 128 and args['anchor'].isprintable()
            and _finite_vector(args['offset'], 1.e6) and _finite_vector(args['angles'], 360.))


def replay_context_point(feature):
    """Validate the typed cache and return a native vector; never consult a file."""
    from UI.model.external_component import _finite_vector

    args = feature.parameters
    if (not _valid_context_header(feature, _FIELDS, CONTEXT_POINT_METHOD)
            or not _finite_vector(args['assembly_point'], 1.e6)
            or not _finite_vector(args['local_point'], 4.e6)):
        raise ValueError('Invalid saved assembly context point.')
    expected = _source_local(args['assembly_point'], args['offset'], args['angles'])
    if not all(isclose(a, b, rel_tol=0., abs_tol=1.e-8)
               for a, b in zip(expected, args['local_point'], strict=True)):
        raise ValueError('The saved assembly context point does not match its occurrence frame.')
    return cad.Vector(args['local_point'])


def _plane_data(plane):
    return [list(plane.origin), list(plane.x_dir), list(plane.z_dir)]


def _valid_plane_data(frame, limit):
    from UI.model.external_component import _finite_vector

    if (not isinstance(frame, list) or len(frame) != 3 or not _finite_vector(frame[0], limit)
            or any(not _finite_vector(axis, 1.00000001) for axis in frame[1:])):
        return False
    x, z = (cad.Vector(values) for values in frame[1:])
    return abs(x.length - 1.) <= 1.e-9 and abs(z.length - 1.) <= 1.e-9 and abs(x.dot(z)) <= 1.e-9


def _local_frame_data(frame, offset, angles):
    inverse = cad.Rotation(*angles).inverse()
    return [list(_source_local(frame[0], offset, angles)),
            *(list(cad.Vertex(*direction).moved(inverse).center()) for direction in frame[1:])]


def replay_context_plane(feature):
    args = feature.parameters
    if (not _valid_context_header(feature, _PLANE_FIELDS, CONTEXT_PLANE_METHOD)
            or not _valid_plane_data(args['assembly_plane'], 1.e6)
            or not _valid_plane_data(args['local_plane'], 4.e6)):
        raise ValueError('Invalid saved assembly context plane.')
    expected = _local_frame_data(args['assembly_plane'], args['offset'], args['angles'])
    if not all(isclose(a, b, rel_tol=0., abs_tol=1.e-8)
               for saved, evaluated in zip(args['local_plane'], expected, strict=True)
               for a, b in zip(saved, evaluated, strict=True)):
        raise ValueError('The saved assembly context plane does not match its occurrence frame.')
    origin, x, z = args['local_plane']
    return cad.Plane(origin, x_dir=x, z_dir=z)


def _valid_axis_data(frame, limit):
    from UI.model.external_component import _finite_vector

    return (isinstance(frame, list) and len(frame) == 2 and _finite_vector(frame[0], limit)
            and _finite_vector(frame[1], 1.00000001) and abs(cad.Vector(frame[1]).length - 1.) <= 1.e-9)


def replay_context_axis(feature):
    args = feature.parameters
    if (not _valid_context_header(feature, _AXIS_FIELDS, CONTEXT_AXIS_METHOD)
            or not _valid_axis_data(args['assembly_axis'], 1.e6) or not _valid_axis_data(args['local_axis'], 4.e6)):
        raise ValueError('Invalid saved assembly context axis.')
    expected = _local_frame_data(args['assembly_axis'], args['offset'], args['angles'])
    if not all(isclose(a, b, rel_tol=0., abs_tol=1.e-8)
               for saved, evaluated in zip(args['local_axis'], expected, strict=True)
               for a, b in zip(saved, evaluated, strict=True)):
        raise ValueError('The saved assembly context axis does not match its occurrence frame.')
    return cad.Axis(*args['local_axis'])


def _literal_primitive(step):
    from UI.model.external_component import _finite_vector
    from UI.model.external_edit_in_place import DIMENSIONS, _valid_dimension

    args = step.parameters
    kind, values = args.get('type'), args.get('dimensions')
    return (step.kind == 'primitive' and step.input_id is None
            and set(args) <= {'type', 'dimensions', 'position', 'operation'}
            and isinstance(kind, str) and kind in DIMENSIONS and isinstance(values, list)
            and len(values) == len(DIMENSIONS[kind]) and all(map(_valid_dimension, values))
            and _finite_vector(args.get('position', [0, 0, 0]), 1.e6)
            and args.get('operation', 'new_body') == 'new_body')


def _literal_prism(graph, step):
    if step.kind != 'extrude':
        return False
    from UI.model.external_edit_in_place import reviewed_native_prism

    try:
        reviewed_native_prism(graph, step)
    except (ValueError, RuntimeError):
        return False
    return True


def eligible_assembly_points(graph, key):
    """Only literal points or exact vertices of a reviewed previous native solid."""
    from UI.model.external_component import _finite_vector

    proven_bodies = {}
    points = {}
    for step in graph.features:
        if step.id == key:
            return points
        if step.suppressed or step.id not in graph.results:
            continue
        args = step.parameters
        if _literal_primitive(step):
            proven_bodies[step.id] = 'primitive'
            continue
        if _literal_prism(graph, step):
            proven_bodies[step.id] = 'prism'
            continue
        if (step.kind != 'datum_point' or step.input_id is not None or args.get('method') != 'point'
                or set(args) != {'method', 'references'}):
            continue
        refs = args['references']
        if not isinstance(refs, list) or len(refs) != 1 or not isinstance(ref := refs[0], dict):
            continue
        if ref.get('kind') == 'coordinates':
            if set(ref) != {'kind', 'point'} or not _finite_vector(ref['point'], 1.e6):
                continue
        elif (ref.get('kind') != 'vertex' or not isinstance(ref.get('feature_id'), str)
              or ref['feature_id'] not in proven_bodies
              or proven_bodies[ref['feature_id']] == 'prism'
              and (ref.get('version') != 3 or ref.get('body_frame') is not True)):
            continue
        point = graph.results[step.id]
        if isinstance(point, cad.Vector) and _finite_vector(list(point), 1.e6):
            points[step.id] = (step.name, tuple(point))
    return {}


def eligible_assembly_frames(graph, key):
    """Literal planes/axes, or an exact planar face or straight edge of a reviewed solid."""
    from UI.model.external_component import _finite_vector

    bodies, frames = set(), {}
    for step in graph.features:
        if step.id == key:
            return frames
        if step.suppressed or step.id not in graph.results:
            continue
        if _literal_primitive(step) or _literal_prism(graph, step):
            bodies.add(step.id)
            continue
        args, geometry = step.parameters, graph.results[step.id]
        if step.kind == 'datum_plane' and isinstance(geometry, cad.Plane):
            face = args.get('face')
            if face is not None:
                if (set(args) - {'origin', 'normal', 'x_dir', 'display_extent', 'face'}
                        or not isinstance(face, dict) or face.get('kind') != 'face'
                        or face.get('version') != 3 or face.get('body_frame') is not True
                        or step.input_id not in bodies or face.get('feature_id') != step.input_id):
                    continue
            elif (step.input_id is not None or not {'origin', 'normal'} <= args.keys()
                  or set(args) - {'origin', 'normal', 'x_dir', 'display_extent'}):
                continue
            if (any(field in args and not _finite_vector(args[field], 1.e6) for field in ('origin', 'normal', 'x_dir'))
                    or not _valid_plane_data(_plane_data(geometry), 1.e6)):
                continue
        elif step.kind == 'datum_axis' and isinstance(geometry, cad.Axis):
            if step.input_id is not None or set(args) - {'method', 'references', 'display_extent'}:
                continue
            refs = args.get('references')
            if not isinstance(refs, list) or any(not isinstance(ref, dict) for ref in refs):
                continue
            if args.get('method') == 'two_points':
                if (len(refs) != 2 or any(set(ref) != {'kind', 'point'} or ref['kind'] != 'coordinates'
                                         or not _finite_vector(ref['point'], 1.e6) for ref in refs)):
                    continue
            elif args.get('method') == 'axis_from_geometry':
                if len(refs) != 1:
                    continue
                selected = refs[0]
                ref = selected.get('reference', selected)
                local = ref.get('local') if isinstance(ref, dict) else None
                if (selected.get('kind') != 'edge' or not isinstance(ref, dict)
                        or ref.get('kind') != 'edge' or ref.get('feature_id') not in bodies
                        or not isinstance(local, dict) or local.get('geometry') != 'LINE' or ref.get('version') != 3
                        or ref.get('body_frame') is not True):
                    continue
            else:
                continue
            if not _valid_axis_data([list(geometry.position), list(geometry.direction)], 1.e6):
                continue
        else:
            continue
        frames[step.id] = (step.name, geometry)
    return {}


def eligible_assembly_planes(graph, key):
    return {identity: (name, value) for identity, (name, value) in eligible_assembly_frames(graph, key).items()
            if isinstance(value, cad.Plane)}


def eligible_assembly_references(graph, key):
    return {**eligible_assembly_points(graph, key), **eligible_assembly_frames(graph, key)}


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
    existing_points: tuple = ()

    @property
    def existing(self):
        return self.existing_points[0] if self.existing_points else None

    def stage(self, anchor):
        return self.stage_many((anchor,))

    def stage_many(self, anchors):
        from UI.model.external_component import prepare_external_update, revision_from_graph
        from UI.model.external_edit_in_place import repack_editable_snapshot
        from UI.model.feature_graph import Feature

        if (not isinstance(anchors, (list, tuple)) or not 1 <= len(anchors) <= MAX_CONTEXT_POINTS
                or any(not isinstance(anchor, str) for anchor in anchors) or len(set(anchors)) != len(anchors)):
            raise ValueError('Choose between one and eight distinct assembly references.')
        points = eligible_assembly_references(self.parent, self.key)
        previous = {step.parameters['anchor']: step for step in self.existing_points}
        if any(anchor not in points for anchor in anchors) or previous and set(anchors) != previous.keys():
            raise ValueError('The original assembly reference is missing or unsupported.')
        if previous:
            anchors = tuple(previous)  # Keep the existing source Timeline order.
        args = self.saved.parameters
        changes, ordered_steps, local_geometry = [], [], []
        for anchor in anchors:
            name, geometry = points[anchor]
            payload = {key: args[key] for key in ('occurrence', 'definition', 'source', 'basename', 'offset', 'angles')}
            if isinstance(geometry, cad.Plane):
                kind, method = 'datum_plane', CONTEXT_PLANE_METHOD
                world = _plane_data(geometry)
                local = _local_frame_data(world, args['offset'], args['angles'])
                payload.update(assembly_plane=world, local_plane=local)
                label = 'Assembly Context Plane' if len(anchors) == 1 else f'Context Plane · {name}'[:128]
            elif isinstance(geometry, cad.Axis):
                kind, method = 'datum_axis', CONTEXT_AXIS_METHOD
                world = [list(geometry.position), list(geometry.direction)]
                local = _local_frame_data(world, args['offset'], args['angles'])
                payload.update(assembly_axis=world, local_axis=local)
                label = 'Assembly Context Axis' if len(anchors) == 1 else f'Context Axis · {name}'[:128]
            else:
                kind, method = 'datum_point', CONTEXT_POINT_METHOD
                local = _source_local(geometry, args['offset'], args['angles'])
                payload.update(assembly_point=list(geometry), local_point=list(local))
                label = 'Assembly Context Point' if len(anchors) == 1 else f'Context Point · {name}'[:128]
            payload.update(method=method, anchor=anchor)
            if anchor not in previous:
                step = Feature.create(label, kind, payload)
                changes.append(step)
            else:
                step = previous[anchor]
                if step.kind != kind:
                    raise ValueError('The original assembly reference changed its geometry type.')
                if payload != step.parameters:
                    step = replace(step, parameters=payload)
                    changes.append(step)
            ordered_steps.append(step)
            local_geometry.append(local)
        if not changes:
            return None
        updated = (self.source.replacing_many({step.id: step for step in changes}) if previous
                   else self.source.inserting(len(self.source.features), changes))
        ids = self.source.body_names[self.source.latest_solid_id]
        count = len(ids)
        if (any(step.id not in updated.results for step in ordered_steps)
                or set(updated.blocked) - set(self.source.blocked)
                or updated.latest_solid_id != self.source.latest_solid_id
                or updated.body_names[updated.latest_solid_id] != ids
                or any(updated.body_material(i) != self.source.body_material(i) for i in range(count))):
            raise ValueError('The updated context would break source geometry or change a source body identity.')
        has_plane = any(step.kind == 'datum_plane' for step in ordered_steps)
        has_axis = any(step.kind == 'datum_axis' for step in ordered_steps)
        version = (CONTEXT_AXIS_ARCHIVE if has_axis else CONTEXT_PLANE_ARCHIVE if has_plane
                   else MULTI_CONTEXT_ARCHIVE if len(ordered_steps) > 1 else 69)
        data = repack_editable_snapshot(self.source_data, self.source, updated, version=version)
        revision = revision_from_graph(self.path.name, data, updated)
        candidate = prepare_external_update(self.parent, self.key, revision)
        before = self.parent.latest_solid.solids()
        after = candidate.latest_solid.solids()
        if (candidate.body_names[self.key] != self.parent.body_names[self.key] or len(before) != len(after)
                or not all(a.is_same(b) for a, b in zip(before[:-count], after[:-count], strict=True))):
            raise ValueError('The context update could not preserve the other assembly bodies.')
        return ContextCandidate(revision, data, candidate, tuple(step.id for step in ordered_steps),
                                tuple(local_geometry), tuple(step.kind for step in ordered_steps))


@dataclass(frozen=True)
class ContextCandidate:
    revision: 'ExternalRevision'
    data: bytes
    graph: 'FeatureGraph'
    reference_ids: tuple
    local_geometry: tuple
    kinds: tuple

    @property
    def point_ids(self):
        return tuple(identity for identity, kind in zip(self.reference_ids, self.kinds, strict=True)
                     if kind == 'datum_point')

    @property
    def local_points(self):
        return tuple(value for value, kind in zip(self.local_geometry, self.kinds, strict=True) if kind == 'datum_point')

    @property
    def point_id(self):
        return self.point_ids[0]

    @property
    def local_point(self):
        return self.local_points[0]


def begin_context(parent, key, selected, assembly_path=None, *, refresh=False):
    from UI.model.external_component import _active_external
    from UI.model.external_edit_in_place import read_pinned_source

    saved = _active_external(parent, key)
    path, stamp, _, graph, units, data = read_pinned_source(parent, key, selected, assembly_path)
    methods = {'datum_point': CONTEXT_POINT_METHOD, 'datum_plane': CONTEXT_PLANE_METHOD, 'datum_axis': CONTEXT_AXIS_METHOD}
    existing = [item for item in graph.features if item.kind in methods
                and item.parameters.get('method') == methods[item.kind]]
    if existing:
        if (not 1 <= len(existing) <= MAX_CONTEXT_POINTS
                or len({step.parameters['anchor'] for step in existing}) != len(existing)
                or any(step.parameters.get(field) != saved.parameters[field]
                       for step in existing for field in ('definition', 'occurrence', 'source', 'basename'))):
            raise ValueError('This source has a context for a different assembly occurrence.')
        if not refresh:
            raise ValueError('This source already has a context. Use Refresh Assembly Context.')
        if any(step.id not in graph.results for step in existing):
            raise ValueError('Unsuppress the assembly context references in the source before refreshing them.')
    elif refresh:
        raise ValueError('This source does not contain an assembly context reference.')
    return ContextSession(path, stamp, data, parent, key, graph, units, saved, tuple(existing))
