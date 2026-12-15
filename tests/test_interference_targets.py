"""Component interference expands visible bodies without double counting."""
import unittest

from UI.model.interference_targets import InterferenceTargets


class InterferenceTargetsTest(unittest.TestCase):
    def test_visible_members_respect_occurrence_and_group_pair_count(self):
        mapping = {'first': {0, 1}, 'linked': {2, 3, 5}, 'empty': set(), 'external': {6}}
        state = InterferenceTargets.resolve({0, 1, 3, 4, 6}, mapping, components=True)
        self.assertEqual(state.available, {'first', 'linked', 'external'})
        self.assertEqual(state.body_owners({'first', 'linked'}), {0: 'first', 1: 'first', 3: 'linked'})
        self.assertEqual(state.pair_count({'first', 'linked'}), 2)
        self.assertEqual(state.pair_count({'first'}), 0)
        self.assertEqual(state.pair_count(state.available), 5)
        raw = InterferenceTargets.resolve({0, 1, 3, 4, 6}, mapping, components=False)
        self.assertEqual(raw.body_owners({1, 3, 4}), {1: 1, 3: 3, 4: 4})
        self.assertEqual(raw.pair_count(raw.available), 10)

    def test_ambiguous_ownership_is_not_assigned_by_order(self):
        state = InterferenceTargets.resolve({0, 1, 2}, {'first': {0, 1}, 'other': {1, 2}}, components=True)
        with self.assertRaisesRegex(ValueError, 'more than one'):
            state.body_owners(state.available)
