"""A genuine native topology change retains a lost sketch's authored support."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import math

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,sketch_profile_witness
from UI.model.geometry_references import make_reference,resolve_reference,GeometryReferenceUnavailable
from UI.model.lost_sketch_face_support import (is_reviewable_planar_support_reference,PRESERVED_LOST_FACE_SUPPORT,LOST_FACE_SUPPORT_ARCHIVE)
from UI.model.lost_sketch_support import has_lost_sketch_support
from UI.model.sketch_redefine_plane import compatible_redefine_planes,redefine_sketch_plane
from UI.model.snapshot import save_snapshot,load_snapshot
from test_tracked_generic_trim_sections import frozen


def topology_fixture(*,body_frame=True,with_sketch=True):
    unrelated=frozen('Независимое тело',cad.Solid.make_box(3.,4.,2.,cad.Plane(origin=(30.,0.,0.))))
    source=Feature.create('Исходное тело','primitive',{'type':'box','dimensions':[8.,6.,2.],'position':[0.,0.,0.]})
    graph=FeatureGraph([unrelated,source]);stock=graph.results[source.id]
    idx,=(i for i,f in enumerate(stock.faces()) if f.geom_type==cad.GeomType.PLANE and f.normal_at().Z>.99)
    ref=make_reference(source.id,stock,'face',idx,body_names=graph.body_names[source.id] if body_frame else None,body_frame=body_frame)
    if body_frame:ref['track_survivors']=False
    datum=Feature.create('Исходная грань эскиза','datum_plane',{'face':ref},source.id)
    new=Feature.create('Новая плоскость','datum_plane',{'origin':[0.,0.,4.]})
    if not with_sketch:return graph.inserting(len(graph.features),[datum,new]),unrelated,source,datum,new,None,None
    sketch=Feature.create('Контур на исходной грани','planar_sketch',{'points':{'c':[0.,0.]},
                           'entities':[{'type':'circle','center':'c','radius':2.}]},datum.id)
    graph=graph.inserting(len(graph.features),[datum,new,sketch]);obj=graph.results[sketch.id]
    pad=Feature.create('Зависимое выдавливание','extrude',{'distance':3.,'profile_index':0,'profile_count':1,
                'profile_key':obj.profile_keys[0],'profile_witness':sketch_profile_witness(obj,0)},sketch.id)
    return graph.inserting(len(graph.features),[pad]),unrelated,source,datum,new,sketch,pad


def replace_box_with_sphere(graph,source):
    graph.edit(source.id,parameters={'type':'sphere','dimensions':[5.],'position':[0.,0.,0.]})


class RecoverTopologicallyLostSketchFaceTest(TestCase):
    def test_native_box_to_sphere_face_loss_retains_sketch_and_repairs_same_authored_pad(self):
        for body_frame in (True,False):
            with self.subTest(body_frame=body_frame):
                graph,other,source,datum,new,sketch,pad=topology_fixture(body_frame=body_frame)
                original=graph.to_data();before=graph.results[sketch.id];ref=datum.parameters['face']
                self.assertTrue(is_reviewable_planar_support_reference(ref,source.id))
                self.assertEqual(len(graph.results[source.id].faces()),6)
                names=graph.body_names[pad.id]
                broken=FeatureGraph.from_data(original,previous=graph)
                replace_box_with_sphere(broken,source)
                self.assertEqual(len(broken.results[source.id].faces()),1)
                self.assertEqual(broken.results[source.id].faces()[0].geom_type,cad.GeomType.SPHERE)
                self.assertAlmostEqual(broken.results[source.id].volume,4*math.pi*5**3/3,places=7)
                self.assertEqual(graph.to_data(),original)
                self.assertEqual(broken.feature_step(datum.id).parameters,{**datum.parameters,PRESERVED_LOST_FACE_SUPPORT:True})
                self.assertEqual(broken.feature_step(datum.id).input_id,datum.input_id)
                with self.assertRaises(GeometryReferenceUnavailable):
                    resolve_reference(ref,broken.results[source.id],source.id,body_names=broken.body_names[source.id])
                self.assertIn('original sketch support face',broken.blocked[datum.id])
                self.assertTrue(has_lost_sketch_support(broken,sketch.id));self.assertIn(pad.id,broken.blocked)
                self.assertNotIn(datum.id,broken.results);self.assertNotIn(sketch.id,broken.results)
                self.assertFalse(broken.link_issues);saved=broken.to_data()
                self.assertIn(new.id,[choice.identifier for choice in compatible_redefine_planes(broken,sketch.id)])
                with TemporaryDirectory() as work:
                    path=Path(work,'Topology loss.fcad');save_snapshot(path,broken.latest_solid,[],[],feature_graph=broken)
                    from test_sheet_base_flange import archive_version
                    from test_elliptic_spline_projection_links import rewrite_manifest
                    self.assertEqual(archive_version(path),LOST_FACE_SUPPORT_ARCHIVE)
                    downgraded=Path(work,'Older archive.fcad')
                    rewrite_manifest(path,downgraded,lambda m:m.update(version=905))
                    with self.assertRaisesRegex(ValueError,'archive data'):load_snapshot(downgraded,include_feature_graph=True)
                    restored=load_snapshot(path,include_feature_graph=True)[-1]
                    self.assertTrue(has_lost_sketch_support(restored,sketch.id));self.assertIn(datum.id,restored.blocked)
                    self.assertEqual(restored.feature_step(datum.id).parameters['face'],ref)
                    plan=redefine_sketch_plane(restored,sketch.id,new.id)
                    self.assertTrue(plan.restored_lost_support);self.assertEqual(plan.recovered_ids,(sketch.id,pad.id))
                    final=plan.graph
                    path2=Path(work,'Repaired topology loss.fcad');save_snapshot(path2,final.latest_solid,[],[],feature_graph=final)
                    self.assertEqual(archive_version(path2),LOST_FACE_SUPPORT_ARCHIVE)
                    reopened=load_snapshot(path2,include_feature_graph=True)[-1]
                self.assertEqual(broken.to_data(),saved)
                self.assertIn(datum.id,reopened.blocked);self.assertNotIn(sketch.id,reopened.blocked)
                self.assertEqual(reopened.feature_step(datum.id).parameters,{**datum.parameters,PRESERVED_LOST_FACE_SUPPORT:True})
                self.assertEqual(reopened.feature_step(sketch.id).input_id,new.id)
                self.assertEqual(reopened.feature_step(sketch.id).parameters,graph.feature_step(sketch.id).parameters)
                self.assertEqual(reopened.results[sketch.id].profile_keys,before.profile_keys)
                self.assertEqual(reopened.body_names[pad.id],names)
                self.assertAlmostEqual(reopened.results[pad.id].volume,12*math.pi,places=7)
                self.assertAlmostEqual(reopened.results[pad.id].center().Z,5.5,places=7)
                self.assertAlmostEqual(reopened.results[source.id].volume,broken.results[source.id].volume,places=7)
                self.assertEqual(reopened.results[other.id].center(),broken.results[other.id].center())
                self.assertFalse(reopened.link_issues)
                reopened.edit(source.id,parameters={'type':'sphere','dimensions':[6.],'position':[0.,0.,0.]})
                self.assertIn(datum.id,reopened.blocked);self.assertIn(pad.id,reopened.results)
                self.assertAlmostEqual(reopened.results[pad.id].volume,12*math.pi,places=7)

    def test_changed_malformed_or_wrong_original_face_recipe_remains_a_failed_edit(self):
        graph,_,source,datum,_,sketch,_=topology_fixture();baseline=graph.to_data()
        for change in ('wrong_body','bad_normal','wrong_source','bad_topology','valid_but_wrong_face'):
            with self.subTest(change=change):
                bad=deepcopy(datum.parameters['face'])
                if change=='wrong_body':bad['body_id']='body:missing'
                elif change=='bad_normal':bad['local']['normal']=[0.,0.,0.]
                elif change=='wrong_source':bad['local']['feature_id']='not-the-original-source'
                elif change=='bad_topology':bad['local']['topology']={'solids':True,'faces':6,'edges':12}
                else:bad['local']['center']=[2.,2.,2.]
                if change in ('bad_normal','wrong_source','bad_topology'):
                    self.assertFalse(is_reviewable_planar_support_reference(bad,source.id))
                if change=='bad_topology':
                    # Even when topology mismatch is found before any normal
                    # matching, malformed saved data cannot become recovery.
                    broken=deepcopy(baseline)
                    for row in broken['features']:
                        if row['id']==datum.id:row['parameters']['face']=bad
                        if row['id']==source.id:row['parameters']={'type':'sphere','dimensions':[5.]}
                    with self.assertRaises(ValueError):FeatureGraph.from_data(broken)
                else:
                    with self.assertRaises(ValueError):graph.edit(datum.id,parameters={'face':bad})
                self.assertEqual(graph.to_data(),baseline)
                self.assertIn(sketch.id,graph.results)

    def test_face_reference_without_a_native_sketch_consumer_does_not_change_error_contract(self):
        graph,_,source,datum,new,_,_=topology_fixture(with_sketch=False);baseline=graph.to_data()
        with self.assertRaises(ValueError):replace_box_with_sphere(graph,source)
        self.assertEqual(graph.to_data(),baseline);self.assertIn(datum.id,graph.results)

    def test_marker_cannot_be_forged_to_mask_a_malformed_face_reference(self):
        graph,_,source,datum,_,_,_=topology_fixture();baseline=graph.to_data()
        for malformed in (False,[],1,True):
            with self.assertRaises(ValueError):graph.edit(datum.id,parameters={**datum.parameters,PRESERVED_LOST_FACE_SUPPORT:malformed})
            self.assertEqual(graph.to_data(),baseline)
        bad=deepcopy(datum.parameters['face']);bad['local']['normal']=[0.,0.,0.]
        with self.assertRaises(ValueError):graph.edit(datum.id,parameters={'face':bad,PRESERVED_LOST_FACE_SUPPORT:True})
        self.assertEqual(graph.to_data(),baseline)
