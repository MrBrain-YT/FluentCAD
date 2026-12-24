"""Several earlier features each own their selected target faces."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.main.sketch_projection_targets import SketchProjectionTargets
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import surface_projection_target_id
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND


def target_features(*, small=False):
    features = []
    for name, z, a, b in (('Upper support', 0., 8., 4.),
                          ('Lower support', -4., 1.5 if small else 8., .5 if small else 4.)):
        plane = Feature.create(name + ' frame', 'datum_plane', {'origin': [0., 0., z]})
        ellipse = Feature.create(name + ' outline', 'planar_sketch', {
            'points': {'c': [0., 0.]},
            'entities': [{'type': 'ellipse', 'center': 'c', 'radius_x': a, 'radius_y': b}],
        }, plane.id)
        profile_key, = FeatureGraph([plane, ellipse]).results[ellipse.id].profile_keys
        face = Feature.create(name, PATCH_KIND, {'profile_key': profile_key}, ellipse.id)
        features.extend((plane, ellipse, face))
    frame = Feature.create('Source frame', 'datum_plane', {'origin': [0., 0., 5.]})
    source = Feature.create('Two source curves', 'planar_sketch', {
        'points': {'a': [-2., 1.], 'b': [2., 1.], 'c': [-2., -1.], 'd': [2., -1.]},
        'entities': [{'type': 'line', 'points': ends} for ends in (['a', 'b'], ['c', 'd'])],
    }, frame.id)
    receiver = Feature.create('Receiver', 'planar_sketch', {'entities': []}, frame.id)
    graph = FeatureGraph([*features, frame, source, receiver])
    return graph, source, receiver, features[2], features[5]


class ProjectionTargetFeaturesTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def open_session(self, *, small=False, mode='vector', many=True):
        self.graph, self.source, self.receiver, self.first, self.second = target_features(small=small)
        scene = self.scene = pv.Plotter(off_screen=True, window_size=(620, 470))
        self.addCleanup(scene.close)
        manager = self.manager = ActionManager(scene)
        manager.parametric_graph = self.graph
        manager.start_history_sketch(self.receiver.id)
        scene.view_xy()
        scene.enable_parallel_projection()
        scene.camera.parallel_scale = 12.
        scene.show(auto_close=False)
        scene.camera.clipping_range = (.1, 300.)
        catalog = {item.id: item.name for item in (self.first, self.second)}
        settings = lambda: (mode, (0., 0., -1.) if mode == 'vector' else None)
        self.session = SketchSurfaceProjectionSession(manager, self.source.id, self.first.id,
                                                        settings, target_catalog=catalog)
        manager.sketch_modifier = self.session
        self.addCleanup(manager.stop_sketch_modifier)
        self.status = []
        manager.status_callback = self.status.append
        self.picker = SketchProjectionTargets(catalog, self.first.id)
        self.picker.attach(self.session)
        self.picker.show()
        self.addCleanup(self.picker.close)
        self.review = SketchIntersectionReview(str, projected=True)
        self.review.attach(self.session)
        self.addCleanup(self.review.close)
        self.session.set_multiple_faces(True)
        if many:
            self.session.set_multiple_sources(True)
            self.click(0., 1., 5.)
            self.click(0., -1., 5.)
            self.assertTrue(self.session.finish_source_selection())
        else:
            self.click(0., 1., 5.)

    def click(self, x, y, z):
        renderer = self.scene.renderer
        renderer.SetWorldPoint(x, y, z, 1.)
        renderer.WorldToDisplay()
        xp, yp, _ = renderer.GetDisplayPoint()
        self.scene.iren.interactor.SetEventPosition(round(xp), round(yp))
        self.manager._on_click()

    def switch(self, item):
        self.picker.active.setCurrentIndex(self.picker.active.findData(item.id))
        self.assertEqual(self.session.target_id, item.id)

    def test_overlapping_faces_share_local_index_but_keep_distinct_3d_links_and_one_undo(self):
        self.open_session()
        before = self.manager.history_edit_graph.to_data()
        starter = self.session.target_actor
        self.click(0., 0., 0.)
        self.switch(self.second)
        self.assertNotIn(starter, self.scene.renderer.actors.values())
        self.click(0., 0., -4.)
        self.assertEqual(self.session.faces, [(self.first.id, 0), (self.second.id, 0)])
        self.assertEqual(self.picker.faces.topLevelItemCount(), 2)
        self.assertEqual(self.review.rows.topLevelItemCount(), 4)
        labels = [self.review.rows.topLevelItem(i).text(0) for i in range(4)]
        self.assertEqual([('Upper support' in text, 'Lower support' in text) for text in labels],
                         [(True, False), (False, True), (True, False), (False, True)])
        self.assertIn('Face 1', labels[1])
        self.assertIn('Source 2', labels[2])
        self.assertEqual(len({row.key for row in self.session.review_rows}), 4)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertTrue(self.session.confirm())
        self.assertEqual(self.picker.faces.topLevelItemCount(), 0)
        current = self.manager.history_edit_graph
        links = current.feature_step(self.receiver.id).parameters['links']
        self.assertEqual([surface_projection_target_id(link) for link in links],
                         [self.first.id, self.second.id, self.first.id, self.second.id])
        self.assertTrue(all(link['vector'] == [0., 0., -1.] for link in links))
        data = current.results[self.receiver.id]
        self.assertEqual(sorted(round(edge.center().Z) for _, edge in data.linked_edges), [-4, -4, 0, 0])
        with TemporaryDirectory() as folder:
            path = Path(folder, 'Overlapping supports.fcad')
            save_snapshot(path, current.latest_solid, [], [], feature_graph=current)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), current.to_data())
        self.manager.stop_sketch_modifier()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())

    def test_invalid_feature_member_prevents_atomic_commit_and_can_be_removed_from_list(self):
        self.open_session(small=True, many=False)
        before = self.manager.history_edit_graph.to_data()
        self.click(0., 0., 0.)
        self.assertEqual(len(self.session.preview_links), 1)
        self.switch(self.second)
        self.click(0., 0., -4.)
        self.assertEqual(self.picker.faces.topLevelItemCount(), 2)
        self.assertFalse(self.session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.session.preview_links)
        self.picker.faces.setCurrentItem(self.picker.faces.topLevelItem(1))
        QtTest.QTest.mouseClick(self.picker.remove, QtCore.Qt.LeftButton)
        self.assertEqual(self.session.faces, [(self.first.id, 0)])
        self.assertEqual(self.session.target_id, self.second.id)
        self.assertTrue(self.session.confirm())
        link, = self.manager.history_edit_graph.feature_step(self.receiver.id).parameters['links']
        self.assertEqual(surface_projection_target_id(link), self.first.id)

    def test_disabled_mode_keeps_only_current_feature_face_and_clear_cannot_change_graph(self):
        self.open_session(many=False, mode='closest')
        before = self.manager.history_edit_graph.to_data()
        self.click(0., 0., 0.)
        self.switch(self.second)
        self.click(0., 0., -4.)
        QtTest.QTest.mouseClick(self.picker.clear, QtCore.Qt.LeftButton)
        self.assertFalse(self.session.faces)
        self.assertFalse(self.session.preview_links)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.click(0., 0., -4.)
        self.switch(self.first)
        self.session.set_multiple_faces(False)
        self.assertIsNone(self.session.face)
        self.assertFalse(self.session.set_target_feature(self.second.id))
        self.click(0., 0., 0.)
        self.assertEqual(self.session.face, 0)
        self.session.set_multiple_faces(True)
        self.assertEqual(self.session.faces, [(self.first.id, 0)])
        self.assertTrue(self.session.confirm())
        link, = self.manager.history_edit_graph.feature_step(self.receiver.id).parameters['links']
        self.assertEqual(surface_projection_target_id(link), self.first.id)

    def test_selected_faces_keep_unpickable_outlines_across_overlapping_supports(self):
        self.open_session(many=False)
        self.click(0., 0., 0.)
        upper = (self.first.id, 0)
        lower = (self.second.id, 0)
        self.assertTrue(self.session.target_outline.outlines[upper])
        self.switch(self.second)
        self.click(0., 0., -4.)
        outlines = self.session.target_outline.outlines
        self.assertEqual(set(outlines), {upper, lower})
        self.assertTrue(all(not actor.GetPickable() for actors in outlines.values() for actor in actors))
        self.assertAlmostEqual(outlines[upper][0].GetProperty().GetOpacity(), .52)
        self.assertAlmostEqual(outlines[lower][0].GetProperty().GetOpacity(), 1.)
        self.assertAlmostEqual(outlines[upper][0].GetCenter()[2], 0.)
        self.assertAlmostEqual(outlines[lower][0].GetCenter()[2], -4.)
        self.picker.faces.setCurrentItem(self.picker.faces.topLevelItem(0))
        self.assertEqual(self.session.focused_target, upper)
        self.assertAlmostEqual(outlines[upper][0].GetProperty().GetLineWidth(), 5.)
        self.picker.outlines.setChecked(False)
        self.assertFalse(self.session.target_outline.outlines)
        self.assertEqual(set(self.session.faces), {upper, lower})
        self.picker.outlines.setChecked(True)
        self.assertEqual(set(outlines), {upper, lower})
        self.assertTrue(self.session.remove_target_face(lower))
        self.assertEqual(set(outlines), {upper})
        self.manager.stop_sketch_modifier()
        self.assertFalse(outlines)
        self.assertFalse(self.manager.undo_solid())

    def test_stale_tool_cannot_switch_replace_mesh_or_drop_a_reviewed_face(self):
        self.open_session(many=False)
        self.click(0., 0., 0.)
        mesh, actor = self.session.target_mesh, self.session.target_actor
        old_picks = list(self.session.faces)
        manager = self.manager
        manager.history_edit_graph = FeatureGraph.from_data(manager.history_edit_graph.to_data())
        with patch.object(self.scene, 'add_mesh', side_effect=AssertionError('stale action created a mesh')):
            self.assertFalse(self.session.set_target_feature(self.second.id))
            self.assertFalse(self.session.remove_target_face(old_picks[0]))
            self.assertFalse(self.session.clear_target_faces())
        self.assertEqual(self.session.faces, old_picks)
        self.assertIs(self.session.target_mesh, mesh)
        self.assertIs(self.session.target_actor, actor)
        self.assertFalse(self.session.confirm())
