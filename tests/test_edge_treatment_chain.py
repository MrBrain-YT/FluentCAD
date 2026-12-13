from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.edge_treatment_chain import EdgeTreatmentChains


class EdgeTreatmentChainTest(unittest.TestCase):
    def test_native_builders_find_whole_tangent_slot_rim_but_not_other_rim(self):
        slot = cad.extrude(cad.SlotOverall(10, 4), amount=5)
        top = tuple(i for i, e in enumerate(slot.edges()) if abs(e.center().Z - 5) < 1e-8)
        bottom = tuple(i for i, e in enumerate(slot.edges()) if abs(e.center().Z) < 1e-8)
        self.assertEqual(len(top), 4)
        self.assertEqual(len(bottom), 4)
        for chamfer in (False, True):
            chain = EdgeTreatmentChains(slot, chamfer=chamfer)
            for i in top:
                self.assertEqual(chain.chain(i), top)
            self.assertEqual(chain.chain(bottom[0]), bottom)

    def test_sharp_corner_does_not_chain_and_no_cross_body_selection(self):
        a = cad.Solid.make_box(4, 6, 8)
        b = a.moved(cad.Location((20, 0, 0)))
        part = cad.Part([a, b])
        at_second_body = next(i for i, e in enumerate(part.edges()) if e.center().X > 19)
        for chamfer in (False, True):
            chain = EdgeTreatmentChains(part, chamfer=chamfer)
            self.assertEqual(chain.chain(at_second_body), (at_second_body,))
            with self.assertRaisesRegex(ValueError, 'no longer'):
                chain.chain(-1)

    def test_empty_document_does_not_require_native_topology(self):
        index = EdgeTreatmentChains(None)
        with self.assertRaisesRegex(ValueError, 'no longer'):
            index.chain(0)
