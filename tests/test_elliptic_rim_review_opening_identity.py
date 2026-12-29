"""The reviewed path shows the face-local hole number, not its row rank."""
from dataclasses import replace
from unittest import TestCase

from PySide6.QtWidgets import QApplication

from UI.main.shell_language import _RU
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.sketch_surface_projection_session import SectionPreviewPiece, SectionPreviewRow


class EllipticRimReviewOpeningIdentityTest(TestCase):
    def test_second_opening_is_shown_as_second_even_if_first_is_not_crossed(self):
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        review = SketchIntersectionReview(lambda text: _RU.get(text, text), projected=True)
        row = SectionPreviewRow('1:1', 1, 1, False, 3, 9., details=(
            SectionPreviewPiece('1:1/1', 'BEZIER', 'projected', 3.),
            SectionPreviewPiece('1:1/2', 'CIRCLE', 'opening:2', 3.),
            SectionPreviewPiece('1:1/3', 'BEZIER', 'projected', 3.),
        ), preserve_opening_numbers=True)
        try:
            review.set_rows((row,))
            arc = review.rows.topLevelItem(0).child(1)
            self.assertIn('Отверстие №2', arc.text(0))
            self.assertIn('Круглое отверстие 2', arc.toolTip(0))
            review.set_rows((replace(row, preserve_opening_numbers=False),))
            prior = review.rows.topLevelItem(0).child(1)
            self.assertIn('Отверстие №1', prior.text(0))
        finally:
            review.close()
