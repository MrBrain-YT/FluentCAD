"""Screen-space picking of edges belonging to a visible CAD face."""
from collections import OrderedDict

import numpy as np
from vtkmodules.vtkRenderingCore import vtkRenderer


class ScreenEdgeCache:
    """Reuse exact screen polylines while the scene projection is unchanged."""

    def __init__(self, capacity=256):
        self.capacity = capacity
        self._geometry = None
        self._stamp = None
        self._projection = None
        self._samples = OrderedDict()

    def clear(self):
        self._geometry = self._stamp = self._projection = None
        self._samples.clear()

    def prepare(self, renderer, geometry):
        if not isinstance(renderer, vtkRenderer):
            self.clear()
            return
        camera = renderer.GetActiveCamera()
        window = renderer.GetRenderWindow()
        if window is None:
            self.clear()
            return
        size = window.GetSize()
        aspect = renderer.GetTiledAspectRatio()
        stereo = window.GetStereoRender()
        stamp = (renderer.GetAddressAsString(''), camera.GetAddressAsString(''), camera.GetMTime(),
                 renderer.GetViewport(), renderer.GetOrigin(), renderer.GetSize(),
                 renderer.GetPixelAspect(), size, aspect, stereo)
        if geometry is not self._geometry or stamp != self._stamp:
            self._geometry = geometry
            self._stamp = stamp
            self._samples.clear()
            self._projection = None
            if all(size) and not stereo:
                matrix = camera.GetCompositeProjectionTransformMatrix(aspect, 0., 1.)
                transform = np.array([[matrix.GetElement(i, j) for j in range(4)] for i in (0, 1, 3)])
                viewport = np.asarray(renderer.GetViewport()).reshape(2, 2) * size
                self._projection = transform, (viewport[1] - viewport[0]) * .5, viewport[0]

    def _project_points(self, renderer, points):
        # A perforated face can have thousands of samples. Use the same
        # world-to-display transform for all of them until the view changes.
        if self._projection is not None and len(points) > 2:
            transform, scale, origin = self._projection
            clip = np.asarray(points) @ transform[:, :3].T + transform[:, 3]
            if np.all(np.abs(clip[:, 2]) > 1e-12):
                return (clip[:, :2] / clip[:, 2:] + 1.) * scale + origin
        projected = []
        set_point, project, display = renderer.SetWorldPoint, renderer.WorldToDisplay, renderer.GetDisplayPoint
        for point in points:
            set_point(*point, 1.)
            project()
            projected.append(display()[:2])
        return np.asarray(projected, dtype=float)

    def project(self, renderer, index, points):
        if index in self._samples:
            self._samples.move_to_end(index)
            return self._samples[index]
        result = self._project_points(renderer, points)
        if self._stamp is not None:
            self._samples[index] = result
            if len(self._samples) > self.capacity:
                self._samples.popitem(last=False)
        return result


def nearest_screen_edge(edges, candidate_indices, cursor, project, tolerance=12.0, samples=65):
    lines = ((index, [project(tuple(edges[index].position_at(t)))[:2] for t in np.linspace(0, 1, samples)])
             for index in candidate_indices)
    return nearest_screen_polyline(lines, cursor, tolerance)


def nearest_screen_polyline(lines, cursor, tolerance, *, allow_face=False):
    """Keep the middle of narrow faces accessible between projected edges.

    In automatic picking the two nearest distances approximate the visible
    width of a strip, including curved rims. Give each rail at most a quarter
    of that width, with a one-pixel minimum for a direct hit. Edge-only tools
    keep their normal pick aperture.
    """
    cursor = np.asarray(cursor, dtype=float)
    edges, starts, ends = [], [], []
    for index, points in lines:
        projected = np.asarray(points, dtype=float)
        if len(projected) < 2 or not np.isfinite(projected).all():
            continue
        edges.append(index)
        starts.append(projected[:-1])
        ends.append(projected[1:])
    if not edges:
        return None
    # Do one distance pass over the face. Keep the segment boundaries so
    # there is no phantom edge between two holes, and compare distinct rails.
    start = np.concatenate(starts)
    delta = np.concatenate(ends) - start
    denominator = np.sum(delta * delta, axis=1)
    numerator = np.sum((cursor - start) * delta, axis=1)
    fractions = np.divide(numerator, denominator, out=np.zeros_like(numerator), where=denominator > 1e-12)
    fractions = np.clip(fractions, 0, 1)
    distances = np.linalg.norm(start + fractions[:, None] * delta - cursor, axis=1)
    offsets = np.cumsum([0] + [len(line) for line in starts[:-1]])
    nearest = np.minimum.reduceat(distances, offsets)
    best = int(nearest.argmin())
    if nearest[best] >= tolerance:
        return None
    if allow_face and nearest[best] > 1. and len(edges) > 1 and 3. * nearest[best] > np.partition(nearest, 1)[1]:
        return None
    return edges[best]


def face_edge_indices(shape, face_index):
    faces, edges = list(shape.faces()), list(shape.edges())
    if not 0 <= face_index < len(faces):
        return edges, []
    face_edges = list(faces[face_index].edges())
    return edges, [index for index, edge in enumerate(edges)
                   if any(edge.is_same(candidate) for candidate in face_edges)]
