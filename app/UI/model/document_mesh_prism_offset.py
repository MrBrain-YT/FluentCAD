"""Signed enclosed volume of indexed triangulation in a stable local frame."""
import math

import numpy as np


def _signed_volume(points, faces, origin):
    shifted = np.asarray(points, dtype=float) - np.asarray(origin, dtype=float)
    vertices = shifted[np.asarray(faces)]
    pieces = np.einsum('ij,ij->i', vertices[:, 0], np.cross(vertices[:, 1], vertices[:, 2]))
    if not np.isfinite(pieces).all():
        raise ValueError('The signed mesh volume is not finite.')
    return math.fsum(map(float, pieces)) / 6.
