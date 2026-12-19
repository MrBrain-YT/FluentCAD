"""Stable circle fit in the cap charts used by exact analytic mesh conversion."""
import numpy as np


def _fit_circle(points):
    chart = np.asarray(points, dtype=float)
    if chart.ndim != 2 or chart.shape[1] != 2 or len(chart) < 3 or not np.isfinite(chart).all():
        raise ValueError('A circle fit requires finite planar points.')
    mean = chart.mean(axis=0)
    shifted = chart - mean
    size = float(np.linalg.norm(shifted, axis=1).max())
    if not np.isfinite(size) or size <= 1.e-8:
        raise ValueError('The circular cap is too small to fit precisely.')
    scaled = shifted / size
    design = np.column_stack((2 * scaled, np.ones(len(scaled))))
    squared = np.einsum('ij,ij->i', scaled, scaled)
    try:
        sol, _, rank, singular = np.linalg.lstsq(design, squared, rcond=None)
    except np.linalg.LinAlgError as exc:
        raise ValueError('Could not resolve the candidate circular cap.') from exc
    r2 = float(sol[2] + sol[:2] @ sol[:2])
    if rank != 3 or singular[-1] <= singular[0] * 1.e-9 or not np.isfinite(r2) or r2 <= 1.e-14:
        raise ValueError('The cap points do not reliably define a circle.')
    center = mean + size * sol[:2]
    radius = size * np.sqrt(r2)
    distances = np.linalg.norm(chart - center, axis=1)
    residual = float(np.max(np.abs(distances - radius)))
    angles = np.arctan2(chart[:, 1] - center[1], chart[:, 0] - center[0])
    return center, float(radius), residual, angles
