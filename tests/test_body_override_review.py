"""Reviewed body color removal does not erase opacity or unlink its neighbors."""

from unittest import TestCase

from test_component_appearance_scope import paired_occurrences
from UI.model.appearance_palette import new_swatch_id
from UI.model.body_appearance import edit_body_appearances, resolve_body_styles
from UI.model.body_override_review import (
    body_override_targets_current, remove_body_overrides, review_body_overrides,
)


class BodyOverrideReviewTest(TestCase):
    def setUp(self):
        graph, _, _, _, _ = paired_occurrences()
        self.bodies = graph.latest_solid.solids()
        self.names = graph.body_names[graph.latest_solid_id]
        self.asset = new_swatch_id()
        entries = edit_body_appearances([], self.bodies, self.names, {0, 1}, '#123456')
        entries = edit_body_appearances(entries, self.bodies, self.names, {2}, opacity=41)
        self.entries = edit_body_appearances(entries, self.bodies, self.names, {3, 4}, '#112266',
                                             swatch=self.asset, opacity=72,
                                             finish={'metalness': 20, 'roughness': 27})

    def test_linked_body_override_removal_retains_own_opacity_and_source_color(self):
        review = review_body_overrides(self.bodies, self.names, self.entries, {2, 3, 4})
        self.assertEqual({target.index for target in review}, {3, 4})
        result = remove_body_overrides(self.bodies, self.names, self.entries, review)
        self.assertEqual(resolve_body_styles(result, self.bodies, self.names), {
            0: {'color': '#123456'}, 1: {'color': '#123456'}, 2: {'opacity': 41},
            3: {'opacity': 72}, 4: {'opacity': 72},
        })
        self.assertTrue(body_override_targets_current(self.bodies, self.names, review))
        self.assertFalse(body_override_targets_current(self.bodies, self.names, review, {4}))

    def test_review_rejects_hidden_unnamed_and_updated_member_without_partial_reset(self):
        with self.assertRaises(ValueError):
            review_body_overrides(self.bodies, self.names, self.entries, {3, 4}, {4})
        with self.assertRaises(ValueError):
            review_body_overrides(self.bodies, (*self.names[:-1], None), self.entries, {3, 4})
        review = review_body_overrides(self.bodies, self.names, self.entries, {3, 4})
        modified = edit_body_appearances(self.entries, self.bodies, self.names, {4}, '#112233')
        with self.assertRaisesRegex(ValueError, 'overrides changed'):
            remove_body_overrides(self.bodies, self.names, modified, review)
