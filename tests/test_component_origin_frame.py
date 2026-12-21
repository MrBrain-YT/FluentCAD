"""Component origins follow authored poses, never a body's center or a guess."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.component_origin_scene import origin_mesh
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_origin_frame import ComponentOriginFrames, ORIGIN_PARTS, validate_component_origins
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture, placed


class OriginFrameModelTest(unittest.TestCase):
    def test_native_origin_starts_at_root_and_tracks_only_explicit_component_pose(self):
        graph, component, _ = fixture()
        identity = graph.results[component.id].occurrence.identity
        self.assertEqual(tuple(ComponentOriginFrames(graph).frame(identity).position), (0., 0., 0.))
        moved, _ = placed(graph, component, (6., 11., -4.))
        pose = ComponentOriginFrames(moved).frame(identity)
        np.testing.assert_allclose(tuple(pose.position), (6., 11., -4.), atol=1e-8)
        move = Feature.create('Body move relative to its component', 'move',
                              {'translation': [40., 0., 0.], 'copy': False}, moved.latest_solid_id)
        adjusted = moved.inserting(len(moved.features), [move])
        np.testing.assert_allclose(tuple(ComponentOriginFrames(adjusted).frame(identity).position),
                                   tuple(pose.position), atol=1e-8)

    def test_external_origin_uses_saved_instance_frame_and_correct_plane(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / 'Part.fcad'
            prim = Feature.create('Box far from origin', 'primitive', {
                'type': 'box', 'dimensions': [8, 11, 6], 'position': [35, 40, 0],
            })
            native = FeatureGraph([prim])
            save_snapshot(source, native.latest_solid, [], [], feature_graph=native)
            imported, _ = prepare_external_insert(FeatureGraph(), read_external_revision(source),
                                                   (9., 7., 4.), (0, 0, 90))
            witness, = ComponentOriginFrames(imported).roots
            pose = ComponentOriginFrames(imported).frame(witness)
            np.testing.assert_allclose(tuple(pose.position), (9., 7., 4.), atol=1e-8)
            mesh = origin_mesh(pose, 'X', 5.)
            np.testing.assert_allclose(mesh.points[0], (9., 7., 4.), atol=1e-7)
            np.testing.assert_allclose(mesh.points[-1], (9., 12., 4.), atol=1e-7)
            plane = origin_mesh(pose, 'XY', 5.)
            np.testing.assert_allclose(plane.points[:, 2], 4., atol=1e-7)

    def test_visibility_own_version_never_changes_brep_or_document_intent(self):
        graph, component, _ = fixture()
        identity = graph.results[component.id].occurrence.identity
        original = graph.to_data()
        self.assertEqual(validate_component_origins({identity: ['YZ', 'point']}), {identity: ['point', 'YZ']})
        with self.assertRaisesRegex(ValueError, 'visibility'):
            validate_component_origins({identity: ['X', 'X']})
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Origin.fcad'
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph,
                          view={'component_origins': {identity: ['X', 'YZ']}})
            with ZipFile(file) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], 311)
            reopened, view = load_snapshot(file, include_feature_graph=True, include_view=True)[-2:]
            self.assertEqual(reopened.to_data(), original)
            self.assertEqual(view['component_origins'], {identity: ['X', 'YZ']})


class ComponentOriginBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_origin_eyes_draw_at_current_pose_and_respect_visibility(self):
        graph, component, _ = fixture()
        identity = graph.results[component.id].occurrence.identity
        view = pv.Plotter(off_screen=True)
        self.addCleanup(view.close)
        manager = ActionManager(view)
        manager.install_parametric_graph(graph, reset_history=True)
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.refresh(manager)
        row = browser.object_rows['component', identity]
        folder = browser._component_origin_folder(row)
        self.assertEqual(folder.text(0), 'Origin')
        self.assertEqual(folder.childCount(), len(ORIGIN_PARTS))
        self.assertIsNotNone(browser._component_body_folder(row))
        self.assertFalse(browser.component_origin_scene.actors)
        folder.setCheckState(0, QtCore.Qt.Checked)
        self.assertEqual(set(browser.component_origin_scene.actors), {(identity, key) for key in ORIGIN_PARTS})
        self.assertEqual(browser.component_origin_snapshot(), {identity: list(ORIGIN_PARTS)})
        native = browser.component_origin_scene.actors[identity, 'X']
        self.assertFalse(native.GetPickable())
        self.assertFalse(native.GetUseBounds())

        next_graph, _ = placed(graph, component, (4., 7., 2.))
        manager.install_parametric_graph(next_graph, preserve_camera=True)
        moved_actor = browser.component_origin_scene.actors[identity, 'X']
        self.assertIsNot(moved_actor, native)
        points = pv.wrap(moved_actor.GetMapper().GetInput()).points
        np.testing.assert_allclose(points[0], (4., 7., 2.), atol=1e-7)
        manager.set_hidden_object_categories({'origin'})
        self.assertFalse(moved_actor.GetVisibility())
        manager.set_hidden_object_categories(set())
        self.assertTrue(moved_actor.GetVisibility())
        browser.set_component_origins_suspended(True)
        self.assertFalse(browser.component_origin_scene.actors)
        self.assertEqual(browser.component_origin_snapshot(), {identity: list(ORIGIN_PARTS)})
        browser.set_component_origins_suspended(False)
        self.assertTrue(browser.component_origin_scene.actors)

        row = browser.object_rows['component', identity]
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertFalse(browser.component_origin_scene.actors)
        self.assertEqual(browser.component_origin_snapshot(), {identity: list(ORIGIN_PARTS)})
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertTrue(browser.component_origin_scene.actors)
        browser.reset_visibility()
        self.assertFalse(browser.component_origin_scene.actors)
        self.assertFalse(browser.component_origin_snapshot())


if __name__ == '__main__':
    unittest.main()
