"""Fast view-only cut caps and hatch lines from existing VTK body surfaces."""
import math

import numpy as np
import pyvista as pv
from vtkmodules.vtkCommonDataModel import vtkPlane, vtkPlaneCollection
from vtkmodules.vtkFiltersGeneral import vtkClipClosedSurface


def _same_object(first, second):
    return first is second or (first is not None and second is not None
                               and first.GetAddressAsString('') == second.GetAddressAsString(''))


class SectionCap:
    """Cached closed-body cap pipeline; no OCC split during a drag."""

    def __init__(self):
        self.plane = vtkPlane()
        planes = vtkPlaneCollection()
        planes.AddItem(self.plane)
        self.clip = vtkClipClosedSurface()
        self.clip.SetClippingPlanes(planes)
        self.clip.GenerateFacesOn()
        self.clip.GenerateClipFaceOutputOn()
        self._source = None
        self._stamp = None
        self._clean = None
        self._closed = False
        self._last = None
        self._cap = None

    def update_source(self, mesh):
        stamp = mesh.GetMTime()
        if _same_object(self._source, mesh) and self._stamp == stamp:
            return False
        self._source, self._stamp = mesh, stamp
        wrapped = pv.wrap(mesh)
        surface = wrapped if isinstance(wrapped, pv.PolyData) else wrapped.extract_surface(algorithm='dataset_surface')
        # OCC tessellates each face separately and splits shading vertices.
        # Weld only numerical duplicates, per solid, before finding contours.
        scale = max(surface.length, 1.e-6)
        self._clean = surface.clean(tolerance=1.e-9 * scale, absolute=True).triangulate()
        self._closed = bool(self._clean.n_cells and self._clean.is_manifold)
        self.clip.SetInputData(self._clean)
        self._last = self._cap = None
        return True

    def cap(self, oriented):
        if not self._closed:
            return None
        signature = oriented.origin, oriented.retained_normal
        if signature != self._last:
            self._last = signature
            self.plane.SetOrigin(oriented.origin)
            self.plane.SetNormal(oriented.retained_normal)
            self.clip.Update()
            raw = pv.wrap(self.clip.GetClipFaceOutput())
            self._cap = raw.remove_unused_points() if raw.n_cells else None
        return self._cap


def section_hatch(cap, oriented, *, max_lines=42):
    """Diagonal lines clipped by cap triangles, not by their bounding box."""
    if cap is None or not cap.n_cells or max_lines < 2:
        return None
    diagonal = (np.asarray(oriented.x_axis) - np.asarray(oriented.y_axis)) / math.sqrt(2.)
    distances = (cap.points - oriented.origin) @ diagonal
    lo, hi = float(np.min(distances)), float(np.max(distances))
    span = hi - lo
    if not span > np.finfo(float).eps:
        return None
    # Snap to an anchored spacing to keep the hatch from swimming when the
    # user drags parallel sections of a body with constant cross section.
    raw = span / max_lines
    decade = 10. ** math.floor(math.log10(raw))
    step = next(mark * decade for mark in (1., 2., 5., 10.) if mark * decade >= raw)
    start, stop = math.floor(lo / step) + 1, math.ceil(hi / step)
    if stop <= start:
        return None
    triangles = cap.regular_faces.reshape(-1, 3)
    vertices = np.asarray(cap.points, dtype=float)[triangles]
    low = np.min(distances[triangles], axis=1)
    high = np.max(distances[triangles], axis=1)
    start_node = np.array([0, 1, 2])
    end_node = np.array([1, 2, 0])
    parts = []
    for value in range(start, stop):
        level = value * step
        hits = (low <= level) & (high > level)
        if not np.any(hits):
            continue
        selected = vertices[hits]
        signed = distances[triangles[hits]] - level
        # A half-open rule gives two edges for each intersected triangle,
        # including a stripe which passes through a mesh vertex.
        rows, edges = np.nonzero((signed[:, start_node] <= 0.) != (signed[:, end_node] <= 0.))
        if not len(rows):
            continue
        src, dst = start_node[edges], end_node[edges]
        along = (-signed[rows, src] / (signed[rows, dst] - signed[rows, src]))[:, None]
        first, second = selected[rows, src, :], selected[rows, dst, :]
        segments = (first + along * (second - first)).reshape(-1, 2, 3)
        nonzero = np.linalg.norm(segments[:, 0] - segments[:, 1], axis=1) > span * 1.e-12
        if np.any(nonzero):
            parts.append(segments[nonzero])
    if not parts:
        return None
    points = np.concatenate(parts).reshape(-1, 3)
    indices = np.arange(len(points), dtype=np.int64).reshape(-1, 2)
    connectivity = np.column_stack((np.full(len(indices), 2), indices)).ravel()
    return pv.PolyData(points, lines=connectivity)
