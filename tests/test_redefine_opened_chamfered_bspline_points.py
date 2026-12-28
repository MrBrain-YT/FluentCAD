"""Rebase a reviewed point sketch without moving its model-space feet."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_redefine_plane import (
    compatible_redefine_face_supports, compatible_redefine_later_datums, compatible_redefine_later_surfaces,
    compatible_redefine_origin_supports, compatible_redefine_surface_supports,
    redefine_sketch_plane_from_later_datum, redefine_sketch_plane_from_later_surface,
    redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND
from test_opened_chamfered_bspline_links import FAMILY, fixture, project, round_vertex
from test_sketch_redefine_station_across_datums import frame
from test_sketch_redefine_station_offset_datums import assemble, offset
from test_sketch_redefine_station_to_patch import with_patch
from test_sketch_planar_point_axis_direction import axis_definition
from test_sketch_rational_bspline_point_projection import chart


def design(*, with_guide=True):
    graph,targets,(datum,named,block,index,axis,plane,receiver),(wall,origin,_) = fixture()
    original,_,_,_,moving=targets
    links=[project(graph,datum,moving,vector=wall-origin)[0],
           project(graph,named,moving,point_name='bevel')[0],
           round_vertex(graph,block,index,moving,family=FAMILY)[0]]
    if with_guide:
        witness=PlanarPointConstructionDirection(make_projection_direction(axis.id,'axis'),graph.results)
        links.append(project(graph,datum,moving,vector=witness)[0])
    graph.edit(receiver.id,parameters={
        'points':{'a':[0.,0.],'b':[2.,0.],'c':[2.,1.],'d':[0.,1.]},
        'entities':[{'type':'line','points':['a','b','c','d','a']}],
        'links':links,
    })
    graph,patch_plane,outline,earlier,_=with_patch(graph,receiver,tilted=True)
    graph,anchor,fixed,crossed,datum_target=assemble(graph,receiver,tilted=True)
    later=Feature.create('Existing independent late Patch',PATCH_KIND,earlier.parameters,outline.id)
    graph=graph.inserting(len(graph.features),[later])
    return graph,(datum,named,block,axis,original,moving,plane,receiver),(patch_plane,outline,earlier,anchor,fixed,crossed,datum_target,later)


class RedefineOpenedChamferedBSplinePointsTest(TestCase):
    def assert_kept(self,before,after,receiver):
        a,b=(next(row['parameters'] for row in graph.to_data()['features'] if row['id']==receiver.id)
             for graph in (before,after))
        self.assertEqual(a,b)
        x,y=(graph.results[receiver.id] for graph in (before,after))
        self.assertEqual(x.constraint_status.points.keys(),y.constraint_status.points.keys())
        for name,value in x.constraint_status.points.items():
            current=y.constraint_status.points[name]
            for previous,observed in zip(value,current,strict=True):
                self.assertAlmostEqual(previous,observed,places=9)
        self.assertEqual(x.profile_keys,y.profile_keys)
        self.assertAlmostEqual(x.profiles[0].area,y.profiles[0].area,places=8)
        self.assertEqual(len(x.linked_points),len(y.linked_points))
        self.assertFalse(lost_projections(after,receiver.id))
        for point,changed in zip(x.linked_points,y.linked_points,strict=True):
            self.assertLess((cad.Vector(point)-cad.Vector(changed)).length,2.e-8)
        self.assertEqual({key:after.body_names[key] for key in before.body_names},before.body_names)
        added=set(after.body_names)-set(before.body_names)
        for key in added:
            self.assertEqual(after.body_names[key],())
            self.assertEqual(after.feature_step(key).kind,'datum_plane')

    def reopen(self,graph):
        with TemporaryDirectory() as work:
            filename=Path(work)/'Rebased points on finite face.fcad'
            save_snapshot(filename,graph.latest_solid,[],[],feature_graph=graph)
            return load_snapshot(filename,include_feature_graph=True)[-1]

    def test_existing_later_offset_rebases_four_point_recipes_through_fixed_datums(self):
        graph,(*sources,plane,receiver),(_,_,_,anchor,fixed,crossed,target,_) = design()
        baseline=graph.to_data()
        self.assertIn(target.id,{option.identifier for option in
                      compatible_redefine_later_datums(graph,receiver.id,allow_reorient=True)})
        plan=redefine_sketch_plane_from_later_datum(graph,receiver.id,target.id,allow_reorient=True)
        self.assertAlmostEqual(plan.tilt,45.,places=7)
        self.assertEqual(plan.advanced_datum.stationary_datum_ids,(fixed.id,crossed.id,anchor.id))
        self.assertEqual(plan.advanced_datum.stationary_pipe_ids,())
        self.assertEqual(plan.fixed_live_points,tuple(link['id'] for link in graph.feature_step(receiver.id).parameters['links']))
        placed=plan.graph
        self.assertEqual(placed.feature_step(receiver.id).input_id,target.id)
        self.assertTrue(placed.feature_precedes(target.id,receiver.id))
        self.assertEqual(feature_dependencies(placed.feature_step(target.id)),{anchor.id})
        for step in (*sources,plane,anchor,fixed,crossed,target):
            self.assertEqual(graph.feature_step(step.id),placed.feature_step(step.id))
        for step in (plane,anchor,fixed,crossed,target):
            self.assertEqual(frame(graph,step),frame(placed,step))
        self.assertEqual(graph.to_data(),baseline)
        self.assert_kept(graph,placed,receiver)

        restored=self.reopen(placed)
        self.assertEqual(restored.to_data(),placed.to_data())
        restored.set_parameters({**restored.parameters,'base_height':'8 mm','target_delta':'6 mm','middle_delta':'10 mm'})
        self.assertNotEqual(frame(restored,target),frame(placed,target))
        self.assert_kept(graph,restored,receiver)
        # Editing the real guide is still a live input, not a detached point.
        guide=sources[3]
        old_points=tuple(restored.results[receiver.id].linked_points)
        start=restored.results[sources[0].id]
        expected=cad.Vector(chart().Value(2.43,.88).Coord())
        restored.edit(guide.id,parameters=axis_definition(*(expected-start)))
        self.assertFalse(lost_projections(restored,receiver.id))
        self.assertLess((expected-restored.results[receiver.id].linked_points[3]).length,2.e-8)
        for previous,current in zip(old_points[:3],restored.results[receiver.id].linked_points[:3],strict=True):
            self.assertLess((previous-current).length,2.e-8)

    def test_earlier_and_later_patch_are_explicit_and_keep_linked_world_points(self):
        graph,(*_,receiver),(patch_plane,outline,earlier,anchor,fixed,crossed,_,later) = design(with_guide=False)
        baseline=graph.to_data()
        for source,is_later in ((earlier,False),(later,True)):
            with self.subTest(later=is_later):
                list_options=compatible_redefine_later_surfaces if is_later else compatible_redefine_surface_supports
                rebase=redefine_sketch_plane_from_later_surface if is_later else redefine_sketch_plane_from_surface
                self.assertEqual(list_options(graph,receiver.id,visible_ids=(),allow_reorient=True),())
                option,=list_options(graph,receiver.id,visible_ids=(source.id,),allow_reorient=True)
                self.assertEqual(option.source_id,source.id)
                plan=rebase(graph,receiver.id,source.id,allow_reorient=True)
                self.assertAlmostEqual(plan.tilt,45.,places=7)
                after=plan.graph
                support=after.feature_step(after.feature_step(receiver.id).input_id)
                self.assertEqual(feature_dependencies(support),{source.id})
                self.assertEqual(after.feature_step(source.id),graph.feature_step(source.id))
                self.assertEqual(after.feature_step(outline.id),graph.feature_step(outline.id))
                self.assertTrue(after.feature_precedes(source.id,receiver.id))
                self.assert_kept(graph,after,receiver)
                if is_later:
                    self.assertIn(fixed.id,plan.advanced_surface.stationary_datum_ids)
                    self.assertIn(crossed.id,plan.advanced_surface.stationary_datum_ids)
                    self.assertIn(anchor.id,plan.advanced_surface.stationary_datum_ids)
                restored=self.reopen(after)
                restored.edit(patch_plane.id,parameters={'origin':[30.,2.,11.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
                self.assertAlmostEqual(restored.results[receiver.id].plane.origin.Z,11.)
                self.assert_kept(graph,restored,receiver)
        self.assertEqual(graph.to_data(),baseline)

    def test_mixed_detached_and_substituted_references_do_not_get_advanced_choices(self):
        graph,(*_,original,moving,plane,receiver),(_,_,earlier,_,_,_,target,later) = design()
        record=graph.feature_step(receiver.id).parameters['links'][0]
        detached=detach_sketch_links(graph,receiver.id,(record['id'],))
        self.assertFalse(lost_projections(detached,receiver.id))
        changed=next(step for step in graph.features if step.name=='То же число отверстий, изменённое положение')
        graph.edit(moving.id,input_id=changed.id)
        self.assertTrue(lost_projections(graph,receiver.id))
        for current in (detached,graph):
            with self.subTest(lost=bool(lost_projections(current,receiver.id))):
                self.assertEqual(compatible_redefine_later_datums(current,receiver.id,allow_reorient=True),())
                self.assertEqual(compatible_redefine_later_surfaces(
                    current,receiver.id,visible_ids=(later.id,),allow_reorient=True),())
                self.assertEqual(compatible_redefine_surface_supports(
                    current,receiver.id,visible_ids=(earlier.id,),allow_reorient=True),())
                with self.assertRaises(ValueError):
                    redefine_sketch_plane_from_later_datum(current,receiver.id,target.id,allow_reorient=True)
        graph.edit(moving.id,input_id=original.id)
        self.assertIn(target.id,{row.identifier for row in compatible_redefine_later_datums(
            graph,receiver.id,allow_reorient=True)})

    def test_crossed_groups_and_dependent_datums_never_gain_new_permissions(self):
        graph,(*_,receiver),(_,_,_,_,fixed,crossed,target,later) = design()
        baseline=graph.to_data()
        self.assertEqual(compatible_redefine_origin_supports(graph,receiver.id,allow_reorient=True),())
        self.assertEqual(compatible_redefine_face_supports(graph,receiver.id,allow_reorient=True),())
        blocked={row.identifier for row in compatible_redefine_later_datums(
            graph,receiver.id,allow_reorient=True,protected_ids=(crossed.id,))}
        self.assertNotIn(target.id,blocked)
        self.assertEqual(compatible_redefine_later_surfaces(
            graph,receiver.id,visible_ids=(later.id,),allow_reorient=True,protected_ids=(fixed.id,)),())
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_later_surface(
                graph,receiver.id,later.id,allow_reorient=True,protected_ids=(fixed.id,))
        dependent=offset('Offset anchored after the receiving sketch',fixed,1.)
        variant=graph.inserting(len(graph.features),[dependent])
        self.assertNotIn(dependent.id,{row.identifier for row in compatible_redefine_later_datums(
            variant,receiver.id,allow_reorient=True)})
        with self.assertRaises(ValueError):
            redefine_sketch_plane_from_later_datum(variant,receiver.id,dependent.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),baseline)
