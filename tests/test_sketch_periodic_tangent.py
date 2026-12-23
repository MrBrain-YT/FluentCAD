"""Native C2 handles on a closed fit spline, including the authored seam."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.constraints import fit_spline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.profiles import indexed_sketch_edges
from UI.model.sketch_fit_geometry import local_fit_curve, transform_fit_geometry
from UI.model.sketch_fit_insert import insert_fit_point
from UI.model.sketch_fit_periodic import toggle_fit_spline_closed
from UI.model.sketch_fit_periodic_basis import curve_with_periodic_tangents
from UI.model.sketch_fit_periodic_tangent import (
    PERIODIC_FIT_TANGENTS, PERIODIC_FIT_TANGENTS_ARCHIVE, periodic_tangent_graph, periodic_tangent_source,
)
from UI.model.snapshot import load_snapshot, save_snapshot


POINTS = {'p0': [5., 0.], 'p1': [3., 3.5], 'p2': [-1.2, 4.1],
          'p3': [-4., .8], 'p4': [-2.2, -3.], 'p5': [2.6, -3.6]}
STATIONS = [0., 1.4, 2.7, 3.9, 5.5, 7.]
PERIOD = 8.75


def periodic_fixture(*, extrude=True):
    plane = Feature.create('Closed spline plane', 'datum_plane', {'origin': [6., -7., 2.]})
    sketch = Feature.create('Periodic profile', 'planar_sketch', {
        'points': POINTS,
        'entities': [{'type':'fit_spline', 'points':list(POINTS), 'fit_closed':True,
                      'fit_parameters':STATIONS, 'fit_period':PERIOD}],
    }, plane.id)
    graph = FeatureGraph([plane, sketch])
    if not extrude:
        return graph, sketch, None
    named = ActionManager.profile_selection_parameters(graph.results[sketch.id], 0)
    pad = Feature.create('Periodic loop extrusion', 'extrude',
                         {**named, 'distance':2.5, 'along_sketch_normal':True}, sketch.id)
    return graph.inserting(len(graph.features), [pad]), sketch, pad


class PeriodicTangentBasisTest(unittest.TestCase):
    def test_nonuniform_seam_preserves_position_and_first_two_derivatives_across_the_wrap(self):
        base = fit_spline(list(POINTS.values()), STATIONS, closed=True, period=PERIOD)
        first = base(0., 1) * .92 + np.array([.2, -.1])
        last = base(STATIONS[-1], 1) * 1.08
        curve = curve_with_periodic_tangents(base, [(0, first), (5, last)])
        self.assertEqual(curve.extrapolate, 'periodic')
        np.testing.assert_allclose(curve(STATIONS), list(POINTS.values()), atol=2.e-9)
        np.testing.assert_allclose(curve(0., 1), first, atol=2.e-9)
        np.testing.assert_allclose(curve(STATIONS[-1], 1), last, atol=2.e-9)
        for order in (0, 1, 2):
            np.testing.assert_allclose(curve(np.nextafter(PERIOD, 0.), order), curve(0., order), atol=2.e-8)
            np.testing.assert_allclose(curve(-.04, order), curve(PERIOD-.04, order), atol=2.e-8)
            np.testing.assert_allclose(curve(3.2, order), base(3.2, order), atol=2.e-9)

    def test_neutral_slots_do_not_make_additional_knots_and_invalid_indices_refuse(self):
        base = fit_spline(list(POINTS.values()), STATIONS, closed=True, period=PERIOD)
        self.assertIs(curve_with_periodic_tangents(base, [(0, base(0.,1))]), base)
        with self.assertRaisesRegex(ValueError, 'distinct authored'):
            curve_with_periodic_tangents(base, [(0,[0., 1.]),(0,[1.,1.])])
        with self.assertRaisesRegex(ValueError, 'distinct authored'):
            curve_with_periodic_tangents(base, [(6,[0., 1.])])


class PeriodicTangentProfileTest(unittest.TestCase):
    def test_seam_handle_keeps_extrude_and_all_topological_span_keys(self):
        original, sketch, pad = periodic_fixture()
        region = original.results[sketch.id]
        _, _, base, _ = periodic_tangent_source(original, sketch.id, 0, 0)
        want = base(0., 1)*.86 + np.array([.18, .1])
        edited = periodic_tangent_graph(original, sketch.id, 0, 0, want)
        self.assertEqual(edited.feature_step(pad.id), pad)
        self.assertEqual(edited.body_names, original.body_names)
        result = edited.results[sketch.id]
        self.assertEqual(result.profile_keys, region.profile_keys)
        edges = indexed_sketch_edges(result.tools[0], tuple(result.plane.z_dir))
        self.assertEqual([name for name,_ in edges], list(range(len(POINTS))))
        self.assertEqual(edges[0][1].geom_type, cad.GeomType.BSPLINE)
        self.assertEqual(edges[-1][1].geom_type, cad.GeomType.BSPLINE)
        for (_, first), (_, second) in zip(edges, (*edges[1:], edges[0]), strict=True):
            self.assertLess((first.position_at(1.)-second.position_at(0.)).length, 2.e-7)
            self.assertLess((first.tangent_at(1.)-second.tangent_at(0.)).length, 2.e-7)
        curve = local_fit_curve(list(POINTS.values()), result.entities[0])
        np.testing.assert_allclose(curve(0., 1), want, atol=1.e-9)
        self.assertNotAlmostEqual(edited.latest_solid.volume, original.latest_solid.volume)
        removed = periodic_tangent_graph(edited, sketch.id, 0, 0, remove=True)
        self.assertEqual(removed.feature_step(sketch.id), sketch)
        self.assertAlmostEqual(removed.latest_solid.volume, original.latest_solid.volume, places=7)

    def test_exact_archive_period_and_tangents_survive_reopen_and_case_rejects_legacy_header(self):
        graph, sketch, _ = periodic_fixture()
        _, _, base, _ = periodic_tangent_source(graph, sketch.id, 0, 0)
        edited = periodic_tangent_graph(graph, sketch.id, 0, 0, base(0.,1)*.94)
        edited = periodic_tangent_graph(edited, sketch.id, 0, 4, base(STATIONS[4],1)*1.04)
        with TemporaryDirectory() as temp:
            file, downgraded = Path(temp,'periodic-tangent.fcad'), Path(temp, 'wrong-version.fcad')
            save_snapshot(file, edited.latest_solid, [], [], feature_graph=edited)
            with ZipFile(file) as src, ZipFile(downgraded, 'w') as dest:
                data = json.loads(src.read('manifest.json'))
                self.assertEqual(data['version'], PERIODIC_FIT_TANGENTS_ARCHIVE)
                data['version'] = 38
                for member in src.namelist():
                    dest.writestr(member, json.dumps(data) if member == 'manifest.json' else src.read(member))
            with self.assertRaisesRegex(ValueError, 'periodic fit tangent archive'):
                load_snapshot(downgraded)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(restored.feature_step(sketch.id), edited.feature_step(sketch.id))
        self.assertEqual(restored.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        self.assertAlmostEqual(restored.latest_solid.volume, edited.latest_solid.volume, places=7)
        entity = restored.feature_step(sketch.id).parameters['entities'][0]
        original = np.asarray(entity[PERIODIC_FIT_TANGENTS][0])
        transform_fit_geometry(entity, set(POINTS), angle=90., factor=2.)
        np.testing.assert_allclose(entity[PERIODIC_FIT_TANGENTS][0], [-2.*original[1], 2.*original[0]], atol=1.e-9)
        self.assertIsNone(entity[PERIODIC_FIT_TANGENTS][1])

    def test_active_closed_handles_block_changes_that_would_reassign_the_authored_slots(self):
        graph, sketch, _ = periodic_fixture(extrude=False)
        edited = periodic_tangent_graph(graph, sketch.id, 0, 0)
        before = edited.to_data()
        with self.assertRaisesRegex(ValueError, 'Deactivate periodic tangent'):
            insert_fit_point(edited, sketch.id, 0, 0, .5)
        with self.assertRaisesRegex(ValueError, 'Deactivate periodic tangent'):
            toggle_fit_spline_closed(edited, sketch.id, 0)
        with self.assertRaises(ValueError):
            periodic_tangent_graph(edited, sketch.id, 0, 0, [-30., -10.])
        self.assertEqual(edited.to_data(), before)


class PeriodicTangentViewportTest(unittest.TestCase):
    def test_named_seam_scalar_length_and_direction_real_dialog_are_undoable(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, pad = periodic_fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(560, 440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.start_history_sketch(sketch.id)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        reports = []
        owner.report_status = reports.append
        wanted = fit_spline(list(POINTS.values()), STATIONS, closed=True, period=PERIOD)(0., 1) *1.12
        applied = iter((QtWidgets.QDialog.Rejected, QtWidgets.QDialog.Accepted))

        class Input:
            def exec_dialog(self, panel):
                panel.findChild(QtWidgets.QDoubleSpinBox, 'tangentDirection').setValue(
                    float(np.degrees(np.arctan2(wanted[1],wanted[0]))))
                panel.findChild(QtWidgets.QDoubleSpinBox, 'tangentLength').setValue(float(np.linalg.norm(wanted)/3.))
                return next(applied)

        owner.panel_inputs = Input()
        self.assertFalse(owner.edit_fit_tangent(0, 0, precise=True, periodic=True))
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(owner.edit_fit_tangent(0, 0, precise=True, periodic=True), reports)
        edited = manager.history_edit_graph
        self.assertEqual(edited.feature_step(pad.id), pad)
        np.testing.assert_allclose(edited.results[sketch.id].entities[0][PERIODIC_FIT_TANGENTS][0], wanted, atol=2.e-8)
        self.assertEqual(edited.results[sketch.id].profile_keys, graph.results[sketch.id].profile_keys)
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), edited.to_data())

    def test_context_seam_handle_drag_preview_cancel_apply_and_deactivate(self):
        from unittest.mock import patch

        from PySide6 import QtCore, QtTest, QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.model.sketch_fit_tangent_session import HANDLE_SCALE
        from test_sketch_fit_tangent import TangentPointer

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        original, sketch, _ = periodic_fixture(extrude=False)
        plotter = pv.Plotter(off_screen=True, window_size=(640,480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=original)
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
        owner.report_status = self.fail
        owner.start_sketch_move_command = lambda: None

        def command(label):
            manager.set_history_selection([('point', 'p0')])
            menu = QtWidgets.QMenu(widget)
            owner.add_sketch_context_items(menu)
            next(action for action in menu.actions() if action.text() == label).trigger()

        def pixel(position):
            plotter.renderer.SetWorldPoint(*position, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            return QtCore.QPoint(round(x), round(widget.height() - 1 - y))

        prior = original.to_data()
        for accept in (False, True):
            command('Activate Tangent Handle')
            session = manager.sketch_modifier
            self.assertTrue(session.periodic)
            self.assertEqual(session.end, 0)
            grip = np.array(session.tip.GetPosition())
            np.testing.assert_allclose(grip, manager.get_global_pos_in_sketch(
                np.asarray(POINTS['p0']) + HANDLE_SCALE*session.initial), atol=1.e-8)
            change = np.array([.13, -.22, 0.])
            QtTest.QTest.mousePress(widget, QtCore.Qt.LeftButton, pos=pixel(grip))
            QtTest.QTest.mouseMove(widget, pixel(grip+change), 10)
            self.assertTrue(session.dragging)
            self.assertIsNotNone(session.curve_actor)
            self.assertEqual(manager.history_edit_graph.to_data(), prior)
            if accept:
                QtTest.QTest.mouseRelease(widget, QtCore.Qt.LeftButton, pos=pixel(grip+change))
                self.assertIsNone(manager.sketch_modifier)
                self.assertEqual(len(manager._constraint_changes), 1)
            else:
                QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
                self.assertFalse(manager._constraint_changes)
        result = manager.history_edit_graph.results[sketch.id]
        np.testing.assert_allclose(result.entities[0][PERIODIC_FIT_TANGENTS][0], session.initial+3.*change[:2], atol=.16)
        self.assertTrue(result.entities[0]['fit_closed'])
        self.assertEqual(result.profile_keys, original.results[sketch.id].profile_keys)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), prior)
        self.assertTrue(manager.redo_solid())
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            command('Deactivate Tangent Handle')
        self.assertEqual(manager.history_edit_graph.to_data(), prior)
