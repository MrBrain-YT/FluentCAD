"""Vectorized display fields for analyzing sampled surface normals."""
from dataclasses import dataclass

import numpy as np


def _normalized(vectors):
    vectors = np.asarray(vectors, dtype=float)
    if vectors.ndim == 0 or vectors.shape[-1] != 3 or not np.isfinite(vectors).all():
        raise ValueError('Expected finite 3D vectors.')
    lengths = np.linalg.norm(vectors, axis=-1, keepdims=True)
    if np.any(lengths <= 1e-12):
        raise ValueError('Expected nonzero 3D vectors.')
    return vectors / lengths


def _direction(vector):
    arrow = _normalized(vector)
    if arrow.shape != (3,):
        raise ValueError('Expected a single direction.')
    return arrow


def draft_angles(normals, pull):
    """Signed angle between the pull direction and each outward tangent plane."""
    dot = _normalized(normals) @ _direction(pull)
    return np.degrees(np.arcsin(np.clip(dot, -1., 1.)))


@dataclass(frozen=True)
class DraftScale:
    low: float = -3.
    high: float = 3.
    tolerance: float = 0.25

    def __post_init__(self):
        values = (self.low, self.high, self.tolerance)
        if any(type(value) not in (int, float) for value in values):
            raise ValueError('Draft limits must be numbers.')
        if not -90. <= self.low < 0. < self.high <= 90. or not 0. <= self.tolerance < min(self.high, -self.low):
            raise ValueError('Choose ordered draft limits and a smaller zero-draft tolerance.')

    def colors(self, angles):
        """Map signed draft to a continuous RGB scale with a distinct near-zero band."""
        data = np.asarray(angles, dtype=float)
        if not np.isfinite(data).all():
            raise ValueError('Draft angles must be finite.')
        thresholds = [self.low, -self.tolerance, 0., self.tolerance, self.high]
        stops = np.array([(159, 34, 66), (255, 170, 88), (250, 221, 130),
                          (158, 218, 145), (21, 137, 92)], dtype=np.uint8)
        if self.tolerance == 0.:
            thresholds = [self.low, 0., self.high]
            stops = stops[[0, 2, 4]]
        return np.round(np.stack([np.interp(data, thresholds, stops[:, channel])
                                  for channel in range(3)], axis=-1)).astype(np.uint8)


def reflected_stripes(normals, to_camera, direction, stripe_count):
    """Phase on a striped environment for Zebra reflections, not projected UV stripes."""
    if type(stripe_count) is not int or not 1 <= stripe_count <= 100:
        raise ValueError('Choose 1 to 100 zebra stripes.')
    surface = _normalized(normals)
    view = _normalized(to_camera)
    reflection = 2. * np.sum(surface * view, axis=-1, keepdims=True) * surface - view
    return (np.clip(reflection @ _direction(direction), -1., 1.) + 1.) * (stripe_count / 2.)
