"""Portable appearance textures keep exact face identity and no source path."""

import base64
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
from PIL import Image, PngImagePlugin
from PySide6 import QtWidgets

from UI.main.body_coloring import COLOR_ARRAY
from UI.main.planar_pattern_layer import build_planar_pattern_layer
from UI.model.planar_appearance_pattern import plan_pattern_sampling
from UI.model.planar_image_pattern import (
    embedded_face_image, has_face_image_pattern, image_pattern, import_face_image, sample_image_albedo,
    validate_image_pattern,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def _source_image(path):
    colored = Image.new('RGBA', (16, 8), (255, 0, 0, 255))
    colored.paste((0, 255, 0, 255), (8, 0, 16, 4))
    colored.paste((0, 0, 255, 120), (8, 4, 16, 8))
    meta = PngImagePlugin.PngInfo()
    meta.add_text('local-only comment', 'private-source-metadata')
    colored.save(path, pnginfo=meta)


def _rewrite_archive(path, target, edit):
    with ZipFile(path) as old, ZipFile(target, 'w') as new:
        for name in old.namelist():
            content = old.read(name)
            if name == 'manifest.json':
                manifest = json.loads(content)
                edit(manifest)
                content = json.dumps(manifest)
            new.writestr(name, content)


class FaceImageDataTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        source = self.directory / 'local-image-not-in-project.png'
        _source_image(source)
        self.img = import_face_image(source)
        source.unlink()

    def test_only_plain_pixels_are_embedded_and_raster_cache_is_immutable(self):
        record, pixels = embedded_face_image(self.img.encoded)
        self.assertEqual((record.width, record.height), (16, 8))
        self.assertEqual(tuple(pixels[1, 2]), (255, 0, 0, 255))
        self.assertFalse(pixels.flags.writeable)
        png = base64.b64decode(record.encoded)
        self.assertNotIn(b'private-source-metadata', png)
        self.assertNotIn(b'local-image-not-in-project', png)
        for extra in (b'unexpected trailing payload', b'\x00'):
            with self.assertRaisesRegex(ValueError, 'embedded face image'):
                embedded_face_image(base64.b64encode(png + extra).decode('ascii'))
        stream = BytesIO()
        meta = PngImagePlugin.PngInfo()
        meta.add_text('comment', 'not part of the portable pixel record')
        Image.fromarray(pixels).save(stream, format='PNG', pnginfo=meta)
        with self.assertRaisesRegex(ValueError, 'embedded face image'):
            embedded_face_image(base64.b64encode(stream.getvalue()).decode('ascii'))

    def test_exact_width_offset_and_rotation_preserve_tint_and_transparency(self):
        old = image_pattern(self.img, width=8.)
        # Image top right, bottom right, and background. Alpha multiplies albedo
        # rather than making the CAD solid itself transparent.
        top = sample_image_albedo([2., 6.], [1.], old)
        np.testing.assert_array_equal(top[0], ((0, 255, 0), (255, 255, 255)))
        bottom = sample_image_albedo([2.], [-1.], old)
        np.testing.assert_array_equal(bottom[0, 0], (135, 135, 255))
        shifted = image_pattern(self.img, width=8., x=4., y=-3.)
        np.testing.assert_array_equal(sample_image_albedo([6.], [-2.], shifted)[0, 0], top[0, 0])
        rotated = image_pattern(self.img, width=8., angle=90.)
        np.testing.assert_array_equal(sample_image_albedo([-1.], [2.], rotated)[0, 0], top[0, 0])
        tiled = image_pattern(self.img, width=8., placement='repeat', strength=50)
        texture = sample_image_albedo([2., 10., 18.], [1., 5., 9.], tiled)
        np.testing.assert_array_equal(texture, np.broadcast_to((128, 255, 128), (3, 3, 3)))

    def test_image_record_never_accepts_paths_or_nonfinite_transforms(self):
        style = image_pattern(self.img)
        for invalid in ({'image': 'file:///local/example.png'}, {'width_mm': float('nan')},
                        {'offset_x_mm': True}, {'offset_y_mm': -1001.},
                        {'angle_deg': 181.}, {'source_path': '/private/file'},
                        {'placement': 'outside'}, {'strength': 0}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_image_pattern(style | invalid)
        with self.assertRaisesRegex(ValueError, 'Increase the image width'):
            plan_pattern_sampling([(0., 0.), (100., 0.), (100., 100.)], image_pattern(self.img, width=.05))


class AppearanceImageOperationTest(unittest.TestCase):
    def setUp(self):
        from test_body_appearance import AppearancePanelTest as _Fixture

        _Fixture.setUpClass()
        fixture = self.fixture = _Fixture()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.browser, self.part, self.actor = fixture.browser, fixture.part, fixture.actor
        self.graph = fixture.graph
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        self.source = self.directory / 'image.png'
        _source_image(self.source)
        self.face = next(i for i, index in enumerate(self.browser.body_topology().owners) if index == 0)

    def test_embedded_editor_preview_cancel_commit_reopen_and_remove(self):
        dialog = self.fixture.open([('face', self.face)])
        self.assertTrue(dialog._edit_image_pattern())
        editor = dialog.image_pattern_editor
        self.assertFalse(editor.use.isEnabled())
        with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(self.source), '')):
            self.assertTrue(editor.choose_image())
        editor.width_box.setValue(2.)
        editor.rotation.setValue(25.)
        editor.x_offset.setValue(.12)
        editor.placement.setCurrentIndex(1)
        editor.request_preview()
        self.assertEqual(self.browser.face_appearance_snapshot(), [])
        self.assertIsNotNone(self.actor.GetProperty().GetTexture('albedoTex'))
        dialog.finish_preview(QtWidgets.QDialog.Rejected)
        self.assertIsNone(self.actor.GetProperty().GetTexture('albedoTex'))

        accepted = self.fixture.open([('face', self.face)])
        settings = image_pattern(import_face_image(self.source), width=2., x=.12, angle=25., placement='repeat')
        self.assertTrue(accepted._preview_pattern(settings))
        accepted.finish_preview(QtWidgets.QDialog.Accepted)
        serialized = self.browser.face_appearance_snapshot()
        self.assertEqual(serialized[0]['pattern'], settings)
        self.source.unlink()
        self.assertIsNotNone(self.actor.GetProperty().GetTexture('albedoTex'))
        editor_dialog = self.fixture.open([('face', self.face)])
        self.assertTrue(editor_dialog._edit_image_pattern())
        reloaded = editor_dialog.image_pattern_editor
        self.assertEqual(reloaded.settings(), settings)
        self.assertTrue(editor_dialog._preview_pattern(None))
        editor_dialog.finish_preview(QtWidgets.QDialog.Accepted)
        self.assertFalse(self.browser.face_appearance_snapshot())
        self.assertIsNone(self.actor.GetProperty().GetTexture('albedoTex'))

    def test_undo_redo_and_cancel_restore_texture_preview_only(self):
        dialog = self.fixture.open([('face', self.face)])
        first = image_pattern(import_face_image(self.source), width=2.)
        second = image_pattern(import_face_image(self.source), width=2., angle=45., placement='repeat')
        self.assertTrue(dialog._preview_pattern(first))
        self.assertTrue(dialog._preview_pattern(second))
        self.assertTrue(dialog.undo_preview.isEnabled())
        dialog.undo_preview.click()
        self.assertEqual(dialog.faces[0]['pattern'], first)
        self.assertTrue(dialog.redo_preview.isEnabled())
        dialog.redo_preview.click()
        self.assertEqual(dialog.faces[0]['pattern'], second)
        dialog.undo_preview.click()
        self.assertTrue(dialog._preview_pattern(None))
        self.assertFalse(dialog.redo_preview.isEnabled())
        self.assertFalse(self.browser.face_appearance_snapshot())
        dialog.finish_preview(QtWidgets.QDialog.Rejected)
        self.assertIsNone(self.actor.GetProperty().GetTexture('albedoTex'))
        self.assertFalse(self.browser.face_appearance_snapshot())

    def test_stale_selection_rejected_and_archive_v219_has_no_source_path(self):
        dialog = self.fixture.open([('face', self.face)])
        self.assertTrue(dialog._edit_image_pattern())
        pattern = image_pattern(import_face_image(self.source), width=2.)
        dialog.targets = set()
        self.assertFalse(dialog._apply_image_pattern(pattern))
        self.assertEqual(self.browser.face_appearance_snapshot(), [])
        dialog.targets = {self.face}
        self.assertTrue(dialog._apply_image_pattern(pattern))
        dialog.finish_preview(QtWidgets.QDialog.Accepted)
        records = self.browser.face_appearance_snapshot()
        path = self.directory / 'portable.fcad'
        save_snapshot(path, self.part, [], [], feature_graph=self.graph,
                      view={'face_appearances': records})
        self.source.unlink()
        with ZipFile(path) as archive:
            raw = archive.read('manifest.json')
            manifest = json.loads(raw)
        self.assertEqual(manifest['version'], 219)
        self.assertTrue(has_face_image_pattern(manifest))
        self.assertNotIn(str(self.directory).encode(), raw)
        self.assertEqual(load_snapshot(path, include_view=True)[-1]['face_appearances'], records)
        forged = self.directory / 'wrong-version.fcad'
        _rewrite_archive(path, forged, lambda manifest: manifest.update(version=79))
        with self.assertRaisesRegex(ValueError, 'planar face image'):
            load_snapshot(forged)

    def test_atlas_keeps_canonical_triangles_and_contains_color_and_white_tiles(self):
        pattern = image_pattern(import_face_image(self.source), width=2., placement='repeat')
        frame = self.browser.face_appearance_index().pattern_frame(self.face)
        original = self.browser._body_mesh
        layer, orm, texture = build_planar_pattern_layer(original, {}, {self.face: (frame, pattern)})
        np.testing.assert_array_equal(layer.cell_data['face_id'], original.cell_data['face_id'])
        self.assertEqual(layer.n_cells, original.n_cells)
        self.assertEqual(layer.n_points >= original.n_points, True)
        self.assertNotIn(COLOR_ARRAY, original.cell_data)
        self.assertIsNone(original.active_texture_coordinates)
        self.assertIsNotNone(orm)
        array = texture.to_array().reshape((-1, 3))
        self.assertTrue(np.any(np.all(array == (255, 255, 255), axis=1)))
        self.assertTrue(np.any(np.all(array == (255, 0, 0), axis=1)))
        self.assertTrue(np.any(np.all(array == (0, 255, 0), axis=1)))
