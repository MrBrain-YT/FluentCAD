"""Native Russian sketch picker applies both matched conic branches in one action."""
from unittest import TestCase

from UI.model.exact_matched_conic_sketch_section import EXACT_MATCHED_CONIC_SKETCH_SECTION
from test_exact_matched_conic_sketch_links import design
import test_native_open_conic_sketch_pair_pick as native


class NativeMatchedConicSketchPairPickTest(TestCase):
    setUp = native.NativeOpenConicSketchPairPickTest.setUp
    click_world = native.NativeOpenConicSketchPairPickTest.click_world
    cleanup_sketch = native.NativeOpenConicSketchPairPickTest.cleanup_sketch

    def test_real_pointer_selects_the_two_open_conics_and_reviews_both_branches(self):
        native.NativeOpenConicSketchPairPickTest.choose_native_pair(self, design, EXACT_MATCHED_CONIC_SKETCH_SECTION, 2)
