"""Exact contact between authored mesh triangles and a finite oriented box."""
from dataclasses import dataclass

import numpy as np

from UI.model.volume_boundary import SolidEnvelope
from UI.model.volume_boundary_query import TOLERANCE


_CHUNK = 8192
_WORLD_EPS = 1.e-7


@dataclass(frozen=True)
class MeshDisplayWitness:
    mesh: object
    actor: object
    dataset: object
    mesh_time: int
    matrix: tuple

    def corresponds(self, other):
        return (other is not None and self.mesh is other.mesh and self.actor is other.actor
                and self.dataset == other.dataset and self.mesh_time == other.mesh_time
                and self.matrix == other.matrix)


def _affine(matrix, frame):
    affine = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
    rotation, translation = affine[:3, :3].T, affine[:3, 3]
    if frame is None:
        return rotation, translation
    local_axes = np.asarray([tuple(axis) for axis in (frame.x_dir, frame.y_dir, frame.z_dir)]).T
    return rotation @ local_axes, (translation - np.asarray(tuple(frame.origin))) @ local_axes


def _batches(witness, frame=None):
    points, faces = witness.mesh.geometry.points, witness.mesh.geometry.faces
    linear, offset = _affine(witness.matrix, frame)
    for begin in range(0, len(faces), _CHUNK):
        yield points[faces[begin:begin + _CHUNK]] @ linear + offset


def _intersect_axes(vertices, axes, half, tolerance):
    # Normalize each candidate axis before comparing lengths so the tolerance
    # isn't accidentally multiplied by triangle area or edge length.
    largest = np.max(np.abs(axes), axis=1)
    axes = np.divide(axes, largest[:, None], out=np.zeros_like(axes), where=largest[:, None] > 0.)
    coordinates = np.einsum('nvi,ni->nv', vertices, axes, optimize=False)
    span = np.abs(axes) @ half + tolerance * np.linalg.norm(axes, axis=1)
    return (coordinates.min(axis=1) <= span) & (coordinates.max(axis=1) >= -span)


def triangles_touch_box(triangles, lower, upper, *, tolerance=TOLERANCE):
    """Use the 13 triangle/box separating axes, including glancing contact."""
    lower, upper = np.asarray(lower), np.asarray(upper)
    half = .5 * (upper - lower)
    center = lower + half
    candidates = ((triangles.min(axis=1) <= upper + tolerance)
                  & (triangles.max(axis=1) >= lower - tolerance)).all(axis=1)
    if not candidates.any():
        return False

    points = triangles[candidates] - center
    edges = points[:, (1, 2, 0), :] - points
    viable = _intersect_axes(points, np.cross(edges[:, 0], edges[:, 1]), half, tolerance)
    if not viable.any():
        return False
    points, edges = points[viable], edges[viable]
    for axis in np.eye(3):
        for index in range(3):
            viable = _intersect_axes(points, np.cross(edges[:, index], axis), half, tolerance)
            if not viable.any():
                return False
            if not viable.all():
                points, edges = points[viable], edges[viable]
    return bool(len(points))


def _bounds(batches):
    lower, upper = np.full(3, np.inf), np.full(3, -np.inf)
    for cells in batches:
        np.minimum(lower, cells.min(axis=(0, 1)), out=lower)
        np.maximum(upper, cells.max(axis=(0, 1)), out=upper)
    return lower, upper


def _envelope(witness):
    lower, upper = _bounds(_batches(witness))
    return SolidEnvelope(tuple(lower), tuple(upper))


def mesh_dimensions(witness, frame=None):
    """Measure only referenced triangles on the requested axes.

    Translate before projecting, then omit the world/UCS translation
    since dimensions are invariant under translation. This avoids
    subtracting two almost equal world coordinates in distant projects.
    """
    points, faces = witness.mesh.geometry.points, witness.mesh.geometry.faces
    linear, _ = _affine(witness.matrix, frame)
    reference = points[faces[0, 0]]
    lower, upper = _bounds(
        (points[faces[begin:begin + _CHUNK]] - reference) @ linear for begin in range(0, len(faces), _CHUNK))
    return tuple(map(float, upper - lower))


class MeshVolumeTargets:
    """Boundary review treats meshes as triangle sets, not filled solid stock."""
    def __init__(self, sources):
        self.sources = tuple(sources)
        self._bounds = None

    def envelopes(self):
        if self._bounds is None:
            self._bounds = tuple(_envelope(source) for source in self.sources)
        return self._bounds

    def match(self, volume, *, crossing):
        lower, upper = np.asarray(volume.lower), np.asarray(volume.upper)
        # Native geometry is in millimetres. Account for the rounded affine
        # translations of a very distant UCS but don't use the rendered LOD.
        epsilon = max(TOLERANCE, 8. * np.spacing(max(float(np.max(np.abs(lower))),
                                                   float(np.max(np.abs(upper))), 1.)))
        if volume.frame is not None:
            epsilon = max(epsilon, _WORLD_EPS + 4. * np.spacing(max(map(abs, volume.frame.origin))))
        for witness, bounds in zip(self.sources, self.envelopes(), strict=True):
            state = volume.classify(volume.conservative_local(bounds))
            if state == 1:
                yield witness.mesh.identity
            elif state == 0:
                batches = _batches(witness, volume.frame)
                if crossing:
                    hit = any(triangles_touch_box(batch, lower, upper, tolerance=epsilon) for batch in batches)
                else:
                    hit = all(((batch >= lower - epsilon) & (batch <= upper + epsilon)).all() for batch in batches)
                if hit:
                    yield witness.mesh.identity
