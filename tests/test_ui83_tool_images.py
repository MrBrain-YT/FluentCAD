"""Bitmap assets shared by the ribbon, selection menus and history."""

import unittest

from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.icons import _IMAGES, _key, chrome_icon, tool_icon
from UI.main.interface_glyphs import ALIASES
from UI.main.theme import DARK, LIGHT, theme_palette


class ToolImagesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_artwork_and_alias_targets_are_bundled_pngs(self):
        self.assertFalse(set(ALIASES.values()) - _IMAGES.keys())
        for name, path in _IMAGES.items():
            with self.subTest(name=name):
                self.assertEqual(bytes(QtGui.QImageReader.imageFormat(str(path))), b'png')
                image = QtGui.QImage(str(path))
                self.assertTrue(image.hasAlphaChannel())
                self.assertGreaterEqual(max(image.width(), image.height()), 96)
                # Downsampling a square outline can partly cover all four
                # corner pixels. Check transparency on the original artwork.
                corners = (image.pixelColor(x, y).alpha() for x in (0, image.width() - 1)
                           for y in (0, image.height() - 1))
                self.assertLess(min(corners), 8)
                small = tool_icon(name).pixmap(16).toImage()
                alpha = [small.pixelColor(x, y).alpha() for x in range(16) for y in range(16)]
                self.assertTrue(any(a > 32 for a in alpha))

    def test_face_menu_and_workspace_images_are_distinct(self):
        groups = (
            'select_other extrude press_pull sketch hole fillet chamfer shell split_face',
            'repeat undo redo move delete_body',
            'patch_surface extrude_surface revolve_surface sweep_surface loft_surface',
            'form_edit form_bridge form_box form_shared_box form_plane form_t_mesh',
            'mesh_compare mesh_thickness mesh_section_sketch mesh_section_stack insert_mesh',
        )
        for group in groups:
            rendered = set()
            for key in group.split():
                self.assertIn(key, _IMAGES)
                image = tool_icon(key).pixmap(19).toImage()
                rendered.add(bytes(image.constBits()))
            self.assertEqual(len(rendered), len(group.split()), group)

    def test_existing_actions_follow_the_palette_and_scale(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        line = QtGui.QAction(tool_icon('line'), 'Line')
        solid = tool_icon('extrude')

        def render(dark):
            palette = theme_palette(DARK if dark else LIGHT)
            self.app.setPalette(palette)
            result = []
            for icon in (line.icon(), chrome_icon('app_home', palette), solid):
                pixmap = icon.pixmap(QtCore.QSize(32, 32), 1.5)
                self.assertEqual(pixmap.size(), QtCore.QSize(48, 48))
                self.assertAlmostEqual(pixmap.devicePixelRatio(), 1.5)
                image = pixmap.toImage()
                colors = [image.pixelColor(x, y) for x in range(48) for y in range(48)]
                result.append(sum(c.lightness() * c.alpha() for c in colors) / sum(c.alpha() for c in colors))
            return result

        light = render(False)
        dark = render(True)
        self.assertGreater(dark[0], light[0] + 30)
        self.assertGreater(dark[1], light[1] + 64)
        self.assertEqual(dark[2], light[2])
        self.assertEqual(render(False), light)

    def test_menu_and_history_use_the_same_resource_without_arbitrary_paths(self):
        for kind in ('fillet', 'chamfer'):
            for suffix in ('_selected', '_all'):
                self.assertEqual(tool_icon(kind + suffix).cacheKey(), tool_icon(kind).cacheKey())
        for kind in ('../splash', 'unknown_operation', 'sketch.png', None, []):
            self.assertEqual(_key(kind), 'base_feature')
            self.assertEqual(tool_icon(kind).cacheKey(), tool_icon('base_feature').cacheKey())
