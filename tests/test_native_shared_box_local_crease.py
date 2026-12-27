"""Native viewport double-click reaches the bounded strip crease path."""
from unittest import TestCase

import test_native_shared_box_crossed_crease as viewport


class NativeSharedBoxLocalCreaseTest(TestCase):
    def test_creases_only_the_chosen_native_strip_and_undoes_it_as_one_edit(self):
        viewport.NativeSharedBoxCrossedCreaseTest.exercise(self,local=True)
