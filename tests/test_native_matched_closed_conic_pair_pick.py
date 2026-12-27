"""Real native clicks can select a pair of complete conics with two shared seam branches."""
from unittest import TestCase

from UI.model.exact_matched_conic_sketch_section import EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION
from test_exact_matched_closed_conic_sketch_links import design
import test_native_open_conic_sketch_pair_pick as native


class NativeMatchedClosedConicPairPickTest(TestCase):
    setUp = native.NativeOpenConicSketchPairPickTest.setUp
    click_world = native.NativeOpenConicSketchPairPickTest.click_world
    cleanup_sketch = native.NativeOpenConicSketchPairPickTest.cleanup_sketch

    def test_real_pointer_does_not_merge_two_periodic_branches_in_preview_or_apply(self):
        native.NativeOpenConicSketchPairPickTest.choose_native_pair(
            self, design, EXACT_MATCHED_CLOSED_CONIC_SKETCH_SECTION, 2)
