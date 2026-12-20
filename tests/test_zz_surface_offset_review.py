"""Transactional mixed exact offsets and their multi-row viewport review."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets

from UI.main.surface_offset_review_dialog import OffsetReviewDialog, _PREVIEW_PREFIX, _SOURCE_ACTOR
from UI.main.surface_ribbon import _invoke
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import (CONE_OFFSET_KIND, CYLINDER_OFFSET_KIND, SPHERE_OFFSET_KIND,
                                   SURFACE_KIND)
from UI.model.surface_offset_review import build_offset_review, offset_sources
import test_zz_round_surface_walls as fixture


def graph_with_all_supports():
    shapes = (
        cad.Box(4., 5., 3.),
        cad.Cylinder(5., 6.).translate((12., 0., 0.)),
        cad.Cone(6., 3., 7.).translate((28., 0., 0.)),
        cad.Sphere(7.).translate((44., 0., 0.)),
    )
    stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part(list(shapes)))})
    graph = FeatureGraph([stock], {'shift': '2'})
    faces = graph.latest_solid.faces()
    face_ids = tuple(next(i for i, face in enumerate(faces) if face.geom_type == kind)
                     for kind in (cad.GeomType.PLANE, cad.GeomType.CYLINDER, cad.GeomType.CONE, cad.GeomType.SPHERE))
    return graph, face_ids


def result_radii(face):
    adaptor = BRepAdaptor_Surface(face.wrapped)
    if face.geom_type == cad.GeomType.SPHERE:
        return adaptor.Sphere().Radius()
    if face.geom_type == cad.GeomType.CYLINDER:
        return adaptor.Cylinder().Radius()
    if face.geom_type == cad.GeomType.CONE:
        return adaptor.Cone().RefRadius()
    return None


class MixedOffsetModelTest(unittest.TestCase):
    def setUp(self):
        self.graph, self.ids = graph_with_all_supports()
        self.plan = offset_sources(self.graph, face_indices=self.ids[::-1])
        self.labels = tuple('Offset ' + p.geometry for p in self.plan)

    def test_selects_all_four_supports_in_deterministic_order_and_uses_native_refs(self):
        self.assertEqual(len(self.plan), 4)
        self.assertEqual([p.label for p in self.plan], [f'Face {i + 1}' for i in sorted(self.ids)])
        self.assertEqual({p.kind for p in self.plan}, {SURFACE_KIND, CYLINDER_OFFSET_KIND, CONE_OFFSET_KIND, SPHERE_OFFSET_KIND})
        self.assertTrue(all(p.reference['body_frame'] is True and p.reference['version'] == 3 for p in self.plan))
        self.assertEqual(len({p.reference['body_id'] for p in self.plan}), 4)
        result = build_offset_review(self.graph, self.plan, ('shift', 1., -1., 0.), self.labels)
        self.assertIs(result.graph.latest_solid, self.graph.latest_solid)
        self.assertEqual(len(result.graph.surface_body_steps()), 4)
        self.assertEqual(result.graph.features[-4:], result.features)
        self.assertEqual(tuple(p for p, _ in result.outputs), (0, 1, 2, 3))
        before_sphere = result.outputs[3][1].face
        self.assertAlmostEqual(result_radii(before_sphere), 7.)
        self.assertAlmostEqual(result_radii(result.outputs[1][1].face), 6.)
        self.assertGreater((result.outputs[0][1].face.center() - self.plan[0].face.center()).length, 1.99)
        result.graph.set_parameters({'shift': '3'})
        updated = result.graph.results[result.features[0].id].face
        self.assertAlmostEqual((updated.center() - self.plan[0].face.center()).length, 3.)
        same_sphere = result.graph.results[result.features[3].id].face
        self.assertAlmostEqual(result_radii(same_sphere), result_radii(before_sphere))
        self.assertAlmostEqual(same_sphere.area, before_sphere.area)
        self.assertLess((same_sphere.center() - before_sphere.center()).length, 1.e-7)

    def test_zero_creates_independent_exact_copies_of_every_support(self):
        result = build_offset_review(self.graph, self.plan, (0.,) * 4, self.labels)
        for index, shifted in result.outputs:
            original = self.plan[index].face
            with self.subTest(kind=original.geom_type):
                self.assertFalse(shifted.face.is_same(original))
                self.assertEqual(shifted.face.geom_type, original.geom_type)
                self.assertAlmostEqual(shifted.face.area, original.area)
                self.assertLess((shifted.face.center() - original.center()).length, 1.e-7)

    def test_multiple_browser_surfaces_are_ordered_by_history_and_can_skip_one(self):
        first = build_offset_review(self.graph, self.plan, (0.,) * 4, self.labels)
        chosen = tuple(item.id for item in reversed(first.features))
        next_plans = offset_sources(first.graph, surface_ids=chosen)
        self.assertEqual([p.source_id for p in next_plans], [item.id for item in first.features])
        self.assertTrue(all(p.reference is None for p in next_plans))
        second = build_offset_review(first.graph, next_plans, (1., None, 1., 1.), self.labels)
        self.assertEqual(tuple(i for i, _ in second.outputs), (0, 2, 3))
        self.assertEqual(len(second.graph.surface_body_steps()), 7)
        self.assertEqual(len(first.graph.surface_body_steps()), 4)
        self.assertEqual([p.input_id for p in second.features],
                         [first.features[i].id for i in (0, 2, 3)])

    def test_invalid_selection_or_distance_never_commits_partial_rows(self):
        original = self.graph.to_data()
        for call in ({}, {'face_indices': (self.ids[0], self.ids[0])}, {'face_indices': (True,)},
                     {'face_indices': (9000,)}, {'face_indices': tuple(range(13))},
                     {'face_indices': self.ids, 'surface_ids': ('unknown',)}, {'surface_ids': ('unknown',)}):
            with self.subTest(call=call), self.assertRaises(ValueError):
                offset_sources(self.graph, **call)
        rounded = [100., 1., 2., -1000.]
        with self.assertRaisesRegex(ValueError, 'collapse'):
            build_offset_review(self.graph, self.plan, rounded, self.labels)
        with self.assertRaisesRegex(ValueError, 'Enable at least'):
            build_offset_review(self.graph, self.plan, (None,) * 4, self.labels)
        with self.assertRaisesRegex(ValueError, 'selection changed'):
            build_offset_review(self.graph, self.plan, (1.,), self.labels)
        self.assertEqual(self.graph.to_data(), original)
        self.assertFalse(self.graph.surface_body_steps())

    def test_native_mixed_recipe_reopens_and_keeps_source_after_individual_edit(self):
        result = build_offset_review(self.graph, self.plan, (0., 1., 0., 1.), self.labels)
        with TemporaryDirectory() as work:
            path = Path(work, 'mixed-offsets.fcad')
            save_snapshot(path, result.graph.latest_solid, [], [], feature_graph=result.graph,
                          graph_history={'undo': [self.graph.to_data()], 'redo': []})
            *_, restored, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(restored.to_data(), result.graph.to_data())
        self.assertEqual(history['undo'], [self.graph.to_data()])
        for step, (_, output) in zip(result.features, result.outputs, strict=True):
            self.assertAlmostEqual(restored.results[step.id].face.area, output.face.area)
        self.assertEqual(len(restored.latest_solid.solids()), 4)
        self.assertEqual(restored.body_names[restored.latest_solid_id],
                         self.graph.body_names[self.graph.latest_solid_id])


class MixedOffsetViewportTest(unittest.TestCase):
    setUpClass = classmethod(fixture.RoundSurfaceViewportTest.setUpClass.__func__)
    setUp = fixture.RoundSurfaceViewportTest.setUp
    install = fixture.RoundSurfaceViewportTest.install

    def test_ribbon_selected_model_faces_shared_offsets_one_undo_redo(self):
        graph, ids = graph_with_all_supports()
        self.install(graph)
        self.manager.selected_face_ids.update(ids)

        def run(dialog):
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual(dialog.table.rowCount(), 4)
            self.assertTrue(dialog.table.isColumnHidden(3))
            dialog.shared.setText('1,5')
            dialog.table.selectRow(0)
            self.assertIn(_SOURCE_ACTOR, self.plotter.actors)
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            for i in range(4):
                actor = self.plotter.actors[f'{_PREVIEW_PREFIX}-{i}']
                self.assertFalse(actor.GetPickable())
                self.assertFalse(actor.GetUseBounds())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        with patch.object(OffsetReviewDialog, 'exec', run):
            self.assertTrue(_invoke(self.owner, 'open_offset_review', 'multi_optional'))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertEqual(len(self.manager.parametric_graph.surface_body_steps()), 4)
        self.assertIs(self.manager.parametric_graph.latest_solid, graph.latest_solid)
        self.assertTrue(self.manager.undo_solid())
        self.assertFalse(self.manager.parametric_graph.surface_body_steps())
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(len(self.manager.parametric_graph.surface_body_steps()), 4)
        self.assertFalse(any(key.startswith(_PREVIEW_PREFIX) for key in self.plotter.actors))

    def test_separate_fields_invalid_row_disables_preview_and_uncheck_can_exclude_it(self):
        graph, ids = graph_with_all_supports()
        self.install(graph)
        self.manager.selected_face_ids.update(ids)

        def run(dialog):
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate)
            dialog.mode.setCurrentIndex(dialog.mode.findData('separate'))
            self.assertIsNone(dialog.candidate)
            self.assertFalse(dialog.table.isColumnHidden(3))
            dialog.editors[3].setText('-8')
            dialog.preview_button.click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('collapse', dialog.message.text())
            self.assertFalse(any(f'{_PREVIEW_PREFIX}-{i}' in self.plotter.actors for i in range(4)))
            dialog.checks[3].setChecked(False)
            dialog.editors[2].setText('1 mm')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertNotIn(f'{_PREVIEW_PREFIX}-3', self.plotter.actors)
            self.assertEqual(len(dialog.candidate.surface_body_steps()), 3)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(OffsetReviewDialog, 'exec', run):
            self.assertFalse(self.owner.open_offset_review())
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertFalse(any(key.startswith(_PREVIEW_PREFIX) for key in self.plotter.actors))

    def test_browser_multi_selection_dispatches_surface_sources_not_solid_faces(self):
        graph, ids = graph_with_all_supports()
        plan = offset_sources(graph, face_indices=ids)
        first = build_offset_review(graph, plan, (0.,) * 4, tuple(item.label for item in plan))
        self.install(first.graph)
        rows = self.browser.groups['Surface Bodies']
        rows.child(0).setSelected(True)
        rows.child(2).setSelected(True)
        self.assertEqual(len(self.browser.selectedItems()), 2)
        self.manager.selected_face_ids.update(ids)

        def run(dialog):
            self.assertEqual(dialog.table.rowCount(), 2)
            self.assertTrue(all(item.reference is None for item in dialog.plans))
            dialog.shared.setText('0.5')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        with patch.object(OffsetReviewDialog, 'exec', run):
            self.assertTrue(_invoke(self.owner, 'open_offset_review', 'multi_optional'))
        self.assertEqual(len(self.manager.parametric_graph.surface_body_steps()), 6)
        self.assertFalse(any(key.startswith(_PREVIEW_PREFIX) for key in self.plotter.actors))

    def test_tab_switch_invalidates_cached_preview_before_accept(self):
        from unittest.mock import Mock

        graph, ids = graph_with_all_supports()
        self.install(graph)
        self.manager.selected_face_ids.update(ids)
        self.owner.documents = tabs = Mock()
        tabs.current = object()

        def run(dialog):
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate)
            self.assertIn(f'{_PREVIEW_PREFIX}-0', self.plotter.actors)
            tabs.current = object()
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('model changed', dialog.message.text())
            self.assertNotIn(f'{_PREVIEW_PREFIX}-0', self.plotter.actors)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(OffsetReviewDialog, 'exec', run):
            self.assertFalse(self.owner.open_offset_review())
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
