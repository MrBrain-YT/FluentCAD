"""Reproject a single independent closed shadow beside a stationary exact Include."""
import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
from test_inline_spatial_surface_orientation import project as surface_design
import test_sketch_redefine_included_brep as brep_fixture
from test_sketch_redefine_mixed_include import design as included_projection
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import compatible_redefine_surface_supports, redefine_sketch_plane_from_surface
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, singular=False, nonround=False):
    graph, sketch, _, _, solid, author, name = included_projection()
    donor, later, patch, _, _ = surface_design()
    earlier = donor.before(later.id).features
    graph = graph.inserting(0,earlier)
    datum = earlier[0]
    if singular:
        graph.edit(datum.id,parameters={'origin':[0.,0.,1.],'normal':[0.,1.,0.],'x_dir':[1.,0.,0.]})
    if nonround:
        graph = graph.before(solid.id)
        source_id = graph.feature_step(sketch.id).parameters['links'][0]['source_id']
        graph.edit(source_id,parameters={
            'points':{'a':[0.,0.],'b':[5.,0.],'c':[5.,5.],'d':[0.,5.]},
            'entities':[{'type':'line','points':['a','b','c','d','a']}],
        })
        step = graph.feature_step(sketch.id)
        plane = graph.results[step.input_id]
        links = [make_sketch_link('project','sketch_curve',source_id,graph.results[source_id],i,None,plane)[0]
                 for i in range(4)]
        graph.edit(sketch.id,parameters={**step.parameters,'links':[*links,step.parameters['links'][-1]]})
        key, = graph.results[sketch.id].profile_keys
        solid = replace(solid,parameters={**solid.parameters,'profile_key':key})
        graph = graph.inserting(len(graph.features),[solid])
    return graph,patch,datum,sketch,solid,author,name


class PatchRoundReprojectionTest(TestCase):
    assert_stationary=brep_fixture.RedefineIncludedBRepTest.assert_stationary

    def test_opt_in_updates_only_the_closed_shadow_and_reports_exact_extrusion_volume(self):
        graph,patch,_,sketch,solid,author,name=design()
        baseline=graph.to_data()
        self.assertFalse(compatible_redefine_surface_supports(graph,sketch.id,visible_ids=[patch.id]))
        choice,=compatible_redefine_surface_supports(graph,sketch.id,visible_ids=[patch.id],allow_reorient=True)
        self.assertEqual(choice.source_id,patch.id)
        with self.assertRaisesRegex(ValueError,'recipe changed|projected geometry'):
            redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),baseline)
        original=graph.results[sketch.id]
        world=dict(original.spatial_edges)[name]
        plan=redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True,allow_reproject=True)
        self.assertEqual(plan.fixed_live_curves,(name,))
        self.assertEqual(plan.reprojected_links,('ring',))
        review,=plan.resized_extrusions
        self.assertAlmostEqual(review.old_volume,50.*math.pi,places=7)
        self.assertAlmostEqual(review.new_volume,40.*math.pi,places=7)
        self.assertEqual(plan.surface_extrusion_ids,(solid.id,))
        rebuilt=plan.graph.results[sketch.id]
        self.assertEqual(rebuilt.profile_keys,original.profile_keys)
        self.assertEqual(dict(rebuilt.linked_edges)['ring:link'].geom_type,cad.GeomType.ELLIPSE)
        self.assertEqual(rebuilt.constraint_status.points.keys(),original.constraint_status.points.keys())
        self.assert_stationary(world,dict(rebuilt.spatial_edges)[name])
        self.assertEqual(plan.graph.body_names[solid.id],graph.body_names[solid.id])
        self.assertEqual(plan.graph.feature_step(solid.id),graph.feature_step(solid.id))
        self.assertIs(plan.graph.results[author.id],graph.results[author.id])
        self.assertEqual(graph.to_data(),baseline)
        with TemporaryDirectory() as work:
            snapshot=Path(work,'Fixed world curve and new closed shadow.fcad')
            save_snapshot(snapshot,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(),plan.graph.to_data())
        opened.set_parameters({'r':7.})
        self.assertAlmostEqual(opened.results[solid.id].volume,78.4*math.pi,places=7)
        self.assert_stationary(world,dict(opened.results[sketch.id].spatial_edges)[name])

    def test_collapsed_shadow_and_generic_line_projections_fail_closed(self):
        for singular,nonround in ((True,False),(False,True)):
            with self.subTest(singular=singular,nonround=nonround):
                graph,patch,_,sketch,_,_,_=design(singular=singular,nonround=nonround)
                before=graph.to_data()
                if nonround:
                    self.assertFalse(compatible_redefine_surface_supports(graph,sketch.id,visible_ids=[patch.id],
                                                                          allow_reorient=True))
                with self.assertRaises(ValueError):
                    redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True,
                                                       allow_reproject=True)
                self.assertEqual(graph.to_data(),before)

    def test_russian_native_review_shows_the_volume_before_explicit_apply(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph,patch,_,sketch,solid,_,name=design()
        manager,view=fixture.manager,fixture.view
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        original=graph.to_data()
        for accept in (False,True):
            errors=[]

            def drive():
                dialog=view.panel_inputs.active_dialog
                try:
                    self.assertTrue(dialog.use_surface.isVisible())
                    dialog.use_surface.click()
                    dialog.allow_reorient.click()
                    dialog.plane.setCurrentIndex(dialog.plane.findData(f'surface:{patch.id}'))
                    self.assertFalse(dialog.confirm.isEnabled())
                    self.assertFalse(dialog.allow_reproject.isChecked())
                    dialog.allow_reproject.click()
                    self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
                    self.assertIn('157.08 → 125.664',dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_live_curves,(name,))
                    self.assertEqual(dialog.plan.surface_extrusion_ids,(solid.id,))
                    self.assertEqual(manager.parametric_graph.to_data(),original)
                    if accept:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0,drive)
            applied=view.redefine_project_sketch_plane(sketch.id)
            if errors:
                raise errors[0]
            self.assertEqual(applied,accept)
            self.assertEqual(len(manager.graph_undo),int(accept))
        self.assertAlmostEqual(manager.parametric_graph.results[solid.id].volume,40.*math.pi,places=7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),original)
