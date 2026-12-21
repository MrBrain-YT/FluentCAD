"""Archive-safe rigid frame and occurrence reference for an authored mesh."""
from dataclasses import dataclass
from math import isfinite

import numpy as np

from UI.model.component_graph import valid_component_identity


MESH_ATTACHMENT_ARCHIVE_VERSION = 317
_FRAME_ANGLE_EPS = 1.e-10
_FRAME_POSITION_EPS = 1.e-8
_LIMIT_MM = 1.e9


@dataclass(frozen=True)
class MeshPlacementFrame:
    """A proper local-to-world rigid transform, stored as three affine rows."""
    values: tuple[float, ...]

    def __post_init__(self):
        raw = self.values
        if not isinstance(raw, (tuple, list)) or len(raw) != 12:
            raise ValueError('A mesh attachment requires a finite rigid frame.')
        if any(type(value) not in (int, float) or not -_LIMIT_MM <= value <= _LIMIT_MM
               or not isfinite(value) for value in raw):
            raise ValueError('A mesh attachment requires a finite rigid frame.')
        normalized = tuple(map(float, raw))
        rotation = np.asarray(normalized, dtype=np.float64).reshape(3, 4)[:, :3]
        if (np.max(np.abs(rotation.T @ rotation - np.eye(3))) > _FRAME_ANGLE_EPS
                or abs(float(np.linalg.det(rotation)) - 1.) > _FRAME_ANGLE_EPS):
            raise ValueError('A mesh attachment cannot contain scaling, shear, or reflection.')
        object.__setattr__(self, 'values', normalized)

    @property
    def axes(self):
        return np.asarray(self.values, dtype=np.float64).reshape(3, 4)[:, :3]

    @property
    def origin(self):
        return np.asarray(self.values[3::4], dtype=np.float64)

    def equivalent(self, other):
        return (isinstance(other, MeshPlacementFrame)
                and np.max(np.abs(self.origin - other.origin)) <= _FRAME_POSITION_EPS
                and np.max(np.abs(self.axes - other.axes)) <= _FRAME_ANGLE_EPS)

    def points_to(self, points, destination):
        """Keep precision by translating around the two frame origins."""
        basis_change = self.axes @ destination.axes.T
        return (points - self.origin) @ basis_change + destination.origin

    def matrix_to(self, destination):
        """Column-vector transform suitable for a native actor's world matrix."""
        rotation = destination.axes @ self.axes.T
        matrix = np.eye(4, dtype=np.float64)
        matrix[:3, :3] = rotation
        matrix[:3, 3] = destination.origin - rotation @ self.origin
        return tuple(matrix.ravel())

    def transformed_by(self, world_delta):
        rotation = world_delta.axes @ self.axes
        translation = world_delta.axes @ self.origin + world_delta.origin
        return MeshPlacementFrame(tuple(np.column_stack((rotation, translation)).ravel().tolist()))

    @classmethod
    def from_location(cls, location):
        transformation = location.wrapped.Transformation()
        return cls(tuple(transformation.Value(row, col) for row in (1, 2, 3) for col in (1, 2, 3, 4)))


IDENTITY_MESH_FRAME = MeshPlacementFrame((1., 0., 0., 0.,
                                          0., 1., 0., 0.,
                                          0., 0., 1., 0.))


@dataclass(frozen=True)
class MeshAttachment:
    """The owner occurrence and its world pose when the mesh was bound."""
    occurrence: str
    authored_frame: MeshPlacementFrame

    def __post_init__(self):
        if not valid_component_identity(self.occurrence) or not isinstance(self.authored_frame, MeshPlacementFrame):
            raise ValueError('Invalid native mesh component attachment.')

    def to_payload(self):
        return {'occurrence': self.occurrence, 'frame': list(self.authored_frame.values)}

    @classmethod
    def from_payload(cls, data):
        if not isinstance(data, dict) or set(data) != {'occurrence', 'frame'}:
            raise ValueError('Invalid native mesh component attachment.')
        return cls(data['occurrence'], MeshPlacementFrame(data['frame']))


def has_mesh_attachments(metadata):
    return isinstance(metadata, list) and any(isinstance(row, dict) and 'attachment' in row for row in metadata)
