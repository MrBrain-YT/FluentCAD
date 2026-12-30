"""Rebind a receiving sketch while keeping its certified nearest curve and Pipe fixed."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.bezier_pipe_certificate import certified_bezier_pipe_radius
from UI.model.feature_graph import Feature,sketch_profile_witness
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import NATIVE_BEZIER_PIPE_PATH,pipe_input_edges
from UI.model.sketch_redefine_plane import (
    compatible_redefine_planes,compatible_redefine_surface_supports,redefine_sketch_plane,redefine_sketch_plane_from_surface,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_planar_spline_boundary_pipe import with_link


def design():
    graph,source,receiver,seed,target,source_params,name,edge=with_link()
    level=Feature.create('Новая независимая плоскость','datum_plane',
                         {'origin':[14.,-5.,10.],'normal':[0.,.6,.8],'x_dir':[1.,0.,0.]})
    outline=Feature.create('Контур для поверхности','planar_sketch',
                           {'points':{'a':[-4.,-4.],'b':[4.,-4.],'c':[4.,4.],'d':[-4.,4.]},
                            'entities':[{'type':'line','points':list('abcda')}]},level.id)
    position=next(i for i,step in enumerate(graph.features) if step.id==receiver.id)
    graph=graph.inserting(position,(level,outline))
    patch=Feature.create('Независимая плоская поверхность','patch_surface',
                         {'profile_key':graph.results[outline.id].profile_keys[0]},outline.id)
    graph=graph.inserting(position+2,(patch,))
    params=deepcopy(graph.feature_step(receiver.id).parameters)
    params.update(points={'p':[1.5,2.3]},entities=[{'type':'circle','center':'p','radius':.45}])
    graph.edit(receiver.id,parameters=params)
    sketch=graph.results[receiver.id]
    pad=Feature.create('Местное выдавливание','extrude',
                       {'distance':1.4,'profile_index':0,'profile_count':1,'profile_key':sketch.profile_keys[0],
                        'profile_witness':sketch_profile_witness(sketch,0)},receiver.id)
    diameter=min(.08,certified_bezier_pipe_radius(edge)*.5)
    pipe=Feature.create('Неподвижная трубка','pipe',
                        {NATIVE_BEZIER_PIPE_PATH:True,'path':[[receiver.id,'derived:'+name]],'size':diameter},receiver.id)
    graph=graph.inserting(len(graph.features),(pad,pipe))
    return graph,source,receiver,seed,target,source_params,name,level,patch,pad,pipe


class RedefinePlanarSplineBoundaryPipeTest(TestCase):
    def assert_fixed(self,before,after,receiver,name,pipe):
        self.assertFalse(lost_projections(after,receiver.id))
        self.assertEqual(after.feature_step(receiver.id).parameters['links'],before.feature_step(receiver.id).parameters['links'])
        self.assertEqual(after.feature_step(pipe.id),before.feature_step(pipe.id))
        self.assertEqual(after.body_names[pipe.id],before.body_names[pipe.id])
        self.assertIn(name,after.results[receiver.id].live_planar_spline_boundaries)
        old,=pipe_input_edges(pipe.parameters,before.results,before.body_names)
        new,=pipe_input_edges(pipe.parameters,after.results,after.body_names)
        self.assertEqual(new.geom_type,cad.GeomType.BEZIER)
        for t in (0.,.19,.67,1.):
            self.assertLess((new.position_at(t)-old.position_at(t)).length,2.e-7)
        self.assertAlmostEqual(after.results[pipe.id].volume,before.results[pipe.id].volume,places=8)
        self.assertLess((after.results[pipe.id].center()-before.results[pipe.id].center()).length,2.e-7)

    def test_exact_world_nearest_curve_and_pipe_stay_while_local_pad_moves(self):
        graph,source,receiver,seed,target,_,name,level,patch,pad,pipe=design()
        baseline=graph.to_data()
        self.assertIn(level.id,[choice.identifier for choice in compatible_redefine_planes(
            graph,receiver.id,allow_reorient=True)])
        self.assertIn(patch.id,[choice.source_id for choice in compatible_redefine_surface_supports(
            graph,receiver.id,visible_ids=(patch.id,),allow_reorient=True)])
        for label,plan in (('плоскость',redefine_sketch_plane(graph,receiver.id,level.id,allow_reorient=True)),
                           ('поверхность',redefine_sketch_plane_from_surface(graph,receiver.id,patch.id,allow_reorient=True))):
            with self.subTest(support=label):
                self.assertEqual(plan.fixed_live_curves,(name,))
                self.assertEqual(plan.fixed_pipes,(pipe.name,))
                result=plan.graph
                self.assert_fixed(graph,result,receiver,name,pipe)
                self.assertGreater((result.results[pad.id].center()-graph.results[pad.id].center()).length,10.)
                self.assertAlmostEqual(result.results[pad.id].volume,graph.results[pad.id].volume,places=7)
                for feature in (source,seed,target):
                    self.assertEqual(result.feature_step(feature.id),graph.feature_step(feature.id))
                with TemporaryDirectory() as work:
                    snapshot=Path(work)/'Перенос ближайшей сплайновой кривой.fcad'
                    save_snapshot(snapshot,result.latest_solid,[],[],feature_graph=result)
                    opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
                self.assert_fixed(graph,opened,receiver,name,pipe)
        self.assertEqual(graph.to_data(),baseline)

    def test_lost_boundary_does_not_authorize_redefine_from_last_good_curve(self):
        graph,source,receiver,_,_,params,name,level,patch,_,pipe=design()
        graph.edit(source.id,parameters={**params,'points':{'a':[-1.,1.4],'b':[1.,1.4]}})
        self.assertTrue(lost_projections(graph,receiver.id))
        self.assertIn(name,graph.results[receiver.id].unresolved_planar_spline_boundaries)
        self.assertIn(pipe.id,graph.blocked)
        baseline=graph.to_data()
        with self.assertRaises(ValueError):
            redefine_sketch_plane(graph,receiver.id,level.id,allow_reorient=True)
        self.assertEqual(compatible_redefine_surface_supports(graph,receiver.id,visible_ids=(patch.id,),allow_reorient=True),())
        self.assertEqual(graph.to_data(),baseline)
        graph.edit(source.id,parameters=params)
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assert_fixed(graph,redefine_sketch_plane(graph,receiver.id,level.id,allow_reorient=True).graph,
                          receiver,name,pipe)

    def test_independent_rigid_target_pose_is_replayed_before_receiving_plane_change(self):
        graph,_,receiver,_,target,_,name,level,_,_,pipe=design()
        graph.edit(target.id,parameters={'translation':[0.,0.,.4],'rotation':[0.,0.,5.]})
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertTrue(graph.results[pipe.id].is_valid)
        baseline=graph.to_data()
        plan=redefine_sketch_plane(graph,receiver.id,level.id,allow_reorient=True)
        self.assert_fixed(graph,plan.graph,receiver,name,pipe)
        self.assertEqual(graph.to_data(),baseline)
