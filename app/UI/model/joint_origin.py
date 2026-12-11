"""Exact vertex attachment and reusable root-aligned joint coordinate frame."""

from copy import deepcopy
from dataclasses import dataclass
from types import SimpleNamespace

import build123d as cad

from UI.model.component_graph import component_projection
from UI.model.geometry_references import make_reference, resolve_reference


JOINT_ORIGIN = 'joint_origin'
JOINT_PLANE_METHOD = 'joint_origin_plane'
_INPUT_PARENT = {'primitive', 'frozen_body', 'move', 'component_translate'}
_PROFILE_PARENT = {'extrude', 'revolve', 'sweep', 'loft'}


@dataclass(frozen=True)
class JointOrigin:
    source_id: str
    reference: dict
    occurrence: str | None
    frame: cad.Plane


def owner_occurrence(features, results, body_id):
    records, owners = component_projection(SimpleNamespace(features=features, results=results))
    owner = owners.get(body_id)
    if owner is None:
        return None
    matches = [entry.occurrence.identity for entry in records.values() if entry.definition.identity == owner]
    if len(matches) != 1:
        raise ValueError('The body’s component occurrence is unavailable or ambiguous.')
    return matches[0]


def _active_ancestry(features, source_id, target_id):
    """Never reattach to a different/unaudited aggregate branch with similar geometry."""
    entries = {feature.id: feature for feature in features}
    seen = set()
    while target_id is not None and target_id not in seen:
        if target_id == source_id:
            return True
        seen.add(target_id)
        feature = entries.get(target_id)
        if feature is None:
            break
        if feature.kind in _INPUT_PARENT:
            target_id = feature.input_id
        elif feature.kind in _PROFILE_PARENT:
            target_id = feature.parameters.get('base_id')
        else:
            break
    return False


def _resolve_frame(reference, occurrence, source_id, shape, names, features, results):
    if not isinstance(reference, dict) or (reference.get('kind'), reference.get('version'),
                                           reference.get('body_frame')) != ('vertex', 3, True):
        raise ValueError('Joint Origin needs a unique body-local vertex reference.')
    if shape is None or not names:
        raise ValueError('The joint origin body is unavailable.')
    if reference.get('body_id') not in names or owner_occurrence(features, results, reference['body_id']) != occurrence:
        raise ValueError('The joint origin no longer belongs to its original occurrence.')
    local = reference.get('local')
    if not isinstance(local, dict):
        raise ValueError('Invalid Joint Origin vertex reference.')
    rebound = {**reference, 'feature_id': source_id, 'track_survivors': False,
               'local': {**local, 'feature_id': source_id}}
    vertex = resolve_reference(rebound, shape, source_id, tolerance=1.e-7, body_names=names)
    return cad.Plane(shape.vertices()[vertex].center(), x_dir=(1, 0, 0), z_dir=(0, 0, 1))


def prepare_joint_origin(graph, vertex_index):
    source = graph.latest_solid_id
    if source is None:
        raise ValueError('Select a vertex on a parametric solid.')
    reference = make_reference(source, graph.latest_solid, 'vertex', vertex_index,
                               graph.body_names.get(source), body_frame=True)
    if reference.get('version') != 3:
        raise ValueError('Choose a vertex with a unique stable body identity.')
    occurrence = owner_occurrence(graph.features, graph.results, reference['body_id'])
    return source, {'reference': reference, 'occurrence': occurrence, 'orientation': 'root_xyz'}


def build_joint_origin(feature, prefix, results, body_names):
    args = feature.parameters
    occurrence = args.get('occurrence')
    if (set(args) != {'reference', 'occurrence', 'orientation'} or args['orientation'] != 'root_xyz'
            or occurrence is not None and (not isinstance(occurrence, str) or len(occurrence) != 32)):
        raise ValueError('Invalid Simple Joint Origin.')
    source_id = feature.input_id
    reference = args['reference']
    if not isinstance(reference, dict) or reference.get('feature_id') != source_id:
        raise ValueError('The Joint Origin vertex source changed.')
    frame = _resolve_frame(reference, occurrence, source_id, results.get(source_id),
                           body_names.get(source_id, ()), prefix, results)
    return JointOrigin(source_id, deepcopy(reference), occurrence, frame)


def resolve_origin_frame(origin, target_id, prefix, results, body_names):
    """Reusable exact model frame on an audited descendant, or a clear blocker."""
    if not isinstance(origin, JointOrigin) or not _active_ancestry(prefix, origin.source_id, target_id):
        raise ValueError('Joint Origin is not attached to this solid aggregate.')
    return _resolve_frame(origin.reference, origin.occurrence, target_id, results.get(target_id),
                          body_names.get(target_id, ()), prefix, results)


def live_joint_frame(graph, feature_id):
    if graph is None:
        return None
    origin = graph.results.get(feature_id)
    if not isinstance(origin, JointOrigin):
        return None
    try:
        return resolve_origin_frame(origin, graph.latest_solid_id, graph.features, graph.results, graph.body_names)
    except ValueError:
        return None
