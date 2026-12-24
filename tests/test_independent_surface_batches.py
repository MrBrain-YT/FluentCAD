"""Turning Projection Link off preserves exact model-space curves without dependencies."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad

from UI.model.feature_graph import feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot

import test_projection_target_features as viewport_fixture


def signatures(named):
    return {key: (edge.geom_type, edge.is_closed, tuple(tuple(edge.position_at(t))
            for t in (0., .13, .42, .76, 1.))) for key, edge in named}


class IndependentSurfaceBatchTest(TestCase):
    @classmethod
    def setUpClass(cls):
        viewport_fixture.ProjectionTargetFeaturesTest.setUpClass()

    open_session = viewport_fixture.ProjectionTargetFeaturesTest.open_session
    click = viewport_fixture.ProjectionTargetFeaturesTest.click
    switch = viewport_fixture.ProjectionTargetFeaturesTest.switch

    def test_four_exact_3d_curves_across_supports_have_no_dependency_after_reload(self):
        self.open_session()
        before = self.manager.history_edit_graph.to_data()
        self.click(0., 0., 0.)
        self.switch(self.second)
        self.click(0., 0., -4.)
        self.assertTrue(self.session.keep_projection_link)
        self.assertTrue(self.session.set_projection_link(False))
        self.assertEqual(len(self.session.faces), 2)
        self.assertEqual(len(self.session.sources), 2)
        expected = signatures([piece for geometry in self.session.preview_geometry for piece in geometry.edges])
        self.assertEqual(len(expected), 4)
        self.assertIn('Independent surface preview', self.status[-1])
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertTrue(self.session.confirm())
        candidate = self.manager.history_edit_graph
        receiver = candidate.feature_step(self.receiver.id)
        self.assertFalse(receiver.parameters['links'])
        self.assertEqual(len(receiver.parameters['detached_links']), 4)
        self.assertTrue(all(item['geometry']['space'] == 'model' for item in receiver.parameters['detached_links']))
        self.assertEqual(set(feature_dependencies(receiver)), {self.receiver.input_id})
        self.assertEqual(signatures(candidate.results[receiver.id].detached_edges), expected)
        self.assertEqual(candidate.results[receiver.id].linked_edges, ())
        self.assertTrue(set(expected).issubset(candidate.results[receiver.id].off_plane_edge_names))
        self.assertFalse(candidate.link_issues)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'No source associations.fcad')
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(signatures(loaded.results[receiver.id].detached_edges), expected)
        reduced = loaded.without_features([self.source, self.first, self.second])
        self.assertEqual(signatures(reduced.results[receiver.id].detached_edges), expected)
        self.assertFalse(reduced.link_issues)
        self.manager.stop_sketch_modifier()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())

    def assert_exact_curves(self, actual, expected):
        self.assertEqual(actual.keys(), expected.keys())
        for key in actual:
            self.assertEqual(actual[key][:2], expected[key][:2])
            for a, b in zip(actual[key][2], expected[key][2], strict=True):
                self.assertLess((cad.Vector(*a) - cad.Vector(*b)).length, 1.e-8)

    def test_native_elliptic_arcs_keep_the_orientation_of_a_detached_multi_piece_path(self):
        create = viewport_fixture.target_features

        def longer_path(*args, **kwargs):
            graph, source, receiver, first, second = create(*args, **kwargs)
            params = graph.feature_step(source.id).parameters
            params['points']['a'][0], params['points']['b'][0] = -11., 11.
            graph.edit(source.id, parameters=params)
            return graph, source, receiver, first, second

        with patch.object(viewport_fixture, 'target_features', longer_path):
            self.open_session(mode='closest', many=False)
        self.click(0., 0., 0.)
        self.assertTrue(self.session.set_projection_link(False))
        expected = signatures(self.session.preview_geometry[0].edges)
        self.assertEqual(sum(1 for native, _, _ in expected.values() if native == cad.GeomType.ELLIPSE), 2)
        self.assertTrue(self.session.confirm())
        new = self.manager.history_edit_graph
        receiver = new.feature_step(self.receiver.id)
        self.assertEqual(len(receiver.parameters['detached_links']), 1)
        self.assert_exact_curves(signatures(new.results[self.receiver.id].detached_edges), expected)
        self.assertFalse(new.link_issues)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Native oriented arcs.fcad')
            save_snapshot(path, new.latest_solid, [], [], feature_graph=new)
            second = load_snapshot(path, include_feature_graph=True)[-1]
        self.assert_exact_curves(signatures(second.results[receiver.id].detached_edges), expected)

    def test_joint_preview_failure_cannot_keep_a_partial_independent_copy(self):
        self.open_session(small=True)
        self.assertTrue(self.session.set_projection_link(False))
        before = self.manager.history_edit_graph.to_data()
        self.click(0., 0., 0.)
        self.switch(self.second)
        self.click(0., 0., -4.)
        self.assertFalse(self.session.preview_links)
        self.assertFalse(self.session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())

    def test_toggling_back_preserves_named_targets_and_recreates_live_dependencies(self):
        self.open_session(many=False)
        self.click(0., 0., 0.)
        self.switch(self.second)
        self.click(0., 0., -4.)
        chosen = tuple(self.session.faces)
        self.assertTrue(self.session.set_projection_link(False))
        self.assertTrue(self.session.set_projection_link(True))
        self.assertEqual(tuple(self.session.faces), chosen)
        self.assertTrue(self.session.confirm())
        feature = self.manager.history_edit_graph.feature_step(self.receiver.id)
        self.assertEqual(len(feature.parameters['links']), 2)
        self.assertNotIn('detached_links', feature.parameters)
        self.assertEqual(set(feature_dependencies(feature)), {self.source.id, self.receiver.input_id,
                                                                self.first.id, self.second.id})
