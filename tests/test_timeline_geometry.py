"""Timeline geometry must not claim unrelated or removed faces."""

import unittest

from UI.model.extrude_cut_scope import CUT_TARGETS
from UI.model.feature_graph import Feature
from UI.model.timeline_geometry import timeline_face_ids
from test_extrude_cut_scope import design


class TimelineGeometryTest(unittest.TestCase):
    def test_separate_primitives_claim_only_their_own_current_faces(self):
        second, sketch, graph = design()
        first = graph.features[0]
        a = timeline_face_ids(graph, [first.id])
        b = timeline_face_ids(graph, [second.id])
        self.assertEqual(len(a), 6)
        self.assertEqual(len(b), 6)
        self.assertFalse(a & b)
        self.assertEqual(a | b, set(range(12)))
        self.assertEqual(timeline_face_ids(graph, [second.id, first.id, second.id]), a | b)
        self.assertFalse(timeline_face_ids(graph, [sketch.id, 'unknown']))

    def test_later_scoped_cut_does_not_claim_untouched_stock(self):
        second, sketch, graph = design()
        names = graph.body_names[second.id]
        shapes = graph.results[second.id]
        cut_body = min(range(2), key=lambda index: shapes.solids()[index].center().X)
        operation = Feature.create('Cut', 'extrude', {
            'operation': 'cut', 'distance': 18., 'base_id': second.id,
            CUT_TARGETS: {'mode': 'keep', 'bodies': [names[cut_body]]},
        }, sketch.id)
        final = graph.inserting(len(graph.features), [operation])
        older = timeline_face_ids(final, [second.id])
        new = timeline_face_ids(final, [operation.id])
        self.assertEqual(len(older), 6)
        self.assertTrue(new)
        self.assertFalse(older & new)
        faces = final.latest_solid.faces()
        self.assertTrue(all(faces[index].center().X < 8. for index in new))

    def test_suppressed_step_is_not_highlighted(self):
        second, _, graph = design()
        muted = graph.with_suppression([second.id], True)
        self.assertFalse(timeline_face_ids(muted, [second.id]))
        self.assertEqual(len(timeline_face_ids(muted, [muted.features[0].id])), 6)


if __name__ == '__main__':
    unittest.main()
