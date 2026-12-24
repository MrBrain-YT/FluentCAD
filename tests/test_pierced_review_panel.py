"""Accessible boundary role rows remain usable during live projection review."""
from dataclasses import replace
import unittest
from types import SimpleNamespace

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.main.shell_language import ShellLanguage
from UI.model.sketch_surface_projection_session import SectionPreviewPiece, SectionPreviewRow


class ReviewFeed:
    def __init__(self):
        self.callback = None
        self.highlights = []

    def set_review_callback(self, callback):
        self.callback = callback
        callback(())

    def publish(self, *rows):
        self.callback(rows)

    def highlight_section(self, key):
        self.highlights.append(key)


def fixture(key, support, roles, *, length=9.):
    details = tuple(SectionPreviewPiece(f'{key}/{i}', 'LINE' if role == 'projected' else 'CIRCLE',
                                        role, length / len(roles))
                    for i, role in enumerate(roles, 1))
    return SectionPreviewRow(key, support, 1, False, len(roles), length, details=details)


class PiercedReviewPanelTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.widget = SketchIntersectionReview(str, projected=True)
        self.addCleanup(self.widget.close)
        self.widget.resize(575, 225)
        self.feed = ReviewFeed()
        self.widget.attach(self.feed)

    def test_selecting_an_opening_with_keyboard_emphasizes_the_actor_key_only(self):
        base = fixture('1:1', 1, ('projected', 'opening:90:0', 'opening:-100:0', 'outer'))
        self.feed.publish(base)
        tree = self.widget.rows
        parent = tree.topLevelItem(0)
        self.assertTrue(parent.isExpanded())
        self.assertIn('Circular openings used: 2', self.widget.note.text())
        self.assertIn('Circular opening 2', parent.child(1).text(0))
        self.assertIn('Circular opening 1', parent.child(2).text(0))
        self.assertIn('Outer circular boundary', parent.child(3).text(0))
        self.widget.show()
        tree.setFocus()
        tree.setCurrentItem(parent.child(0))
        QtTest.QTest.keyClick(tree, QtCore.Qt.Key_Down)
        self.assertEqual(self.feed.highlights[-1], '1:1/2')
        self.assertTrue(self.widget.clear.isEnabled())
        QtTest.QTest.mouseClick(self.widget.clear, QtCore.Qt.LeftButton)
        self.assertIsNone(self.feed.highlights[-1])
        self.assertFalse(self.widget.clear.isEnabled())
        self.assertEqual(tree.accessibleName(), 'Projected curves')

    def test_multi_face_review_deduplicates_roles_only_within_the_same_face(self):
        first = fixture('1:1', 1, ('opening:-90:0', 'projected', 'opening:-90:0'))
        second = fixture('2:1', 2, ('opening:-90:0', 'opening:70:0'))
        third = fixture('2:2', 2, ('opening:70:0',))
        self.feed.publish(first, second, third)
        tree = self.widget.rows
        self.assertEqual(tree.topLevelItemCount(), 3)
        self.assertIn('Circular openings used: 3', self.widget.note.text())
        self.assertIn('Face 1', tree.topLevelItem(0).text(0))
        self.assertIn('Face 2', tree.topLevelItem(1).text(0))
        self.assertTrue(all(not tree.topLevelItem(i).isExpanded() for i in range(3)))
        tree.topLevelItem(1).setExpanded(True)
        self.feed.publish(replace(first, length=11.), second, third)
        self.assertTrue(tree.topLevelItem(1).isExpanded())
        self.assertFalse(tree.topLevelItem(0).isExpanded())

    def test_manual_collapse_survives_length_refresh_and_outer_only_has_own_note(self):
        first = fixture('1:1', 1, ('outer', 'projected'))
        self.feed.publish(first)
        tree = self.widget.rows
        self.assertTrue(tree.topLevelItem(0).isExpanded())
        self.assertIn('Outer circular boundary used', self.widget.note.text())
        tree.topLevelItem(0).setExpanded(False)
        self.feed.publish(replace(first, length=13.))
        self.assertFalse(tree.topLevelItem(0).isExpanded())
        self.feed.publish()
        self.assertEqual(tree.topLevelItemCount(), 0)
        self.assertTrue(self.widget.isHidden())

    def test_pure_polygon_role_does_not_claim_any_circular_opening(self):
        row = fixture('1:1', 1, ('projected',))
        piece = replace(row.details[0], role='polygon')
        self.feed.publish(replace(row, details=(piece,)))
        parent = self.widget.rows.topLevelItem(0)
        self.assertIn('Straight boundary', parent.child(0).text(0))
        self.assertNotIn('Circular openings used', self.widget.note.text())
        self.assertFalse(parent.isExpanded())

    def test_russian_opening_rows_put_the_distinct_role_before_elided_details(self):
        owner = SimpleNamespace(window=QtWidgets.QMainWindow())
        self.addCleanup(owner.window.close)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        widget = SketchIntersectionReview(language.text, owner.window, projected=True)
        widget.setLocale(QtCore.QLocale('ru_RU'))
        self.addCleanup(widget.close)
        feed = ReviewFeed()
        widget.attach(feed)
        feed.publish(fixture('1:1', 1, ('opening:-90:0', 'projected', 'opening:90:0'), length=3.75))
        row = widget.rows.topLevelItem(0)
        self.assertTrue(row.isExpanded())
        for i, n in ((0, 1), (2, 2)):
            child = row.child(i)
            self.assertTrue(child.text(0).startswith(f'Отверстие №{n}'))
            self.assertIn(f'Круглое отверстие {n}', child.toolTip(0))
            self.assertIn('Дуга окружности', child.data(0, QtCore.Qt.AccessibleTextRole))
            self.assertEqual(child.toolTip(1), '1,250 мм')
            self.assertEqual(child.data(0, QtCore.Qt.UserRole), f'1:1/{i + 1}')
        widget.rows.setCurrentItem(row.child(2))
        self.assertEqual(feed.highlights[-1], '1:1/3')
