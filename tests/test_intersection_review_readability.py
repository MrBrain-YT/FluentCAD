"""Section lengths and complete accessible ownership survive a narrow Qt pane."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.sketch_surface_projection_session import SectionPreviewPiece, SectionPreviewRow


def clipped_rows():
    return (
        SectionPreviewRow('clip:start',1,1,False,1,3.456,analytic_role='cylinder-sector-window/sector-start-to-bottom',
                          plate_cut_end='start'),
        SectionPreviewRow('clip:middle',1,2,False,1,12.308,analytic_role='cylinder-sector-window/top-island'),
        SectionPreviewRow('clip:end',1,3,False,1,4.125,analytic_role='cylinder-sector-window/bottom-to-sector-end',
                          plate_cut_end='end'),
    )


class IntersectionReviewReadabilityTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.host = QtWidgets.QWidget()
        self.host.setLocale(QtCore.QLocale('ru_RU'))
        self.language = ShellLanguage(SimpleNamespace(window=self.host))
        self.language.locale = 'Russian'
        self.review = SketchIntersectionReview(self.language.text, self.host)
        self.host_layout = QtWidgets.QVBoxLayout(self.host)
        self.host_layout.setContentsMargins(2,2,2,2)
        self.host_layout.addWidget(self.review)
        self.relay = Mock()
        self.review.session = self.relay
        self.addCleanup(self.host.close)
        self.addCleanup(self.app.removeEventFilter,self.language)

    def settle(self, width):
        self.host.resize(width,280)
        self.host.show()
        self.app.processEvents()
        QtTest.QTest.qWait(20)

    def columns(self):
        header = self.review.rows.header()
        return header.sectionSize(0), header.sectionSize(1)

    def test_numeric_column_fits_its_localized_content_and_yields_expansion_to_curve_label(self):
        records = clipped_rows()
        self.review.set_rows(records)
        self.settle(288)
        table = self.review.rows
        row = table.topLevelItem(1)
        self.assertEqual(row.text(1),'12,308')
        self.assertEqual(row.data(1,QtCore.Qt.AccessibleTextRole),'12,308 мм')
        self.assertFalse(table.header().stretchLastSection())
        narrow_label,narrow_length = self.columns()
        self.assertGreater(narrow_label,narrow_length)
        self.assertEqual(narrow_label+narrow_length,table.viewport().width())
        self.assertGreater(narrow_length,table.fontMetrics().horizontalAdvance(row.text(1)))
        self.settle(576)
        wide_label,wide_length = self.columns()
        self.assertGreater(wide_label,narrow_label+250)
        self.assertEqual(wide_length,narrow_length)
        self.assertFalse(table.horizontalScrollBar().isVisible())

    def test_keyboard_selection_at_narrow_width_keeps_entire_direction_and_length_then_clears(self):
        records = clipped_rows()
        self.review.set_rows(records)
        self.settle(264)
        table = self.review.rows
        heading = 'Край пластины → нижняя кромка выреза'
        table.setFocus()
        table.setCurrentItem(table.topLevelItem(2))
        self.relay.highlight_section.reset_mock()
        QtTest.QTest.keyClick(table,QtCore.Qt.Key_Home)
        self.relay.highlight_section.assert_called_once_with('clip:start')
        self.assertEqual(self.review.note.text(),f'{heading} · 3,456 мм')
        self.assertIn(heading,table.topLevelItem(0).toolTip(0))
        self.assertEqual(table.topLevelItem(0).data(0,QtCore.Qt.AccessibleTextRole),heading)
        self.assertTrue(self.review.note.wordWrap())
        self.assertLess(self.review.note.geometry().bottom(),table.geometry().top())
        self.assertGreater(self.review.note.heightForWidth(104),self.review.note.heightForWidth(500))
        self.assertTrue(self.review.clear.isEnabled())

        QtTest.QTest.keyClick(table,QtCore.Qt.Key_Down)
        self.relay.highlight_section.assert_called_with('clip:middle')
        self.assertEqual(self.review.note.text(),'Средняя дуга у верхней кромки выреза · 12,308 мм')
        QtTest.QTest.keyClick(table,QtCore.Qt.Key_Down)
        self.relay.highlight_section.assert_called_with('clip:end')
        self.assertEqual(self.review.note.text(),'Нижняя кромка выреза → край пластины · 4,125 мм')
        # An identical live repaint must not drop the keyboard's review focus.
        self.review.set_rows(records)
        self.assertEqual(table.currentItem(),table.topLevelItem(2))
        self.assertTrue(self.review.clear.isEnabled())
        self.relay.highlight_section.reset_mock()
        QtTest.QTest.mouseClick(self.review.clear,QtCore.Qt.LeftButton)
        self.relay.highlight_section.assert_called_once_with(None)
        self.assertFalse(self.review.clear.isEnabled())
        self.assertEqual(self.review.note.text(),self.review.base_note)

    def test_changed_review_removes_previous_measure_and_wraps_literal_feature_name(self):
        records = clipped_rows()
        self.review.set_rows(records)
        self.settle(315)
        table = self.review.rows
        table.setCurrentItem(table.topLevelItem(1))
        self.assertIn('12,308 мм',self.review.note.text())
        updated = replace(records[0],target_name='Пластина <b>тест</b>',face_number=5,length=123456.125)
        self.review.set_rows((updated,))
        self.app.processEvents()
        self.assertFalse(table.selectedItems())
        self.assertEqual(self.review.note.text(),self.review.base_note)
        row = table.topLevelItem(0)
        self.assertIn('&lt;b&gt;тест&lt;/b&gt;',row.toolTip(0))
        self.assertEqual(row.text(1), QtCore.QLocale('ru_RU').toString(123456.125,'f',3))
        self.assertGreater(self.columns()[1],table.fontMetrics().horizontalAdvance(row.text(1)))
        table.setCurrentItem(row)
        self.assertEqual(self.review.note.textFormat(),QtCore.Qt.PlainText)
        self.assertIn('Пластина <b>тест</b>',self.review.note.text())
        self.assertIn(row.toolTip(1),self.review.note.text())
        self.review.set_rows(())
        self.assertFalse(self.review.isVisible())
        self.assertEqual(self.review.note.text(),self.review.base_note)

    def test_child_row_exposes_full_native_kind_and_boundary_without_extra_selection(self):
        pieces = (
            SectionPreviewPiece('tube/a','ELLIPSE','opening:1',2.75),
            SectionPreviewPiece('tube/b','LINE','projected',6.32),
        )
        self.review.set_rows((SectionPreviewRow('tube',1,1,False,2,9.07,details=pieces),))
        self.settle(280)
        table = self.review.rows
        root = table.topLevelItem(0)
        self.assertTrue(root.isExpanded())
        child = root.child(0)
        detail = child.data(0,QtCore.Qt.AccessibleTextRole)
        self.assertIn('Эллипс',detail)
        self.assertIn('Эллиптическое отверстие 1',detail)
        self.assertTrue(child.text(0).startswith('Эллиптическое отверстие 1'))
        self.relay.highlight_section.reset_mock()
        table.setCurrentItem(child)
        self.relay.highlight_section.assert_called_once_with('tube/a')
        self.assertEqual(self.review.note.text(),f'{detail} · 2,750 мм')
        root.setExpanded(False)
        self.review.set_rows((SectionPreviewRow('tube',1,1,False,2,9.10,details=pieces),))
        self.assertFalse(table.topLevelItem(0).isExpanded())
        self.assertFalse(self.review.clear.isEnabled())
        self.assertIn('1',self.review.note.text())

    def test_round_opening_identity_is_shared_and_accessible_on_adjacent_rows(self):
        rows = (SectionPreviewRow('a',1,1,False,1,2.1,tracked_trim_ends=(0,1),
                                  tracked_round_openings=(None,(4,'ELLIPSE'))),
                SectionPreviewRow('b',1,2,False,1,3.8,tracked_trim_ends=(1,0),
                                  tracked_round_openings=((4,'ELLIPSE'),None)),
                SectionPreviewRow('c',1,3,False,1,1.3,tracked_trim_ends=(0,1),
                                  tracked_round_openings=(None,(5,'CIRCLE'))))
        self.review.set_rows(rows)
        self.settle(264)
        table = self.review.rows
        for index in (0,1):
            item = table.topLevelItem(index)
            table.setCurrentItem(item)
            self.assertIn('Исходное эллиптическое отверстие 4', self.review.note.text())
            self.assertIn('Исходное эллиптическое отверстие 4', item.toolTip(0))
            self.assertIn('Одинаковый номер отверстия', item.toolTip(0))
            self.assertNotIn('отверстие 5', self.review.note.text())
        table.setCurrentItem(table.topLevelItem(2))
        self.assertIn('Исходное круглое отверстие 5', self.review.note.text())
        self.assertNotIn('отверстие 4', self.review.note.text())
        self.review.set_rows(rows)
        self.assertEqual(table.currentItem(),table.topLevelItem(2))

    def test_closed_revolution_row_names_one_periodic_anchor_without_open_ends(self):
        row=SectionPreviewRow('closed',1,1,True,1,27.785,tracked_closed_seam=1)
        self.review.set_rows((row,));self.settle(288)
        item=self.review.rows.topLevelItem(0)
        self.assertIn('Замкнутый сплайн',item.text(0))
        self.review.rows.setCurrentItem(item)
        self.assertIn('вторая грань',self.review.note.text())
        self.assertIn('нет открытых концов',self.review.note.text())
        self.assertNotIn('Начало:',self.review.note.text())
        self.assertIn('Фиолетовым',item.toolTip(0))
