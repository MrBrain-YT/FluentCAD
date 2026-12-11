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
from UI.model.project_to_surface import (exact_projection_on_planar_face, has_sketch_surface_projection_manifest,
                                         make_surface_projection, named_surface_projection_lines)
from UI.model.snapshot import load_snapshot, save_snapshot


def model():
    stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': ['width', 8, 'height']})
    above = Feature.create('Above', 'datum_plane', {'origin': [0, 0, 5]})
    source = Feature.create('Drawing', 'planar_sketch', {
        'points': {'a': [-2, 1], 'b': ['end', 1]},
        'entities': [{'type': 'line', 'points': ['a', 'b']}],
    }, above.id)
    plane = Feature.create('XY', 'datum_plane', {})
    sketch = Feature.create('Destination', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([stock, above, source, plane, sketch], {'width': 12., 'height': 3., 'end': 2.})
    return stock, source, sketch, graph


def link_for(graph, stock, source, vector=None):
    shape = graph.results[stock.id]
    face_index = max(range(len(shape.faces())), key=lambda i: shape.faces()[i].center().Z)
    src = graph.results[source.id]
    key = named_surface_projection_lines(src)[0][0]
    link, _ = make_surface_projection(source.id, src, key, stock.id, shape, face_index, graph.body_names[stock.id], vector)
    return link


def endpoints(edge):
    return sorted(tuple(edge.position_at(t)) for t in (0., 1.))


class ProjectToSurfaceTest(unittest.TestCase):
    def test_analytic_line_projection_respects_exact_trim_and_hole_and_vector_ray(self):
        face = cad.Face(cad.Wire.make_rect(8, 6), [cad.Wire.make_circle(1)])
        valid = cad.Edge.make_line((-3, 2, 6), (3, 2, 6))
        line = exact_projection_on_planar_face(valid, face)
        np.testing.assert_allclose(endpoints(line), [(-3., 2., 0.), (3., 2., 0.)])
        directed = exact_projection_on_planar_face(valid, face, [1, 0, -6])
        np.testing.assert_allclose(endpoints(directed), [(-2., 2., 0.), (4., 2., 0.)])
        for coordinates in (((-3, 0, 5), (3, 0, 5)), ((-5, 2, 5), (2, 2, 5))):
            with self.subTest(coordinates=coordinates), self.assertRaisesRegex(ValueError, 'trimmed face'):
                exact_projection_on_planar_face(cad.Edge.make_line(*coordinates), face)
        for vector, message in (([1, 0, 0], 'parallel'), ([0, 0, 1], 'behind'), ([0, 0, 0], 'nonzero')):
            with self.subTest(vector=vector), self.assertRaisesRegex(ValueError, message):
                exact_projection_on_planar_face(valid, face, vector)
        curved = next(side for side in cad.Solid.make_cylinder(3, 5).faces() if side.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'planar solid face'):
            exact_projection_on_planar_face(valid, curved)

    def test_rebuild_reopen_and_deletion_order_use_both_real_sources(self):
        stock, source, sketch, graph = model()
        link = link_for(graph, stock, source, [1, 0, -2])
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        before = graph.results[sketch.id]
        name, line = before.linked_edges[0]
        self.assertIn(name, before.off_plane_edge_names)
        self.assertFalse(before.profiles)
        np.testing.assert_allclose(endpoints(line), [(-.25, 1, 1.5), (3.75, 1, 1.5)])
        self.assertEqual(graph.deletion_order(stock.id)[-1].id, sketch.id)
        self.assertEqual(graph.deletion_order(source.id)[-1].id, sketch.id)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Projection.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'width': 12, 'height': 4, 'end': 3})
        rebound_id, rebound = restored.results[sketch.id].linked_edges[0]
        self.assertEqual(rebound_id, name)
        np.testing.assert_allclose(endpoints(rebound), [(-.5, 1, 2), (4.5, 1, 2)])
        last_saved = restored.to_data()
        with self.assertRaisesRegex(ValueError, 'trimmed face'):
            restored.set_parameters({'width': 5, 'height': 4, 'end': 3})
        self.assertEqual(restored.to_data(), last_saved)

    def test_native_select_segment_then_face_vector_preview_cancel_apply_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock, source, sketch, graph = model()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        original = graph.to_data()

        def open_tool():
            self.assertTrue(owner.start_sketch_surface_projection())
            panel = owner.sketch_modifier_panel
            mode = panel.findChild(QtWidgets.QComboBox)
            mode.setCurrentIndex(mode.findData('vector'))
            panel.numbers[0].setValue(1.)
            panel.numbers[2].setValue(-2.)
            hover(0, 1)
            manager._on_click()
            self.assertIsNotNone(manager.sketch_modifier.source)
            hover(0, 0)
            self.assertEqual(len(manager.sketch_modifier.preview), 1)
            manager._on_click()
            self.assertIsNotNone(manager.sketch_modifier.face)
            self.assertEqual(manager.history_edit_graph.to_data(), original)
            self.assertEqual(manager.sketch_modifier.preview_link['target_face']['feature_id'], stock.id)
            return panel

        panel = open_tool()
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        panel = open_tool()
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph.results[sketch.id]
        np.testing.assert_allclose(endpoints(result.linked_edges[0][1]), [(-.25, 1, 1.5), (3.75, 1, 1.5)])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].linked_edges), 1)

    def test_manifest_capability_detects_real_archives_in_all_graph_slots(self):
        stock, source, sketch, plain = model()
        changed = FeatureGraph.from_data(plain.to_data())
        changed.edit(sketch.id, parameters={'entities': [], 'links': [link_for(changed, stock, source)]})
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Projection.fcad'
            for location in ('plain', 'live', 'undo', 'redo', 'draft'):
                kwargs = {'feature_graph': changed if location == 'live' else plain}
                if location in ('undo', 'redo'):
                    kwargs['graph_history'] = {key: [changed.to_data()] if key == location else [] for key in ('undo', 'redo')}
                if location == 'draft':
                    kwargs['sketch_draft'] = {'graph': changed.to_data(), 'sketch_id': sketch.id, 'is_new': False}
                save_snapshot(path, plain.latest_solid, [], [], **kwargs)
                with zipfile.ZipFile(path) as archive:
                    manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(has_sketch_surface_projection_manifest(manifest), location != 'plain')
                if location != 'plain':
                    self.assertEqual(manifest['version'], 21)
