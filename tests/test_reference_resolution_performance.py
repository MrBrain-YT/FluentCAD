"""Keep exact saved geometry identities while reducing OCC traversal."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from build123d import Box, Compound, Pos

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model import geometry_references as refs


class GeometryResolutionPerformanceTest(unittest.TestCase):
    def test_resolver_reuses_exact_shape_frame_for_all_candidates(self):
        shape = Compound([Pos(8 * i, 0, 0) * Box(3, 4, 5) for i in range(6)])
        for kind in ('face', 'edge', 'vertex'):
            with self.subTest(kind=kind):
                reference = refs.make_reference('stock', shape, kind, 0)
                # Resolve against a newly constructed shape, not the original
                # Python/OCC identity. The serialized fallback stays portable.
                reopened = Compound([Pos(8 * i, 0, 0) * Box(3, 4, 5) for i in range(6)])
                with patch.object(refs, '_frame', wraps=refs._frame) as frame:
                    self.assertEqual(refs.resolve_reference(reference, reopened, 'stock'), 0)
                    frame.assert_called_once_with(reopened)


    def test_batch_reuses_exact_placed_body_frame_without_changing_pins(self):
        from copy import deepcopy
        from build123d import Rot

        shape = Compound([Pos(11., 4., 7.) * Rot(12., -8., 21.) * Box(3., 4., 5.),
                          Pos(-9., 7., 2.) * Box(2., 4., 6.)])
        names = ('left', 'right')
        indices = tuple(range(len(shape.edges())))
        plain = [refs.make_reference('stock', shape, 'edge', i, names, body_frame=True, tolerance=1.e-6)
                 for i in indices]
        lookup = refs.GeometryReferenceBatch(shape)
        with patch.object(refs, '_frame', wraps=refs._frame) as frame:
            batched = [refs.make_reference('stock', shape, 'edge', i, names, body_frame=True, tolerance=1.e-6,
                                           _lookup=lookup) for i in indices]
            self.assertEqual(plain, batched)
            self.assertEqual(frame.call_count, 2)
            for i, record in zip(indices, batched, strict=True):
                record['track_survivors'] = False
                self.assertEqual(refs.resolve_reference(record, shape, 'stock', 1.e-6, names, _lookup=lookup), i)
            self.assertEqual(frame.call_count, 2)
        original = deepcopy(batched)
        batched[0]['local']['topology']['edges'] += 1
        self.assertEqual(batched[1:], original[1:])
        with self.assertRaisesRegex(ValueError, 'topology changed'):
            refs.resolve_reference(batched[0], shape, 'stock', 1.e-6, names, _lookup=lookup)
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            refs.resolve_reference(original[0], shape, 'stock', 1.e-6, (original[0]['body_id'],)*2, _lookup=lookup)
        moved = shape.moved(Pos(40., 20., -3.))
        with self.assertRaisesRegex(ValueError, 'different shape'):
            refs.resolve_reference(original[0], moved, 'stock', 1.e-6, names, _lookup=lookup)
        new_scope = refs.GeometryReferenceBatch(moved)
        for index, record in zip(indices, original, strict=True):
            actual = refs.resolve_reference(record, moved, 'stock', 1.e-6, names, _lookup=new_scope)
            self.assertEqual(actual, index)


if __name__ == '__main__':
    unittest.main()
