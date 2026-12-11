"""Restore the verified finite ancestor of an existing planar outer cut."""
from dataclasses import replace
import math
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_planar_patch_surface import _brep
from test_split_trim_surface import model as split_model, split_steps
from test_trim_surface import model as trim_model, trim
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import RestoreOuterTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import RESTORE_OUTER_TRIM_KIND, planar_thicken


def restore(trimmed, original):
    return Feature.create('Restore Outer', RESTORE_OUTER_TRIM_KIND,
                          {'ancestor_surface_id': original.id}, trimmed.id)


def notch(*, rectangle=(3.5, -1., 7., 1.)):
    graph, source, cutter, datum = trim_model(rectangle=rectangle)
    clipped = trim(graph, source, cutter)
    return graph.inserting(len(graph.features), [clipped]), source, clipped, cutter


class RestoreOuterModelTest(unittest.TestCase):
    def test_native_notched_annulus_restores_exact_original_domain_and_circular_hole(self):
        graph, source, clipped, cutter = notch()
        original, trimmed = (graph.results[item.id].face for item in (source, clipped))
        witness = _brep(original), _brep(trimmed), _brep(graph.results[cutter.id].profiles[0])
        feature = restore(clipped, source)
        candidate = graph.inserting(len(graph.features), [feature])
        self.assertEqual(feature_dependencies(feature), {source.id, clipped.id})
        result = candidate.results[feature.id].face
        self.assertIsNone(candidate.latest_solid)
        self.assertEqual(result.geom_type, cad.GeomType.PLANE)
        self.assertFalse(result.is_same(original))
        self.assertAlmostEqual(result.area, 24. * math.pi)
        self.assertGreater(result.area, trimmed.area)
        self.assertEqual(len(result.outer_wire().edges()), 1)
        self.assertEqual(len(result.inner_wires()), 1)
        self.assertAlmostEqual(result.outer_wire().edges()[0].radius, 5.)
        self.assertAlmostEqual(result.inner_wires()[0].edges()[0].radius, 1.)
        self.assertAlmostEqual(result.normal_at().dot(original.normal_at()), 1.)
        self.assertAlmostEqual(planar_thicken(candidate.results[feature.id], 2.).volume, 48. * math.pi)
        self.assertIs(candidate.results[source.id].face, original)
        self.assertIs(candidate.results[clipped.id].face, trimmed)
        self.assertEqual((_brep(original), _brep(trimmed), _brep(graph.results[cutter.id].profiles[0])), witness)
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            candidate.replacing(replace(feature, parameters={'ancestor_surface_id': cutter.id}))

        definition = {**cutter.parameters, 'points': {'a': [4.2, -1.], 'b': [7., -1.],
                                                      'c': [7., 1.], 'd': [4.2, 1.]}}
        other = Feature.create('Alternative cutting region', 'planar_sketch', definition, cutter.input_id)
        with_other = candidate.inserting(len(graph.features) - 1, [other])
        key, = with_other.results[other.id].profile_keys
        rebound = with_other.replacing(replace(clipped, parameters={
            **clipped.parameters, 'profiles': [{'sketch_id': other.id, 'profile_key': key}]}))
        self.assertGreater(rebound.results[clipped.id].face.area, trimmed.area)
        self.assertAlmostEqual(rebound.results[feature.id].face.area, original.area)
        self.assertEqual(rebound.features[-1].parameters, feature.parameters)


    def test_rectangular_split_uses_finite_ancestry_and_rebuilds_archives(self):
        graph, source, strip, _plane = split_model()
        near, far = split_steps(graph, source, strip)
        split = graph.inserting(len(graph.features), [near, far])
        feature = restore(far, source)
        built = split.inserting(len(split.features), [feature])
        self.assertAlmostEqual(built.results[feature.id].face.area, 80.)
        built.set_parameters({'width': '12', 'left': '3'})
        self.assertAlmostEqual(built.results[feature.id].face.area, 96.)
        self.assertAlmostEqual(built.results[feature.id].face.bounding_box().max.X, 12.)
        self.assertNotEqual(built.results[far.id].face.area, built.results[feature.id].face.area)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'restore.fcad'
            save_snapshot(path, None, [], [], feature_graph=built,
                          graph_history={'undo': [split.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 22)
            _, _, _, reopened, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(history['undo'], [split.to_data()])
        self.assertAlmostEqual(reopened.results[feature.id].face.area, 96.)

    def test_rejects_hole_only_changed_holes_keep_and_arbitrary_ancestry(self):
        graph, source, cutter, _plane = trim_model()
        clipped = trim(graph, source, cutter)
        built = graph.inserting(len(graph.features), [clipped])
        with self.assertRaisesRegex(ValueError, 'outer boundary was not reduced'):
            built.inserting(len(built.features), [restore(clipped, source)])
        graph, source, clipped, cutter = notch(rectangle=(-.4, -6., .4, 0.))
        self.assertNotEqual(len(graph.results[source.id].face.inner_wires()),
                            len(graph.results[clipped.id].face.inner_wires()))
        with self.assertRaisesRegex(ValueError, 'internal holes changed'):
            graph.inserting(len(graph.features), [restore(clipped, source)])
        with self.assertRaisesRegex(ValueError, 'direct planar Remove Trim'):
            graph.inserting(len(graph.features), [restore(source, source)])
        base, source, cutter, _plane = trim_model()
        keep = trim(base, source, cutter, 'keep')
        built = base.inserting(len(base.features), [keep])
        with self.assertRaisesRegex(ValueError, 'direct planar Remove Trim'):
            built.inserting(len(built.features), [restore(keep, source)])


class RestoreOuterRenderedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_browser_qualified_face_preview_cancel_and_undo(self):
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
        graph, source, clipped, _cutter = notch()

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        plotter.render()
        rows = browser.groups['Surface Bodies']
        original_context = browser._object_menu(rows.child(0))
        self.addCleanup(original_context.deleteLater)
        self.assertNotIn('Restore Outer Trim as Copy…', [item.text() for item in original_context.actions()])
        context = browser._object_menu(rows.child(1))
        self.addCleanup(context.deleteLater)
        action = next(item for item in context.actions() if item.text() == 'Restore Outer Trim as Copy…')
        preview = 'restore-outer-trim-preview'
        originals = dict(scene.actors)

        def interact(dialog, accepted):
            actor = plotter.actors[preview]
            self.assertFalse(actor.GetPickable())
            self.assertAlmostEqual(actor.GetMapper().GetInput().GetBounds()[1], 5., delta=.06)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok if accepted else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()

        with patch.object(RestoreOuterTrimDialog, 'exec', lambda dialog: interact(dialog, False)):
            action.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        with patch.object(RestoreOuterTrimDialog, 'exec', lambda dialog: interact(dialog, True)):
            action.trigger()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, RESTORE_OUTER_TRIM_KIND)
        self.assertEqual(feature.input_id, clipped.id)
        self.assertEqual(feature.parameters['ancestor_surface_id'], source.id)
        self.assertFalse(owner.can_edit_feature(feature))
        self.assertNotIn(preview, plotter.actors)
        self.assertIn(feature.id, scene.actors)
        for identity, actor in originals.items():
            self.assertIs(scene.actors[identity], actor)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, scene.actors)
