"""Render Fusion Team list rows without an account or a network transport."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.fusion_file_rows import FusionFileDelegate
from UI.main.theme import DARK, LIGHT, theme_palette


_ICON = QtCore.QRect(0, 0, 32, 36)
_ARROW = QtCore.QRect(186, 0, 24, 36)


class FusionFileRowsTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.files = QtWidgets.QListWidget()
        self.addCleanup(self.files.close)
        self.files.setItemDelegate(FusionFileDelegate(self.files))
        for kind in ('folders', 'items', 'designs'):
            item = QtWidgets.QListWidgetItem('A', self.files)
            item.setData(QtCore.Qt.UserRole, SimpleNamespace(name=item.text(), kind=kind))

    def render_row(self, row, colors, state=QtWidgets.QStyle.State_None):
        option = QtWidgets.QStyleOptionViewItem()
        self.files.initViewItemOption(option)
        option.state = QtWidgets.QStyle.State_Enabled | state
        option.palette = theme_palette(colors)
        option.rect = QtCore.QRect(0, 0, 210, 36)
        image = QtGui.QImage(option.rect.size(), QtGui.QImage.Format_RGB32)
        image.fill(option.palette.base().color())
        with QtGui.QPainter(image) as painter:
            self.files.itemDelegate().paint(painter, option, self.files.model().index(row, 0))
        return image

    def test_long_names_fit_the_viewport_and_leave_space_for_the_arrow(self):
        item = self.files.item(0)
        arrow = self.render_row(0, LIGHT).copy(_ARROW)
        name = 'Сборка двигателя — ' * 12 + 'v4'
        item.setText(name)
        item.data(QtCore.Qt.UserRole).name = name
        self.assertEqual(self.render_row(0, LIGHT).copy(_ARROW), arrow)
        with patch.object(QtGui.QPainter, 'drawText') as draw:
            self.render_row(0, LIGHT)
            draw.assert_called_once()
            self.assertRegex(draw.call_args.args[-1], r'^С.*(?:…|\.\.\.).*v4$')
        self.files.show()
        for width in (210, 560):
            self.files.resize(width, 150)
            self.app.processEvents()
            rect = self.files.visualItemRect(item)
            self.assertIn(rect.height(), range(34, 39))
            self.assertEqual(rect.width(), self.files.viewport().width())
            self.assertEqual(self.files.horizontalScrollBar().maximum(), 0)
            self.assertEqual(item.text(), name)

    def test_distinct_icons_folder_arrow_and_interaction_in_both_palettes(self):
        for colors in (LIGHT, DARK):
            folder, file, design = (self.render_row(row, colors) for row in range(3))
            self.assertNotEqual(folder.copy(_ICON), file.copy(_ICON))
            self.assertNotEqual(folder.copy(_ICON), design.copy(_ICON))
            self.assertNotEqual(design.copy(_ICON), file.copy(_ICON))
            self.assertNotEqual(folder.copy(_ARROW), file.copy(_ARROW))
            self.assertEqual(design.copy(_ARROW), file.copy(_ARROW))
            hovered = self.render_row(1, colors, QtWidgets.QStyle.State_MouseOver)
            selected = self.render_row(1, colors, QtWidgets.QStyle.State_Selected)
            self.assertNotEqual(hovered, file)
            self.assertNotEqual(selected, hovered)
            self.assertNotEqual(selected, file)
