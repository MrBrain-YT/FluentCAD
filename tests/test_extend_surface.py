"""Exact rectangular Extend with stable plane-local selection and UI highlighting."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_offset_surface import _surface
from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (EXTEND_SURFACE_KIND, SurfaceBody, planar_extend_edge_references,
                                   planar_extend_surface, planar_thicken)


def model():
    box = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': ['width', 8., 6.]})
    graph = FeatureGraph([box], {'width': '10', 'level': '1', 'extra': '3'})
    source = _surface(graph, 'level')
    return graph.inserting(1, [source]), source


def extend(graph, source, distance='extra'):
    choices = planar_extend_edge_references(graph.results[source.id], source.id)
    edge = next(ref for candidate, ref in choices if candidate.center().Y > 3.9)
    return Feature.create('Extension', EXTEND_SURFACE_KIND, {'edge': edge, 'distance': distance}, source.id)


class SurfaceExtendModelTest(unittest.TestCase):
    def test_exact_selected_edge_expands_rectangle_and_survives_rebuild_archive(self):
        graph, source = model()
        original = graph.results[source.id].face
        original_brep = _brep(original)
        feature = extend(graph, source)
        built = graph.inserting(2, [feature])
        result = built.results[feature.id]
        self.assertEqual(result.face.geom_type, cad.GeomType.PLANE)
        self.assertEqual(len(result.face.edges()), 4)
        self.assertAlmostEqual(result.face.area, 110.)
        self.assertAlmostEqual(result.face.bounding_box().max.Y, 7.)
        self.assertAlmostEqual(result.face.bounding_box().min.Y, -4.)
        self.assertAlmostEqual(result.face.center().Z, 4.)
        self.assertAlmostEqual(result.face.normal_at().dot(original.normal_at()), 1.)
        self.assertAlmostEqual(planar_thicken(result, 1.).volume, 110.)
        self.assertIs(built.results[source.id].face, original)
        self.assertEqual(_brep(original), original_brep)
        self.assertIs(built.latest_solid, graph.latest_solid)

        built.set_parameters({'width': '14', 'level': '2', 'extra': '5'})
        moved = built.results[feature.id].face
        self.assertAlmostEqual(moved.area, 182.)
        self.assertAlmostEqual(moved.bounding_box().max.Y, 9.)
        self.assertAlmostEqual(moved.center().Z, 5.)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'extend.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[feature.id].face.area, 182.)
        self.assertEqual(history['undo'], [graph.to_data()])

    def test_rotated_source_support_side_and_source_orientation_remain_exact(self):
        source = SurfaceBody(cad.Face.make_rect(10., 8., cad.Plane.XY))
        candidates = planar_extend_edge_references(source, 'plane')
        edge, ref = next((edge, ref) for edge, ref in candidates if edge.center().Y > 3.9)
        transform = cad.Location((2., 3., 4.), (90., 0., 35.))
        rotated = SurfaceBody(source.face.moved(transform))
        result = planar_extend_surface(rotated, 'plane', {'edge': ref, 'distance': 2.}, float)
        expected = cad.Vertex(0., 1., 0.).moved(transform).center()
        self.assertLess((result.face.center() - expected).length, 1.e-7)
        self.assertAlmostEqual(result.face.area, 100.)
        self.assertAlmostEqual(result.face.normal_at().dot(rotated.face.normal_at()), 1.)
        self.assertAlmostEqual(edge.length, 10.)

    def test_non_rectangle_holes_negative_zero_and_forged_edge_rejected(self):
        graph, source = model()
        feature = extend(graph, source)
        built = graph.inserting(2, [feature])
        for distance in (0., -1., 1.e9):
            with self.subTest(distance=distance), self.assertRaisesRegex(ValueError, 'positive outward'):
                built.replacing(replace(feature, parameters={**feature.parameters, 'distance': distance}))
        with self.assertRaisesRegex(ValueError, 'different feature'):
            built.replacing(replace(feature, parameters={**feature.parameters,
                'edge': {**feature.parameters['edge'], 'feature_id': 'other'}}))
        triangle = cad.Face(cad.Wire.make_polygon([(0., 0.), (5., 0.), (2., 2.)]))
        skew = cad.Face(cad.Wire.make_polygon([(0., 0.), (5., 0.), (7., 2.), (2., 2.)]))
        annulus = cad.Face(cad.Wire.make_circle(5.), [cad.Wire.make_circle(1.)])
        for face in (triangle, skew, annulus):
            with self.assertRaisesRegex(ValueError, 'rectangle|four straight'):
                planar_extend_edge_references(SurfaceBody(face), 'other')


class SurfaceExtendRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_edge_selector_highlight_cancel_browser_edit_timeline_and_undo(self):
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
        graph, source = model()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.render()
        choice = planar_extend_edge_references(graph.results[source.id], source.id)
        index = next(i for i, (edge, _) in enumerate(choice) if edge.center().Y > 3.9)
        original = scene.actors[source.id]
        context = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(context.deleteLater)
        action = next(item for item in context.actions() if item.text() == 'Extend Rectangular Surface…')
        preview_name = 'extend-surface-edge-preview'
        band_name = 'extend-surface-band-preview'

        def reject(dialog):
            self.assertEqual(dialog.edge.currentIndex(), 0)
            dialog.edge.setCurrentIndex(index + 1)
            self.assertIn(preview_name, plotter.actors)
            dialog.distance.setText('3')
            dialog.preview_button.click()
            band = plotter.actors[band_name]
            self.assertFalse(band.GetPickable())
            bounds = band.GetMapper().GetInput().GetBounds()
            self.assertAlmostEqual(bounds[2], 4.)
            self.assertAlmostEqual(bounds[3], 7.)
            self.assertIs(manager.parametric_graph, graph)
            dialog.distance.setText('4')
            self.assertNotIn(band_name, plotter.actors)
            dialog.preview_button.click()
            self.assertIn(band_name, plotter.actors)
            return QtWidgets.QDialog.Rejected

        with patch.object(owner, 'exec_viewport_tool', reject):
            action.trigger()
        self.assertNotIn(preview_name, plotter.actors)
        self.assertNotIn(band_name, plotter.actors)
        self.assertIs(manager.parametric_graph, graph)

        def accept(distance, *, initial=False):
            def interact(dialog):
                button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
                if initial:
                    button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('Select an outer edge', dialog.message.text())
                    dialog.edge.setCurrentIndex(index + 1)
                else:
                    self.assertEqual(dialog.edge.currentIndex(), index + 1)
                overlay = plotter.actors[preview_name]
                self.assertFalse(overlay.GetPickable())
                self.assertAlmostEqual(overlay.GetMapper().GetInput().GetCenter()[1], 4.)
                dialog.distance.setText(distance)
                button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                return dialog.result()
            return interact

        with patch.object(owner, 'exec_viewport_tool', accept('3', initial=True)):
            action.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, EXTEND_SURFACE_KIND)
        self.assertIs(scene.actors[source.id], original)
        self.assertIn(feature.id, scene.actors)
        self.assertNotIn(preview_name, plotter.actors)
        self.assertNotIn(band_name, plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        output = browser._object_menu(browser.groups['Surface Bodies'].child(1))
        self.addCleanup(output.deleteLater)
        edit = next(item for item in output.actions() if item.text() == 'Edit Surface Extension…')
        with patch.object(owner, 'exec_viewport_tool', accept('5')):
            edit.trigger()
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 130.)
        with patch.object(owner, 'exec_viewport_tool', accept('4')):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 120.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 130.)
        self.assertNotIn(preview_name, plotter.actors)
        self.assertNotIn(band_name, plotter.actors)
