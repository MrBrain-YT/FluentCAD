"""Authoritative and projected mesh geometry for native component ownership."""
from collections import Counter
from dataclasses import dataclass, replace
from types import SimpleNamespace

import numpy as np

from UI.model.component_graph import component_occurrence_projection, valid_component_identity
from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.document_mesh import MeshBody, TriangleGeometry, mesh_document
from UI.model.mesh_attachment import IDENTITY_MESH_FRAME, MeshAttachment, MeshPlacementFrame


_UNSUPPORTED = 'Choose an independent editable root component for the mesh.'
_UNAVAILABLE = 'The mesh owner or its rigid frame is no longer available.'


class MeshComponentFrames:
    """Resolve poses only from live native root occurrences and their exact graph."""
    def __init__(self, graph, *, end=None):
        if end is not None:
            if graph is None or type(end) is not int or not 0 <= end <= len(graph.features):
                raise ValueError('The mesh component history marker is outside the feature list.')
            # Results already exist in the installed graph; do not rebuild or
            # copy solids just to inspect an earlier occurrence placement.
            graph = SimpleNamespace(features=graph.features[:end], results=graph.results, body_names=graph.body_names,
                                    solid_id_at=graph.solid_id_at, feature_step=graph.feature_step)
        self.graph = graph
        self._native = ComponentOriginFrames(graph)
        records, _, _ = component_occurrence_projection(graph) if graph is not None else ({}, {}, {})
        instances = Counter(record.definition.identity for record in records.values())
        sources = {record.occurrence.identity: record for creation, record in records.items()
                   if graph.feature_step(creation).kind == 'component_create'
                   and record.occurrence.owner_definition_id is None}
        self.owners = {identity: record.definition.name for identity, record in sources.items()}
        self.eligible = {identity: record.definition.name for identity, record in sources.items()
                         if instances[record.definition.identity] == 1}
        self._frames = {}

    def resolve(self, occurrence):
        if not valid_component_identity(occurrence) or occurrence not in self.owners:
            return None
        if occurrence not in self._frames:
            try:
                native = self._native.frame(occurrence)
                frame = MeshPlacementFrame.from_location(native) if native is not None else None
            except (ValueError, RuntimeError):
                frame = None
            self._frames[occurrence] = frame
        return self._frames[occurrence]

    def require(self, occurrence):
        if not valid_component_identity(occurrence) or occurrence not in self.eligible:
            raise ValueError(_UNSUPPORTED)
        if (pose := self.resolve(occurrence)) is None:
            raise ValueError(_UNSUPPORTED)
        return pose


def _transport(geometry, starts, ends):
    if starts.equivalent(ends):
        return geometry
    points = starts.points_to(geometry.points, ends)
    return TriangleGeometry(np.ascontiguousarray(points, dtype='<f8').tobytes(), geometry.indices)


@dataclass(frozen=True)
class MeshPresentation:
    """A read-only pose for the renderer that retains the authored mapper data."""
    visible: bool
    pose: MeshPlacementFrame | None = None
    matrix: tuple | None = None
    issue: str | None = None


def mesh_geometry_envelope(geometry):
    points = geometry.points
    return tuple(points.min(axis=0)), tuple(points.max(axis=0))


def _check_world_envelope(geometry, starts, ends, *, envelope=None):
    points = geometry.points
    limits = mesh_geometry_envelope(geometry) if envelope is None else envelope
    corners = np.asarray([[limits[bool(mask & (1 << axis))][axis] for axis in range(3)] for mask in range(8)])
    if (np.abs(starts.points_to(corners, ends)) > 1.e9).any():
        # A rotated local bounding box can be larger than its actual mesh.
        # Only the rare uncertain case evaluates exact encoded vertices.
        moved = starts.points_to(points, ends)
        if not np.all(np.isfinite(moved)) or (np.abs(moved) > 1.e9).any():
            raise ValueError('The placed mesh coordinates must be finite and in range.')


def mesh_presentation(mesh, frames, *, hidden_owners=()):
    binding = mesh.attachment
    if binding is None:
        return MeshPresentation(mesh.visible)
    pose = frames.resolve(binding.occurrence) if frames is not None else None
    if pose is None:
        return MeshPresentation(False, issue=_UNAVAILABLE)
    visible = mesh.visible and binding.occurrence not in hidden_owners
    return placed_mesh_display(mesh, pose, visible=visible)


def placed_mesh_display(mesh, pose, *, visible, envelope=None):
    binding = mesh.attachment
    if binding is None:
        return MeshPresentation(visible)
    if binding.authored_frame.equivalent(pose):
        return MeshPresentation(visible, pose)
    try:
        _check_world_envelope(mesh.geometry, binding.authored_frame, pose, envelope=envelope)
        return MeshPresentation(visible, pose, binding.authored_frame.matrix_to(pose))
    except ValueError as exc:
        return MeshPresentation(False, pose, issue=str(exc))


@dataclass(frozen=True)
class MeshProjection:
    """An evaluated edit/display view, not a second authoritative document mesh."""
    authored: MeshBody
    pose: MeshPlacementFrame | None
    geometry: TriangleGeometry | None
    owner_hidden: bool = False
    issue: str | None = None

    @property
    def visible(self):
        return self.authored.visible and not self.owner_hidden and self.geometry is not None

    def world_edit_input(self):
        if self.geometry is None:
            raise ValueError(self.issue or _UNAVAILABLE)
        if self.authored.attachment is None:
            return self.authored
        return replace(self.authored, geometry=self.geometry, attachment=None)

    def _bind_output(self, world):
        if self.geometry is None:
            raise ValueError(self.issue or _UNAVAILABLE)
        attachment = self.authored.attachment
        if attachment is None:
            return world
        if world.geometry is self.geometry:
            geometry = self.authored.geometry
        else:
            geometry = _transport(world.geometry, self.pose, attachment.authored_frame)
        return replace(world, geometry=geometry, attachment=attachment)

    def store_world_edit(self, world):
        """Return the reviewed world edit to the binding frame, preserving ownership."""
        if (not isinstance(world, MeshBody) or world.identity != self.authored.identity
                or world.attachment is not None):
            raise ValueError('The reviewed world mesh does not match the edited mesh occurrence.')
        return self._bind_output(world)

    def store_world_copy(self, world):
        """A new mesh follows the source instance but keeps its own identity."""
        if (not isinstance(world, MeshBody) or world.identity == self.authored.identity
                or world.attachment is not None):
            raise ValueError('A world-space result copy needs a new, unowned mesh identity.')
        return self._bind_output(world)


def project_mesh(mesh, frames, *, hidden_owners=()):
    if not isinstance(mesh, MeshBody):
        raise ValueError('Select a native mesh body.')
    presentation = mesh_presentation(mesh, frames, hidden_owners=hidden_owners)
    if presentation.issue is not None:
        return MeshProjection(mesh, presentation.pose, None, True, presentation.issue)
    if mesh.attachment is None:
        return MeshProjection(mesh, None, mesh.geometry)
    if presentation.matrix is None:
        geometry = mesh.geometry
    else:
        geometry = _transport(mesh.geometry, mesh.attachment.authored_frame, presentation.pose)
    return MeshProjection(mesh, presentation.pose, geometry, mesh.attachment.occurrence in hidden_owners)


def placed_mesh_export_inputs(meshes, frames, local_owner=None, *, cancelled=None):
    """Produce world or common-owner local assets without a world roundtrip."""
    stopped = cancelled or (lambda: False)
    reviewed = []
    for mesh in mesh_document(meshes):
        if stopped():
            return None
        if local_owner is None:
            reviewed.append(project_mesh(mesh, frames).world_edit_input())
            continue
        if mesh.attachment is None or mesh.attachment.occurrence != local_owner:
            raise ValueError('Choose meshes with one common component to use its coordinate system.')
        if (issue := mesh_presentation(mesh, frames).issue) is not None:
            raise ValueError(issue)
        source = mesh.attachment.authored_frame
        geometry = mesh.geometry
        if not source.equivalent(IDENTITY_MESH_FRAME):
            points = source.points_to(geometry.points, IDENTITY_MESH_FRAME)
            geometry = TriangleGeometry(np.ascontiguousarray(points, dtype='<f8').tobytes(), geometry.indices)
        reviewed.append(replace(mesh, geometry=geometry, attachment=None))
    return None if stopped() else tuple(reviewed)


def attach_mesh_import(mesh, occurrence, frames):
    """Treat reviewed input positions as local coordinates for a new insert."""
    if not isinstance(mesh, MeshBody) or mesh.attachment is not None:
        raise ValueError('A source mesh import must be a new unowned mesh.')
    frames.require(occurrence)
    attached = replace(mesh, attachment=MeshAttachment(occurrence, IDENTITY_MESH_FRAME))
    shown = mesh_presentation(attached, frames)
    if shown.issue is not None:
        raise ValueError(shown.issue)
    return attached


def plan_mesh_reassignment(meshes, identities, target, frames):
    """Atomically bind or detach a checked group without moving it at commit."""
    authored = mesh_document(meshes)
    if not isinstance(identities, (list, tuple, set, frozenset)) or not identities:
        raise ValueError('Select at least one mesh body before changing its owner.')
    if not all(isinstance(item, str) for item in identities):
        raise ValueError('One of the selected mesh bodies no longer exists.')
    ids = frozenset(identities)
    if not ids <= {item.identity for item in authored}:
        raise ValueError('One of the selected mesh bodies no longer exists.')
    attachment = MeshAttachment(target, frames.require(target)) if target is not None else None
    result = []
    for mesh in authored:
        if mesh.identity not in ids or (mesh.attachment.occurrence if mesh.attachment else None) == target:
            result.append(mesh)
        else:
            current_world = project_mesh(mesh, frames).world_edit_input()
            result.append(replace(current_world, attachment=attachment))
    return mesh_document(result)
