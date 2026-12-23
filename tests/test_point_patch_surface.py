"""Bounded native OCC Patch fitting with one explicit interior construction point."""
from dataclasses import replace
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.panel_inputs import PanelInputs
from UI.main.point_patch_dialog import PointPatchDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (PATCH_KIND, POINT_PATCH_KIND, POINT_PATCH_TOLERANCE_MM,
                                   SurfaceBody, patch_interior_point, planar_thicken)


def point_args(xyz):
    return {'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(xyz)}]}


def model():
    plane = Feature.create('Datum', 'datum_plane', {})
    sketch = Feature.create('Rectangle', 'planar_sketch', {
        'points': {'a': [-5., -4.], 'b': ['width', -4.], 'c': ['width', 4.], 'd': [-5., 4.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, plane.id)
    points = [Feature.create(name, 'datum_point', point_args(value))
              for name, value in (('Primary', (0., 0., .5)), ('Alternative', (1., 1., 1.)), ('Outside', (6., 0., 1.)))]
    graph = FeatureGraph([plane, sketch, *points], {'width': '5'})
    profile_key, = graph.results[sketch.id].profile_keys
    source = Feature.create('Rectangular boundary', PATCH_KIND, {'profile_key': profile_key}, sketch.id)
    return graph.inserting(len(graph.features), [source]), source, points


def fitting(source, point):
    return Feature.create('Point Patch', POINT_PATCH_KIND, {'point_id': point.id}, source.id)


class PointPatchModelTest(unittest.TestCase):
    def test_native_fit_moves_with_datum_and_boundary_preserves_exact_edges(self):
        graph, source, (point, other, _outside) = model()
        source_face = graph.results[source.id].face
        evidence = _brep(source_face)
        feature = fitting(source, point)
        built = graph.inserting(len(graph.features), [feature])
        self.assertEqual(feature_dependencies(feature), {source.id, point.id})
        self.assertIsNone(built.latest_solid)
        first = built.results[feature.id].face
        self.assertEqual(first.geom_type, cad.GeomType.BSPLINE)
        self.assertTrue(first.is_valid)
        self.assertAlmostEqual(source_face.area, 80.)
        self.assertGreater(first.area, 80.)
        self.assertEqual(sorted(round(edge.length, 8) for edge in first.edges()), [8., 8., 10., 10.])
        self.assertTrue(all(edge.geom_type == cad.GeomType.LINE for edge in first.edges()))
        self.assertLess(first.distance_to(cad.Vertex(0., 0., .5)), POINT_PATCH_TOLERANCE_MM)
        self.assertGreater(first.distance_to(cad.Vertex(0., 0., .0)), .4)
        self.assertIs(built.results[source.id].face, source_face)
        self.assertEqual(_brep(source_face), evidence)
        with self.assertRaisesRegex(ValueError, 'planar surface'):
            planar_thicken(built.results[feature.id], 1.)

        moved = built.replacing(replace(point, parameters=point_args((-.5, -.5, -1.))))
        self.assertLess(moved.results[feature.id].face.distance_to(cad.Vertex(-.5, -.5, -1.)), POINT_PATCH_TOLERANCE_MM)
        self.assertGreater(moved.results[feature.id].face.distance_to(cad.Vertex(0., 0., .5)), .9)
        moved.set_parameters({'width': '6'})
        self.assertEqual(max(round(edge.length, 8) for edge in moved.results[feature.id].face.edges()), 11.)
        changed = moved.replacing(replace(feature, parameters={'point_id': other.id}))
        fit = changed.results[feature.id].face
        self.assertLess(fit.distance_to(cad.Vertex(1., 1., 1.)), POINT_PATCH_TOLERANCE_MM)
        self.assertGreater(fit.center().Z, 0.)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'filling.fcad'
            save_snapshot(path, None, [], [], feature_graph=changed,
                          graph_history={'undo': [moved.to_data()], 'redo': []})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertLess(reopened.results[feature.id].face.distance_to(cad.Vertex(1., 1., 1.)), POINT_PATCH_TOLERANCE_MM)
        self.assertEqual(history['undo'], [moved.to_data()])

    def test_guards_invalid_point_and_bad_boundary_without_a_flat_fallback(self):
        graph, source, (point, _other, outside) = model()
        with self.assertRaisesRegex(ValueError, 'inside the middle'):
            graph.inserting(len(graph.features), [fitting(source, outside)])
        built = graph.inserting(len(graph.features), [fitting(source, point)])
        old = built.features[-1]
        for xyz in ((0., 0., 0.), (0., 0., 3.)):
            with self.subTest(xyz=xyz), self.assertRaisesRegex(ValueError, 'off the plane'):
                built.replacing(replace(point, parameters=point_args(xyz)))
        with self.assertRaisesRegex(ValueError, 'earlier'):
            built.replacing(replace(old, parameters={'point_id': source.id}))
        blocked = built.replacing(replace(point, suppressed=True))
        self.assertIn('suppressed', blocked.blocked[old.id])
        annulus = SurfaceBody(cad.Face(cad.Wire.make_circle(5.), [cad.Wire.make_circle(1.)]))
        with self.assertRaisesRegex(ValueError, 'rectangle without holes'):
            patch_interior_point(annulus, cad.Vector(0., 0., 1.))
        thin = SurfaceBody(cad.Face.make_rect(10., 1.))
        with self.assertRaisesRegex(ValueError, 'aspect ratio'):
            patch_interior_point(thin, cad.Vector(0., 0., .1))


class PointPatchRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_live_verified_preview_cancel_and_history_edit_real_browser(self):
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
        graph, source, (point, other, outside) = model()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.render()
        original = scene.actors[source.id]
        previews = ('interior-point-patch-preview', 'interior-point-patch-target')
        menu = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(menu.deleteLater)
        create = next(item for item in menu.actions() if item.text() == 'Patch Rectangle to Interior Point…')

        def choose(dialog, choice, *, invalid_first=False, reject=False):
            button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            if invalid_first:
                self.assertFalse(button.isEnabled())
                dialog.point.setCurrentIndex(dialog.point.findData(outside.id))
                self.assertFalse(button.isEnabled())
                self.assertNotIn(previews[0], plotter.actors)
                self.assertIn(previews[1], plotter.actors)
                self.assertIn('inside the middle', dialog.message.text())
            dialog.point.setCurrentIndex(dialog.point.findData(choice.id))
            self.assertTrue(button.isEnabled(), dialog.message.text())
            fitted = plotter.actors[previews[0]]
            self.assertFalse(fitted.GetPickable())
            self.assertGreater(fitted.GetMapper().GetInput().GetBounds()[5], .4)
            self.assertFalse(plotter.actors[previews[1]].GetPickable())
            if reject:
                return QtWidgets.QDialog.Rejected
            button.click()
            self.assertIsNotNone(dialog.candidate)
            return dialog.result()

        owner.panel_inputs = PanelInputs(owner)
        owner.documents = SimpleNamespace(current=object())
        pinned_document = owner.documents.current

        def switch_document_after_preview(dialog):
            outcome = choose(dialog, point)
            self.assertEqual(dialog.objectName(), 'pointPatchOperationPanel')
            owner.documents.current = object()
            return outcome

        with patch.object(PointPatchDialog, 'exec', side_effect=AssertionError('unexpected native dialog')):
            with patch.object(owner.panel_inputs, 'exec_dialog', side_effect=switch_document_after_preview) as hosted:
                create.trigger()
                hosted.assert_called_once()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(any(name in plotter.actors for name in previews))
        self.assertIn('model changed', owner.report_status.call_args.args[0])
        owner.documents.current = pinned_document
        del owner.panel_inputs, owner.documents

        with patch.object(PointPatchDialog, 'exec', lambda dialog: choose(dialog, point, invalid_first=True, reject=True)):
            create.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(any(name in plotter.actors for name in previews))
        with patch.object(PointPatchDialog, 'exec', lambda dialog: choose(dialog, point)):
            create.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, POINT_PATCH_KIND)
        self.assertEqual(feature.parameters['point_id'], point.id)
        self.assertIs(scene.actors[source.id], original)
        self.assertIn(feature.id, scene.actors)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        menu_out = browser._object_menu(browser.groups['Surface Bodies'].child(1))
        self.addCleanup(menu_out.deleteLater)
        self.assertEqual([item.text() for item in menu_out.actions()], [
            'Edit Point Patch…', 'Restore Outer Trim as Copy…', 'Adjust Polygonal Spline Side…',
            'Trim Spline Surface with Sketch…', 'Split Spline Surface with Sketch…',
            'Continue B-spline Trim Side…', 'Isocurve Analysis…',
            'Surface Body Pattern…', 'Mirror Surface Body…',
        ])
        with patch.object(PointPatchDialog, 'exec', lambda dialog: choose(dialog, other)):
            menu_out.actions()[0].trigger()
        self.assertLess(manager.parametric_graph.results[feature.id].face.distance_to(cad.Vertex(1., 1., 1.)),
                        POINT_PATCH_TOLERANCE_MM)
        with patch.object(PointPatchDialog, 'exec', lambda dialog: choose(dialog, point)):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['point_id'], point.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['point_id'], other.id)
        self.assertFalse(any(name in plotter.actors for name in previews))
