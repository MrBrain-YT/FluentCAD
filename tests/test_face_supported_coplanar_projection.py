"""Both automatic projection preferences retain their independent face-sketch behavior."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class FaceSupportedCoplanarProjectionTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 10, 6]})
        initial = FeatureGraph([stock], {'visible_radius': 2.})
        shape = initial.results[stock.id]
        cap, = [index for index, face in enumerate(shape.faces())
                if face.geom_type == cad.GeomType.PLANE and face.normal_at().Z > .99999]
        self.top = shape.faces()[cap]
        self.cap = cap
        self.stock = stock.id
        level = self.top.center().Z
        upper = Feature.create('Same elevation as top', 'datum_plane', {'origin': [0., 0., level]})
        raised = Feature.create('Different drawing plane', 'datum_plane', {'origin': [0., 0., level + 2.]})

        def circle(title, on, x, radius):
            return Feature.create(title, 'planar_sketch',
                                  {'points': {'c': [x, 2.]}, 'entities': [{'type': 'circle', 'center': 'c',
                                                                           'radius': radius}]}, on.id)

        visible = circle('Visible authored circle', upper, 19., 'visible_radius')
        hidden = circle('Hidden authored circle', upper, 25., 2.)
        nonpick = circle('Unpickable source', upper, 31., 2.)
        off_plane = circle('Elevated authored circle', raised, 37., 2.)
        box = shape.bounding_box()
        def overlapping_line(name, lo, hi):
            return Feature.create(name, 'planar_sketch', {
                'points': {'a': [hi, box.min.Y], 'b': [lo, box.min.Y]},
                'entities': [{'type': 'line', 'points': ['a', 'b']}],
            }, upper.id)

        self.overlap = overlapping_line('Only part of original top edge', box.min.X + 2., box.max.X)
        self.duplicate = overlapping_line('Full edge, reversed orientation', box.min.X, box.max.X)
        self.visible = visible
        self.graph = initial.inserting(1, [upper, raised, visible, hidden, nonpick, off_plane,
                                          self.overlap, self.duplicate])
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.status_callback = Mock()
        self.manager.install_parametric_graph(self.graph, allow_empty=True, record=False)
        camera = self.plotter.camera
        camera.position = (1., -2., 60.)
        camera.focal_point = (1., -2., 0.)
        camera.up = (0., 1., 0.)
        camera.parallel_projection = True
        camera.parallel_scale = 26.
        self.plotter.show(auto_close=False)
        for source in (visible, hidden, nonpick, off_plane):
            self.manager.show_browser_sketch(source.id)
        for actor, (identity, _) in tuple(self.manager.sketch_curve_sources.items()):
            if identity == hidden.id:
                self.manager.object_visibility.set(actor, 'sketch', False)
                self.assertFalse(actor.GetVisibility())
            if identity == nonpick.id:
                actor.PickableOff()
        self.assertIn(visible.id, {identity for identity, _ in self.manager._visible_sketch_projection_sources()})
        self.assertFalse({hidden.id, nonpick.id} &
                         {identity for identity, _ in self.manager._visible_sketch_projection_sources()})

    def enter(self, *, reference, coplanar, canvas=False):
        manager = self.manager
        manager.auto_project_reference_edges = reference
        manager.auto_project_coplanar_geometry = coplanar
        if canvas:
            manager.activate_sketch_mode()
            self.assertTrue(manager.selecting_sketch_plane)
            world = self.top.center() + cad.Vector(1.3, .9, 0)
            renderer = self.plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            self.plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._select_sketch_plane()
        else:
            manager.start_sketch_on_face(self.cap)
        self.assertTrue(manager.sketch_editing)
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertFalse(manager.graph_undo)
        self.assertNotIn(self.visible.id, {identity for identity, _ in manager._visible_sketch_projection_sources()})
        if manager.history_edit_id is None:
            return None, None
        draft = manager.history_edit_graph
        feature = draft.feature_step(manager.history_edit_id)
        self.assertEqual(draft.feature_step(feature.input_id).parameters['face']['kind'], 'face')
        return draft, feature

    def test_face_pick_composes_both_preferences_then_commits_snapshots_and_one_undo(self):
        draft, feature = self.enter(reference=True, coplanar=True, canvas=True)
        self.assertIsNotNone(feature)
        links = feature.parameters['links']
        self.assertEqual([(link['kind'], link['source_id']) for link in links],
                         [('face', self.stock), ('sketch_curve', self.visible.id)])
        self.assertEqual(len(links[0]['anchors']), 4)
        self.assertEqual(len(draft.results[feature.id].linked_edges), 5)
        self.manager.status_callback.assert_called_with(
            'Reference face edges and visible coplanar curves projected into the new sketch.')
        self.manager.finish_history_sketch()
        final = self.manager.parametric_graph
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertEqual(final.feature_step(feature.id).parameters['links'], links)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Face plus earlier circle.fcad')
            save_snapshot(snapshot, final.latest_solid, [], [], feature_graph=final)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        reopened.set_parameters({'visible_radius': 3.25})
        edges = [edge for _, edge in reopened.results[feature.id].linked_edges]
        circles = [edge for edge in edges if edge.geom_type == cad.GeomType.CIRCLE]
        self.assertEqual(len(circles), 1)
        self.assertAlmostEqual(circles[0].radius, 3.25)
        np.testing.assert_allclose(tuple(circles[0].arc_center)[2], self.top.center().Z, atol=1e-8)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def test_visible_curves_alone_dont_force_projection_of_the_support_loop(self):
        draft, feature = self.enter(reference=False, coplanar=True)
        self.assertEqual([(item['kind'], item['source_id']) for item in feature.parameters['links']],
                         [('sketch_curve', self.visible.id)])
        self.assertEqual(len(draft.results[feature.id].linked_edges), 1)
        self.manager.cancel_history_sketch()
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)

    def test_reference_only_leaves_other_visible_geometry_out(self):
        draft, feature = self.enter(reference=True, coplanar=False)
        self.assertEqual([link['source_id'] for link in feature.parameters['links']], [self.stock])
        self.assertEqual(len(draft.results[feature.id].linked_edges), 4)

    def test_both_disabled_does_not_promote_pending_face_sketch(self):
        draft, feature = self.enter(reference=False, coplanar=False)
        self.assertIsNone(draft)
        self.assertIsNone(feature)
        self.assertTrue(self.manager.pending_sketch)

    def test_overlap_refuses_curves_without_discarding_selected_support_loop(self):
        self.manager.show_browser_sketch(self.overlap.id)
        draft, feature = self.enter(reference=True, coplanar=True)
        self.assertEqual([link['source_id'] for link in feature.parameters['links']], [self.stock])
        self.assertEqual(len(draft.results[feature.id].linked_edges), 4)
        self.manager.cancel_history_sketch()
        self.assertFalse(self.manager.graph_undo)

    def test_live_input_change_refuses_finish_then_cancel_keeps_changed_snapshot(self):
        _, feature = self.enter(reference=True, coplanar=True)
        self.graph.set_parameters({'visible_radius': 4.})
        current = self.graph.to_data()
        manager = self.manager
        self.assertAlmostEqual(manager.history_edit_graph.parameters['visible_radius'], 2.)
        with self.assertRaisesRegex(ValueError, 'model changed after automatic projection'):
            manager.finish_history_sketch()
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertFalse(manager.graph_undo)
        self.assertEqual(manager.history_edit_id, feature.id)
        self.assertTrue(manager.cancel_history_sketch())
        self.assertIsNone(manager._auto_projected_source)
        self.assertEqual(manager.parametric_graph.to_data(), current)
        self.assertFalse(manager.graph_undo)

    def test_exact_reversed_duplicate_does_not_replace_boundary_or_block_independent_curve(self):
        manager = self.manager
        manager.show_browser_sketch(self.duplicate.id)
        self.assertIn(self.duplicate.id, {identity for identity, _ in manager._visible_sketch_projection_sources()})
        draft, feature = self.enter(reference=True, coplanar=True, canvas=True)
        self.assertIsNotNone(feature)
        links = feature.parameters['links']
        self.assertEqual([(link['kind'], link['source_id']) for link in links],
                         [('face', self.stock), ('sketch_curve', self.visible.id)])
        self.assertEqual(len(draft.results[feature.id].linked_edges), 5)
        manager.finish_history_sketch()
        final = manager.parametric_graph
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertNotIn(self.duplicate.id, {link['source_id'] for link in links})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact boundary only once.fcad')
            save_snapshot(snapshot, final.latest_solid, [], [], feature_graph=final)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        duplicate = reopened.feature_step(self.duplicate.id)
        moved = {**duplicate.parameters, 'points': {
            key: [value[0] + 7., value[1] + 3.] for key, value in duplicate.parameters['points'].items()}}
        reopened.edit(self.duplicate.id, parameters=moved)
        self.assertEqual(reopened.feature_step(feature.id).parameters['links'], links)
        self.assertEqual(len(reopened.results[feature.id].linked_edges), 5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())

    def test_without_reference_boundary_full_line_is_not_silently_discarded(self):
        self.manager.show_browser_sketch(self.duplicate.id)
        draft, feature = self.enter(reference=False, coplanar=True)
        self.assertEqual([link['source_id'] for link in feature.parameters['links']],
                         [self.visible.id, self.duplicate.id])
        self.assertEqual(len(draft.results[feature.id].linked_edges), 2)
