"""Planar Move/Copy handles are ray based and drag two fields only."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.arrow_hit_filter import ArrowHitFilter
from UI.main.extrude_handle import MoveAxisHandles
from UI.main.move_plane_handle import MovePlaneQuads, plane_quad, pointer_on_plane, quad_hit_distance


class MovePlaneHandlesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    @staticmethod
    def project(renderer, point):
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        return renderer.GetDisplayPoint()[:2]

    def test_world_ray_roundtrips_and_rejects_edge_on_plane_in_both_projections(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        plotter.camera.position = (30, -40, 50)
        plotter.camera.focal_point = (0, 0, 0)
        origin, normal = np.array([3., 4., 7.]), np.array([0., 0., 1.])
        for parallel in (True, False):
            with self.subTest(parallel=parallel):
                plotter.camera.SetParallelProjection(parallel)
                for target in ((0., 0., 7.), (15., 4., 7.), (-5., 8., 7.)):
                    cursor = self.project(plotter.renderer, target)
                    result = pointer_on_plane(plotter.renderer, cursor, origin, normal)
                    np.testing.assert_allclose(result, target, atol=1e-8)
        plotter.camera.position = (0, 0, 50)
        plotter.camera.up = (0, 1, 0)
        cursor = self.project(plotter.renderer, (0., 0., 0.))
        self.assertIsNone(pointer_on_plane(plotter.renderer, cursor, origin, (1., 0., 0.)))
        self.assertIsNone(quad_hit_distance((1, 1), [(0, 0), (1, 0), (2, 0), (3, 0)]))

    def test_qt_drag_changes_two_real_fields_finish_once_and_reuses_actor(self):
        view = QtWidgets.QWidget()
        self.addCleanup(view.close)
        view.resize(600, 450)
        view.show()
        self.app.processEvents()
        ratio = view.devicePixelRatioF()
        plotter = pv.Plotter(off_screen=True, window_size=(round(600 * ratio), round(450 * ratio)))
        self.addCleanup(plotter.close)
        plotter.camera.position = (0, 0, 50)
        plotter.camera.focal_point = (0, 0, 0)
        plotter.camera.up = (0, 1, 0)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(22.5)
        view.renderer = plotter.renderer

        handle = MoveAxisHandles.__new__(MoveAxisHandles)
        handle.basis = MoveAxisHandles._validated_basis(None)
        fields = {}
        for axis, value in zip('XYZ', (1., -2., 7.)):
            field = fields['d' + axis] = QtWidgets.QDoubleSpinBox()
            field.setRange(-100, 100)
            field.setValue(value)
        handle.dialog = SimpleNamespace(controls=fields, manager=SimpleNamespace(move_increments=None),
                                        finish_move_drag=Mock())
        handle.plotter, handle.updating, handle.move_preview_managed = view, False, True
        handle.drag_start = handle.plane_drag = None
        handle.plane_center = np.zeros(3)
        hit = ArrowHitFilter(handle)
        self.addCleanup(hit.dispose)
        corners = plane_quad(np.zeros(3), 15., 'XY')
        hit.quads['XY'] = corners
        quads = MovePlaneQuads(plotter)
        quads.update('XY', corners)
        self.addCleanup(quads.close)
        actor = quads.entries['XY'][1]
        quads.update('XY', corners + [0.2, 0.1, 0.], active=True)
        self.assertIs(quads.entries['XY'][1], actor)
        self.assertFalse(actor.GetPickable())

        def ui(point):
            x, y = self.project(plotter.renderer, point)
            return QtCore.QPoint(round(x / ratio), round(view.height() - y / ratio))

        start = corners.mean(axis=0)
        end = start + np.array([2., 3., 0.])
        QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=ui(start))
        self.assertEqual(hit.active, 'XY')
        QtTest.QTest.mouseMove(view, ui(end))
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=ui(end))
        self.assertAlmostEqual(fields['dX'].value(), 3., delta=.15)
        self.assertAlmostEqual(fields['dY'].value(), 1., delta=.15)
        self.assertEqual(fields['dZ'].value(), 7.)
        self.assertIsNone(hit.active)
        self.assertIsNone(handle.plane_drag)
        handle.dialog.finish_move_drag.assert_called_once_with()
