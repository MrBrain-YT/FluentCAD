import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as native_fixture

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import resolve_reference
from UI.model.sketch_links import has_sketch_vertex_projection_manifest, make_sketch_link
from UI.model.snapshot import load_snapshot, save_snapshot


def model():
    solid = Feature.create('Source block', 'primitive', {'type': 'box', 'dimensions': ['width', 5, 3]})
    plane = Feature.create('Plane', 'datum_plane', {})
    curve = Feature.create('Source sketch', 'rectangle_sketch', {'width': 2, 'height': 1}, plane.id)
    sketch = Feature.create('Destination', 'planar_sketch', {'entities': []}, plane.id)
    return solid, sketch, FeatureGraph([solid, plane, curve, sketch], {'width': 4.})


def pin_index(shape):
    return max(range(len(shape.vertices())), key=lambda i: tuple(shape.vertices()[i].center()))


class ProjectVertexTest(unittest.TestCase):
    def test_true_pin_project_entities_switch_preview_link_and_native_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock, sketch, graph = model()
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        factory = projection_fixture.IndependentSketchProjectionTest.owner
        owner = factory(self, manager)
        manager.scene_filters = {'body', 'constraint'}  # Neither vertices nor edges in normal Solid selection.
        normal_filters = manager.scene_filters.copy()
        self.assertTrue(owner.start_sketch_link_command('project', 'entities'))
        panel = owner.sketch_modifier_panel
        entities = next(control for control in panel.findChildren(QtWidgets.QComboBox)
                        if control.accessibleName() == 'Entities')
        self.assertEqual([entities.itemText(i) for i in range(entities.count())], ['Edges', 'Vertices', 'Sketch curves'])
        first = manager.sketch_modifier
        entities.setCurrentIndex(entities.findData('sketch_curve'))
        self.assertEqual(manager.sketch_modifier.kind, 'sketch_curve')
        self.assertTrue(manager.sketch_modifier.source_curves)
        entities.setCurrentIndex(entities.findData('vertex'))
        session = manager.sketch_modifier
        self.assertNotEqual(first, session)
        self.assertEqual(session.kind, 'vertex')
        self.assertIsNotNone(session.vertex_pins)
        self.assertEqual(manager.scene_filters, normal_filters)
        plotter = manager.plotter
        plotter.view_isometric()
        plotter.render()

        def at(position):
            plotter.renderer.SetWorldPoint(*position, 1.)
            plotter.renderer.WorldToDisplay()
            xy = plotter.renderer.GetDisplayPoint()[:2]
            plotter.iren.interactor.SetEventPosition(*(round(item) for item in xy))
            manager._on_hover()

        shape = graph.results[stock.id]
        at(tuple(shape.center()))
        self.assertIsNone(session._selection_at_cursor())
        self.assertFalse(session.links)
        vertex = pin_index(shape)
        position = tuple(shape.vertices()[vertex].center())
        at(position)
        self.assertEqual(session._selection_at_cursor(), vertex)
        self.assertEqual(len(session.links), 1)
        self.assertFalse(manager.history_edit_graph.results[sketch.id].linked_points)
        manager._on_click()
        after = manager.history_edit_graph
        link, = after.features[-1].parameters['links']
        self.assertEqual(link['kind'], 'vertex')
        self.assertIs(link['reference']['body_frame'], True)
        self.assertIs(link['reference']['track_survivors'], False)
        np.testing.assert_allclose(tuple(after.results[sketch.id].linked_points[0]), (*position[:2], 0.))
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.scene_filters, normal_filters)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.history_edit_graph.results[sketch.id].linked_points)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_points), 1)

    def test_linked_body_local_pin_updates_parametrically_and_reopens(self):
        stock, sketch, plain = model()
        shape = plain.results[stock.id]
        vertex = pin_index(shape)
        link, _ = make_sketch_link('project', 'vertex', stock.id, shape, vertex, plain.body_names[stock.id],
                                   plain.results[sketch.id].plane)
        with self.assertRaisesRegex(ValueError, 'stable body-local'):
            make_sketch_link('project', 'vertex', stock.id, shape, vertex, None, plain.results[sketch.id].plane)
        with self.assertRaisesRegex(ValueError, 'Invalid'):
            make_sketch_link('include', 'vertex', stock.id, shape, vertex, plain.body_names[stock.id],
                             plain.results[sketch.id].plane)
        plain.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Vertex.fcad'
            save_snapshot(file, plain.latest_solid, [], [], feature_graph=plain)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        before = restored.results[sketch.id].linked_points[0]
        self.assertAlmostEqual(before.X, 2.)
        restored.set_parameters({'width': 10.})
        new = restored.results[sketch.id].linked_points[0]
        self.assertAlmostEqual(new.X, 5.)
        self.assertEqual(new.Y, before.Y)
        self.assertEqual(new.Z, 0.)
        self.assertFalse(restored.link_issues)
        source = restored.results[stock.id]
        unique = resolve_reference(link['reference'], source, stock.id, body_names=restored.body_names[stock.id])
        self.assertAlmostEqual(source.vertices()[unique].center().X, 5.)
        restored.edit(stock.id, parameters={'type': 'sphere', 'dimensions': [3.]})
        # A topology replacement is reported lost; never move the linked pin
        # to some nearby vertex of a different shape.
        self.assertIn(link['id'], restored.link_issues[sketch.id])
        np.testing.assert_allclose(tuple(restored.results[sketch.id].linked_points[0]), tuple(new))

    def test_entities_defaults_to_curves_for_a_sketch_only_source(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, sketch, graph = model()
        graph = FeatureGraph(graph.features[1:], graph.parameters)
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'entities'))
        self.assertEqual(manager.sketch_modifier.kind, 'sketch_curve')
        combo = owner.sketch_modifier_panel.findChild(QtWidgets.QComboBox)
        self.assertFalse(combo.model().item(combo.findData('vertex')).isEnabled())
        self.assertTrue(combo.model().item(combo.findData('sketch_curve')).isEnabled())
        owner.stop_sketch_modifier()

    def test_unlinked_pin_stays_exact_after_source_update_and_deletion(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock, sketch, graph = model()
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'vertex'))
        panel = owner.sketch_modifier_panel
        checkbox = projection_fixture.IndependentSketchProjectionTest.checkbox(panel)
        projection_fixture.IndependentSketchProjectionTest.click(checkbox)
        self.assertFalse(manager.sketch_modifier.keep_projection_link)
        manager.plotter.view_isometric()
        manager.plotter.render()
        vertex = pin_index(graph.results[stock.id])
        point = graph.results[stock.id].vertices()[vertex].center()
        manager.plotter.renderer.SetWorldPoint(*point, 1.)
        manager.plotter.renderer.WorldToDisplay()
        manager.plotter.iren.interactor.SetEventPosition(*[round(v) for v in manager.plotter.renderer.GetDisplayPoint()[:2]])
        manager._on_click()
        after = manager.history_edit_graph
        result = after.results[sketch.id]
        self.assertEqual(len(result.detached_points), 1)
        self.assertFalse(result.linked_points)
        self.assertNotIn(stock.id, str(after.features[-1].parameters))
        after.set_parameters({'width': 10.})
        removed = after.without_features(after.deletion_order(stock.id))
        np.testing.assert_allclose(tuple(removed.results[sketch.id].detached_points[0]), (point.X, point.Y, 0.))
        owner.stop_sketch_modifier()

    def test_capability_detects_vertex_links_in_every_graph_slot_but_not_detached_points(self):
        stock, sketch, plain = model()
        shape = plain.results[stock.id]
        link, _ = make_sketch_link('project', 'vertex', stock.id, shape, pin_index(shape), plain.body_names[stock.id],
                                   plain.results[sketch.id].plane)
        linked = FeatureGraph.from_data(plain.to_data())
        linked.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Manifest.fcad'
            for location in ('live', 'undo', 'redo', 'draft'):
                kwargs = {'feature_graph': linked if location == 'live' else plain}
                if location in ('undo', 'redo'):
                    kwargs['graph_history'] = {key: [linked.to_data()] if key == location else []
                                               for key in ('undo', 'redo')}
                if location == 'draft':
                    kwargs['sketch_draft'] = {'graph': linked.to_data(), 'sketch_id': sketch.id, 'is_new': False}
                save_snapshot(file, plain.latest_solid, [], [], **kwargs)
                with zipfile.ZipFile(file) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                    self.assertTrue(has_sketch_vertex_projection_manifest(manifest))
                    self.assertEqual(manifest['version'], 20)
        plain.edit(sketch.id, parameters={'entities': [], 'detached_links': [
            {'id': 'detached-point', 'geometry': {'edges': [], 'points': [[1, 1]]}}]})
        self.assertFalse(has_sketch_vertex_projection_manifest({'feature_graph': plain.to_data()}))
