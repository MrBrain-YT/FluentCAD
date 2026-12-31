"""Chamfer insertion is an ordinary feature with a conservatively rebased suffix."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtWidgets

import test_timeline_reference_ui
from UI.main.timeline_fillet_dialog import TimelineFilletDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.timeline_chamfer import insert_timeline_chamfer


def stock():
    body = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 12, 14]})
    move = Feature.create('Later Move', 'move', {'translation': [4, 0, 0]}, body.id)
    return body, move, FeatureGraph([body, move])


class TimelineChamferModelTest(unittest.TestCase):
    def test_real_bevel_volume_stable_names_and_exact_surviving_face(self):
        body, move, graph = stock()
        solid = graph.results[body.id]
        chamfered = insert_timeline_chamfer(graph, 1, 0, 1.)
        chamfer = chamfered.features[1]
        length = solid.edges()[0].length
        self.assertAlmostEqual(chamfered.results[chamfer.id].volume, solid.volume - .5 * length)
        self.assertEqual(len(chamfered.results[chamfer.id].faces()), 7)
        survivor = next(i for i, face in enumerate(solid.faces()) if any(
            face.wrapped.IsEqual(updated.wrapped) for updated in chamfered.results[chamfer.id].faces()))
        ref = make_reference(body.id, solid, 'face', survivor, graph.body_names[body.id], body_frame=True)
        ref['track_survivors'] = False
        datum = Feature.create('Existing datum', 'datum_plane', {'face': ref}, body.id)
        with_plane = FeatureGraph([body, datum, move], previous=graph)
        original = with_plane.to_data()
        inserted = insert_timeline_chamfer(with_plane, 1, 0, 1.)
        replay = inserted.features[1:3]
        self.assertEqual(replay[0].kind, 'chamfer')
        self.assertEqual(replay[1].parameters['face']['feature_id'], replay[0].id)
        self.assertTrue(replay[1].parameters['face']['body_frame'])
        self.assertFalse(replay[1].parameters['face']['track_survivors'])
        self.assertFalse(replay[0].parameters['edges'][0]['track_survivors'])
        self.assertEqual(inserted.features[-1].id, move.id)
        self.assertEqual(inserted.features[-1].input_id, replay[0].id)
        self.assertEqual(inserted.body_names[move.id], with_plane.body_names[move.id])
        for attribute in ('origin', 'x_dir', 'z_dir'):
            self.assertLess((getattr(inserted.results[datum.id], attribute) -
                             getattr(with_plane.results[datum.id], attribute)).length, 1.e-8)
        self.assertEqual(with_plane.to_data(), original)
        named_move = Feature.create('Native named move', 'move', {'translation': [4, 0, 0], 'copy': False,
                                    'body_targets': [graph.body_names[body.id][0]]}, body.id)
        named = insert_timeline_chamfer(FeatureGraph([body, named_move], previous=graph), 1, 0, 1.)
        self.assertEqual(named.features[-1].parameters, named_move.parameters)
        self.assertAlmostEqual(named.latest_solid.volume, inserted.latest_solid.volume)

    def test_reject_modified_face_non_whitelisted_dependants_and_independent_final(self):
        body, move, graph = stock()
        solid = graph.latest_solid if graph.latest_solid_id == body.id else graph.results[body.id]
        edge = solid.edges()[0]
        touched = next(i for i, face in enumerate(solid.faces()) if any(other.is_same(edge) for other in face.edges()))
        ref = make_reference(body.id, solid, 'face', touched, graph.body_names[body.id])
        datum = Feature.create('Cut-face reference', 'datum_plane', {'face': ref}, body.id)
        changed = FeatureGraph([body, datum, move], previous=graph)
        before = changed.to_data()
        with self.assertRaisesRegex(ValueError, 'Cut-face reference.*unchanged'):
            insert_timeline_chamfer(changed, 1, 0, .7)
        self.assertEqual(changed.to_data(), before)
        scale = Feature.create('Downstream scale', 'scale', {'factors': [2., 2., 2.]}, move.id)
        cascade = FeatureGraph([body, move, scale], previous=graph)
        with self.assertRaisesRegex(ValueError, 'Downstream scale.*unsupported dependent'):
            insert_timeline_chamfer(cascade, 1, 0, .8)
        other = Feature.create('Unrelated replacement', 'primitive', {'type': 'box', 'dimensions': [1, 2, 3]})
        with self.assertRaisesRegex(ValueError, 'independent solid'):
            insert_timeline_chamfer(FeatureGraph([body, other]), 1, 0, .5)
        for step, index, distance, message in [(0, 0, 1, 'marker between'), (2, 0, 1, 'marker between'),
                                                (1, 99, 1, 'straight edge'), (1, 0, 0, 'positive'),
                                                (1, 0, float('nan'), 'positive'), (1, 0, 100, 'Chamfer')]:
            with self.subTest(step=step, index=index, distance=distance), self.assertRaisesRegex(ValueError, message):
                insert_timeline_chamfer(graph, step, index, distance)
        second = Feature.create('Second body', 'primitive', {'type': 'box', 'dimensions': [1., 2., 3.]}, body.id)
        tail = Feature.create('Tail', 'move', {'translation': [0, 1, 0]}, second.id)
        with self.assertRaisesRegex(ValueError, 'one historical solid'):
            insert_timeline_chamfer(FeatureGraph([body, second, tail]), 2, 0, 1.)
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [2, 6]})
        moved = Feature.create('Tail', 'move', {'translation': [1, 0, 0]}, cylinder.id)
        with self.assertRaisesRegex(ValueError, 'straight edge between two planar'):
            insert_timeline_chamfer(FeatureGraph([cylinder, moved]), 1, 0, .25)

    def test_archive_ordinary_chamfer_works_in_current_and_history(self):
        _, move, graph = stock()
        candidate = insert_timeline_chamfer(graph, 1, 0, .45)
        chamfer = candidate.features[1]
        with TemporaryDirectory() as tmp:
            name = Path(tmp) / 'chamfer.fcad'
            save_snapshot(name, candidate.latest_solid, [], [], feature_graph=candidate,
                          graph_history={'undo': [graph.to_data()], 'redo': [candidate.to_data()]})
            _, _, _, reopened, history = load_snapshot(name, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(reopened.to_data(), candidate.to_data())
        self.assertEqual(reopened.features[-1].input_id, chamfer.id)
        self.assertEqual(reopened.latest_solid_id, move.id)
        self.assertAlmostEqual(reopened.latest_solid.volume, candidate.latest_solid.volume)
        self.assertEqual(history['undo'], [graph.to_data()])
        self.assertEqual(history['redo'], [candidate.to_data()])


class TimelineChamferUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_marker_action_native_edge_picker_preview_cancel_accept_and_undo_redo(self):
        owner, _, _ = test_timeline_reference_ui.TimelineReferenceTest.layout(self)
        box, move, graph = stock()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(plotter.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.plotter = plotter
        owner.report_status = Mock()
        owner.panel_inputs = Mock()
        manager.install_parametric_graph(graph)
        manager.timeline_callback = owner.refresh_timeline
        owner.refresh_timeline()
        plotter.show(auto_close=False)
        plotter.camera.SetFocalPoint(0., 0., 0.)
        plotter.camera.SetPosition(0., 0., 50.)
        plotter.camera.SetViewUp(0., 1., 0.)
        plotter.camera.SetParallelProjection(True)
        plotter.camera.SetParallelScale(12.)
        pose = tuple(tuple(item) for item in plotter.camera_position)
        self.assertFalse(owner.history_insert_chamfer_action.isEnabled())
        owner.move_history_marker(1)
        self.assertTrue(owner.history_insert_chamfer_action.isEnabled())
        preview = owner.timeline_preview
        opacity = preview.actor.GetProperty().GetOpacity()

        def exec_dialog(dialog, outcome):
            self.assertIsInstance(dialog, TimelineFilletDialog)
            self.assertTrue(dialog.chamfer)
            self.assertTrue(preview.actor.GetPickable())
            self.assertFalse(owner.timeline_widget.isEnabled())
            shape = graph.results[box.id]
            top = max(shape.faces(), key=lambda face: face.normal_at().Z)
            face_center = top.center()
            edge = next(e for e in top.edges() if abs(e.center().X - face_center.X) > 2.)
            point = edge.center()*.97 + face_center*.03
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            plotter.iren.interactor.SetEventPosition(*[round(p) for p in renderer.GetDisplayPoint()[:2]])
            manager.operation_scene_click()
            self.assertIsNotNone(dialog.edge)
            self.assertTrue(shape.edges()[dialog.edge].is_same(edge))
            self.assertIsNotNone(dialog.result_actor, dialog.issue.text())
            self.assertFalse(dialog.result_actor.GetPickable())
            self.assertLess(preview.actor.GetProperty().GetOpacity(), opacity)
            candidate = dialog._prepared
            volume = candidate.results[candidate.features[1].id].volume
            self.assertAlmostEqual(volume, shape.volume - edge.length/2)
            self.assertIs(manager.parametric_graph, graph)
            self.assertFalse(manager.graph_undo)
            if outcome:
                dialog.accept()
                self.assertIs(dialog.candidate, candidate)
            else:
                dialog.reject()
            return dialog.result()

        owner.panel_inputs.exec_dialog.side_effect = lambda dialog: exec_dialog(dialog, False)
        owner.history_insert_chamfer_action.trigger()
        self.assertIs(owner.timeline_preview, preview)
        self.assertEqual(preview.actor.GetProperty().GetOpacity(), opacity)
        self.assertFalse(preview.actor.GetPickable())
        self.assertTrue(owner.timeline_widget.isEnabled())
        self.assertIs(manager.parametric_graph, graph)
        self.assertIsNone(manager.operation_scene_click)

        owner.panel_inputs.exec_dialog.side_effect = lambda dialog: exec_dialog(dialog, True)
        owner.history_insert_chamfer_action.trigger()
        self.assertEqual(owner.timeline_widget.marker_row, 2)
        self.assertEqual(manager.parametric_graph.features[-1].kind, 'chamfer')
        owner.step_timeline('last')
        updated = manager.parametric_graph
        self.assertIsNone(owner.timeline_preview)
        self.assertFalse(manager.interaction_locked)
        self.assertEqual(updated.features[1].kind, 'chamfer')
        self.assertEqual(updated.latest_solid_id, move.id)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(tuple(tuple(item) for item in plotter.camera_position), pose)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), updated.to_data())
