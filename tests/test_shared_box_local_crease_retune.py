"""A localized crease can change sign without moving the other crease or its cage."""
from copy import deepcopy
from unittest import TestCase

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.form_shared_box import (
    build_shared_form_box, insert_shared_volume_knot, native_shared_box_face, shared_box_chart,
    shared_local_crease_records,
)
from UI.model.shared_box_local_crease import retune_shared_local_crease, uncrease_shared_local_loop
from test_shared_box_crease import point
from test_shared_box_local_crease import face_uv
from test_shared_box_paired_local_creases import design


class LocalCreaseRetuneTest(TestCase):
    def test_reverse_selected_crease_excludes_other_station_and_outside_carrier(self):
        _, _, pair, _ = design()
        source = deepcopy(pair)
        pair = insert_shared_volume_knot(pair, 0, .61)
        first, second = shared_local_crease_records(pair)
        selection = {key: second['hinge'][key] for key in ('axis', 'at')}
        neutral = uncrease_shared_local_loop(pair, **selection)
        retuned = retune_shared_local_crease(pair, .075, **selection)
        first_after, second_after = shared_local_crease_records(retuned)
        self.assertEqual(first_after, first)
        self.assertEqual(second_after, {**second, 'hinge': {**second['hinge'], 'strength': .075}})
        self.assertTrue(build_shared_form_box(retuned).is_valid)
        before_chart, after_chart, neutral_chart = map(shared_box_chart, (pair, retuned, neutral))
        self.assertEqual(after_chart.knots, before_chart.knots)
        for side in (4, 5):
            old, updated, flat = [
                BRepAdaptor_Surface(native_shared_box_face(chart, side).wrapped)
                for chart in (before_chart, after_chart, neutral_chart)
            ]
            for xy in ((.5,.7), (.1,.98), (.92,.97), (.6,second['hinge']['at'])):
                uv = face_uv(side, *xy)
                np.testing.assert_allclose(point(old, uv), point(updated, uv), atol=2.e-9)
            uv = face_uv(side, .6, .98)
            old_delta = point(old, uv) - point(flat, uv)
            new_delta = point(updated, uv) - point(flat, uv)
            self.assertGreater(np.linalg.norm(old_delta), .025)
            np.testing.assert_allclose(new_delta, -.5 * old_delta, atol=2.e-9)
        removed = shared_box_chart(uncrease_shared_local_loop(retuned, **selection))
        self.assertEqual(removed.knots, neutral_chart.knots)
        np.testing.assert_allclose(removed.points * removed.size,
                                   neutral_chart.points * neutral_chart.size, atol=1.e-8, rtol=0.)
        self.assertEqual(pair, insert_shared_volume_knot(source, 0, .61))

    def test_validates_before_replacing_and_preserves_no_op_identity(self):
        _, single, pair, _ = design()
        untouched = deepcopy(pair)
        second = shared_local_crease_records(pair)[1]['hinge']
        with self.assertRaisesRegex(ValueError, 'Select one recorded local'):
            retune_shared_local_crease(pair, .10)
        with self.assertRaisesRegex(ValueError, 'Select one recorded local'):
            retune_shared_local_crease(pair, .10, axis=second['axis'], at=.3141)
        for invalid in (True, float('nan'), float('inf'), 0., -.0009, .3501, '-0.15'):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'signed crease strength'):
                retune_shared_local_crease(pair, invalid, axis=second['axis'], at=second['at'])
        self.assertIs(retune_shared_local_crease(pair, second['strength'],
                                               axis=second['axis'], at=second['at']), pair)
        self.assertEqual(pair, untouched)
        self.assertEqual(shared_local_crease_records(retune_shared_local_crease(single, -.09))[0]['hinge']['strength'],
                         -.09)
