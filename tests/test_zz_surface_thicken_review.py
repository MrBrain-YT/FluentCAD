"""Generate several individual walls without rewriting the stock or each other."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import math
from unittest.mock import patch

import build123d as cad
from PySide6 import QtWidgets

from UI.main.surface_ribbon import _invoke
from UI.main.surface_thicken_review_dialog import THICKEN_PREVIEW_PREFIX, ThickenReviewDialog
from UI.model.cylindrical_surface_thicken import (CYLINDRICAL_SECTOR_THICKEN, CYLINDRICAL_THICKEN_KIND,
                                                 SYMMETRIC_CYLINDRICAL_THICKEN_KIND)
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND, ROUND_THICKEN_KIND, THICKEN_KIND
from UI.model.surface_offset_review import build_offset_review, offset_sources
from UI.model.surface_thicken_review import build_thicken_review, thicken_sources
import test_zz_round_surface_walls as fixture
from test_zz_surface_offset_review import graph_with_all_supports


def mixed_surface_graph():
    initial, face_ids = graph_with_all_supports()
    plans = offset_sources(initial, face_indices=face_ids)
    names = tuple(f'{row.geometry} skin' for row in plans)
    result = build_offset_review(initial, plans, (0.,) * len(plans), names)
    return result.graph, tuple(step.id for step in result.features)


def cylinder_sector_graph():
    base = Feature.create('120-degree stock', 'frozen_body',
                          {'brep': encode_body(cad.Solid.make_cylinder(5., 6., angle=120.))})
    graph = FeatureGraph([base])
    index, = [i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.CYLINDER]
    surface = Feature.create('Open cylindrical side', EXTRACT_SOLID_FACE_KIND,
                             {'face': solid_face_extraction_reference(graph, index)}, base.id)
    return graph.inserting(1, [surface]), surface


class BatchThickenModelTest(unittest.TestCase):
    def setUp(self):
        self.graph, self.ids = mixed_surface_graph()
        self.plan = thicken_sources(self.graph, self.ids[::-1])
        self.labels = tuple(f'Wall {row.geometry}' for row in self.plan)

    def test_symmetric_mixed_walls_use_native_recipes_and_sequential_separate_body_lineage(self):
        built = build_thicken_review(self.graph, self.plan, ('shift', 2., 2., 2.), self.labels, True)
        plane, cylinder, cone, sphere = built.features
        self.assertEqual((plane.kind, cylinder.kind, cone.kind, sphere.kind),
                         (THICKEN_KIND, SYMMETRIC_CYLINDRICAL_THICKEN_KIND, ROUND_THICKEN_KIND, ROUND_THICKEN_KIND))
        self.assertEqual(tuple(step.input_id for step in built.features), self.ids)
        self.assertEqual(tuple(step.parameters['base_id'] for step in built.features),
                         (self.graph.latest_solid_id, plane.id, cylinder.id, cone.id))
        self.assertEqual(built.graph.body_names[sphere.id],
                         (*self.graph.body_names[self.graph.latest_solid_id], *(f'body:{s.id}' for s in built.features)))
        self.assertEqual(len(built.graph.latest_solid.solids()), 8)
        self.assertEqual(tuple(i for i, _ in built.outputs), (0, 1, 2, 3))
        for index, (old, new) in enumerate(zip(self.graph.latest_solid.solids(), built.graph.latest_solid.solids())):
            with self.subTest(sibling=index):
                self.assertTrue(old.is_same(new))
        self.assertAlmostEqual(built.outputs[0][1].volume, self.plan[0].face.area * 2.)
        fixture.assert_sphere_radii(self, built.outputs[-1][1], [6., 8.])
        for identity in self.ids:
            self.assertIs(built.graph.results[identity], self.graph.results[identity])

    def test_skipped_rows_are_not_copied_and_opposite_signed_sphere_goes_inward(self):
        result = build_thicken_review(self.graph, self.plan, (None, None, 2., -2.), self.labels, False)
        self.assertEqual(len(result.features), 2)
        self.assertEqual([i for i, _ in result.outputs], [2, 3])
        self.assertEqual(result.features[0].parameters['base_id'], self.graph.latest_solid_id)
        self.assertEqual(result.features[1].parameters['base_id'], result.features[0].id)
        fixture.assert_sphere_radii(self, result.outputs[-1][1], [5., 7.])

    def test_cylindrical_sector_saves_explicit_mode_and_preserves_analytic_volume(self):
        graph, skin = cylinder_sector_graph()
        plan = thicken_sources(graph, [skin.id])
        self.assertTrue(plan[0].sector)
        created = build_thicken_review(graph, plan, ['2'], ['Sector'], False)
        feature, = created.features
        self.assertEqual(feature.kind, CYLINDRICAL_THICKEN_KIND)
        self.assertIs(feature.parameters[CYLINDRICAL_SECTOR_THICKEN], True)
        self.assertAlmostEqual(created.outputs[0][1].volume, math.pi * 24. * 6. / 3.)

    def test_bad_rows_do_not_create_previous_walls_or_destroy_an_existing_source(self):
        before = self.graph.to_data()
        self.assertEqual(len(self.graph.latest_solid.solids()), 4)
        for thicknesses, symmetric, error in (
                ((1., 1., 2., -9.), False, 'collapse'),
                ((1., 1., 2., 0.), True, 'finite'),
                ((None,) * 4, True, 'Enable at least'),
                ((1.,) * 4, 'symmetric', 'supported thicken direction'),
                ((1.,), True, 'selection changed')):
            with self.subTest(thicknesses=thicknesses, symmetric=symmetric), self.assertRaisesRegex(ValueError, error):
                build_thicken_review(self.graph, self.plan, thicknesses, self.labels, symmetric)
        self.assertEqual(self.graph.to_data(), before)
        self.assertEqual(len(self.graph.latest_solid.solids()), 4)
        self.assertEqual(len(self.graph.surface_body_steps()), 4)

    def test_batch_uses_existing_archive_recipes_and_rebuilds_saved_tail(self):
        result = build_thicken_review(self.graph, self.plan, (2., 2., 2., 2.), self.labels, True)
        with TemporaryDirectory() as work:
            path = Path(work, 'wall-review.fcad')
            save_snapshot(path, result.graph.latest_solid, [], [], feature_graph=result.graph,
                          graph_history={'undo': [self.graph.to_data()], 'redo': []})
            _, _, _, loaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(loaded.to_data(), result.graph.to_data())
        self.assertEqual(history['undo'], [self.graph.to_data()])
        for expected, actual in zip(result.graph.latest_solid.solids(), loaded.latest_solid.solids(), strict=True):
            self.assertAlmostEqual(expected.volume, actual.volume)
        self.assertEqual(loaded.body_names[loaded.latest_solid_id], result.graph.body_names[result.graph.latest_solid_id])


class BatchThickenViewportTest(unittest.TestCase):
    setUpClass = classmethod(fixture.RoundSurfaceViewportTest.setUpClass.__func__)
    setUp = fixture.RoundSurfaceViewportTest.setUp
    install = fixture.RoundSurfaceViewportTest.install

    def choose_all(self):
        group = self.browser.groups['Surface Bodies']
        for index in range(group.childCount()):
            group.child(index).setSelected(True)

    def test_ribbon_thickens_four_mixed_sources_in_one_undo_without_moving_camera(self):
        graph, _ = mixed_surface_graph()
        self.install(graph)
        self.choose_all()
        camera = tuple(self.plotter.camera_position)

        def run(dialog):
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual(dialog.table.rowCount(), 4)
            self.assertFalse(hasattr(dialog, 'operation'))
            dialog.direction.setCurrentIndex(dialog.direction.findData(True))
            dialog.shared.setText('2')
            dialog.table.selectRow(1)
            self.assertIn(f'{THICKEN_PREVIEW_PREFIX}-source', self.plotter.actors)
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            for index in range(4):
                actor = self.plotter.actors[f'{THICKEN_PREVIEW_PREFIX}-{index}']
                self.assertFalse(actor.GetPickable())
                self.assertFalse(actor.GetUseBounds())
            self.assertEqual(tuple(self.plotter.camera_position), camera)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        with patch.object(ThickenReviewDialog, 'exec', run):
            self.assertTrue(_invoke(self.owner, 'open_thicken_review', 'multi_named'))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertEqual(len(self.manager.current_part.solids()), 8)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(len(self.manager.current_part.solids()), 4)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(len(self.manager.current_part.solids()), 8)
        self.assertFalse(any(key.startswith(THICKEN_PREVIEW_PREFIX) for key in self.plotter.actors))

    def test_different_thicknesses_and_direction_updates_clear_an_invalid_review(self):
        graph, _ = mixed_surface_graph()
        self.install(graph)
        self.choose_all()

        def run(dialog):
            dialog.mode.setCurrentIndex(dialog.mode.findData('separate'))
            dialog.editors[3].setText('-2')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertIn(f'{THICKEN_PREVIEW_PREFIX}-3', self.plotter.actors)
            dialog.direction.setCurrentIndex(dialog.direction.findData(True))
            self.assertIsNone(dialog.candidate)
            self.assertFalse(any(key.startswith(THICKEN_PREVIEW_PREFIX) for key in self.plotter.actors))
            dialog.preview_button.click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('positive', dialog.message.text())
            dialog.checks[3].setChecked(False)
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertEqual(len(dialog.candidate.latest_solid.solids()), 7)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(ThickenReviewDialog, 'exec', run):
            self.assertFalse(_invoke(self.owner, 'open_thicken_review', 'multi_named'))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertFalse(any(key.startswith(THICKEN_PREVIEW_PREFIX) for key in self.plotter.actors))
