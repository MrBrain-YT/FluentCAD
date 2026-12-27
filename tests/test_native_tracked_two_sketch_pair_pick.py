"""Real pointer checks the separate fitted branch tracking toggle and source picks."""
from unittest import TestCase

from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION
from test_tracked_two_sketch_links import design
import test_native_open_conic_sketch_pair_pick as native


class NativeTrackedTwoSketchPairPickTest(TestCase):
    setUp = native.NativeOpenConicSketchPairPickTest.setUp
    click_world = native.NativeOpenConicSketchPairPickTest.click_world
    cleanup_sketch = native.NativeOpenConicSketchPairPickTest.cleanup_sketch

    def test_selecting_both_sources_keeps_two_fitted_branches_by_authored_boundary(self):
        native.NativeOpenConicSketchPairPickTest.choose_native_pair(
            self, design, TRACKED_TWO_SKETCH_SECTION, 2, tracked=True)
