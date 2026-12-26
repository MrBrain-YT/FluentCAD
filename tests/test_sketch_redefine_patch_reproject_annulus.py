"""A planar Patch can reproject a bounded perforated region without moving Includes."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
import test_sketch_redefine_included_brep as brep_fixture
from test_sketch_redefine_patch_reproject_round import design as single_shadow
from UI.model.feature_graph import Feature
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_redefine_plane import compatible_redefine_surface_supports, redefine_sketch_plane_from_surface
from UI.model.snapshot import load_snapshot, save_snapshot


def design(*, holes=2, singular=False):
    graph,patch,datum,sketch,solid,author,name=single_shadow(singular=singular)
    base=graph.feature_step(sketch.id).input_id
    graph=graph.before(solid.id)
    dimensions=((-.8,-2.,.8),(1.6,.9,1.1),(1.5,-1.7,.45))
    extras=tuple(Feature.create(f'Independent inner circle {i+1}','planar_sketch',{
        'points':{'c':[x,y]},'entities':[{'type':'circle','center':'c','radius':radius}],
    },base) for i,(x,y,radius) in enumerate(dimensions[:holes]))
    position=next(i for i,step in enumerate(graph.features) if step.id==sketch.id)
    graph=graph.inserting(position,extras)
    old=graph.feature_step(sketch.id)
    new_links=[make_sketch_link('project','sketch_curve',source.id,graph.results[source.id],0,None,
                                graph.results[base],link_id=f'inner{i+1}')[0] for i,source in enumerate(extras)]
    graph.edit(sketch.id,parameters={**old.parameters,'links':[*old.parameters['links'],*new_links]})
    current=graph.results[sketch.id]
    index,=(i for i,face in enumerate(current.profiles) if len(face.inner_wires())==holes)
    volume=replace(solid,parameters={**solid.parameters,'profile_key':current.profile_keys[index],'profile_index':index})
    graph=graph.inserting(len(graph.features),[volume])
    return graph,patch,datum,sketch,volume,author,name,extras


class PatchPerforatedReprojectionTest(TestCase):
    assert_stationary=brep_fixture.RedefineIncludedBRepTest.assert_stationary

    def test_exact_native_holes_keep_independent_shadow_sources_and_one_body_identity(self):
        for count in (1,2):
            with self.subTest(holes=count):
                graph,patch,_,sketch,solid,_,name,sources=design(holes=count)
                initial=graph.results[sketch.id]
                edge=dict(initial.spatial_edges)[name]
                old_volume=graph.results[solid.id].volume
                old_payload=graph.to_data()
                choice,=compatible_redefine_surface_supports(graph,sketch.id,visible_ids=(patch.id,),
                                                              allow_reorient=True)
                self.assertEqual(choice.source_id,patch.id)
                with self.assertRaisesRegex(ValueError,'recipe changed|projected geometry'):
                    redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True)
                self.assertEqual(graph.to_data(),old_payload)
                result=redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True,
                                                          allow_reproject=True)
                candidate=result.graph
                after=candidate.results[sketch.id]
                self.assertEqual(result.fixed_live_curves,(name,))
                self.assertEqual(result.reprojected_links,('ring',*(f'inner{i+1}' for i in range(count))))
                self.assertEqual(result.surface_extrusion_ids,(solid.id,))
                self.assertEqual(set(after.profile_keys),set(initial.profile_keys))
                target=after.profiles[after.profile_keys.index(solid.parameters['profile_key'])]
                self.assertEqual(len(target.inner_wires()),count)
                self.assertTrue(all(dict(after.linked_edges)[f'{key}:link'].geom_type==cad.GeomType.ELLIPSE
                                    for key in result.reprojected_links))
                self.assertEqual(candidate.feature_step(solid.id),graph.feature_step(solid.id))
                self.assertEqual(candidate.body_names[solid.id],graph.body_names[solid.id])
                self.assertAlmostEqual(candidate.results[solid.id].volume,old_volume*.8,places=7)
                self.assert_stationary(edge,dict(after.spatial_edges)[name])
                conic_links=[link for link in candidate.feature_step(sketch.id).parameters['links']
                             if link['operation']=='project']
                self.assertEqual([link['source_id'] for link in conic_links[1:]],[source.id for source in sources])
                with TemporaryDirectory() as work:
                    snapshot=Path(work,'Projected independent holes.fcad')
                    save_snapshot(snapshot,candidate.latest_solid,[],[],feature_graph=candidate)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                self.assertEqual(opened.to_data(),candidate.to_data())
                first,*others=sources
                extra_radius=1.0
                edited=[{**first.parameters['entities'][0],'radius':extra_radius}]
                shadow_before=dict(opened.results[sketch.id].linked_edges)
                opened.edit(first.id,parameters={**first.parameters,'entities':edited})
                shadow_after=dict(opened.results[sketch.id].linked_edges)
                self.assertGreater(shadow_after['inner1:link'].length,shadow_before['inner1:link'].length)
                for key in ('ring',*(f'inner{i+2}' for i in range(len(others)))):
                    self.assert_stationary(shadow_before[f'{key}:link'],shadow_after[f'{key}:link'])
                expected=old_volume*.8 - 1.6*math.pi*(extra_radius**2-.8**2)
                self.assertAlmostEqual(opened.results[solid.id].volume,expected,places=7)
                self.assert_stationary(edge,dict(opened.results[sketch.id].spatial_edges)[name])

    def test_four_projected_sources_or_singular_support_are_not_silently_admitted(self):
        for holes,singular in ((3,False),(2,True)):
            with self.subTest(holes=holes,singular=singular):
                graph,patch,_,sketch,_,_,_,_=design(holes=holes,singular=singular)
                before=graph.to_data()
                if holes==3:
                    self.assertFalse(compatible_redefine_surface_supports(
                        graph,sketch.id,visible_ids=(patch.id,),allow_reorient=True))
                with self.assertRaises(ValueError):
                    redefine_sketch_plane_from_surface(graph,sketch.id,patch.id,allow_reorient=True,
                                                       allow_reproject=True)
                self.assertEqual(graph.to_data(),before)

    def test_native_russian_review_of_two_holes_is_atomic_and_undoable(self):
        fixture=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph,patch,_,sketch,solid,_,name,_=design()
        manager,view=fixture.manager,fixture.view
        manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        initial=graph.to_data()
        for apply in (False,True):
            errors=[]

            def drive():
                dialog=view.panel_inputs.active_dialog
                try:
                    dialog.use_surface.click()
                    dialog.allow_reorient.click()
                    dialog.plane.setCurrentIndex(dialog.plane.findData(f'surface:{patch.id}'))
                    self.assertFalse(dialog.confirm.isEnabled())
                    dialog.allow_reproject.click()
                    self.assertTrue(dialog.confirm.isEnabled(),dialog.review_label.text())
                    self.assertEqual(dialog.plan.fixed_live_curves,(name,))
                    self.assertEqual(dialog.plan.reprojected_links,('ring','inner1','inner2'))
                    self.assertIn('Связанные пространственные кривые останутся',dialog.review_label.text())
                    change,=dialog.plan.resized_extrusions
                    self.assertAlmostEqual(change.new_volume,change.old_volume*.8,places=7)
                    self.assertEqual(manager.parametric_graph.to_data(),initial)
                    if apply:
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
            self.assertEqual(applied,apply)
            self.assertEqual(len(manager.graph_undo),int(apply))
        self.assertAlmostEqual(manager.parametric_graph.results[solid.id].volume,graph.results[solid.id].volume*.8,places=7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),initial)
