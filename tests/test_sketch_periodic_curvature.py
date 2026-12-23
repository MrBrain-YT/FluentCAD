"""Signed periodic curvature edits respect the closed native fit-point seam."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.constraints import fit_spline
from UI.model.sketch_fit_geometry import local_fit_curve, transform_fit_geometry
from UI.model.sketch_fit_periodic import toggle_fit_spline_closed
from UI.model.sketch_fit_periodic_basis import curve_with_periodic_derivatives
from UI.model.sketch_fit_periodic_curvature import (
    PERIODIC_FIT_CURVATURES, PERIODIC_FIT_CURVATURES_ARCHIVE, current_periodic_curvature, periodic_curvature_graph,
)
from UI.model.sketch_fit_periodic_tangent import PERIODIC_FIT_TANGENTS, periodic_tangent_graph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_tangent_basis import signed_curvature
from test_sketch_periodic_tangent import PERIOD, POINTS, STATIONS, periodic_fixture


class ExactPeriodicCurvatureTest(unittest.TestCase):
    def test_seam_curvature_and_neighbor_tangent_share_exact_c2_interpolation(self):
        base = fit_spline(list(POINTS.values()), STATIONS, closed=True, period=PERIOD)
        seam = base(0., 1)*1.05
        last = base(STATIONS[5], 1)*.94
        desired_seam = .22
        desired_last = .11
        adjusted = curve_with_periodic_derivatives(base, [(0,seam),(5,last)], [(0,desired_seam),(5,desired_last)])
        np.testing.assert_allclose(adjusted(STATIONS), list(POINTS.values()), atol=2.e-9)
        np.testing.assert_allclose(adjusted(0.,1), seam, atol=2.e-9)
        np.testing.assert_allclose(adjusted(STATIONS[5],1), last, atol=2.e-9)
        self.assertAlmostEqual(signed_curvature(adjusted(0.,1),adjusted(0.,2))[0], desired_seam, places=9)
        self.assertAlmostEqual(signed_curvature(adjusted(STATIONS[5],1),adjusted(STATIONS[5],2))[0], desired_last, places=9)
        for order in range(3):
            np.testing.assert_allclose(adjusted(0.,order), adjusted(np.nextafter(PERIOD,0.),order), atol=2.e-8)
            np.testing.assert_allclose(adjusted(3.2,order), base(3.2,order), atol=1.e-9)

    def test_target_survives_tangent_change_and_preserves_the_original_named_pad(self):
        graph, sketch, pad = periodic_fixture()
        original = current_periodic_curvature(graph, sketch.id, 0, 0)
        target = original + .07
        curve = fit_spline(list(POINTS.values()), STATIONS, closed=True, period=PERIOD)
        edited = periodic_curvature_graph(graph, sketch.id, 0, 0, target)
        self.assertAlmostEqual(current_periodic_curvature(edited, sketch.id, 0, 0), target, places=8)
        modified = periodic_tangent_graph(edited, sketch.id, 0, 0, curve(0.,1)*1.1)
        self.assertAlmostEqual(current_periodic_curvature(modified, sketch.id, 0, 0), target, places=8)
        self.assertEqual(modified.body_names, graph.body_names)
        self.assertEqual(modified.feature_step(pad.id), pad)
        self.assertEqual(modified.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        self.assertNotAlmostEqual(modified.latest_solid.volume, graph.latest_solid.volume)
        remove = periodic_curvature_graph(modified, sketch.id, 0, 0, remove=True)
        self.assertIn(PERIODIC_FIT_TANGENTS, remove.results[sketch.id].entities[0])
        self.assertNotIn(PERIODIC_FIT_CURVATURES, remove.results[sketch.id].entities[0])
        self.assertNotAlmostEqual(current_periodic_curvature(remove, sketch.id, 0, 0), target)

    def test_archive_live_handles_cannot_be_downgraded_to_tangent_only(self):
        graph, sketch, _ = periodic_fixture()
        target = current_periodic_curvature(graph, sketch.id, 0, 0) + .07
        edited = periodic_curvature_graph(graph, sketch.id, 0, 0, target)
        with TemporaryDirectory() as directory:
            exact, downgraded = Path(directory,'periodic-curvature.fcad'),Path(directory,'old.fcad')
            save_snapshot(exact, edited.latest_solid, [], [], feature_graph=edited)
            with ZipFile(exact) as source, ZipFile(downgraded,'w') as result:
                manifest = json.loads(source.read('manifest.json'))
                self.assertEqual(manifest['version'], PERIODIC_FIT_CURVATURES_ARCHIVE)
                manifest['version'] -= 1
                for name in source.namelist():
                    result.writestr(name, json.dumps(manifest) if name=='manifest.json' else source.read(name))
            with self.assertRaisesRegex(ValueError, 'periodic fit curvature archive'):
                load_snapshot(downgraded)
            loaded = load_snapshot(exact, include_feature_graph=True)[-1]
        self.assertAlmostEqual(current_periodic_curvature(loaded, sketch.id, 0, 0), target, places=8)
        self.assertAlmostEqual(loaded.latest_solid.volume, edited.latest_solid.volume, places=8)
        entry = loaded.feature_step(sketch.id).parameters['entities'][0]
        transform_fit_geometry(entry,set(POINTS),angle=90.,factor=3.)
        self.assertAlmostEqual(entry[PERIODIC_FIT_CURVATURES][0],target/3.)
        self.assertTrue(all(value is None for value in entry[PERIODIC_FIT_CURVATURES][1:]))

    def test_bad_slots_and_open_toggle_do_not_silently_change_periodic_geometry(self):
        graph, sketch, _ = periodic_fixture(extrude=False)
        target = current_periodic_curvature(graph, sketch.id, 0, 0)+.06
        edited = periodic_curvature_graph(graph, sketch.id, 0, 0, target)
        with self.assertRaisesRegex(ValueError, 'Remove periodic curvature targets'):
            toggle_fit_spline_closed(edited, sketch.id, 0)
        for value in (True, float('nan'), 1.e6):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError,'finite signed curvature'):
                periodic_curvature_graph(edited, sketch.id, 0, 0, value)
        entity = edited.results[sketch.id].entities[0]
        resolved = local_fit_curve(list(POINTS.values()), entity)
        np.testing.assert_allclose(resolved(STATIONS), list(POINTS.values()), atol=1.e-8)


class PeriodicCurvatureViewportTest(unittest.TestCase):
    def test_seam_grip_uses_wrapped_neighbors_and_keeps_a_preexisting_tangent(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager
        from test_sketch_fit_tangent import TangentPointer

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        base, sketch, _ = periodic_fixture(extrude=False)
        tangent = fit_spline(list(POINTS.values()), STATIONS, closed=True, period=PERIOD)(0.,1)*1.04
        graph = periodic_tangent_graph(base, sketch.id, 0, 0, tangent)
        plotter = pv.Plotter(off_screen=True, window_size=(640,480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 8.
        plotter.show(auto_close=False)
        widget = TangentPointer(manager)
        self.addCleanup(widget.close)
        widget.show()
        app.processEvents()
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager, owner.window = manager, widget
        owner.start_sketch_move_command = lambda: None

        def command(label):
            manager.set_history_selection([('point', 'p0')])
            menu = QtWidgets.QMenu(widget)
            owner.add_sketch_context_items(menu)
            next(action for action in menu.actions() if action.text() == label).trigger()

        def pixel(position):
            plotter.renderer.SetWorldPoint(*position, 1.)
            plotter.renderer.WorldToDisplay()
            x,y,_ = plotter.renderer.GetDisplayPoint()
            return QtCore.QPoint(round(x), round(widget.height()-1-y))

        before = graph.to_data()
        for grip_index, accept in ((0,False),(1,True)):
            command('Activate Curvature Handle')
            session = manager.sketch_modifier
            self.assertTrue(session.periodic)
            self.assertGreater(session.width,.1)
            self.assertEqual(session.station,0)
            grip = session.tips.mesh.points[grip_index].copy()
            shift = np.r_[session.normal,0.] * (.18 if accept else -.19)
            QtTest.QTest.mousePress(widget, QtCore.Qt.LeftButton,pos=pixel(grip))
            QtTest.QTest.mouseMove(widget,pixel(grip+shift),10)
            self.assertTrue(session.curve.visible)
            samples = session.curve.mesh.points
            self.assertLess(np.linalg.norm(samples[0]-samples[-1]),2.e-7)
            self.assertEqual(manager.history_edit_graph.to_data(),before)
            if accept:
                previewed = session.key[0]
                self.assertGreater(previewed,session.initial)
                QtTest.QTest.mouseRelease(widget,QtCore.Qt.LeftButton,pos=pixel(grip+shift))
            else:
                QtTest.QTest.keyClick(widget,QtCore.Qt.Key_Escape)
                self.assertFalse(manager._constraint_changes)
            self.assertFalse(session.hidden)
            self.assertIsNone(manager.sketch_modifier)
        result = manager.history_edit_graph
        self.assertAlmostEqual(current_periodic_curvature(result,sketch.id,0,0),previewed,places=8)
        np.testing.assert_allclose(result.results[sketch.id].entities[0][PERIODIC_FIT_TANGENTS][0],tangent,atol=1.e-9)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_numeric_periodic_target_two_step_preview_and_cancel_on_named_pad(self):
        from unittest.mock import patch

        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, pad = periodic_fixture()
        plotter = pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        manager.start_history_sketch(sketch.id)
        owner=LayoutManager.__new__(LayoutManager)
        owner.action_manager=manager
        owner.window=QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        target=current_periodic_curvature(graph,sketch.id,0,0)+.05

        class Input:
            def getText(self, parent, title, label, *, text):
                return f'{target:.12g}', True

        owner.panel_inputs=Input()
        before=graph.to_data()
        with patch.object(QtWidgets.QMessageBox,'question',return_value=QtWidgets.QMessageBox.No):
            self.assertFalse(owner.edit_fit_curvature(0,0,'p0',periodic=True))
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        with patch.object(QtWidgets.QMessageBox,'question',return_value=QtWidgets.QMessageBox.Yes):
            self.assertTrue(owner.edit_fit_curvature(0,0,'p0',periodic=True))
        modified=manager.history_edit_graph
        self.assertAlmostEqual(current_periodic_curvature(modified,sketch.id,0,0),target,places=8)
        self.assertEqual(modified.feature_step(pad.id),pad)
        self.assertEqual(modified.results[sketch.id].profile_keys,graph.results[sketch.id].profile_keys)
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
