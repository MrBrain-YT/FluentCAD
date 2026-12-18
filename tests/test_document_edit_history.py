"""Contracts for the shared CAD/mesh publication journal."""
import unittest

from UI.model.document_edit_history import Checkpoint, DocumentEditHistory


def checkpoint(cad_count, mesh_count, cost=0):
    model = (cad_count, mesh_count)
    return Checkpoint(model, model, cost)


class AtomicHistoryTest(unittest.TestCase):
    def setUp(self):
        self.live = (0, 0)
        self.history = DocumentEditHistory(checkpoint(0, 0))

    def publish(self, old, target):
        self.assertEqual(self.live, old)
        self.live = target
        return True

    def commit(self, label, cad, mesh):
        return self.history.commit(self.history.lease, label, checkpoint(cad, mesh), self.publish)

    def test_interleaved_cad_and_mesh_are_one_order_and_new_edit_invalidates_redo(self):
        history = self.history
        for label, cad, mesh in (('Box', 1, 0), ('Import mesh', 1, 1),
                                 ('Cut', 2, 1), ('Separate mesh', 2, 3)):
            self.assertTrue(self.commit(label, cad, mesh))
        for expected in ((2, 1), (1, 1), (1, 0), (0, 0)):
            self.assertTrue(history.undo(history.lease, self.publish))
            self.assertEqual(self.live, expected)
        self.assertIsNone(history.undo_label)
        for expected in ((1, 0), (1, 1)):
            self.assertTrue(history.redo(history.lease, self.publish))
            self.assertEqual(self.live, expected)
        self.assertTrue(self.commit('New import', 1, 2))
        self.assertIsNone(history.redo_label)

    def test_stale_lease_and_failed_native_publish_cannot_move_cursor(self):
        history = self.history
        before = history.lease
        self.assertTrue(self.commit('Box', 1, 0))
        current = history.lease
        self.assertFalse(history.commit(before, 'Stale mesh', checkpoint(1, 1), self.publish))
        self.assertFalse(history.undo(current, lambda _old, _new: False))
        self.assertEqual(history.lease, current)
        self.assertEqual(history.undo_label, 'Box')
        self.assertTrue(history.undo(current, self.publish))
        self.assertNotEqual(history.lease, before)
        self.assertFalse(history.commit(before, 'ABA', checkpoint(0, 1), self.publish))

    def test_draft_cancel_keeps_redo_stack_and_successful_finish_is_one_entry(self):
        history = self.history
        self.commit('Box', 1, 0)
        self.assertTrue(history.undo(history.lease, self.publish))
        self.assertTrue(history.begin_draft(history.lease))
        self.assertFalse(self.commit('Unfinished sketch', 1, 0))
        self.assertIsNone(history.redo_label)
        self.assertTrue(history.cancel_draft(history.lease, lambda old: old == (0, 0)))
        self.assertEqual(history.redo_label, 'Box')
        self.assertTrue(history.begin_draft(history.lease))
        self.assertTrue(history.commit(history.lease, 'Finish sketch', checkpoint(2, 0), self.publish, finish_draft=True))
        self.assertIsNone(history.redo_label)
        self.assertEqual(history.undo_label, 'Finish sketch')
        self.assertTrue(history.undo(history.lease, self.publish))
        self.assertEqual(self.live, (0, 0))

    def test_byte_budget_drops_only_oldest_unreachable_checkpoints(self):
        history = DocumentEditHistory(checkpoint(0, 0, 4), limit=5, byte_budget=12)
        for value in (1, 2, 3):
            self.assertTrue(history.commit(history.lease, f'Edit {value}', checkpoint(value, 0, 4), self.publish))
        self.assertTrue(history.undo(history.lease, self.publish))
        self.assertTrue(history.undo(history.lease, self.publish))
        self.assertEqual(self.live, (1, 0))
        self.assertFalse(history.undo(history.lease, self.publish))

    def test_undo_uses_the_observed_predecessor_when_nongeometry_state_changed(self):
        initial = Checkpoint((0, 0), {'camera': 'original'})
        changed = Checkpoint(initial.identity, {'camera': 'rotated'})
        target = Checkpoint((1, 0), {'camera': 'rotated'})
        history = DocumentEditHistory(initial)
        self.assertFalse(history.commit(history.lease, 'Invalid predecessor', target,
                                        lambda old, new: self.fail('unexpected install'),
                                        observed_before=Checkpoint((0, 1), {})))
        self.assertTrue(history.commit(history.lease, 'Box', target, lambda old, new: True,
                                       observed_before=changed))
        self.assertTrue(history.undo(history.lease, lambda old, previous: previous is changed.state))
