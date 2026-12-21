"""A native Timeline pose for independent components with meshes but no solids."""
from collections import Counter
from dataclasses import dataclass, replace
from types import SimpleNamespace

import build123d as cad
import numpy as np

from UI.model.component_graph import (
    MESH_COMPONENT_POSE, component_occurrence_projection, descendant_components, valid_component_identity,
)
from UI.model.component_pin import require_not_pinned
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.mesh_attachment import MeshPlacementFrame
from UI.model.remove_objects import stops_solid_history


MESH_COMPONENT_POSE_ARCHIVE = 318
_SCOPE_ERROR = 'Choose an independent root mesh component without child components or solid bodies.'
_STALE_ERROR = 'The prior mesh component position changed. Review the move again.'


class UnresolvedMeshPose(ValueError):
    """The payload was valid but its current Timeline witness no longer is."""


@dataclass(frozen=True)
class MeshOccurrencePose:
    component: str
    occurrence: str
    before: MeshPlacementFrame
    frame: MeshPlacementFrame

    @property
    def location(self):
        return location_from_frame(self.frame)


def location_from_frame(frame):
    from OCP.gp import gp_Trsf
    kernel = gp_Trsf()
    kernel.SetValues(*frame.values)
    return cad.Location(kernel)


@dataclass(frozen=True)
class MeshMotionBounds:
    lower: tuple[float, float, float]
    upper: tuple[float, float, float]

    @property
    def center(self):
        return tuple(lo + .5 * (hi - lo) for lo, hi in zip(self.lower, self.upper, strict=True))

    @property
    def size(self):
        return tuple(hi - lo for lo, hi in zip(self.lower, self.upper, strict=True))


def mesh_motion_bounds(assets, occurrence, frame):
    """Use only referenced mesh vertices at the pre-edit component frame."""
    if not isinstance(frame, MeshPlacementFrame) or not valid_component_identity(occurrence):
        raise ValueError(_SCOPE_ERROR)
    low, high = np.full(3, np.inf), np.full(3, -np.inf)
    found = False
    for asset in assets:
        attachment = asset.attachment
        if attachment is None or attachment.occurrence != occurrence:
            continue
        found = True
        geometry = asset.geometry
        for start in range(0, geometry.triangle_count, 8192):
            used = np.unique(geometry.faces[start:start + 8192])
            points = attachment.authored_frame.points_to(geometry.points[used], frame)
            np.minimum(low, points.min(axis=0), out=low)
            np.maximum(high, points.max(axis=0), out=high)
    if not found or not (np.isfinite(low).all() and np.isfinite(high).all()):
        raise ValueError('The selected component has no attached mesh bodies.')
    return MeshMotionBounds(tuple(map(float, low)), tuple(map(float, high)))


def mesh_translation_vector(frame, vector, *, to_world):
    """Rotate a vector without translating the component or its origin."""
    if not isinstance(frame, MeshPlacementFrame) or type(to_world) is not bool:
        raise ValueError('Choose a valid mesh component coordinate system.')
    if (not isinstance(vector, (list, tuple)) or len(vector) != 3
            or any(type(value) not in (int, float) or not np.isfinite(value) for value in vector)):
        raise ValueError('Enter three finite mesh component offsets.')
    basis = frame.axes.T if to_world else frame.axes
    return tuple(map(float, np.asarray(vector) @ basis))


def _feature_id(value):
    return isinstance(value, str) and 1 <= len(value) <= 128 and value.isprintable()


def motion_dependencies(args):
    return {value for key in ('component', 'prior') if _feature_id(value := args.get(key))}


def _arguments(feature):
    args = feature.parameters
    if (feature.input_id is not None
            or set(args) != {'component', 'occurrence', 'prior', 'reference', 'motion'}
            or not _feature_id(args['component'])
            or not valid_component_identity(args['occurrence'])
            or (args['prior'] is not None and not _feature_id(args['prior']))
            or not isinstance(args['reference'], list)):
        raise ValueError('Invalid native mesh component pose.')
    motion = RootRigidMotion.from_data(args['motion'])
    if motion.is_stationary():
        raise ValueError('Enter at least one effective translation or rotation.')
    return args['component'], args['occurrence'], args['prior'], MeshPlacementFrame(args['reference']), motion


def mesh_only_occurrence(features, results, body_names, occurrence):
    """Only live unique roots with no active owned native BRep are editable here."""
    if not valid_component_identity(occurrence):
        raise ValueError(_SCOPE_ERROR)
    records, _, owners = component_occurrence_projection(SimpleNamespace(features=features, results=results))
    matches = [(identity, record) for identity, record in records.items() if record.occurrence.identity == occurrence]
    if len(matches) != 1:
        raise ValueError(_SCOPE_ERROR)
    identity, record = matches[0]
    creation = next((step for step in features if step.id == identity), None)
    if (creation is None or creation.kind != 'component_create' or record.occurrence.owner_definition_id is not None
            or sum(entry.definition.identity == record.definition.identity for entry in records.values()) != 1
            or descendant_components(records, record.definition.identity)):
        raise ValueError(_SCOPE_ERROR)
    require_not_pinned(features, results, (occurrence,))

    source = _solid_id(features, results, len(features))
    if source is not None:
        part, names = results[source], tuple(body_names.get(source, ()))
        if len(part.solids()) != len(names) or not all(names) or any(
                owner == occurrence and body in names for body, owner in owners.items()):
            raise ValueError(_SCOPE_ERROR)
        counts = Counter(names)
        if any(count != 1 for count in counts.values()):
            raise ValueError(_SCOPE_ERROR)
    return identity, record


def _solid_id(features, results, end):
    for step in reversed(features[:end]):
        if step.id not in results:
            continue
        result = results[step.id]
        if callable(getattr(result, 'solids', None)) and result.solids():
            return step.id
        if stops_solid_history(step):
            break
    return None


def _prior(features, occurrence):
    return next((step.id for step in reversed(features)
                 if step.kind == MESH_COMPONENT_POSE and not step.suppressed
                 and step.parameters.get('occurrence') == occurrence), None)


def _absolute_frame(features, results, body_names, occurrence):
    from UI.model.component_origin_frame import ComponentOriginFrames

    graph = SimpleNamespace(features=features, results=results, body_names=body_names,
                            solid_id_at=lambda end: _solid_id(features, results, end))
    native = ComponentOriginFrames(graph).frame(occurrence)
    if native is None:
        raise ValueError(_STALE_ERROR)
    return MeshPlacementFrame.from_location(native)


def evaluate_mesh_occurrence_pose(feature, prefix, results, body_names):
    component, occurrence, prior, reference, motion = _arguments(feature)
    try:
        identity, _ = mesh_only_occurrence(prefix, results, body_names, occurrence)
        if identity != component or prior != _prior(prefix, occurrence):
            raise ValueError(_STALE_ERROR)
        before = _absolute_frame(prefix, results, body_names, occurrence)
        if not before.equivalent(reference):
            raise ValueError(_STALE_ERROR)
        delta = MeshPlacementFrame.from_location(motion.location())
        after = before.transformed_by(delta)
    except ValueError as exc:
        raise UnresolvedMeshPose(str(exc)) from exc
    return MeshOccurrencePose(component, occurrence, before, after)


def _owned_meshes(meshes, occurrence):
    owned = tuple(mesh for mesh in meshes if mesh.attachment is not None and mesh.attachment.occurrence == occurrence)
    if not owned:
        raise ValueError('The selected component has no attached mesh bodies.')
    return owned


def _validate_candidate(graph, candidate, step, owned):
    from UI.model.mesh_component_document import MeshComponentFrames, placed_mesh_display, mesh_presentation

    evaluated = candidate.results.get(step.id)
    if not isinstance(evaluated, MeshOccurrencePose) or candidate.latest_solid is not graph.latest_solid:
        raise ValueError(candidate.blocked.get(step.id, _STALE_ERROR))
    previous_frames = MeshComponentFrames(graph)
    for mesh in owned:
        if (issue := mesh_presentation(mesh, previous_frames).issue) is not None:
            raise ValueError(issue)
        output = placed_mesh_display(mesh, evaluated.frame, visible=mesh.visible)
        if output.issue is not None:
            raise ValueError(output.issue)
    return candidate


def append_mesh_occurrence_pose(graph, occurrence, motion, meshes):
    """Validate visible and hidden owned assets before a one-node transaction."""
    from UI.model.feature_graph import Feature

    if graph is None or not isinstance(motion, RootRigidMotion) or motion.is_stationary():
        raise ValueError('Enter at least one effective translation or rotation.')
    component, _ = mesh_only_occurrence(graph.features, graph.results, graph.body_names, occurrence)
    owned = _owned_meshes(meshes, occurrence)
    before = _absolute_frame(graph.features, graph.results, graph.body_names, occurrence)
    args = {'component': component, 'occurrence': occurrence, 'reference': list(before.values),
            'prior': _prior(graph.features, occurrence), 'motion': motion.to_data()}
    step = Feature.create('Position Mesh Component', MESH_COMPONENT_POSE, args)
    return _validate_candidate(graph, graph.inserting(len(graph.features), [step]), step, owned)


def mesh_pose_is_editable(graph, feature):
    return (graph is not None and feature is not None and feature.kind == MESH_COMPONENT_POSE
            and bool(graph.features) and graph.features[-1] == feature
            and isinstance(graph.results.get(feature.id), MeshOccurrencePose))


def mesh_pose_edit_context(graph, feature):
    if not mesh_pose_is_editable(graph, feature):
        raise ValueError('Only the last captured mesh component position can be edited.')
    _, occurrence, _, _, motion = _arguments(feature)
    installed = graph.results[feature.id]
    return occurrence, motion, installed.before


def replace_mesh_occurrence_pose(graph, feature, motion, meshes):
    occurrence, installed_motion, _ = mesh_pose_edit_context(graph, feature)
    if not isinstance(motion, RootRigidMotion) or motion.is_stationary():
        raise ValueError('Enter at least one effective translation or rotation.')
    owned = _owned_meshes(meshes, occurrence)
    if isinstance(motion, RootRigidMotion) and motion == installed_motion:
        return graph
    patched = replace(feature, parameters={**feature.parameters, 'motion': motion.to_data()})
    return _validate_candidate(graph, graph.replacing(patched), patched, owned)
