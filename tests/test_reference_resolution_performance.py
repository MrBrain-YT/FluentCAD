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


if __name__ == '__main__':
    unittest.main()
