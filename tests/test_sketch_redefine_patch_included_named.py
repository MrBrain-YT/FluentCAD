"""Earlier independent Patch can coexist with bounded, truly authored Include curves."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
from test_sketch_redefine_patch_included_brep import design as patch_design
import test_sketch_redefine_included_brep as brep_fixture
from UI.model.curve_spans import native_curve
from UI.model.sketch_redefine_plane import compatible_redefine_surface_supports, redefine_sketch_plane_from_surface
from UI.model.snapshot import load_snapshot, save_snapshot


def mixed_design():
    graph, patch, datum, authored, sketch, solid, named = patch_design(named=True)
    physical, move, _, _, brep_sketch, _, brep = brep_fixture.design(conic=True)
    stock = physical.feature_step(move.input_id)
    position = next(i for i, step in enumerate(graph.features) if step.id == sketch.id)
    graph = graph.inserting(position,[stock,move])
    current = graph.feature_step(sketch.id)
    native_link, = physical.feature_step(brep_sketch.id).parameters['links']
    graph.edit(sketch.id,parameters={**current.parameters,'links':[*current.parameters['links'],native_link]})
    return graph, patch, datum, authored, move, sketch, solid, (named,brep)


class RedefinePatchIncludedNamedTest(TestCase):
    assert_stationary = brep_fixture.RedefineIncludedBRepTest.assert_stationary

    def test_exact_named_source_and_surface_rebuild_independently_after_archive(self):
        for conic in (False,True):
            with self.subTest(conic=conic):
                graph,patch,datum,authored,sketch,solid,name=patch_design(conic=conic,named=True)
                initial=graph.results[sketch.id]
                edge=dict(initial.spatial_edges)[name]
                expected=cad.GeomType.CIRCLE if conic else cad.GeomType.BSPLINE
                self.assertEqual(edge.geom_type,expected)
                before=graph.to_data()
                choice,=compatible_redefine_surface_supports(graph,sketch.id,visible_ids=[patch.id],
                                                              allow_reorient=True)
                self.assertEqual(choice.source_id,patch.id)
                plan=redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
                self.assertEqual(plan.fixed_live_curves,(name,))
                self.assertEqual(plan.surface_extrusion_ids,(solid.id,))
                self.assertFalse(plan.reprojected_links)
                result=plan.graph.results[sketch.id]
                self.assertEqual(result.profile_keys,initial.profile_keys)
                self.assertIn(name,result.off_plane_edge_names)
                self.assertEqual(plan.graph.feature_step(sketch.id).parameters,graph.feature_step(sketch.id).parameters)
                self.assertEqual(plan.graph.feature_step(solid.id),graph.feature_step(solid.id))
                self.assert_stationary(edge,dict(result.spatial_edges)[name])
                self.assertEqual(graph.to_data(),before)
                with TemporaryDirectory() as work:
                    snapshot=Path(work,'Fixed authored curve and live support.fcad')
                    save_snapshot(snapshot,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(),plan.graph.to_data())
                center=opened.results[solid.id].center()
                opened.edit(datum.id,parameters={**datum.parameters,'origin':[7.,-4.,11.]})
                np.testing.assert_allclose(tuple(opened.results[solid.id].center()-center),[0.,0.,6.],atol=1.e-7)
                self.assert_stationary(edge,dict(opened.results[sketch.id].spatial_edges)[name])
                center=opened.results[solid.id].center()
                opened.set_parameters({'width':4.2,'radius':5.})
                native,=tuple(e for _,e in opened.results[authored.id].projectable_curves)
                updated=dict(opened.results[sketch.id].spatial_edges)[name]
                self.assert_stationary(native,updated)
                self.assertLess((opened.results[solid.id].center()-center).length,1.e-7)
                if conic:
                    self.assertAlmostEqual(updated.radius,5.,places=8)
                else:
                    shift=opened.results[authored.id].plane.x_dir * 1.4
                    np.testing.assert_allclose(np.subtract(native_curve(updated)[0].Pole(2).Coord(),
                                                           native_curve(edge)[0].Pole(2).Coord()),tuple(shift),atol=1.e-8)

    def test_brep_and_authored_edges_can_share_a_redefinition_with_independent_sources(self):
        graph,patch,_,_,move,sketch,solid,names=mixed_design()
        baseline=graph.to_data()
        self.assertFalse(graph.link_issues)
        self.assertEqual(set(dict(graph.results[sketch.id].spatial_edges)),set(names))
        plan=redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
        self.assertEqual(set(plan.fixed_live_curves),set(names))
        self.assertEqual(plan.surface_extrusion_ids,(solid.id,))
        rebuilt=plan.graph
        before=dict(graph.results[sketch.id].spatial_edges)
        for label in names:
            self.assert_stationary(before[label],dict(rebuilt.results[sketch.id].spatial_edges)[label])
        offset=(1.,-2.,.5)
        rebuilt.edit(move.id,parameters={'translation':list(offset)})
        after=dict(rebuilt.results[sketch.id].spatial_edges)
        self.assert_stationary(before[names[0]],after[names[0]])
        self.assert_stationary(before[names[1]].translate(offset),after[names[1]])
        self.assertEqual(graph.to_data(),baseline)

    def test_lost_named_source_keeps_its_cache_but_cannot_be_a_live_surface_redefine(self):
        graph,patch,_,source,sketch,_,name=patch_design(named=True)
        before=dict(graph.results[sketch.id].spatial_edges)[name]
        graph.edit(source.id,parameters={'entities': []})
        self.assertIn(sketch.id,graph.link_issues)
        self.assert_stationary(before,dict(graph.results[sketch.id].spatial_edges)[name])
        baseline=graph.to_data()
        with self.assertRaisesRegex(ValueError,'lost projections'):
            redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),baseline)

    def test_loop_on_the_new_patch_plane_cannot_become_a_second_profile(self):
        graph,patch,datum,source,sketch,solid,name=patch_design(conic=True,named=True)
        native_plane=graph.feature_step(graph.feature_step(source.id).input_id)
        graph.edit(datum.id,parameters=native_plane.parameters)
        original=graph.to_data()
        self.assertIn(name,graph.results[sketch.id].off_plane_edge_names)
        with self.assertRaisesRegex(ValueError,'planar profile boundary'):
            redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),original)
        self.assertIn(solid.id,graph.results)
        self.assertEqual(len(graph.results[sketch.id].profiles),1)

    def test_native_russian_review_uses_both_world_edge_types_and_one_undo(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph,patch,_,_,_,sketch,solid,names=mixed_design()
        manager,view=fixture.manager,fixture.view
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        baseline=graph.to_data()
        for accept in (False,True):
            errors=[]

            def drive():
                dialog=view.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.use_surface.isVisible())
                    dialog.use_surface.click()
                    dialog.allow_reorient.click()
                    dialog.plane.setCurrentIndex(dialog.plane.findData(f'surface:{patch.id}'))
                    self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
                    self.assertFalse(dialog.allow_reproject.isVisible())
                    self.assertEqual(set(dialog.plan.fixed_live_curves),set(names))
                    self.assertEqual(dialog.plan.surface_extrusion_ids,(solid.id,))
                    self.assertEqual(manager.parametric_graph.to_data(),baseline)
                    if accept:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0,drive)
            self.assertEqual(view.redefine_project_sketch_plane(sketch.id),accept)
            if errors:
                raise errors[0]
            self.assertEqual(len(manager.graph_undo),int(accept))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
