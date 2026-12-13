"""A lost-projection batch is one checked sketch transaction, not a series of edits."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_lost_projections import break_lost_projections, lost_projections, remove_lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
import test_independent_sketch_projection as projection_fixture
import test_sketch_scene_constraints as native_fixture


def design(*, consumer=False):
    plane = Feature.create('Plane', 'datum_plane', {})
    body = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [4, 5, 6]})
    curves = Feature.create('Curves', 'planar_sketch', {
        'points': {'o': [7., 1.], 'p': [-6., -1.], 'q': [-5., 1.],
                   'r': [-4., 1.5], 's': [-3., .2]},
        'entities': [{'type': 'ellipse', 'center': 'o', 'radius_x': 1.2, 'radius_y': .7},
                     {'type': 'fit_spline', 'points': ['p', 'q', 'r', 's']}],
    }, plane.id)
    healthy = Feature.create('Retained source', 'planar_sketch', {
        'points': {'a': [-2, 6], 'b': [2, 6]}, 'entities': [{'type': 'line', 'points': ['a', 'b']}],
    }, plane.id)
    sketch = Feature.create('Projected records', 'planar_sketch', {'entities': []}, plane.id)
    graph = FeatureGraph([plane, body, curves, healthy, sketch])
    model = graph.results[body.id]
    top = max(range(len(model.faces())), key=lambda index: model.faces()[index].center().Z)
    records = [('face', 'face', body, top), ('oval', 'sketch_curve', curves, 0),
               ('spline', 'sketch_curve', curves, 1), ('healthy', 'sketch_curve', healthy, 0)]
    links = [make_sketch_link('project', kind, feature.id, graph.results[feature.id], index,
                              graph.body_names.get(feature.id), cad.Plane.XY, link_id=identifier)[0]
             for identifier, kind, feature, index in records]
    graph.edit(sketch.id, parameters={'entities': [], 'links': links})
    # Store every fallback with its authentic source geometry before losing it.
    if consumer:
        destination = graph.results[sketch.id]
        index = min(range(len(destination.profiles)), key=lambda i: abs(destination.profiles[i].center().X))
        extrude = Feature.create('Depends on face', 'extrude', {
            'profile_index': index, 'profile_key': destination.profile_keys[index],
            'profile_count': len(destination.profiles), 'profile_witness': sketch_profile_witness(destination, index),
            'distance': 2.,
        }, sketch.id)
        graph = FeatureGraph([*graph.features, extrude], previous=graph)
    return graph.without_features([body, curves]), sketch


class GroupLostProjectionTest(unittest.TestCase):
    def test_exact_cached_face_chain_ellipse_and_spline_keep_identity_and_dependent_extrusion(self):
        graph, sketch = design(consumer=True)
        old = graph.results[sketch.id]
        before = graph.to_data()
        rows = lost_projections(graph, sketch.id)
        self.assertEqual([row.identifier for row in rows], ['face', 'oval', 'spline'])
        self.assertTrue(all(row.can_break for row in rows))
        selected = break_lost_projections(graph, sketch.id, ('spline', 'face', 'oval'))
        detached = selected.results[sketch.id]
        self.assertEqual(detached.profile_keys, old.profile_keys)
        self.assertAlmostEqual(graph.latest_solid.volume, selected.latest_solid.volume)
        self.assertEqual([item['id'] for item in selected.features[-2].parameters['detached_links']],
                         ['face', 'oval', 'spline'])
        self.assertEqual([name for name, _ in detached.linked_edges], ['healthy:link'])
        shapes = dict(detached.detached_edges)
        self.assertEqual(len(shapes), 6)
        self.assertEqual(shapes['oval:link'].geom_type, cad.GeomType.ELLIPSE)
        cached_spline = dict(old.linked_edges)['spline:link']
        self.assertIn(cached_spline.geom_type, (cad.GeomType.BEZIER, cad.GeomType.BSPLINE))
        self.assertEqual(shapes['spline:link'].geom_type, cached_spline.geom_type)
        for name, edge in old.linked_edges:
            if name in shapes:
                self.assertAlmostEqual(shapes[name].length, edge.length, places=8)
                for t in (0., .2, .47, .76, 1.):
                    self.assertLess((shapes[name].position_at(t) - edge.position_at(t)).length, 1e-8)
        with self.assertRaisesRegex(ValueError, 'downstream|dependent|profile'):
            remove_lost_projections(graph, sketch.id, ('oval', 'face'))
        self.assertEqual(graph.to_data(), before)
        self.assertFalse(lost_projections(selected, sketch.id))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'group.fcad'
            save_snapshot(filename, selected.latest_solid, [], [], feature_graph=selected)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(set(dict(reopened.results[sketch.id].detached_edges)), set(shapes))
        self.assertAlmostEqual(reopened.latest_solid.volume, selected.latest_solid.volume)

    def test_group_remove_and_bad_members_cannot_partially_commit(self):
        graph, sketch = design()
        before = graph.to_data()
        removed = remove_lost_projections(graph, sketch.id, ('face', 'oval'))
        self.assertEqual([row.identifier for row in lost_projections(removed, sketch.id)], ['spline'])
        for action in (remove_lost_projections, break_lost_projections):
            with self.assertRaisesRegex(ValueError, 'no longer'):
                action(graph, sketch.id, ('face', 'healthy'))
            with self.assertRaisesRegex(ValueError, 'only once'):
                action(graph, sketch.id, ('face', 'face'))
        self.assertEqual(graph.to_data(), before)

    def test_native_multiselection_highlights_group_and_applies_one_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch = design()
        manager, _ = native_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = projection_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.report_status = manager.status_callback = lambda *_: None
        before = graph.to_data()
        observed = []

        def run(dialog, accept):
            def confirm():
                current = QtWidgets.QApplication.activeModalWidget()
                observed.append((current.windowTitle(), manager.history_edit_graph.to_data()))
                QtTest.QTest.mouseClick(current.button(QtWidgets.QMessageBox.Yes if accept else
                                                     QtWidgets.QMessageBox.Cancel), QtCore.Qt.LeftButton)

            def choose():
                dialog.table.selectAll()
                observed.append((dialog.relink.isEnabled(), dialog.break_link.isEnabled(),
                                 set(manager.history_selection_items)))
                QtTest.QTest.mouseClick(dialog.break_link, QtCore.Qt.LeftButton)
                QtCore.QTimer.singleShot(25, confirm)

            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        self.assertFalse(owner.manage_lost_projections())
        self.assertEqual(observed[0], (False, True, {('link', name) for name in ('face', 'oval', 'spline')}))
        self.assertEqual(observed[1], ('Break Lost Projection Links', before))
        self.assertFalse(manager.undo_solid())
        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        self.assertTrue(owner.manage_lost_projections())
        self.assertEqual(observed[-1], ('Break Lost Projection Links', before))
        after = manager.history_edit_graph.to_data()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), after)
        app.processEvents()
