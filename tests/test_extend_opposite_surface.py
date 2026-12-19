"""Two exact opposite rectangular extensions, one feature transaction."""

from dataclasses import replace
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_extend_surface import model
from test_planar_patch_surface import _brep
from UI.main.content import LayoutManager
from UI.main.extend_opposite_dialog import ExtendOppositeDialog
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (EXTEND_OPPOSITE_SURFACE_KIND, SurfaceBody, extend_opposite_surface_edges,
                                   planar_extend_edge_references, planar_thicken)


def references(surface, source_id):
    edges = planar_extend_edge_references(surface, source_id)
    return (max(edges, key=lambda item: item[0].center().Y)[1],
            min(edges, key=lambda item: item[0].center().Y)[1])


def operation(graph, source):
    first, second = references(graph.results[source.id], source.id)
    return Feature.create('Extend Opposite Edges', EXTEND_OPPOSITE_SURFACE_KIND, {
        'first_edge': first, 'second_edge': second, 'first_distance': 'extra', 'second_distance': 2.,
    }, source.id)


class ExtendOppositeModelTest(unittest.TestCase):
    def test_both_independent_offsets_keep_plane_lineage_and_shape(self):
        graph, source = model()
        original = graph.results[source.id].face
        evidence = _brep(original)
        feature = operation(graph, source)
        built = graph.inserting(len(graph.features), [feature])
        result = built.results[feature.id]
        box = result.face.bounding_box()
        self.assertAlmostEqual(box.min.Y, -6.)
        self.assertAlmostEqual(box.max.Y, 7.)
        self.assertAlmostEqual(box.min.Z, 4.)
        self.assertAlmostEqual(box.max.Z, 4.)
        self.assertAlmostEqual(result.face.area, 130.)
        self.assertEqual(len(result.face.edges()), 4)
        self.assertAlmostEqual(result.face.normal_at().dot(original.normal_at()), 1.)
        self.assertAlmostEqual(planar_thicken(result, 1.).volume, 130.)
        self.assertEqual(feature_dependencies(feature), {source.id})
        self.assertIs(built.results[source.id].face, original)
        self.assertEqual(_brep(original), evidence)
        self.assertIs(built.latest_solid, graph.latest_solid)

        built.set_parameters({'width': '14', 'level': '2', 'extra': '5'})
        self.assertAlmostEqual(built.results[feature.id].face.area, 210.)
        self.assertAlmostEqual(built.results[feature.id].face.bounding_box().min.Y, -6.)
        self.assertAlmostEqual(built.results[feature.id].face.bounding_box().max.Y, 9.)
        self.assertAlmostEqual(built.results[feature.id].face.center().Z, 5.)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'opposite.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 23)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertAlmostEqual(reopened.results[feature.id].face.area, 210.)
        self.assertEqual(history['undo'], [graph.to_data()])

    def test_body_local_witnesses_survive_rotation_and_fail_closed_on_adjacent_edges(self):
        original = SurfaceBody(-cad.Face.make_rect(10., 8., cad.Plane.XY))
        first, second = references(original, 'original')
        moved = cad.Location((5., 4., -3.), (29., -18., 36.))
        relocated = SurfaceBody(original.face.moved(moved))
        params = {'first_edge': first, 'second_edge': second, 'first_distance': 2., 'second_distance': 4.}
        built = extend_opposite_surface_edges(relocated, 'original', params, float)
        self.assertAlmostEqual(built.face.area, 140.)
        self.assertAlmostEqual(built.face.normal_at().dot(relocated.face.normal_at()), 1.)
        strip = built.face.moved(moved.inverse()).bounding_box()
        self.assertAlmostEqual(strip.min.Y, -8.)
        self.assertAlmostEqual(strip.max.Y, 6.)
        self.assertAlmostEqual(strip.min.Z, 0.)
        self.assertAlmostEqual(strip.max.Z, 0.)
        adjacent = next(ref for edge, ref in planar_extend_edge_references(original, 'original') if edge.center().X > 4.9)
        for edge in (adjacent, first):
            with self.assertRaisesRegex(ValueError, 'opposite edges'):
                extend_opposite_surface_edges(relocated, 'original', {**params, 'second_edge': edge}, float)
        with self.assertRaisesRegex(ValueError, 'positive outward'):
            extend_opposite_surface_edges(relocated, 'original', {**params, 'second_distance': 0.}, float)


class ExtendOppositeRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_both_real_edges_and_distances_preview_once_and_roundtrip_undo(self):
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
        original = scene.actors[source.id]
        names = ('opposite-extend-first-edge', 'opposite-extend-second-edge', 'opposite-extend-face-preview')
        refs = references(graph.results[source.id], source.id)
        menu = browser._object_menu(browser.groups['Surface Bodies'].child(0))
        self.addCleanup(menu.deleteLater)
        action = next(item for item in menu.actions() if item.text() == 'Extend Two Opposite Edges…')

        def accept(a, b, *, initial=False, reject=False):
            def interact(dialog):
                indices = [next(i for i in range(combo.count()) if combo.itemData(i) == ref)
                           for combo, ref in zip(dialog.edges, refs)]
                if initial:
                    dialog.preview_button.click()
                    self.assertIn('Select two opposite', dialog.message.text())
                    dialog.edges[0].setCurrentIndex(indices[0])
                    dialog.edges[1].setCurrentIndex(indices[0])
                    dialog.preview_button.click()
                    self.assertIsNone(dialog.candidate)
                    self.assertIn('Adjacent or duplicate', dialog.message.text())
                    dialog.edges[1].setCurrentIndex(indices[1])
                else:
                    self.assertEqual([combo.currentIndex() for combo in dialog.edges], indices)
                for field, value in zip(dialog.distances, (a, b)):
                    field.setText(str(value))
                dialog.preview_button.click()
                self.assertIsNotNone(dialog.candidate, dialog.message.text())
                for name, y in zip(names, (4., -4.)):
                    self.assertAlmostEqual(plotter.actors[name].GetMapper().GetInput().GetCenter()[1], y)
                actor = plotter.actors[names[2]]
                self.assertFalse(actor.GetPickable())
                bounds = actor.GetMapper().GetInput().GetBounds()
                self.assertAlmostEqual(bounds[2], -4. - b)
                self.assertAlmostEqual(bounds[3], 4. + a)
                key = QtWidgets.QDialogButtonBox.Cancel if reject else QtWidgets.QDialogButtonBox.Ok
                dialog.buttons.button(key).click()
                return dialog.result()
            return interact

        with (patch.object(owner, 'exec_viewport_tool', wraps=owner.exec_viewport_tool) as open_panel,
              patch.object(ExtendOppositeDialog, 'exec', accept(2., 4., initial=True, reject=True))):
            action.trigger()
            open_panel.assert_called_once()
            self.assertIsInstance(open_panel.call_args.args[0], ExtendOppositeDialog)
        self.assertFalse(any(name in plotter.actors for name in names))
        self.assertIs(manager.parametric_graph, graph)
        with patch.object(ExtendOppositeDialog, 'exec', accept(2., 4., initial=True)):
            action.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, EXTEND_OPPOSITE_SURFACE_KIND)
        self.assertIs(scene.actors[source.id], original)
        self.assertIn(feature.id, scene.actors)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())

        output = browser._object_menu(browser.groups['Surface Bodies'].child(1))
        self.addCleanup(output.deleteLater)
        edit = next(item for item in output.actions() if item.text() == 'Edit Opposite Edge Extension…')
        with patch.object(ExtendOppositeDialog, 'exec', accept(1., 5.)):
            edit.trigger()
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.bounding_box().min.Y, -9.)
        with patch.object(ExtendOppositeDialog, 'exec', accept(2., 2.)):
            self.assertTrue(owner.timeline_feature_editor(feature, manager.parametric_graph)())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 120.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[feature.id].face.area, 140.)
        self.assertFalse(any(name in plotter.actors for name in names))
