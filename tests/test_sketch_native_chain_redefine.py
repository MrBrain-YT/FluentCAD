"""Actual chamfer/fillet history, including wrong normalized edge rotations."""
import build123d as cad
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_sketch_redefine_plane import model
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference,resolve_reference
from UI.model.sketch_redefine_plane import redefine_sketch_plane,redefine_sketch_plane_from_origin,SketchFrameChange,_same_moved_geometry
from UI.model.sketch_native_chain_redefine import can_review_native_chain,_same_entity,_rebind
from UI.model.snapshot import save_snapshot,load_snapshot


def design(*, fillet=False,body_frame=True):
    base,moved,rotated,tilted,_,sketch,pad,graph=model()
    solid=graph.results[pad.id]
    ref=make_reference(pad.id,solid,'edge',0,graph.body_names[pad.id],body_frame=body_frame)
    ref['track_survivors']=False
    bevel=Feature.create('Native chamfer','chamfer',{'edges':[ref],'distance':.2},pad.id)
    graph=graph.inserting(len(graph.features),[bevel])
    stages=[pad,bevel]
    if fillet:
        shape=graph.results[bevel.id]
        # An original straight vertical edge on the opposite side.
        index=next(i for i,edge in enumerate(shape.edges())
                   if abs(edge.length-2.)<1.e-7 and edge.center().X>3.9 and edge.center().Y>2.9)
        ref=make_reference(bevel.id,shape,'edge',index,graph.body_names[bevel.id],body_frame=body_frame)
        ref['track_survivors']=False
        rounded=Feature.create('Native fillet','fillet',{'edges':[ref],'radius':.15},bevel.id)
        graph=graph.inserting(len(graph.features),[rounded])
        stages.append(rounded)
    return graph,sketch,tuple(stages),(moved,rotated,tilted)


class NativeChainRedefineTest(unittest.TestCase):
    def assert_chain(self,graph,sketch,stages,target,plan):
        result=plan.graph
        transform=SketchFrameChange(graph.results[sketch.id].plane,result.results[sketch.id].plane)
        self.assertEqual(plan.native_chain_ids,tuple(item.id for item in stages))
        self.assertEqual(result.feature_step(sketch.id).input_id,target.id)
        self.assertEqual(graph.body_names,{key:result.body_names[key] for key in graph.body_names})
        self.assertTrue(all(not names for key,names in result.body_names.items() if key not in graph.body_names))
        self.assertFalse(result.blocked)
        for step in stages:
            self.assertTrue(_same_moved_geometry(graph.results[step.id],result.results[step.id],transform,'volume'))
        for predecessor,step in zip(stages,stages[1:]):
            old,new=graph.results[predecessor.id],result.results[predecessor.id]
            names=graph.body_names[predecessor.id]
            a=step.parameters['edges'][0]
            b=result.feature_step(step.id).parameters['edges'][0]
            first=resolve_reference(a,old,predecessor.id,body_names=names)
            second=resolve_reference(b,new,predecessor.id,body_names=names)
            self.assertTrue(_same_entity('edge',old.edges()[first],new.edges()[second],transform))
            self.assertEqual({key:a.get(key) for key in ('body_id','feature_id','track_survivors','body_frame')},
                             {key:b.get(key) for key in ('body_id','feature_id','track_survivors','body_frame')})
            self.assertEqual({k:v for k,v in step.parameters.items() if k!='edges'},
                             {k:v for k,v in result.feature_step(step.id).parameters.items() if k!='edges'})

    def test_parallel_rotation_and_tilt_preserve_exact_original_native_edge(self):
        graph,sketch,stages,targets=design()
        baseline=graph.to_data()
        self.assertTrue(can_review_native_chain(graph,sketch.id))
        self.assertAlmostEqual(graph.latest_solid.volume,23.96)
        for target in targets:
            with self.subTest(target=target.name):
                with self.assertRaises(ValueError):
                    redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
                naive=FeatureGraph.from_data(baseline,previous=graph)
                naive.edit(sketch.id,input_id=target.id)
                transform=SketchFrameChange(graph.results[sketch.id].plane,naive.results[sketch.id].plane)
                if target != targets[0]:
                    self.assertFalse(_same_moved_geometry(graph.latest_solid,naive.latest_solid,transform,'volume'))
                plan=redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True,allow_native_chain=True)
                self.assert_chain(graph,sketch,stages,target,plan)
                self.assertEqual(plan.rebound_native_references,int(target!=targets[0]))
                self.assertEqual(graph.to_data(),baseline)
                with TemporaryDirectory() as folder:
                    path=Path(folder)/'checked.fcad'
                    save_snapshot(path,plan.graph.latest_solid,[],[],feature_graph=plan.graph)
                    reopened=load_snapshot(path,include_feature_graph=True)[-1]
                    self.assertEqual(reopened.to_data(),plan.graph.to_data())
                    self.assertTrue(_same_moved_geometry(graph.latest_solid,reopened.latest_solid,transform,'volume'))

    def test_two_native_operations_rebind_in_order(self):
        graph,sketch,stages,targets=design(fillet=True)
        self.assertLess(graph.latest_solid.volume,23.96)
        for target in targets[1:]:
            with self.subTest(target=target.name):
                plan=redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True,allow_native_chain=True)
                self.assert_chain(graph,sketch,stages,target,plan)
                self.assertGreaterEqual(plan.rebound_native_references,1)

    def test_ordinary_ui_world_normalized_body_reference(self):
        graph,sketch,stages,targets=design(body_frame=False)
        for target in targets:
            plan=redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True,allow_native_chain=True)
            self.assert_chain(graph,sketch,stages,target,plan)

    def test_origin_support_rebuilds_same_chain(self):
        graph,sketch,stages,_=design(body_frame=False)
        plan=redefine_sketch_plane_from_origin(graph,sketch.id,'XZ',allow_reorient=True,allow_native_chain=True)
        self.assertEqual(plan.origin_plane,'XZ')
        support=plan.graph.feature_step(plan.graph.feature_step(sketch.id).input_id)
        self.assert_chain(graph,sketch,stages,support,plan)

    def test_earlier_solid_face_and_surface_remain_independent(self):
        from test_sketch_redefine_face_support import fixture,planar_face
        from test_sketch_redefine_surface_support import section_design
        from UI.model.sketch_redefine_plane import redefine_sketch_plane_from_face,redefine_sketch_plane_from_surface
        for support_kind in ('face','surface'):
            if support_kind=='face':
                graph,source,sketch,pad,later=fixture()
                index=planar_face(graph,source,(1.,0.,0.))
                graph=graph.before(later.id)
            else:
                graph,source,_,sketch,pad,_=section_design(extrusion=True)
            ref=make_reference(pad.id,graph.results[pad.id],'edge',0,graph.body_names[pad.id])
            bevel=Feature.create('Native chamfer','chamfer',{'edges':[ref],'distance':.2},pad.id)
            graph=graph.inserting(len(graph.features),[bevel])
            if support_kind=='face':
                plan=redefine_sketch_plane_from_face(graph,sketch.id,source.id,index,allow_reorient=True,allow_native_chain=True)
            else:
                plan=redefine_sketch_plane_from_surface(graph,sketch.id,source.id,allow_reorient=True,allow_native_chain=True)
                self.assertEqual(plan.surface_extrusion_ids,())
            support=plan.graph.feature_step(plan.graph.feature_step(sketch.id).input_id)
            self.assertEqual(support.input_id,source.id)
            self.assert_chain(graph,sketch,(pad,bevel),support,plan)
            self.assertIs(graph.results[source.id],plan.graph.results[source.id])

    def test_native_face_click_and_vertex_witness_in_new_frame(self):
        graph,sketch,stages,targets=design()
        pad=stages[0]
        names=graph.body_names[pad.id]
        old=graph.results[pad.id]
        index=next(i for i,face in enumerate(old.faces()) if face.normal_at().Z>.9)
        point=old.faces()[index].position_at(.3,.7)
        face=make_reference(pad.id,old,'face',index,names,anchor=point)
        vertex=make_reference(pad.id,old,'vertex',0,names)
        for target in targets[1:]:
            # Prefix ends at the original edit; actual face/vertex references
            # are independently checked in the newly rebuilt native pad.
            candidate=graph.before(stages[1].id)
            candidate.edit(sketch.id,input_id=target.id)
            transform=SketchFrameChange(graph.results[sketch.id].plane,candidate.results[sketch.id].plane)
            new=candidate.results[pad.id]
            for ref in (face,vertex):
                fresh,_=_rebind(ref,graph,candidate,pad.id,transform)
                kind=ref['kind']
                a=resolve_reference(ref,old,pad.id,body_names=names)
                b=resolve_reference(fresh,new,pad.id,body_names=names)
                items=lambda shape:shape.faces() if kind=='face' else shape.vertices()
                self.assertTrue(_same_entity(kind,items(old)[a],items(new)[b],transform))
                if kind=='face':
                    from UI.model.geometry_references import _frame
                    import numpy as np
                    minimum,span=_frame(new.solids()[0])
                    stored=cad.Vector(*(minimum+span*np.asarray(fresh['local']['witnesses'][0]['point'])))
                    self.assertLess((stored-transform.point(point)).length,2.e-7)

    def test_refuses_external_consumer_and_world_placement(self):
        graph,sketch,stages,targets=design()
        for feature in (
            Feature.create('Independent placement','move',{'translation':[1.,0.,0.]},stages[-1].id),
            Feature.create('Branch from original pad','chamfer',{'edges':stages[1].parameters['edges'],'distance':.3},stages[0].id),
        ):
            branched=graph.inserting(len(graph.features),[feature])
            baseline=branched.to_data()
            self.assertFalse(can_review_native_chain(branched,sketch.id))
            with self.assertRaises(ValueError):
                redefine_sketch_plane(branched,sketch.id,targets[0].id,allow_native_chain=True)
            self.assertEqual(branched.to_data(),baseline)
