"""Reviewing, removing and recovering face textures in the Appearance draft."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.texture_assignment_review import AssignmentDecision, TextureAssignmentReview
from UI.model.planar_image_pattern import image_pattern, import_face_image
from UI.model.round_appearance_pattern import SPHERE_MAPPING, TORUS_MAPPING
from UI.model.texture_assignments import (
    drop_texture_assignments, texture_assignments, transfer_texture_assignment,
)
from test_face_image_texture import _source_image
from test_zz_cylindrical_appearance_pattern import face_index, stripe


def planar_body():
    return cad.Box(12., 14., 8.).solid()


def torus_and_sphere():
    return cad.Compound([cad.Solid.make_sphere(8.), cad.Pos(40., 0., 0.) * cad.Solid.make_torus(10., 3.)])


def face_for(body, geom):
    return next(i for i, face in enumerate(body.faces()) if face.geom_type == geom)


class FaceTextureInventoryTest(unittest.TestCase):
    def test_unresolved_style_remains_in_inventory_until_reassigned_or_removed(self):
        ball = cad.Solid.make_sphere(8.)
        original = face_index(ball)
        old = original.edit_pattern([], [0], stripe())
        next_model = planar_body()
        target = face_index(next_model)
        item, = texture_assignments(target, old)
        self.assertTrue(item.lost)
        self.assertEqual(item.mapping, SPHERE_MAPPING)
        self.assertEqual(item.kind, 'stripes')
        retained = transfer_texture_assignment(target, old, item.key, 0, move=False)
        self.assertEqual(len(texture_assignments(target, retained)), 2)
        self.assertEqual(sum(row.lost for row in texture_assignments(target, retained)), 1)
        moved = transfer_texture_assignment(target, old, item.key, 0, move=True)
        visible, = texture_assignments(target, moved)
        self.assertEqual(visible.face, 0)
        self.assertIsNone(visible.mapping)
        self.assertEqual(visible.pattern, stripe())
        self.assertEqual(len(old), 1)

    def test_replacement_never_alters_target_color_finish_source_color_or_other_faces(self):
        shape = planar_body()
        index = face_index(shape)
        entries = index.edit([], [0], '#359321')
        entries = index.edit(entries, [2], '#12b4a5', finish={'roughness': 36, 'metalness': 23})
        entries = index.edit_pattern(entries, [0, 4], stripe(kind='grid', offset_x_mm=1.2, offset_y_mm=-.4))
        entries = index.edit_pattern(entries, [2], stripe(pitch_mm=3.0))
        source = index.key(0)
        with self.assertRaisesRegex(ValueError, 'already'):
            transfer_texture_assignment(index, entries, source, 2, move=True)
        result = transfer_texture_assignment(index, entries, source, 2, move=True, replace_existing=True)
        live = index.resolve_styles(result)
        self.assertNotIn('pattern', live[0])
        self.assertEqual(live[0]['color'], '#359321')
        self.assertEqual(live[2]['color'], '#12b4a5')
        self.assertEqual(live[2]['finish'], {'roughness': 36, 'metalness': 23})
        self.assertEqual(live[4]['pattern'], live[2]['pattern'])
        self.assertEqual(live[2]['pattern']['offset_x_mm'], 1.2)
        self.assertNotEqual(index.resolve_styles(entries)[2]['pattern'], live[2]['pattern'])

    def test_seam_preserving_transfer_refuses_unsupported_format_without_discarding_original(self):
        part = torus_and_sphere()
        index = face_index(part, ['Ball', 'Tube'])
        a, b = face_for(part, cad.GeomType.SPHERE), face_for(part, cad.GeomType.TORUS)
        entries = index.edit_pattern([], [b], stripe(mapping=TORUS_MAPPING, kind='grid', repeat_count=9, repeat_count_v=5))
        with self.assertRaisesRegex(ValueError, 'Meridian repeats|cross-section|grid with fitted'):
            transfer_texture_assignment(index, entries, index.key(b), a, move=True)
        only, = texture_assignments(index, entries)
        self.assertEqual(only.face, b)
        self.assertEqual(only.pattern['repeat_count_v'], 5)

    def test_remove_multiple_is_one_atomic_draft_preserving_round_color_marker(self):
        part = torus_and_sphere()
        index = face_index(part, ['Ball', 'Tube'])
        a, b = face_for(part, cad.GeomType.SPHERE), face_for(part, cad.GeomType.TORUS)
        entries = index.edit([], [a], '#117744')
        entries = index.edit_pattern(entries, [a, b], stripe())
        rows = texture_assignments(index, entries)
        with self.assertRaisesRegex(ValueError, 'no longer'):
            drop_texture_assignments(entries, (rows[0].key, ('missing', 'invalid')))
        result, = drop_texture_assignments(entries, [row.key for row in rows])
        self.assertEqual(result['color'], '#117744')
        self.assertEqual(result['support'], SPHERE_MAPPING)
        self.assertNotIn('pattern', result)


class TextureAssignmentUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.window = QtWidgets.QWidget()
        self.addCleanup(self.window.close)
        self.model = planar_body()
        self.index = face_index(self.model)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        source = Path(folder.name) / 'image.png'
        _source_image(source)
        image = import_face_image(source)
        source.unlink()
        data = self.index.edit_pattern([], [0], image_pattern(image, width=2.))
        data = self.index.edit_pattern(data, [2], stripe(kind='grid'))
        lost = face_index(cad.Sphere(8)).edit_pattern([], [0], stripe())
        self.data = [*data, *lost]
        self.rows = texture_assignments(self.index, self.data)

    def panel(self, target):
        dialog = TextureAssignmentReview(self.window, self.rows, target, lambda i: f'Face {i + 1}', self.window)
        def teardown():
            dialog.close()
            dialog.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)
        self.addCleanup(teardown)
        return dialog

    def test_filter_shows_lost_row_and_uses_embedded_preview_without_original_file(self):
        panel = self.panel(4)
        panel.show()
        self.app.processEvents()
        self.assertEqual(panel.table.topLevelItemCount(), 3)
        panel.table.setCurrentItem(panel.table.topLevelItem(0))
        self.assertFalse(panel.preview.pixmap().isNull())
        self.assertTrue(panel.actions['select'].isEnabled())
        panel.filter.setCurrentIndex(panel.filter.findData('lost'))
        self.assertEqual(panel.table.topLevelItemCount(), 1)
        lost = panel.table.topLevelItem(0)
        panel.table.setCurrentItem(lost)
        self.assertEqual(lost.text(0), 'Face not found')
        self.assertFalse(panel.actions['select'].isEnabled())
        self.assertTrue(panel.actions['move'].isEnabled())
        self.assertTrue(panel.choose('move'))
        self.assertEqual(panel.decision, AssignmentDecision('move', (self.rows[-1].key,)))

    def test_overwrite_does_not_implicitly_accept_and_multi_remove_needs_no_target(self):
        panel = self.panel(2)
        panel.table.setCurrentItem(panel.table.topLevelItem(0))
        with patch.object(panel, '_confirm_replace', return_value=False):
            self.assertFalse(panel.choose('copy'))
        self.assertIsNone(panel.decision)
        with patch.object(panel, '_confirm_replace', return_value=True):
            self.assertTrue(panel.choose('copy'))
        self.assertTrue(panel.decision.replace_existing)
        other = self.panel(None)
        other.table.topLevelItem(0).setSelected(True)
        other.table.topLevelItem(2).setSelected(True)
        self.assertFalse(other.actions['copy'].isEnabled())
        self.assertFalse(other.actions['select'].isEnabled())
        self.assertTrue(other.choose('remove'))
        self.assertEqual(other.decision.keys, (self.rows[0].key, self.rows[2].key))

    def test_live_review_transfer_is_reversible_through_existing_appearance_preview_history(self):
        from test_body_appearance import AppearancePanelTest

        AppearancePanelTest.setUpClass()
        fixture = AppearancePanelTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        index = fixture.browser.face_appearance_index()
        a, b = 0, 1
        self.assertIsNotNone(index.key(a))
        self.assertIsNotNone(index.key(b))
        rows = index.edit_pattern([], [a], stripe())
        fixture.browser.set_face_appearances(rows)
        dialog = fixture.open([('face', b)])
        decision = AssignmentDecision('move', (index.key(a),))
        with patch('UI.main.appearance_dialog.open_texture_assignment_review', return_value=decision):
            self.assertTrue(dialog._review_texture_assignments())
        self.assertEqual(fixture.browser.face_appearance_snapshot(), rows)
        self.assertIn(b, index.resolve_styles(dialog.faces))
        self.assertNotIn(a, index.resolve_styles(dialog.faces))
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.faces, rows)

    def test_review_refuses_stale_target_before_publication(self):
        from test_body_appearance import AppearancePanelTest

        AppearancePanelTest.setUpClass()
        fixture = AppearancePanelTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        index = fixture.browser.face_appearance_index()
        initial = index.edit_pattern([], [0], stripe())
        fixture.browser.set_face_appearances(initial)
        dialog = fixture.open([('face', 1)])

        def stale(*args, **kwargs):
            dialog.targets = {2}
            return AssignmentDecision('copy', (index.key(0),))

        with patch('UI.main.appearance_dialog.open_texture_assignment_review', side_effect=stale):
            self.assertFalse(dialog._review_texture_assignments())
        self.assertEqual(dialog.faces, initial)
        self.assertEqual(fixture.browser.face_appearance_snapshot(), initial)


    def test_aligned_batch_replacement_reviews_every_occupied_target(self):
        panel = TextureAssignmentReview(
            self.window, self.rows, None, lambda i: f'Face {i + 1}', self.window,
            aligned_targets=(0, 2), can_align=lambda _entry: True,
        )
        self.addCleanup(panel.deleteLater)
        self.assertIn('2 selected faces', panel.detail.text())
        panel.table.setCurrentItem(panel.table.topLevelItem(2))
        self.assertFalse(panel.actions['copy_aligned'].isEnabled())

        targets = (2, 4)
        data = self.index.edit_pattern(self.data, (4,), stripe())
        rows = texture_assignments(self.index, data)
        eligible = TextureAssignmentReview(self.window, rows, None, lambda i: str(i), self.window,
                                           aligned_targets=targets, can_align=lambda _entry: True)
        self.addCleanup(eligible.deleteLater)
        position = next(i for i, row in enumerate(rows) if row.face == 0)
        eligible.table.setCurrentItem(eligible.table.topLevelItem(position))
        self.assertTrue(eligible.actions['copy_aligned'].isEnabled())
        self.assertFalse(eligible.actions['copy'].isEnabled())
        self.assertFalse(eligible.actions['move'].isEnabled())
        with patch.object(eligible, '_confirm_replace', return_value=False) as check:
            self.assertFalse(eligible.choose('copy_aligned'))
            check.assert_called_once_with(2)
        self.assertIsNone(eligible.decision)
        with patch.object(eligible, '_confirm_replace', return_value=True):
            self.assertTrue(eligible.choose('copy_aligned'))
        self.assertEqual(eligible.decision, AssignmentDecision('copy_aligned', (rows[position].key,), True))

    def test_fold_route_changing_during_replacement_confirmation_keeps_the_chooser_open(self):
        planned = [(0, 2, 4)]
        panel = TextureAssignmentReview(self.window, self.rows, None, lambda i: f'Face {i}', self.window,
                                        aligned_targets=(2, 4), fold_chain=lambda _entry: planned[0])
        self.addCleanup(panel.deleteLater)
        position = next(i for i, row in enumerate(self.rows) if row.face == 0)
        panel.table.setCurrentItem(panel.table.topLevelItem(position))
        self.assertTrue(panel.actions['copy_fold_chain'].isEnabled())

        def approve_old_route(_count):
            planned[0] = (0, 4, 2)
            return True

        with patch.object(panel, '_confirm_replace', side_effect=approve_old_route) as question:
            self.assertFalse(panel.choose('copy_fold_chain'))
            question.assert_called_once_with(1)
        self.assertIsNone(panel.decision)
        self.assertIn('Face 0 → Face 4 → Face 2', panel.detail.text())
        with patch.object(panel, '_confirm_replace', return_value=True):
            self.assertTrue(panel.choose('copy_fold_chain'))
        self.assertEqual(panel.decision.route, (0, 4, 2))
