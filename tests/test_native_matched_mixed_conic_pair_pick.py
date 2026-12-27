"""Native source picking preserves the finite arc when the other curve is periodic."""
from unittest import TestCase

from UI.model.exact_matched_conic_sketch_section import EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION
from test_exact_matched_mixed_conic_sketch_links import design
import test_native_open_conic_sketch_pair_pick as native


class NativeMatchedMixedConicPairPickTest(TestCase):
    setUp = native.NativeOpenConicSketchPairPickTest.setUp
    click_world = native.NativeOpenConicSketchPairPickTest.click_world
    cleanup_sketch = native.NativeOpenConicSketchPairPickTest.cleanup_sketch

    def test_actual_clicks_review_and_commit_both_finite_branches(self):
        native.NativeOpenConicSketchPairPickTest.choose_native_pair(self, design, EXACT_MATCHED_MIXED_CONIC_SKETCH_SECTION, 2)
