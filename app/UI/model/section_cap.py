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
    """Use the display mesh first and recover missing cuts from the native solid."""

    def __init__(self):
        self.plane = vtkPlane()
        planes = vtkPlaneCollection()
        planes.AddItem(self.plane)
        self.clip = vtkClipClosedSurface()
        self.clip.SetClippingPlanes(planes)
        self.clip.GenerateFacesOn()
        self.clip.GenerateClipFaceOutputOn()
        self._source = None
        self._solid = None
        self._stamp = None
        self._clean = None
        self._closed = False
        self._last = None
        self._cap = None

    def update_source(self, mesh, solid=None):
        stamp = mesh.GetMTime() if mesh is not None else None
        if _same_object(self._source, mesh) and self._stamp == stamp and self._solid is solid:
            return False
        self._solid = solid
        self._source, self._stamp = mesh, stamp
        self._last = self._cap = None
        if mesh is None:
            self._clean = None
            self._closed = False
            self.clip.RemoveAllInputConnections(0)
            return True
        wrapped = pv.wrap(mesh)
        surface = wrapped if isinstance(wrapped, pv.PolyData) else wrapped.extract_surface(algorithm='dataset_surface')
        # OCC tessellates each face separately and splits shading vertices.
        # Weld only numerical duplicates, per solid, before finding contours.
        scale = max(surface.length, 1.e-6)
        self._clean = surface.clean(tolerance=1.e-9 * scale, absolute=True).triangulate()
        self._closed = bool(self._clean.n_cells and self._clean.is_manifold)
        self.clip.SetInputData(self._clean)
        return True

    def _native_cap(self, oriented):
        # A visible solid may have a split seam or a missing display triangle.
        # Never repair it by filling an arbitrary contour: that closes real bores.
        if self._solid is None:
            return None
        from OCP.Standard import Standard_Failure
        import build123d as cad
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.section_measurement import section_faces

        try:
            faces = section_faces(self._solid, oriented)
            if not faces:
                return None
            result = b123d_to_pro_mesh(cad.Compound(faces), tol=.001, ang=.05)
            result.clear_data()
            return result if result.GetNumberOfPolys() and result.area > 0 else None
        except (ValueError, RuntimeError, Standard_Failure):
            # Invalid/open inputs have no verified material to draw.
            return None

    def cap(self, oriented):
        signature = oriented.origin, oriented.retained_normal
        if signature != self._last:
            self._last = signature
            self._cap = None
            if self._clean is None or not self._clean.n_cells:
                self._cap = self._native_cap(oriented)
                return self._cap
            if self._closed:
                self.plane.SetOrigin(oriented.origin)
                self.plane.SetNormal(oriented.retained_normal)
                self.clip.Update()
                raw = pv.wrap(self.clip.GetClipFaceOutput())
                if raw.GetNumberOfPolys():
                    self._cap = raw.remove_unused_points()
            if self._cap is None and self._solid is not None:
                # Skip cuts outside or tangent to the display bounds. The exact
                # intersect runs only on a failed cut and is cached per plane.
                bounds = np.asarray(self._clean.bounds).reshape(3, 2)
                midpoint = bounds.mean(axis=1)
                half = (bounds[:, 1] - bounds[:, 0]) / 2
                radius = half @ np.abs(oriented.retained_normal)
                if abs(oriented.depth(midpoint)) < radius:
                    self._cap = self._native_cap(oriented)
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
