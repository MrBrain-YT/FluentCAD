"""Browser origin layers locate the same occurrences that a sketch can project."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_occurrence_projection, hidden_component_occurrences
from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.linked_occurrence import edit_linked_offset
from UI.model.sketch_component_origin import origin_choices
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import placed
from test_nested_component_rigid_group import nested_fixture
from test_sketch_linked_instance_origin import placed_copy
from test_sketch_nested_component_origin import ground


class ComponentOriginHierarchyViewTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def browser_for(self, graph):
        plotter = pv.Plotter(off_screen=True, window_size=(520, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.refresh(manager)
        return manager, browser

    def row(self, browser, identity):
        return browser.object_rows['component', identity]

    def assert_origin(self, browser, identity, expected):
        actor = browser.component_origin_scene.actors[identity, 'point']
        point, = pv.wrap(actor.GetMapper().GetInput()).points
        np.testing.assert_allclose(point, expected, atol=1.e-7)
        self.assertFalse(actor.GetUseBounds())
        self.assertFalse(actor.GetPickable())
        return actor

    def test_linked_visual_follows_native_pose_even_if_original_is_hidden(self):
        graph, _, original, copy, identity = placed_copy()
        original_id = original.parameters['occurrence_id']
        graph.edit(copy, parameters={**graph.feature_step(copy).parameters, 'rotation': ['Z', 90.]})
        manager, browser = self.browser_for(graph)
        baseline = graph.to_data()
        left = browser._component_origin_folder(self.row(browser, original_id))
        right = browser._component_origin_folder(self.row(browser, identity))
        self.assertIsNot(left, right)
        self.assertEqual(right.text(0), 'Origin')
        self.assertEqual(right.parent(), self.row(browser, identity))
        self.assertEqual(right.data(0, QtCore.Qt.UserRole), ('component_origin_group', identity))
        self.assertFalse(browser.component_origin_scene.actors)
        browser.set_component_origin_visibility({identity: ['point', 'X'], original_id: ['point']})
        self.assert_origin(browser, original_id, (4., -3., 6.))
        self.assert_origin(browser, identity, (11., 34., 4.))
        actor = browser.component_origin_scene.actors[identity, 'X']
        pts = pv.wrap(actor.GetMapper().GetInput()).points
        direction = pts[-1] - pts[0]
        np.testing.assert_allclose(direction / np.linalg.norm(direction), (0., 1., 0.), atol=1.e-7)
        np.testing.assert_allclose(tuple(ComponentOriginFrames(graph).display_frame(identity).position),
                                   origin_choices(graph, None, None)[copy][3], atol=1.e-8)

        self.row(browser, original_id).setCheckState(0, QtCore.Qt.Unchecked)
        self.assertNotIn((original_id, 'point'), browser.component_origin_scene.actors)
        self.assert_origin(browser, identity, (11., 34., 4.))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        updated = edit_linked_offset(graph, copy, (6., 9., 0.))
        manager.install_parametric_graph(updated, preserve_camera=True)
        self.assert_origin(browser, identity, (9., 13., 6.))
        off = updated.with_suppression([copy], True)
        manager.install_parametric_graph(off, preserve_camera=True)
        self.assertNotIn((identity, 'point'), browser.component_origin_scene.actors)
        self.assertEqual(browser.component_origin_snapshot()[identity], ['point', 'X'])
        manager.install_parametric_graph(off.with_suppression([copy], False), preserve_camera=True)
        self.assert_origin(browser, identity, (9., 13., 6.))

    def test_nested_origin_inherits_visibility_without_clearing_its_own_eye(self):
        graph, _, _, father, parent_identity, child, leaf, _ = nested_fixture()
        ready = ground(ground(graph, child), leaf)
        graph, _ = placed(ready, ready.feature_step(father), (7., 3., 11.))
        index = component_occurrence_projection(graph)[0]
        child_id, leaf_id = (index[key].occurrence.identity for key in (child, leaf))
        station_id = next(item.occurrence.identity for item in index.values() if item.definition.name == 'Station')
        self.assertEqual(hidden_component_occurrences(index, {parent_identity}), {parent_identity, child_id, leaf_id})
        self.assertEqual(hidden_component_occurrences(index, {child_id}), {child_id, leaf_id})
        manager, browser = self.browser_for(graph)

        origin_visibility = {leaf_id: ['point', 'XY'], station_id: ['point']}
        browser.set_component_origin_visibility(origin_visibility)
        self.assert_origin(browser, leaf_id, (7., 3., 11.))
        self.assert_origin(browser, station_id, (0., 0., 0.))
        self.assertEqual(self.row(browser, leaf_id).parent(), self.row(browser, child_id))
        self.assertIsNotNone(browser._component_origin_folder(self.row(browser, leaf_id)))
        plane = browser.component_origin_scene.actors[leaf_id, 'XY']
        self.assertTrue(np.allclose(pv.wrap(plane.GetMapper().GetInput()).points[:, 2], 11.))

        for hidden in (parent_identity, child_id, leaf_id):
            row = self.row(browser, hidden)
            row.setCheckState(0, QtCore.Qt.Unchecked)
            self.assertNotIn((leaf_id, 'point'), browser.component_origin_scene.actors)
            self.assert_origin(browser, station_id, (0., 0., 0.))
            self.assertEqual(browser.component_origin_snapshot(), origin_visibility)
            row.setCheckState(0, QtCore.Qt.Checked)
            self.assert_origin(browser, leaf_id, (7., 3., 11.))

        with TemporaryDirectory() as folder:
            saved = Path(folder, 'Nested origin layers.fcad')
            save_snapshot(saved, graph.latest_solid, [], [], feature_graph=graph,
                          view={'component_origins': browser.component_origin_snapshot()})
            loaded, view = load_snapshot(saved, include_feature_graph=True, include_view=True)[-2:]
            self.assertEqual(view['component_origins'], origin_visibility)
            manager.install_parametric_graph(loaded, reset_history=True)
            browser.set_component_origin_visibility(view['component_origins'])
        node = self.assert_origin(browser, leaf_id, (7., 3., 11.))
        manager.set_hidden_object_categories({'origin'})
        self.assertFalse(node.GetVisibility())
        manager.set_hidden_object_categories(set())
        self.assertTrue(node.GetVisibility())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
