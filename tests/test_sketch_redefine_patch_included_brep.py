"""An independent earlier Patch moves the sketch frame, not its live model edge."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
from test_inline_spatial_surface_orientation import project as surface_design
from test_round_face_modifications import _frozen
import test_sketch_redefine_included_brep as brep_fixture
from test_sketch_redefine_included_named import design as named_design
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_redefine_plane import (
    compatible_redefine_face_supports, compatible_redefine_later_surfaces,
    compatible_redefine_origin_supports, compatible_redefine_surface_supports,
    redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND, SURFACE_KIND
from UI.model.surface_construction_axis import SURFACE_SKETCH_PLANE


def design(*, conic=False, named=False):
    graph, reference, _, _, sketch, solid, name = (named_design(circle=conic) if named
                                                     else brep_fixture.design(conic=conic))
    surface_graph, receiver, candidate, _, _ = surface_design()
    earlier = surface_graph.before(receiver.id).features
    return graph.inserting(0, earlier), candidate, earlier[0], reference, sketch, solid, name


class RedefinePatchIncludedBRepTest(TestCase):
    assert_stationary = brep_fixture.RedefineIncludedBRepTest.assert_stationary

    def test_native_brep_curve_and_its_patch_have_independent_associative_updates(self):
        for conic in (False, True):
            with self.subTest(conic=conic):
                graph, patch, datum, source, sketch, solid, name = design(conic=conic)
                value = graph.results[sketch.id]
                edge = dict(value.spatial_edges)[name]
                authored = graph.to_data()
                self.assertFalse(compatible_redefine_surface_supports(graph, sketch.id, visible_ids=(patch.id,)))
                self.assertFalse(compatible_redefine_surface_supports(graph, sketch.id, visible_ids=(),
                                                                     allow_reorient=True))
                choice, = compatible_redefine_surface_supports(graph, sketch.id, visible_ids=(patch.id,),
                                                               allow_reorient=True)
                result = redefine_sketch_plane_from_surface(graph, sketch.id, patch.id, allow_reorient=True)
                self.assertEqual(choice, result.support_surface)
                self.assertEqual(result.fixed_live_curves, (name,))
                self.assertEqual(result.surface_extrusion_ids, (solid.id,))
                self.assertEqual(graph.to_data(), authored)
                rebuilt = result.graph
                self.assertEqual([step.id for step in rebuilt.features if step.id != rebuilt.feature_step(sketch.id).input_id],
                                 [step.id for step in graph.features])
                moved = rebuilt.results[sketch.id]
                support = rebuilt.feature_step(rebuilt.feature_step(sketch.id).input_id)
                self.assertEqual(support.parameters['method'], SURFACE_SKETCH_PLANE)
                self.assertEqual(feature_dependencies(support), {patch.id})
                self.assertEqual(rebuilt.feature_step(sketch.id).parameters, graph.feature_step(sketch.id).parameters)
                self.assertEqual(moved.profile_keys, value.profile_keys)
                self.assertIn(name, moved.off_plane_edge_names)
                self.assert_stationary(edge, dict(moved.spatial_edges)[name])
                self.assertEqual(rebuilt.feature_step(solid.id), graph.feature_step(solid.id))
                self.assertAlmostEqual(rebuilt.results[solid.id].volume, graph.results[solid.id].volume, places=7)
                with TemporaryDirectory() as work:
                    path = Path(work, 'Independent included edge and support.fcad')
                    save_snapshot(path, rebuilt.latest_solid, [], [], feature_graph=rebuilt)
                    opened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(), rebuilt.to_data())
                center = opened.results[solid.id].center()
                opened.edit(datum.id, parameters={**datum.parameters,'origin':[7., -4., 11.]})
                np.testing.assert_allclose(tuple(opened.results[solid.id].center()-center), (0.,0.,6.), atol=1e-7)
                self.assert_stationary(edge, dict(opened.results[sketch.id].spatial_edges)[name])
                shifted_center = opened.results[solid.id].center()
                offset = (1.,-2.,.5)
                opened.edit(source.id, parameters={'translation':list(offset)})
                self.assertLess((opened.results[solid.id].center()-shifted_center).length, 1.e-7)
                self.assert_stationary(edge.translate(offset), dict(opened.results[sketch.id].spatial_edges)[name])

    def test_does_not_promote_a_later_patch_or_cached_brep(self):
        graph, patch, _, source, sketch, _, _ = design()
        outline = graph.feature_step(patch.input_id)
        later = Feature.create('Later independent Patch', PATCH_KIND, patch.parameters, outline.id)
        graph = graph.inserting(len(graph.features), [later])
        self.assertFalse(compatible_redefine_later_surfaces(graph, sketch.id, visible_ids=(later.id,),
                                                           allow_reorient=True))
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'before this sketch'):
            redefine_sketch_plane_from_surface(graph, sketch.id, later.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)
        self.assertFalse(compatible_redefine_face_supports(graph, sketch.id, allow_reorient=True))
        self.assertFalse(compatible_redefine_origin_supports(graph, sketch.id, allow_reorient=True))
        graph.edit(source.input_id, parameters=_frozen(cad.Box(4.,4.,4.)).parameters)
        self.assertIn(sketch.id, graph.link_issues)
        stale = graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_surface(graph, sketch.id, patch.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), stale)

    def test_derived_offset_surface_is_not_an_independent_patch_for_this_route(self):
        graph, patch, _, _, sketch, _, _ = design()
        offset = Feature.create('Earlier derived offset', SURFACE_KIND, {'distance': 3.}, patch.id)
        index = [step.id for step in graph.features].index(patch.id)
        graph = graph.inserting(index + 1, [offset])
        self.assertIn(offset.id, graph.results)
        self.assertEqual(graph.results[offset.id].face.geom_type, cad.GeomType.PLANE)
        choice, = compatible_redefine_surface_supports(graph, sketch.id, visible_ids=(patch.id,offset.id),
                                                       allow_reorient=True)
        self.assertEqual(choice.source_id, patch.id)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'independent planar Patch'):
            redefine_sketch_plane_from_surface(graph, sketch.id, offset.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)

    def test_same_plane_as_the_world_curve_does_not_absorb_it_into_the_profile(self):
        graph, patch, datum, _, sketch, _, _ = design()
        graph.edit(datum.id, parameters={'origin':[0.,0.,6.]})
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'planar profile boundary'):
            redefine_sketch_plane_from_surface(graph, sketch.id, patch.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), before)

    def test_russian_native_review_commits_once_and_refuses_a_hidden_support(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph, patch, _, _, sketch, solid, name = design(conic=True)
        manager, view = fixture.manager, fixture.view
        view.shell_language.locale = 'Russian'
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        authored = graph.to_data()
        key = f'surface:{patch.id}'
        for mode in ('cancel','hidden','apply'):
            errors = []

            def ready():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.use_surface.isVisible())
                    dialog.use_surface.click()
                    self.assertEqual(dialog.plane.findData(key), -1)
                    dialog.allow_reorient.click()
                    dialog.plane.setCurrentIndex(dialog.plane.findData(key))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_live_curves, (name,))
                    self.assertEqual(dialog.plan.surface_extrusion_ids, (solid.id,))
                    preview = dialog.preview.__self__
                    self.assertIsNotNone(preview.pending)
                    self.assertTrue(preview.actors)
                    self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
                    self.assertEqual(manager.parametric_graph.to_data(), authored)
                    if mode == 'hidden':
                        self.assertTrue(view.set_surface_body_visibility(patch.id, False))
                    if mode == 'cancel':
                        dialog.reject()
                    else:
                        dialog.confirm.click()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, ready)
            applied = view.redefine_project_sketch_plane(sketch.id)
            if errors:
                raise errors[0]
            self.assertEqual(applied, mode == 'apply')
            if not applied:
                self.assertFalse(manager.graph_undo)
                self.assertEqual(manager.parametric_graph.to_data(), authored)
            if mode == 'hidden':
                self.assertTrue(view.set_surface_body_visibility(patch.id, True))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), authored)
