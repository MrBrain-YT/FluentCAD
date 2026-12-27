"""Explicit, no-retarget upgrade of one legacy two-cylinder intersection."""
from copy import deepcopy
from dataclasses import dataclass, replace
import math

import build123d as cad

from UI.model.feature_graph import FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    FACE_PAIR_GROUP, rebuild_surface_projection, resolve_projection_face, validate_surface_projection,
)
from UI.model.sketch_links import restore_sketch_geometry
from UI.model.tracked_generic_cylinder_rails import (
    TOPOLOGY, TRACKED_GENERIC_CYLINDER_RAILS, tracked_generic_rail_geometry,
)


_TOLERANCE = 2.e-6
_UNPROVED = 'The current linked rails do not match the saved names and directed endpoints.'
_UNSUPPORTED_CONSUMERS = 'This intersection has dependents other than directly linked straight pipes.'


@dataclass(frozen=True)
class LegacyRailBranch:
    name: str
    role: str
    start: tuple
    end: tuple


@dataclass(frozen=True)
class LegacyRailUpgrade:
    graph: FeatureGraph
    sketch_id: str
    identifier: str
    baseline: dict
    branches: tuple[LegacyRailBranch, ...]
    pipe_names: tuple[str, ...]
    candidate: FeatureGraph

    def apply(self, graph):
        if graph is not self.graph or graph.to_data() != self.baseline:
            raise ValueError('The sketch changed. Review the current cylinder branches again.')
        # Use a new validated candidate rather than trusting a mutable graph
        # retained by a preview consumer between review and confirmation.
        current = review_legacy_cylinder_rails(graph, self.sketch_id, self.identifier)
        if current.branches != self.branches or current.pipe_names != self.pipe_names:
            raise ValueError('The sketch changed. Review the current cylinder branches again.')
        return current.candidate


def is_legacy_cylinder_rail_candidate(link):
    """Cheap conservative menu filter; the full geometry proof is done on review."""
    if (link.get('operation') != 'project_surface' or link.get('kind') != 'face'
            or link.get('direction_mode') != FACE_PAIR_GROUP or link.get('section_topology') != TOPOLOGY):
        return False
    for key in ('source_face', 'target_face'):
        ref = link.get(key)
        local = ref.get('local') if isinstance(ref, dict) else None
        if not isinstance(local, dict) or local.get('geometry') != 'CYLINDER':
            return False
    return True


def legacy_cylinder_rail_candidates(graph, sketch_id):
    step = graph.feature_step(sketch_id) if graph is not None else None
    if step is None or step.kind != 'planar_sketch' or sketch_id not in graph.results:
        return ()
    issues = graph.link_issues.get(sketch_id, {})
    return tuple(link['id'] for link in step.parameters.get('links', ())
                 if link['id'] not in issues and is_legacy_cylinder_rail_candidate(link))


def _named_edges(graph, sketch_id, identifier):
    return tuple((name, edge) for name, edge in graph.results[sketch_id].linked_edges
                 if name.startswith(f'{identifier}:section:'))


def _same_directed_edges(first, second):
    if len(first) != 2 or len(second) != 2:
        return False
    for (name, a), (other, b) in zip(first, second, strict=True):
        if (name != other or a.geom_type != cad.GeomType.LINE or b.geom_type != cad.GeomType.LINE
                or a.is_closed or b.is_closed or not a.is_valid or not b.is_valid):
            return False
        for t in (0., 1.):
            if (a.position_at(t) - b.position_at(t)).length > _TOLERANCE:
                return False
    return True


def _direct_pipes(graph, sketch_id, names):
    pipes = []
    derived_names = {f'derived:{name}' for name in names}
    for feature in graph.features:
        if sketch_id not in feature_dependencies(feature):
            continue
        path = feature.parameters.get('path') or ()
        if (feature.kind != 'pipe' or feature.input_id != sketch_id or len(path) != 1
                or not isinstance(path[0], (tuple, list)) or len(path[0]) != 2
                or path[0][0] != sketch_id or path[0][1] not in derived_names
                or feature.id not in graph.results or feature.id in graph.blocked):
            raise ValueError(_UNSUPPORTED_CONSUMERS)
        pipes.append(feature)
    inherited = {feature.id for feature in pipes}
    if inherited and any(feature_dependencies(feature) & inherited for feature in graph.features):
        raise ValueError(_UNSUPPORTED_CONSUMERS)
    return tuple(pipes)


def _same_pipe(before, after, identifier):
    old_names, new_names = before.body_names.get(identifier), after.body_names.get(identifier)
    old, new = before.results.get(identifier), after.results.get(identifier)
    if old is None or new is None or old_names != new_names:
        return False
    old_bodies, new_bodies = old.solids(), new.solids()
    if not old_bodies or len(old_bodies) != len(new_bodies):
        return False
    for a, b in zip(old_bodies, new_bodies, strict=True):
        if (not a.is_valid or not b.is_valid
                or not math.isclose(a.volume, b.volume, abs_tol=_TOLERANCE, rel_tol=1.e-9)
                or (a.center() - b.center()).length > _TOLERANCE
                or any((getattr(a.bounding_box(), corner) - getattr(b.bounding_box(), corner)).length > _TOLERANCE
                       for corner in ('min', 'max'))):
            return False
    return True


def review_legacy_cylinder_rails(graph, sketch_id, identifier):
    """Lock the currently saved sides; never infer or restore a historical side."""
    if identifier not in legacy_cylinder_rail_candidates(graph, sketch_id):
        raise ValueError('Choose a resolved legacy intersection with two cylindrical rails.')
    step = graph.feature_step(sketch_id)
    params = deepcopy(step.parameters)
    index, = [i for i, link in enumerate(params['links']) if link['id'] == identifier]
    original = params['links'][index]
    validate_surface_projection(original)
    source_ref, target_ref = original['source_face'], original['target_face']
    source, target = source_ref['feature_id'], target_ref['feature_id']
    source_names, target_names = graph.body_names.get(source), graph.body_names.get(target)
    source_shape, target_shape = graph.results.get(source), graph.results.get(target)
    first, second = (resolve_projection_face(ref, shape, names) for ref, shape, names in (
        (source_ref, source_shape, source_names), (target_ref, target_shape, target_names)))
    if first.geom_type != cad.GeomType.CYLINDER or second.geom_type != cad.GeomType.CYLINDER:
        raise ValueError('Choose a resolved legacy intersection with two cylindrical rails.')
    current = rebuild_surface_projection(original, source_shape, target_shape, target_names, source_names=source_names)
    saved = restore_sketch_geometry(original.get('fallback'), graph.results[sketch_id].plane, identifier)
    if (not saved.spatial or saved.points or saved.endpoint_anchors
            or not _same_directed_edges(current.edges, saved.edges)
            or not _same_directed_edges(current.edges, _named_edges(graph, sketch_id, identifier))):
        raise ValueError(_UNPROVED)
    pipes = _direct_pipes(graph, sketch_id, (name for name, _ in current.edges))
    roles, _ = tracked_generic_rail_geometry(current, first, second)
    replacement = {**original, 'direction_mode': TRACKED_GENERIC_CYLINDER_RAILS, 'section_roles': roles}
    validate_surface_projection(replacement)
    params['links'][index] = replacement
    candidate = graph.replacing(replace(step, parameters=params))
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())
            or not _same_directed_edges(current.edges, _named_edges(candidate, sketch_id, identifier))):
        raise ValueError(_UNPROVED)
    if any(not _same_pipe(graph, candidate, pipe.id) for pipe in pipes):
        raise ValueError('Keeping the current rail identities would change a dependent pipe.')
    branches = tuple(LegacyRailBranch(name, role, tuple(edge.position_at(0.)), tuple(edge.position_at(1.)))
                     for (name, edge), role in zip(current.edges, roles, strict=True))
    return LegacyRailUpgrade(graph, sketch_id, identifier, graph.to_data(), branches,
                             tuple(pipe.name for pipe in pipes), candidate)
