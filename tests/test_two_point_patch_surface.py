"""Two actual native OCC interior constraints, independently validated."""

from dataclasses import replace
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
from OCP.GeomAbs import GeomAbs_C0
from OCP.TopoDS import TopoDS
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from test_point_patch_surface import model as source_model, point_args
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.point_patch_dialog import TwoPointPatchDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (POINT_PATCH_TOLERANCE_MM, TWO_POINT_PATCH_KIND, SurfaceBody,
                                   TwoPointPatchBody, patch_two_interior_points)


SADDLE = [(-2., 0., .5), (2., 0., -.5)]
SAME_SIDE = [(-2., 0., .5), (2., 0., .6)]
CONFLICT = [(-1., 0., 1.), (1., 0., -1.)]


def model(*, stock=False):
    graph, boundary, _original_datums = source_model()
    if stock:
        solid = Feature.create('Existing solid', 'primitive', {'type': 'box', 'dimensions': [2., 2., 2.]})
        graph = graph.inserting(0, [solid])
    points = [Feature.create(name, 'datum_point', point_args(value))
              for name, value in zip(('First', 'Second', 'Alternative', 'Outside'),
                                     (*SADDLE, SAME_SIDE[1], (6., 0., .3)))]
    return graph.inserting(len(graph.features), points), boundary, points


def operation(boundary, first, second):
    return Feature.create('Two-Point Patch', TWO_POINT_PATCH_KIND, {'point_ids': [first.id, second.id]}, boundary.id)


class TwoPointPatchModelTest(unittest.TestCase):
    def test_opposite_and_same_side_true_fitted_result_preserves_exact_boundary_and_datum_changes(self):
        graph, boundary, (first, second, alt, _outside) = model()
        original = graph.results[boundary.id].face
        evidence = _brep(original)
        features = [operation(boundary, first, item) for item in (second, alt)]
        built = graph.inserting(len(graph.features), features)
        self.assertEqual(feature_dependencies(features[0]), {boundary.id, first.id, second.id})
        self.assertIsNone(built.latest_solid)
        for step, coords in zip(features, (SADDLE, SAME_SIDE)):
            output = built.results[step.id]
            face = output.face
            self.assertIsInstance(output, TwoPointPatchBody)
            self.assertEqual(face.geom_type, cad.GeomType.BSPLINE)
            self.assertTrue(face.is_valid and face.outer_wire().is_closed)
            self.assertFalse(face.inner_wires())
            self.assertEqual(sorted(round(edge.length, 8) for edge in face.edges()), [8., 8., 10., 10.])
            self.assertTrue(all(edge.geom_type == cad.GeomType.LINE for edge in face.edges()))
            self.assertAlmostEqual(face.normal_at(.5, .5).Z, 1., delta=.15)
            self.assertLess(output.kernel_g0_error_mm, POINT_PATCH_TOLERANCE_MM)
            for xyz, recorded in zip(coords, output.point_errors_mm):
                measured = face.distance_to(cad.Vertex(*xyz))
                self.assertAlmostEqual(recorded, measured, delta=1.e-8)
                self.assertLess(measured, POINT_PATCH_TOLERANCE_MM)
                self.assertGreater(original.distance_to(cad.Vertex(*xyz)), .4)
        self.assertIs(built.results[boundary.id].face, original)
        self.assertEqual(_brep(original), evidence)
        moved_xyz = (2., .2, -.6)
        rebuilt = built.replacing(replace(second, parameters=point_args(moved_xyz)))
        fit = rebuilt.results[features[0].id].face
        self.assertLess(fit.distance_to(cad.Vertex(*moved_xyz)), POINT_PATCH_TOLERANCE_MM)
        self.assertGreater(fit.distance_to(cad.Vertex(*SADDLE[1])), .03)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'two-points.fcad'
            save_snapshot(path, None, [], [], feature_graph=rebuilt,
                          graph_history={'undo': [built.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 24)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(history['undo'], [built.to_data()])
        self.assertLess(reopened.results[features[0].id].face.distance_to(cad.Vertex(*moved_xyz)),
                        POINT_PATCH_TOLERANCE_MM)

    def test_actual_conflicting_saddle_fails_despite_good_kernel_g0(self):
        # Raw native fitting can report G0 below tolerance yet miss points
        # on its *trimmed* face. Reproduce, don't mock, that failure mode.
        plane = cad.Face.make_rect(10., 8.)
        fill = BRepOffsetAPI_MakeFilling(3, 21, 3, False, 1.e-6, 1.e-5, .01, .1, 8, 9)
        for edge in plane.outer_wire().edges():
            fill.Add(edge.wrapped, GeomAbs_C0, True)
        for coords in CONFLICT:
            fill.Add(cad.Vector(coords).to_pnt())
        fill.Build()
        self.assertTrue(fill.IsDone())
        self.assertLess(fill.G0Error(), POINT_PATCH_TOLERANCE_MM)
        result = cad.Face(TopoDS.Face_s(fill.Shape()))
        self.assertTrue(result.is_valid)
        self.assertTrue(all(result.distance_to(cad.Vertex(*point)) > POINT_PATCH_TOLERANCE_MM for point in CONFLICT))
        with self.assertRaisesRegex(ValueError, 'misses the trimmed patch'):
            patch_two_interior_points(SurfaceBody(cad.Face.make_rect(10., 8.)),
                                      *(cad.Vector(point) for point in CONFLICT))

    def test_rejects_duplicate_ids_conflicting_projections_flat_outside_and_missing_point(self):
        graph, boundary, (first, second, alt, outside) = model()
        for pair, reason in (((first, first), 'two distinct'), ((first, outside), 'inside the middle')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                graph.inserting(len(graph.features), [operation(boundary, *pair)])
        feature = operation(boundary, first, second)
        built = graph.inserting(len(graph.features), [feature])
        with self.assertRaisesRegex(ValueError, '15%'):
            built.replacing(replace(second, parameters=point_args((-1.8, 0., -.5))))
        with self.assertRaisesRegex(ValueError, 'off the plane'):
            built.replacing(replace(second, parameters=point_args((2., 0., 0.))))
        with self.assertRaisesRegex(ValueError, 'earlier'):
            built.replacing(replace(feature, parameters={'point_ids': [first.id, 'not-found']}))
        blocked = built.replacing(replace(alt, suppressed=True)).replacing(
            replace(feature, parameters={'point_ids': [first.id, alt.id]}))
        self.assertIn('suppressed', blocked.blocked[feature.id])


class TwoPointPatchRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_two_actual_datums_native_preview_cancel_rebind_history_and_measured_status(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)

        def cleanup():
            browser.command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(cleanup)
        graph, boundary, (first, second, alt, outside) = model()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.render()
        original = scene.actors[boundary.id]
        names = ('interior-point-patch-preview', 'interior-point-patch-target')
        menu = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(menu.deleteLater)
        action = next(item for item in menu.actions() if item.text() == 'Patch Rectangle to Two Interior Points…')

        def select(dialog, choose, *, initial=False, cancel=False):
            one, two = dialog.selectors
            button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            if initial:
                self.assertFalse(button.isEnabled())
                one.setCurrentIndex(one.findData(first.id))
                two.setCurrentIndex(two.findData(first.id))
                self.assertIn('two distinct', dialog.message.text())
                two.setCurrentIndex(two.findData(outside.id))
                self.assertFalse(button.isEnabled())
                self.assertIn('inside the middle', dialog.message.text())
            two.setCurrentIndex(two.findData(choose.id))
            self.assertTrue(button.isEnabled(), dialog.message.text())
            self.assertAlmostEqual(plotter.actors[names[1]].GetMapper().GetInput().GetNumberOfPoints(), 2)
            surface = plotter.actors[names[0]]
            self.assertFalse(surface.GetPickable())
            bounds = surface.GetMapper().GetInput().GetBounds()
            self.assertGreater(bounds[5], .45)
            if choose.id == second.id:
                self.assertLess(bounds[4], -.45)
            key = QtWidgets.QDialogButtonBox.Cancel if cancel else QtWidgets.QDialogButtonBox.Ok
            dialog.buttons.button(key).click()
            return dialog.result()

        with patch.object(TwoPointPatchDialog, 'exec', lambda dialog: select(dialog, second, initial=True, cancel=True)):
            action.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(any(name in plotter.actors for name in names))
        with patch.object(TwoPointPatchDialog, 'exec', lambda dialog: select(dialog, second, initial=True)):
            action.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, TWO_POINT_PATCH_KIND)
        self.assertEqual(feature.parameters['point_ids'], [first.id, second.id])
        self.assertIs(scene.actors[boundary.id], original)
        self.assertIn('Measured point deviations', owner.report_status.call_args.args[0])
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        output = browser._object_menu(browser.groups['Surface Bodies'].child(1))
        self.addCleanup(output.deleteLater)
        self.assertEqual([item.text() for item in output.actions()], ['Edit Two-Point Patch…', 'Isocurve Analysis…', 'Surface Body Pattern…', 'Mirror Surface Body…'])
        with patch.object(TwoPointPatchDialog, 'exec', lambda dialog: select(dialog, alt)):
            output.actions()[0].trigger()
        self.assertEqual(manager.parametric_graph.features[-1].parameters['point_ids'], [first.id, alt.id])
        with patch.object(TwoPointPatchDialog, 'exec', lambda dialog: select(dialog, second)):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['point_ids'], [first.id, alt.id])
        self.assertFalse(any(name in plotter.actors for name in names))
