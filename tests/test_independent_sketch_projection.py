from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints as native_fixture

from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


class IndependentSketchProjectionTest(unittest.TestCase):
    def owner(self, manager):
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        owner.disable_active_tool = manager.stop_sketch_modifier
        owner.update_tool_state = lambda: None

        def show(panel):
            panel.session = manager.sketch_modifier
            panel.show()
            owner.sketch_modifier_panel = panel
            self.addCleanup(panel.close)

        owner.show_sketch_modifier_panel = show
        return owner

    @staticmethod
    def checkbox(panel):
        return next(box for box in panel.findChildren(QtWidgets.QCheckBox) if box.text() == 'Projection Link')

    @staticmethod
    def click(box):
        QtTest.QTest.mouseClick(box, QtCore.Qt.LeftButton, pos=QtCore.QPoint(8, box.height() // 2))

    def test_native_curve_checkbox_exact_circle_cancel_undo_and_independence(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        top = Feature.create('Top plane', 'datum_plane', {'origin': [0, 0, 3]})
        base = Feature.create('Bottom plane', 'datum_plane', {})
        circle = Feature.create('Source circle', 'planar_sketch', {
            'points': {'c': [1, 1]}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': 'r'}],
        }, top.id)
        target = Feature.create('Target', 'planar_sketch', {'entities': []}, base.id)
        graph = FeatureGraph([top, circle, base, target], {'r': 2})
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, target, graph)
        owner = self.owner(manager)
        original = graph.to_data()
        self.assertTrue(owner.start_sketch_link_command('project', 'sketch_curve'))
        panel = owner.sketch_modifier_panel
        check = self.checkbox(panel)
        self.assertTrue(check.isChecked())
        self.click(check)
        hover(3, 1)
        session = manager.sketch_modifier
        self.assertFalse(session.keep_projection_link)
        self.assertEqual(len(session.preview_actors), 1)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertFalse(manager.undo_solid())

        self.assertTrue(owner.start_sketch_link_command('project', 'sketch_curve'))
        panel = owner.sketch_modifier_panel
        self.click(self.checkbox(panel))
        hover(3, 1)
        manager._on_click()
        committed = manager.history_edit_graph
        params = committed.features[-1].parameters
        self.assertFalse(params.get('links'))
        entry, = params['detached_links']
        self.assertEqual(set(entry), {'id', 'geometry'})
        self.assertNotIn(circle.id, str(entry))
        edge_name, edge = committed.results[target.id].detached_edges[0]
        self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.radius, 2.)
        np.testing.assert_allclose(tuple(edge.arc_center), (1, 1, 0), atol=1e-8)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        committed = manager.history_edit_graph
        self.assertEqual(committed.deletion_order(circle.id), [circle])
        key, = committed.results[target.id].profile_keys
        solid = Feature.create('Extrude', 'extrude', {'distance': 2, 'profile_key': key}, target.id)
        graph = FeatureGraph([*committed.features, solid], committed.parameters, previous=committed)
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Independent.fcad'
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        restored.set_parameters({'r': 3.})
        self.assertEqual(restored.results[target.id].profile_keys, (key,))
        self.assertAlmostEqual(restored.results[target.id].detached_edges[0][1].radius, 2.)
        deleted = restored.without_features(restored.deletion_order(circle.id))
        self.assertNotIn(circle.id, deleted.results)
        self.assertAlmostEqual(deleted.results[solid.id].volume, 8 * np.pi)
        self.assertEqual(deleted.results[target.id].detached_edges[0][0], edge_name)

    def test_two_preselected_solid_edges_commit_exact_curve_and_collapsed_point_as_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [4, 5, 3]})
        plane = Feature.create('Plane', 'datum_plane', {})
        target = Feature.create('Empty', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([stock, plane, target])
        shape = graph.results[stock.id]
        vertical = next(i for i, edge in enumerate(shape.edges()) if abs(edge.tangent_at(0).Z) > .99)
        horizontal = next(i for i, edge in enumerate(shape.edges()) if abs(edge.tangent_at(0).Z) < .01)
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, target, graph)
        manager.sketch_link_preselection = {'edge': (stock.id, [make_reference(
            stock.id, shape, 'edge', index, graph.body_names[stock.id]) for index in (vertical, horizontal)])}
        owner = self.owner(manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'edge'))
        panel = owner.sketch_modifier_panel
        self.click(self.checkbox(panel))
        self.assertEqual(len(manager.sketch_modifier.preselected), 2)
        owner.finish_sketch_interaction()
        after = manager.history_edit_graph
        result = after.results[target.id]
        self.assertEqual(len(result.detached_edges), 1)
        self.assertEqual(len(result.detached_points), 1)
        self.assertAlmostEqual(result.detached_edges[0][1].length, shape.edges()[horizontal].length)
        self.assertAlmostEqual(result.detached_points[0].Z, 0.)
        self.assertFalse(result.linked_edges)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertFalse(manager.undo_solid())

    def test_project_filter_switches_between_curves_and_linked_body_silhouettes(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plane = Feature.create('Plane', 'datum_plane', {})
        source = Feature.create('Source', 'rectangle_sketch', {'width': 5, 'height': 3}, plane.id)
        body = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [7., 8., 2.]})
        target = Feature.create('Target', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([plane, source, body, target])
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, target, graph)
        owner = self.owner(manager)
        owner.choose_sketch_link_source = lambda kind, title: {
            'sketch_curve': source.id, 'body': body.id,
        }[kind]
        self.assertTrue(owner.start_sketch_link_command('project', 'sketch_curve'))
        panel = owner.sketch_modifier_panel
        filters = panel.findChild(QtWidgets.QComboBox, 'sketchProjectionFilter')
        check = self.checkbox(panel)
        check.setChecked(False)
        filters.setCurrentIndex(filters.findData('body'))
        self.assertIs(panel.session, manager.sketch_modifier)
        self.assertEqual(panel.session.kind, 'body')
        self.assertEqual(panel.session.source_id, body.id)
        self.assertTrue(panel.session.keep_projection_link)
        self.assertTrue(check.isChecked())
        self.assertFalse(check.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        filters.setCurrentIndex(filters.findData('sketch_curve'))
        self.assertIs(panel.session, manager.sketch_modifier)
        self.assertTrue(check.isEnabled())
        self.assertFalse(check.isChecked())
        self.assertFalse(panel.session.keep_projection_link)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        owner.stop_sketch_modifier()

    def test_link_checkbox_stays_on_by_default_and_only_supported_for_new_edge_or_curve_project(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plane = Feature.create('Plane', 'datum_plane', {})
        source = Feature.create('Source', 'rectangle_sketch', {'width': 5, 'height': 3}, plane.id)
        target = Feature.create('Target', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([plane, source, target])
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, target, graph)
        owner = self.owner(manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'sketch_curve'))
        panel = owner.sketch_modifier_panel
        self.assertTrue(self.checkbox(panel).isChecked())
        edge = next(iter(manager.sketch_modifier.source_curves)).GetMapper().GetInput()
        hover(*edge.points[len(edge.points) // 2][:2])
        manager._on_click()
        result = manager.history_edit_graph.results[target.id]
        self.assertEqual(len(result.linked_edges), 1)
        self.assertFalse(result.detached_edges)
        owner.stop_sketch_modifier()
        self.assertTrue(owner.start_sketch_link_command('include', 'sketch_curve'))
        self.assertFalse(manager.sketch_modifier.independent_projection_available)
        with self.assertRaisesRegex(ValueError, 'only when projecting'):
            manager.sketch_modifier.set_projection_link(False)
        owner.stop_sketch_modifier()
