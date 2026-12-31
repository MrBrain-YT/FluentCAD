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
        self._samples = OrderedDict()

    def clear(self):
        self._geometry = self._stamp = None
        self._samples.clear()

    def prepare(self, renderer, geometry):
        if not isinstance(renderer, vtkRenderer):
            self.clear()
            return
        camera = renderer.GetActiveCamera()
        stamp = (renderer.GetAddressAsString(''), camera.GetAddressAsString(''), camera.GetMTime(),
                 renderer.GetViewport(), renderer.GetOrigin(), renderer.GetSize(),
                 renderer.GetPixelAspect())
        if geometry is not self._geometry or stamp != self._stamp:
            self._geometry = geometry
            self._stamp = stamp
            self._samples.clear()

    def project(self, renderer, index, points):
        if index in self._samples:
            self._samples.move_to_end(index)
            return self._samples[index]
        projected = []
        for point in points:
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            projected.append(renderer.GetDisplayPoint()[:2])
        result = np.asarray(projected, dtype=float)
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
    best_index, best_distance = None, float(tolerance)
    second = float('inf')
    for index, points in lines:
        projected = np.asarray(points, dtype=float)
        if not np.isfinite(projected).all():
            continue
        start, delta = projected[:-1], np.diff(projected, axis=0)
        denominator = np.sum(delta * delta, axis=1)
        numerator = np.sum((cursor - start) * delta, axis=1)
        fractions = np.divide(numerator, denominator, out=np.zeros_like(numerator), where=denominator > 1e-12)
        fractions = np.clip(fractions, 0, 1)
        distances = np.linalg.norm(start + fractions[:, None] * delta - cursor, axis=1)
        distance = float(np.min(distances))
        if distance < best_distance:
            if best_index is not None:
                second = best_distance
            best_index, best_distance = index, distance
        elif distance < second:
            second = distance
    if allow_face and best_distance > 1. and 3. * best_distance > second:
        return None
    return best_index


def face_edge_indices(shape, face_index):
    faces, edges = list(shape.faces()), list(shape.edges())
    if not 0 <= face_index < len(faces):
        return edges, []
    face_edges = list(faces[face_index].edges())
    return edges, [index for index, edge in enumerate(edges)
                   if any(edge.is_same(candidate) for candidate in face_edges)]
