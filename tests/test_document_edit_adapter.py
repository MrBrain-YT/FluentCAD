"""Adapter coverage for committed CAD and mesh chronology, not keyboard routing."""

from types import SimpleNamespace
import unittest

from UI.main.document_edit_adapter import DocumentEditAdapter, recorded_edit
from UI.main.document_tabs import Document
from test_mesh_scene_atomic import body


class DocumentEditAdapterTest(unittest.TestCase):
    def setUp(self):
        manager = SimpleNamespace(sketch_editing=False, selecting_sketch_plane=False, pending_sketch=False)
        self.model = dict(graph=None, current=None, meshes=(), planes=[], timeline={'cursor': 0})
        self.owner = SimpleNamespace(action_manager=manager, capture_document_state=lambda: self.model.copy())
        docs = self.docs = SimpleNamespace(owner=self.owner, switching=False, current=Document())
        self.owner.documents = docs
        self.adapter = docs.edit_adapter = DocumentEditAdapter(docs)

    def test_explicit_mixed_commits_record_cad_and_mesh_without_rendering_or_rollback(self):
        first, later = object(), object()
        piece = body('a')
        recorded_edit(self.owner, 'Box', lambda: self.model.update(graph=first))
        recorded_edit(self.owner, 'Insert mesh', lambda: self.model.update(meshes=(piece,)))
        recorded_edit(self.owner, 'Cut', lambda: self.model.update(graph=later))
        journal = self.docs.current.edit_history
        self.assertEqual(journal.undo_label, 'Cut')
        self.assertTrue(journal.undo(journal.lease, lambda previous, target:
                                     previous['graph'] is later and target['graph'] is first
                                     and target['meshes'][0] is piece))
        self.assertEqual(journal.undo_label, 'Insert mesh')

    def test_same_document_failed_edit_or_outer_cancel_does_not_consume_history(self):
        recorded_edit(self.owner, 'Box', lambda: self.model.update(graph=object()))
        journal = self.docs.current.edit_history
        before = journal.lease
        self.assertFalse(recorded_edit(self.owner, 'Cancel', lambda: False))
        self.assertEqual(journal.undo_label, 'Box')
        self.assertEqual(journal.lease, before)
        with self.assertRaises(RuntimeError):
            recorded_edit(self.owner, 'Rejected', lambda: (_ for _ in ()).throw(RuntimeError('native rejection')))
        self.assertEqual(journal.lease, before)

    def test_old_writer_does_not_silently_leave_a_wrong_predecessor_and_tab_stales_pin(self):
        recorded_edit(self.owner, 'Box', lambda: self.model.update(graph=object()))
        old_document = self.docs.current
        journal = old_document.edit_history
        self.model.update(graph=object())  # intentionally bypass the adapter
        recorded_edit(self.owner, 'Mesh copy', lambda: self.model.update(meshes=(body('b'),)))
        self.assertIsNot(old_document.edit_history, journal)
        outstanding = self.adapter.begin('Stale insert')
        self.adapter.before_switch(old_document)
        self.docs.current = Document()
        self.assertFalse(self.adapter.publish(outstanding))
        self.assertIsNone(self.docs.current.edit_history)

    def test_mixed_dispatch_uses_mesh_stage_then_cad_checkpoint_without_touching_live_camera(self):
        from unittest.mock import Mock, patch

        self.docs.can_switch = lambda: True
        self.docs.refresh = Mock()
        self.owner.report_status = Mock()
        self.model.update(view={'camera': 'first view', 'ground_plane': True})
        saved = object()
        piece = body('a')
        recorded_edit(self.owner, 'Box', lambda: self.model.update(graph=saved))
        recorded_edit(self.owner, 'Mesh', lambda: self.model.update(meshes=(piece,)))
        recorded_edit(self.owner, 'Cut', lambda: self.model.update(graph=object()))
        self.model.update(view={'camera': 'rotated view', 'ground_plane': True})
        self.owner.restore_document_state = lambda state, _path: self.model.update(state)
        self.assertTrue(self.docs.current.mixed_history)
        self.assertTrue(self.adapter.step())
        self.assertIs(self.model['graph'], saved)
        self.assertEqual(self.model['view']['camera'], 'rotated view')
        self.assertEqual(self.model['meshes'], (piece,))

        def install_meshes(target):
            self.model['meshes'] = target['meshes']
            return True

        with patch.object(self.adapter, '_restore_meshes', side_effect=install_meshes):
            self.assertTrue(self.adapter.step())
            self.assertEqual(self.model['meshes'], ())
            self.assertTrue(self.adapter.step(redo=True))
            self.assertEqual(self.model['meshes'], (piece,))
        self.model.update(graph=object())  # committed by a writer not ported yet
        self.assertFalse(self.adapter.step())
        self.owner.report_status.assert_called_with('This edit was not recorded in the shared history.')

    def test_failed_mixed_restore_preserves_visible_state_and_cursor(self):
        from unittest.mock import Mock

        self.docs.can_switch = lambda: True
        self.docs.refresh = Mock()
        self.owner.report_status = Mock()
        old_graph, new_graph = object(), object()
        self.model.update(view={})
        piece = body('a')
        recorded_edit(self.owner, 'Box', lambda: self.model.update(graph=old_graph))
        recorded_edit(self.owner, 'Mesh', lambda: self.model.update(meshes=(piece,)))
        recorded_edit(self.owner, 'Cut', lambda: self.model.update(graph=new_graph))
        lease = self.docs.current.edit_history.lease

        def restore(state, _path):
            self.model.update(state)
            if state['graph'] is old_graph:
                raise RuntimeError('controlled native failure')

        self.owner.restore_document_state = restore
        self.assertFalse(self.adapter.step())
        self.assertIs(self.model['graph'], new_graph)
        self.assertEqual(self.model['meshes'], (piece,))
        self.assertEqual(self.docs.current.edit_history.lease, lease)
        self.assertEqual(self.docs.current.edit_history.undo_label, 'Cut')

    def test_staged_gap_cannot_discard_previous_journal_when_edit_rejected(self):
        old = object()
        recorded_edit(self.owner, 'Box', lambda: self.model.update(graph=old))
        journal = self.docs.current.edit_history
        self.model.update(graph=object())
        self.assertFalse(recorded_edit(self.owner, 'Rejected mesh', lambda: False))
        self.assertIs(self.docs.current.edit_history, journal)
        self.model.update(graph=old)
        self.assertEqual(self.docs.current.edit_history.undo_label, 'Box')

    def test_legacy_profile_consumption_is_recorded_with_its_result(self):
        manager = self.owner.action_manager
        manager.parametric_graph = None
        piece = body('a')
        recorded_edit(self.owner, 'Mesh', lambda: self.model.update(meshes=(piece,)))
        manager.pending_sketch = True
        manager.activated_sketch_id = 1
        self.model.update(legacy_sketches={1: {'label': 'Section'}})
        solid = object()

        def apply():
            manager.pending_sketch = False
            self.model.update(current=solid, timeline={'cursor': 1})

        recorded_edit(self.owner, 'Extrude', apply, consuming_sketch=True)
        journal = self.docs.current.edit_history
        self.assertEqual(journal.undo_label, 'Extrude')
        self.assertTrue(journal.undo(journal.lease, lambda current, before:
                                     current['current'] is solid and before['current'] is None
                                     and before['meshes'] == (piece,) and before['legacy_sketches'] == {}))
        self.assertEqual(journal.undo_label, 'Mesh')

    def test_rename_is_a_model_edit_and_does_not_restore_old_canvas_or_inspection(self):
        from unittest.mock import Mock

        self.docs.can_switch = lambda: True
        self.docs.refresh = Mock()
        self.owner.report_status = Mock()
        current_canvas = object()
        self.model.update(view={}, visibility={'origin_labels': {'XY': 'Before'}})
        recorded_edit(self.owner, 'Mesh', lambda: self.model.update(meshes=(body('a'),)))
        self.model.update(canvas_image=current_canvas, view={'section_analyses': [{'name': 'Recent'}]})
        recorded_edit(self.owner, 'Rename', lambda: self.model.update(visibility={'origin_labels': {'XY': 'After'}}))
        self.owner.restore_document_state = lambda state, _path: self.model.update(state)
        self.assertTrue(self.adapter.step())
        self.assertEqual(self.model['visibility']['origin_labels'], {'XY': 'Before'})
        self.assertEqual(self.model['view']['section_analyses'], [{'name': 'Recent'}])
        self.assertIs(self.model['canvas_image'], current_canvas)
        self.assertTrue(self.adapter.step(redo=True))
        self.assertEqual(self.model['visibility']['origin_labels'], {'XY': 'After'})

    def test_reviewed_model_replacement_clears_the_mixed_history(self):
        recorded_edit(self.owner, 'Mesh', lambda: self.model.update(meshes=(body('a'),)))
        document = self.docs.current
        self.assertTrue(document.mixed_history)
        journal, lease = document.edit_history, document.edit_history.lease
        self.adapter.clear(document)
        self.assertFalse(journal.is_current(lease))
        self.assertIsNone(document.edit_history)
        self.assertFalse(document.mixed_history)
        self.assertIsNone(self.adapter.step())

    def test_appearance_and_mesh_follow_one_order_without_reinstalling_model(self):
        from unittest.mock import Mock, patch

        self.docs.can_switch = lambda: True
        self.docs.refresh = Mock()
        self.owner.report_status = Mock()
        self.owner.restore_document_state = Mock(side_effect=AssertionError('Appearance must not reinstall CAD'))
        graph = object()
        self.model.update(graph=graph, view={'camera': 'original'})
        piece = body('a')
        styles = [{'body': 'old-body', 'color': '#112233'}]
        palette = [{'name': 'Paint', 'color': '#112233'}]

        def draw_appearance(*, bodies, faces, palette):
            self.model['view'] = {**self.model['view'], 'body_appearances': bodies,
                                  'face_appearances': faces, 'appearance_palette': palette}

        self.owner.model_browser = SimpleNamespace(finish_appearance_preview=draw_appearance)
        recorded_edit(self.owner, 'First appearance', lambda: draw_appearance(bodies=styles, faces=[], palette=palette))
        self.assertTrue(self.docs.current.mixed_history)
        recorded_edit(self.owner, 'Insert mesh', lambda: self.model.update(meshes=(piece,)))
        self.model['view']['camera'] = 'new camera'

        def install_meshes(target):
            self.model['meshes'] = target['meshes']
            return True

        with patch.object(self.adapter, '_restore_meshes', side_effect=install_meshes):
            self.assertTrue(self.adapter.step())
            self.assertEqual(self.model['meshes'], ())
            self.assertEqual(self.model['view']['body_appearances'], styles)
            self.assertTrue(self.adapter.step())
            self.assertEqual(self.model['view']['body_appearances'], [])
            self.assertEqual(self.model['view']['appearance_palette'], [])
            self.assertTrue(self.adapter.step(redo=True))
            self.assertEqual(self.model['view']['body_appearances'], styles)
            self.assertEqual(self.model['view']['appearance_palette'], palette)
            self.assertTrue(self.adapter.step(redo=True))
            self.assertEqual(self.model['meshes'], (piece,))
        self.assertIs(self.model['graph'], graph)
        self.assertEqual(self.model['view']['camera'], 'new camera')
        self.owner.restore_document_state.assert_not_called()

    def test_rejected_visual_restore_keeps_appearance_and_redo_cursor(self):
        from unittest.mock import Mock

        self.docs.can_switch = lambda: True
        self.docs.refresh = Mock()
        self.owner.report_status = Mock()
        self.model.update(view={'body_appearances': [{'color': '#123456'}]})
        recorded_edit(self.owner, 'Recolor', lambda: self.model.update(view={'body_appearances': [{'color': '#654321'}]}))
        lease = self.docs.current.edit_history.lease

        def draw(*, bodies, faces, palette):
            self.model.update(view={'body_appearances': bodies, 'face_appearances': faces, 'appearance_palette': palette})
            if bodies == [{'color': '#123456'}]:
                raise RuntimeError('injected visual restore failure')

        self.owner.model_browser = SimpleNamespace(finish_appearance_preview=draw)
        self.assertFalse(self.adapter.step())
        self.assertEqual(self.model['view']['body_appearances'], [{'color': '#654321'}])
        self.assertEqual(self.docs.current.edit_history.lease, lease)
        self.assertEqual(self.docs.current.edit_history.undo_label, 'Recolor')
        self.assertIsNone(self.docs.current.edit_history.redo_label)


class CadPublicationBoundaryTest(unittest.TestCase):
    def test_first_native_graph_keeps_legacy_undo_baseline_inside_recorded_boundary(self):
        from unittest.mock import Mock
        from UI.model.ActionManager import ActionManager

        initial = Mock(to_data=Mock(return_value={'features': []}))
        graph = SimpleNamespace(features=(SimpleNamespace(id='new', name='New model'),))
        host = SimpleNamespace(parametric_graph=None, graph_undo=[], _install_parametric_graph=Mock(return_value=True))
        observed = []

        def record(label, apply):
            self.assertEqual(label, 'New model')
            result = apply()
            observed.extend(host.graph_undo)
            return result

        host.record_graph_edit = record
        self.assertTrue(ActionManager.install_parametric_graph(host, graph, initial_undo=initial))
        self.assertEqual(observed, [{'features': []}])
        host.parametric_graph = graph
        with self.assertRaisesRegex(ValueError, 'initial Undo baseline'):
            ActionManager.install_parametric_graph(host, graph, initial_undo=initial)
