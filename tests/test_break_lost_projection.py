from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import test_independent_sketch_projection as projection_fixture
import test_manage_lost_projections as lost_fixture
import test_sketch_scene_constraints as native_fixture

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies, sketch_profile_witness
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import break_lost_projection, lost_projections
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot


def model(geometry):
    plane = Feature.create('Plane', 'datum_plane', {})
    if geometry == 'point':
        source = Feature.create('Vertex source', 'primitive', {'type': 'box', 'dimensions': [2, 4, 6]})
    else:
        entities = {
            'arc': {'type': 'arc', 'points': ['a', 'b', 'm']},
            'ellipse': {'type': 'ellipse', 'center': 'm', 'radius_x': 2., 'radius_y': 1.},
        }
        source = Feature.create('Source', 'planar_sketch', {
            'points': {'a': [-2, 0], 'b': [2, 0], 'm': [0, 2]}, 'entities': [entities[geometry]],
        }, plane.id)
    sketch = Feature.create('Destination', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([plane, source, sketch])
    kind = 'vertex' if geometry == 'point' else 'sketch_curve'
    link, _ = make_sketch_link('project', kind, source.id, graph.results[source.id], 0,
                               graph.body_names.get(source.id), cad.Plane.XY, link_id='cached')
    graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
    graph = graph.without_features([source])
    return sketch, graph


class BreakLostProjectionTest(unittest.TestCase):
    def test_exact_arc_and_point_saved_brep_data_id_and_no_source_dependency(self):
        for kind in ('arc', 'point'):
            with self.subTest(kind=kind):
                sketch, graph = model(kind)
                before = graph.results[sketch.id]
                lost, = lost_projections(graph, sketch.id)
                self.assertTrue(lost.can_break)
                old = graph.features[-1].parameters['links'][0]
                candidate = break_lost_projection(graph, sketch.id, lost.identifier)
                params = candidate.features[-1].parameters
                self.assertEqual(params['detached_links'], [{'id': old['id'], 'geometry': old['fallback']}])
                self.assertFalse(params['links'])
                self.assertNotIn(old['source_id'], feature_dependencies(candidate.features[-1]))
                self.assertFalse(lost_projections(candidate, sketch.id))
                after = candidate.results[sketch.id]
                if kind == 'arc':
                    name, edge = after.detached_edges[0]
                    self.assertEqual(name, before.linked_edges[0][0])
                    self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                    self.assertFalse(edge.is_closed)
                    self.assertAlmostEqual(edge.radius, 2.)
                    self.assertAlmostEqual(edge.length, 2. * np.pi)
                else:
                    self.assertFalse(after.detached_edges)
                    self.assertEqual(after.detached_points, before.linked_points)

    def test_freeze_preserves_keyed_extrude_and_exact_reference_downstream_projection(self):
        graph, sketch, _ = lost_fixture.setup(circles=True)
        target = graph.results[sketch.id]
        profile = next(i for i, face in enumerate(target.profiles) if abs(face.center().X + 4.) < 1.e-8)
        key = target.profile_keys[profile]
        witness = sketch_profile_witness(target, profile)
        extrude = Feature.create('Depends on old circle', 'extrude', {
            'distance': 2., 'profile_key': key, 'profile_index': profile,
            'profile_count': len(target.profiles), 'profile_witness': witness,
        }, sketch.id)
        index = next(i for i, (name, _) in enumerate(projectable_sketch_curves(target)) if name == 'derived:lost:link')
        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, target, index, None, cad.Plane.XY,
                                   link_id='child-projection')
        projection = Feature.create('Projected again', 'planar_sketch', {'entities': [], 'links': [link]},
                                    graph.features[0].id)
        graph = FeatureGraph([*graph.features, extrude, projection], previous=graph)
        candidate = break_lost_projection(graph, sketch.id, 'lost')
        self.assertIn(key, candidate.results[sketch.id].profile_keys)
        self.assertAlmostEqual(candidate.results[extrude.id].volume, graph.results[extrude.id].volume)
        self.assertAlmostEqual(candidate.results[extrude.id].center().X, graph.results[extrude.id].center().X)
        self.assertEqual(candidate.features[-1].parameters['links'][0]['curve'], 'derived:lost:link')
        self.assertFalse(candidate.link_issues.get(projection.id))
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Frozen.fcad'
            save_snapshot(file, candidate.latest_solid, [], [], feature_graph=candidate)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertEqual(restored.features[-1].parameters['links'][0]['curve'], 'derived:lost:link')
        self.assertEqual(restored.results[sketch.id].detached_edges[0][0], 'lost:link')
        self.assertAlmostEqual(restored.results[projection.id].linked_edges[0][1].arc_center.X, -4.)

    def test_detaches_exact_ellipse_and_refuses_duplicate_key_or_unknown_profile_identity(self):
        sketch, graph = model('ellipse')
        self.assertTrue(lost_projections(graph, sketch.id)[0].can_break)
        before = graph.to_data()
        frozen = break_lost_projection(graph, sketch.id, 'cached')
        original = graph.results[sketch.id].linked_edges[0][1]
        ellipse = frozen.results[sketch.id].detached_edges[0][1]
        self.assertEqual(ellipse.geom_type, cad.GeomType.ELLIPSE)
        for t in (0., .17, .45, .81, 1.):
            self.assertLess((ellipse.position_at(t) - original.position_at(t)).length, 1e-8)
        self.assertEqual(graph.to_data(), before)

        graph, sketch, _ = lost_fixture.setup()
        params = graph.features[-1].parameters
        fallback = params['links'][0]['fallback']
        fallback['edges'][0][0] = 'lost:alias:curve'
        # This fixture intentionally duplicates a valid identity. Keep its saved
        # orientation metadata valid; a dangling anchor is a different error.
        for anchor in fallback.get('endpoint_anchors', []):
            anchor[0] = 'lost:alias:curve'
        params['detached_links'] = [{'id': 'lost:alias', 'geometry': deepcopy(fallback)}]
        graph.edit(sketch.id, parameters=params)
        self.assertEqual(sum(name == 'derived:lost:alias:curve' for name, _ in
                             projectable_sketch_curves(graph.results[sketch.id])), 2)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'exact projected curve identity'):
            break_lost_projection(graph, sketch.id, 'lost')
        self.assertEqual(graph.to_data(), before)

        graph, sketch, _ = lost_fixture.setup(circles=True)
        params = graph.features[-1].parameters
        duplicate = deepcopy(params['links'][0]['fallback'])
        duplicate['edges'][0][0] = 'ambiguous:circle'
        params['detached_links'] = [{'id': 'ambiguous', 'geometry': duplicate}]
        graph.edit(sketch.id, parameters=params)
        self.assertTrue(graph.results[sketch.id].profiles)
        self.assertIsNone(graph.results[sketch.id].profile_keys[0])
        extrude = Feature.create('Legacy positional profile', 'extrude', {'distance': 2}, sketch.id)
        graph = FeatureGraph([*graph.features, extrude], previous=graph)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'downstream feature|downstream profile'):
            break_lost_projection(graph, sketch.id, 'lost')
        self.assertEqual(graph.to_data(), before)

    def test_actual_break_button_highlight_confirm_cancel_undo_redo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _ = lost_fixture.setup()
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.report_status = manager.status_callback = lambda *_: None
        before = graph.to_data()
        observations = []

        def run(dialog, accept):
            def confirm():
                message = QtWidgets.QApplication.activeModalWidget()
                observations.append((message.windowTitle(), manager.history_edit_graph.to_data()))
                QtTest.QTest.mouseClick(message.button(QtWidgets.QMessageBox.Yes if accept else QtWidgets.QMessageBox.Cancel),
                                        QtCore.Qt.LeftButton)

            def choose():
                observations.append((dialog.break_link.isEnabled(), manager.history_selection))
                QtTest.QTest.mouseClick(dialog.break_link, QtCore.Qt.LeftButton)
                QtCore.QTimer.singleShot(25, confirm)

            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        self.assertFalse(owner.manage_lost_projections('lost'))
        self.assertEqual(observations[0], (True, ('link', 'lost')))
        self.assertEqual(observations[1], ('Break Lost Projection Link', before))
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        self.assertTrue(owner.manage_lost_projections())
        self.assertEqual(observations[-1], ('Break Lost Projection Link', before))
        self.assertEqual(manager.history_edit_graph.results[sketch.id].detached_edges[0][0], 'lost:link')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertFalse(lost_projections(manager.history_edit_graph, sketch.id))
