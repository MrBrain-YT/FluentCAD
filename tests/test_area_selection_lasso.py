"""Lasso pruning must not change exact Qt path selection semantics."""
from pathlib import Path
import sys
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui
import vtk
from vtk.util.numpy_support import vtk_to_numpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.selection_window import LassoWindow, SelectionWindow


def exact_cells(window, mesh):
    """Slow per-cell Qt oracle, without shared vertex or bounds shortcuts."""
    xy, valid = window._project(mesh.points)
    stroke = QtGui.QPainterPathStroker()
    stroke.setWidth(1.)
    result = []
    for group in (mesh.GetVerts(), mesh.GetLines(), mesh.GetPolys(), mesh.GetStrips()):
        if not group.GetNumberOfCells():
            continue
        ids = vtk_to_numpy(group.GetConnectivityArray())
        offsets = vtk_to_numpy(group.GetOffsetsArray())
        for begin, end in zip(offsets[:-1], offsets[1:]):
            vertices = [QtCore.QPointF(*xy[i]) for i in ids[begin:end] if valid[i]]
            contains = [window.path.contains(point) for point in vertices]
            if not vertices or not window.crossing and (len(vertices) != end - begin or not all(contains)):
                result.append(False)
            elif window.crossing and any(contains):
                result.append(True)
            elif len(vertices) == 1:
                result.append(not window.crossing)
            else:
                shape = QtGui.QPainterPath(vertices[0])
                for point in vertices[1:]:
                    shape.lineTo(point)
                if len(vertices) > 2:
                    shape.closeSubpath()
                else:
                    shape = stroke.createStroke(shape)
                result.append(window.path.intersects(shape) if window.crossing else window.path.contains(shape))
    return np.asarray(result, dtype=bool)


class LassoExactnessTests(unittest.TestCase):
    def test_mixed_cells_match_exact_path_under_orthographic_and_perspective_cameras(self):
        random = np.random.default_rng(42)
        points = random.uniform([-10, -8, -9], [10, 8, 10], (125, 3))
        lines = np.column_stack((np.full(200, 2), random.integers(len(points), size=(200, 2))))
        polys = np.column_stack((np.full(350, 3), random.integers(len(points), size=(350, 3))))
        strips = np.column_stack((np.full(30, 4), random.integers(len(points), size=(30, 4))))
        mesh = pv.PolyData(points, lines=lines.ravel(), faces=polys.ravel(),
                           strips=strips.ravel(), verts=[1, 0, 1, 1, 1, 2])
        window = vtk.vtkRenderWindow()
        window.SetSize(411, 301)
        renderer = vtk.vtkRenderer()
        renderer.SetViewport(.30, .1, 1., 1.)
        window.AddRenderer(renderer)
        self.addCleanup(window.RemoveRenderer, renderer)
        camera = renderer.GetActiveCamera()
        camera.SetPosition(0, 0, 9)
        camera.SetFocalPoint(0, 0, 0)
        camera.SetClippingRange(1, 16)
        camera.SetParallelScale(7)
        paths = [
            [(140, 49), (361, 57), (358, 255), (239, 248), (231, 153), (137, 154)],
            [(140, 41), (371, 265), (152, 270), (383, 39)],  # self-intersection
            [(200, 95), (201, 95), (201, 96), (200, 96)],
        ]
        for parallel in (True, False):
            camera.SetParallelProjection(parallel)
            for path in paths:
                for crossing in (True, False):
                    with self.subTest(parallel=parallel, crossing=crossing, path=path):
                        selection = LassoWindow(renderer, path, crossing)
                        xy, valid = selection._project(points)
                        self.assertTrue(valid.any() and (~valid).any())
                        expected = [ok and selection.path.contains(QtCore.QPointF(*point))
                                    for point, ok in zip(xy, valid)]
                        np.testing.assert_array_equal(selection.points_inside(points), expected)
                        np.testing.assert_array_equal(selection.matching_cells(mesh), exact_cells(selection, mesh))

    def test_crossing_keeps_segments_with_no_contained_vertices(self):
        # Isolate screen-space path semantics from camera projection.
        selection = LassoWindow(vtk.vtkRenderer(), [(2, 2), (7, 2), (7, 7), (2, 7)], True)
        mesh = pv.PolyData(np.array([(0., 4, 0), (10, 4, 0), (0, 20, 0), (10, 20, 0),
                                    (3, 5, 0), (6, 5, 0)]), lines=[2, 0, 1, 2, 2, 3, 2, 4, 5])
        selection._project = lambda points: (points[:, :2], np.ones(len(points), dtype=bool))
        np.testing.assert_array_equal(selection.matching_cells(mesh), [True, False, True])
        selection.crossing = False
        np.testing.assert_array_equal(selection.matching_cells(mesh), [False, False, True])


    def test_group_ids_keep_any_or_all_cells_for_small_and_large_meshes(self):
        for copies in (1, 150):
            ids = np.tile([7, 7, 2, 2, 3, 3], copies)
            cells = np.tile([True, True, True, False, False, False], copies)
            window = SelectionWindow.__new__(SelectionWindow)
            window.matching_cells = lambda _mesh: cells
            window.crossing = True
            self.assertEqual(window.matching_groups(None, ids), {2, 7})
            window.crossing = False
            self.assertEqual(window.matching_groups(None, ids), {7})
            window.matching_cells = lambda _mesh: np.zeros(len(ids), dtype=bool)
            self.assertEqual(window.matching_groups(None, ids), set())


if __name__ == '__main__':
    unittest.main()
