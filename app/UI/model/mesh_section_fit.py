"""Fit an editable line or circular arc to one ordered section contour interval."""
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class SectionCurveFit:
    kind: str
    points: tuple
    preview: np.ndarray
    deviation: float


def section_interval(path, first, last):
    path = np.asarray(path, dtype=float)
    if path.ndim != 2 or path.shape[1] != 2 or len(path) < 2 or not np.isfinite(path).all():
        raise ValueError('Choose a valid mesh section contour.')
    closed = np.array_equal(path[0], path[-1])
    count = len(path) - int(closed)
    if (type(first) is not int or type(last) is not int or not 0 <= first < count
            or not 0 <= last < count or first == last or not closed and first > last):
        raise ValueError('Choose different interval endpoints in contour order.')
    return path[first:last + 1] if first < last else np.vstack((path[first:-1], path[:last + 1]))


def fit_mesh_section_curve(path, first, last, kind, tolerance):
    if (kind not in ('line', 'arc') or type(tolerance) not in (int, float)
            or not math.isfinite(tolerance) or not 0 < tolerance <= 1000.):
        raise ValueError('Choose a line or an arc and a positive fit tolerance.')
    samples = section_interval(path, first, last)
    a, b = samples[0], samples[-1]
    eps = max(1.e-10, 64. * np.spacing(max(1., float(np.max(np.abs(samples))))))
    chord = b - a
    length = float(np.linalg.norm(chord))
    if length <= eps:
        raise ValueError('The selected interval has coincident endpoints.')
    if kind == 'line':
        axis = chord / length
        direction = (samples - a) @ axis
        if np.any(np.diff(direction) < -eps) or direction.min() < -eps or direction.max() > length + eps:
            raise ValueError('The selected contour doubles back along the fitted line.')
        normal = (-axis[1], axis[0])
        error = float(np.abs((samples - a) @ normal).max())
        points = (a, b)
        preview = np.asarray(points)
    else:
        if len(samples) < 3:
            raise ValueError('An arc fit needs at least three contour vertices.')
        mid = samples[len(samples) // 2]
        matrix = np.asarray((mid - a, b - a))
        scale = np.linalg.norm(matrix, axis=1).max()
        normalized = matrix / scale
        if abs(np.linalg.det(normalized)) <= 1.e-9:
            raise ValueError('Choose three non-collinear points for the arc fit.')
        center = a + scale * np.linalg.solve(2. * normalized, np.einsum('ij,ij->i', normalized, normalized))
        radial = samples - center
        radii = np.linalg.norm(radial, axis=1)
        radius = float(radii[0])
        if radius <= eps or np.any(radii <= eps):
            raise ValueError('The selected contour does not follow one circular arc.')
        theta = np.unwrap(np.arctan2(radial[:, 1], radial[:, 0]))
        turns = np.diff(theta)
        sweep = theta[-1] - theta[0]
        if (not 1.e-8 < abs(sweep) < 2. * math.pi - 1.e-8
                or np.any(turns * np.sign(sweep) <= 1.e-8) or np.any(np.abs(turns) >= math.pi - 1.e-8)):
            raise ValueError('The selected contour does not follow one circular arc.')
        # Extremal radius of every contour chord, not just the sampled vertices.
        step = np.diff(radial, axis=0)
        t = np.clip(-np.einsum('ij,ij->i', radial[:-1], step) / np.einsum('ij,ij->i', step, step), 0., 1.)
        minima = np.linalg.norm(radial[:-1] + t[:, None] * step, axis=1)
        error = max(float(np.max(np.abs(radii - radius))), float(radius - minima.min()))
        angles = np.linspace(theta[0], theta[-1], 97)
        points = (a, b, mid)
        preview = center + radius * np.column_stack((np.cos(angles), np.sin(angles)))
    if not math.isfinite(error) or error > tolerance + eps:
        raise ValueError('The section fit exceeds the selected tolerance.')
    return SectionCurveFit(kind, tuple(tuple(map(float, item)) for item in points), preview, error)
