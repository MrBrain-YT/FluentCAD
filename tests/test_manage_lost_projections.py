from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets
import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as native_fixture

from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection, remove_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot


def line_source(name, plane, y):
    return Feature.create(name, 'planar_sketch', {
        'points': {'a': [-3, y], 'b': [3, y]}, 'entities': [{'type': 'line', 'points': ['a', 'b']}],
    }, plane.id)


def circle_source(name, plane, x):
    return Feature.create(name, 'planar_sketch', {
        'points': {'c': [x, 0]}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': 1.}],
    }, plane.id)


def setup(circles=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    source = circle_source('Needs repair', plane, -4) if circles else line_source('Needs repair', plane, -2)
    replacement = circle_source('Good source', plane, 4) if circles else line_source('Good source', plane, 1)
    other = line_source('Intentionally suppressed', plane, 3)
    hidden = line_source('Not a projection', plane, 5)
    healthy = line_source('Healthy projection', plane, -5)
    sketch = Feature.create('Destination', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([plane, source, replacement, other, hidden, healthy, sketch])
    links = [make_sketch_link(op, 'sketch_curve', feature.id, graph.results[feature.id], 0, None,
                             cad.Plane.XY, link_id=identifier)[0] for op, feature, identifier in (
        ('project', source, 'lost'), ('project', other, 'suppressed'), ('include', hidden, 'not-project'),
        ('project', healthy, 'healthy'))]
    graph.edit(sketch.id, parameters={'entities': [], 'links': links})
    rebuilt = graph.without_features([source, hidden]).with_suppression([other.id], True)
    return rebuilt, sketch, replacement


class ManageLostProjectionsTest(unittest.TestCase):
    def test_only_current_unresolved_projection_is_listed_with_stable_id_and_diagnostics(self):
        graph, sketch, _ = setup()
        self.assertEqual(set(graph.link_issues[sketch.id]), {'lost', 'suppressed', 'not-project'})
        row, = lost_projections(graph, sketch.id)
        self.assertEqual(row.identifier, 'lost')
        self.assertEqual(row.source_name, 'Missing source')
        self.assertIn('missing', row.issue)
        self.assertTrue(row.can_relink)
        self.assertFalse(lost_projections(graph, graph.features[0].id))
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'no longer'):
            remove_lost_projection(graph, sketch.id, 'suppressed')
        self.assertEqual(graph.to_data(), before)

    def test_repair_preserves_identity_and_rejects_wrong_geometry_type(self):
        graph, sketch, replacement = setup()
        old_name, old_edge = graph.results[sketch.id].linked_edges[0]
        assert old_name == 'lost:link'
        circle = circle_source('Invalid replacement', graph.features[0], 0)
        graph = FeatureGraph([*graph.features[:-1], circle, graph.features[-1]], previous=graph)
        link, geom = make_sketch_link('project', 'sketch_curve', circle.id, graph.results[circle.id], 0, None,
                                      cad.Plane.XY, link_id='lost')
        with self.assertRaisesRegex(ValueError, 'same curve type'):
            relink_lost_projection(graph, sketch.id, 'lost', link, geom)
        self.assertIn('lost', graph.link_issues[sketch.id])
        link, geom = make_sketch_link('project', 'sketch_curve', replacement.id, graph.results[replacement.id],
                                      0, None, cad.Plane.XY, link_id='lost')
        restored = relink_lost_projection(graph, sketch.id, 'lost', link, geom)
        name, edge = restored.results[sketch.id].linked_edges[0]
        self.assertEqual(name, old_name)
        self.assertAlmostEqual(edge.length, old_edge.length)
        self.assertAlmostEqual(edge.center().Y, 1.)
        self.assertEqual(set(restored.link_issues[sketch.id]), {'suppressed', 'not-project'})
        self.assertIn('lost', graph.link_issues[sketch.id])

    def test_remove_refuses_silent_witness_retarget_or_frozen_dependent_link(self):
        graph, sketch, replacement = setup(circles=True)
        params = graph.features[-1].parameters
        healthy, _ = make_sketch_link('project', 'sketch_curve', replacement.id,
                                     graph.results[replacement.id], 0, None, cad.Plane.XY, link_id='healthy-circle')
        params['links'].append(healthy)
        graph.edit(sketch.id, parameters=params)
        sketch_shape = graph.results[sketch.id]
        index = next(i for i, face in enumerate(sketch_shape.profiles) if abs(face.center().X + 4) < 1.e-7)
        selector = {'profile_index': index, 'profile_count': len(sketch_shape.profiles),
                    'profile_key': sketch_shape.profile_keys[index], 'profile_witness': sketch_profile_witness(sketch_shape, index),
                    'distance': 2}
        self.assertIsNotNone(selector['profile_witness'])
        output = Feature.create('Extrusion from lost projection', 'extrude', selector, sketch.id)
        solid = FeatureGraph([*graph.features, output], previous=graph)
        before = solid.to_data()
        with self.assertRaisesRegex(ValueError, 'downstream feature|profile'):
            remove_lost_projection(solid, sketch.id, 'lost')
        self.assertEqual(solid.to_data(), before)
        self.assertAlmostEqual(solid.latest_solid.center().X, -4.)

        projected, _ = make_sketch_link('project', 'sketch_curve', sketch.id, sketch_shape, 0, None,
                                       cad.Plane.XY, link_id='needs-lost')
        target = Feature.create('Downstream projection', 'planar_sketch',
                                {'entities': [], 'links': [projected]}, graph.features[0].id)
        dependent = FeatureGraph([*graph.features, target], previous=graph)
        before = dependent.to_data()
        with self.assertRaisesRegex(ValueError, 'dependent feature|projected curve'):
            remove_lost_projection(dependent, sketch.id, 'lost')
        self.assertEqual(dependent.to_data(), before)

    def test_qt_list_highlight_cancel_and_native_relink_preview_confirm_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, replacement = setup()
        manager, hover = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.choose_sketch_link_source = lambda *_: replacement.id
        messages = []
        owner.report_status = manager.status_callback = messages.append
        before = graph.to_data()
        observations = []

        def run(dialog, action):
            def click():
                row = dialog.table.topLevelItem(0)
                observations.append((dialog.table.topLevelItemCount(), row.data(0, QtCore.Qt.UserRole),
                                     dialog.reason.text(), manager.history_selection))
                if action == 'cancel':
                    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                else:
                    QtTest.QTest.mouseClick(dialog.relink, QtCore.Qt.LeftButton)

            QtCore.QTimer.singleShot(0, click)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, 'cancel'))
        self.assertFalse(owner.manage_lost_projections())
        self.assertEqual(observations[0][:2], (1, 'lost'))
        self.assertIn('missing', observations[0][2])
        self.assertEqual(observations[0][3], ('link', 'lost'))
        self.assertIsNone(manager.history_selection)
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, 'relink'))
        self.assertTrue(owner.manage_lost_projections('lost'))
        session = manager.sketch_modifier
        self.assertTrue(session.repair_lost)
        hover(0, 1)
        self.assertTrue(session.preview_actors)
        self.assertIn('lost', manager.history_edit_graph.link_issues[sketch.id])
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

        self.assertTrue(owner.manage_lost_projections())
        hover(0, 1)
        manager._on_click()
        self.assertIsNone(manager.sketch_modifier)
        self.assertNotIn('lost', manager.history_edit_graph.link_issues[sketch.id])
        self.assertIn('repaired', messages[-1])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertIn('lost:link', dict(manager.history_edit_graph.results[sketch.id].linked_edges))

    def test_confirmed_native_removal_cancel_then_one_undo_and_reopen(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, _ = setup()
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.report_status = manager.status_callback = lambda *_: None
        before = graph.to_data()
        confirmations = []

        def run(dialog, accept):
            def confirm():
                confirm = QtWidgets.QApplication.activeModalWidget()
                confirmations.append(confirm.windowTitle())
                btn = QtWidgets.QMessageBox.Yes if accept else QtWidgets.QMessageBox.Cancel
                QtTest.QTest.mouseClick(confirm.button(btn), QtCore.Qt.LeftButton)

            def choose():
                QtTest.QTest.mouseClick(dialog.remove, QtCore.Qt.LeftButton)
                QtCore.QTimer.singleShot(30, confirm)

            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        self.assertFalse(owner.manage_lost_projections())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        self.assertTrue(owner.manage_lost_projections())
        self.assertEqual(confirmations, ['Remove Lost Projection'] * 2)
        self.assertNotIn('lost:link', dict(manager.history_edit_graph.results[sketch.id].linked_edges))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'Removed.fcad'
            save_snapshot(file, None, [], [], feature_graph=manager.history_edit_graph)
            restored = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(restored, sketch.id))
