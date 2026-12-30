"""Redefine repairs an unavailable sketch datum without inventing its old pose."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import math

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,sketch_profile_witness
from UI.model.geometry_references import make_reference
from UI.model.lost_sketch_support import has_lost_sketch_support
from UI.model.sketch_redefine_plane import (collect_redefine_support_choices,compatible_redefine_planes,
    redefine_sketch_plane,redefine_sketch_plane_from_origin,redefine_sketch_plane_from_face)
from UI.model.snapshot import save_snapshot,load_snapshot
from test_tracked_generic_trim_sections import frozen


def fixture(*,upstream=False):
    unrelated=frozen('Независимое тело',cad.Solid.make_box(4.,4.,2.,cad.Plane(origin=(30.,0.,0.))))
    steps=[unrelated]
    if upstream:
        donor=frozen('Исходная опора',cad.Solid.make_box(8.,6.,.4,cad.Plane(origin=(-4.,-3.,0.))))
        graph=FeatureGraph([unrelated,donor]);shape=graph.results[donor.id]
        idx,=(i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-.4)<1.e-7)
        ref=make_reference(donor.id,shape,'face',idx,body_names=graph.body_names[donor.id],body_frame=True)
        old=Feature.create('Исходная плоскость грани','datum_plane',{'face':ref},donor.id)
        steps.append(donor);suppress=donor
    else:
        old=Feature.create('Исходная плоскость','datum_plane',{'origin':[0.,0.,0.]});suppress=old
    new=Feature.create('Новая плоскость','datum_plane',{'origin':[0.,0.,4.]})
    sketch=Feature.create('Эскиз на потерянной опоре','planar_sketch',{'points':{'c':[0.,0.]},
                           'entities':[{'type':'circle','center':'c','radius':2.}]},old.id)
    graph=FeatureGraph([*steps,old,new,sketch]);obj=graph.results[sketch.id]
    pad=Feature.create('Зависимое выдавливание','extrude',{'distance':3.,'profile_index':0,'profile_count':1,
                'profile_key':obj.profile_keys[0],'profile_witness':sketch_profile_witness(obj,0)},sketch.id)
    later=Feature.create('Поздняя плоскость','datum_plane',{'origin':[0.,0.,10.]})
    graph=graph.inserting(len(graph.features),[pad,later])
    broken=graph.with_suppression([suppress.id],True)
    return graph,broken,unrelated,old,new,sketch,pad,later,suppress


class RecoverLostSketchSupportTest(TestCase):
    def assert_recovery(self,graph,broken,unrelated,old,new,sketch,pad,later,suppress,plan):
        self.assertTrue(plan.restored_lost_support);self.assertEqual(plan.recovered_ids,(sketch.id,pad.id))
        self.assertNotIn(sketch.id,broken.results);self.assertNotIn(pad.id,broken.results)
        final=plan.graph
        self.assertIn(old.id,final.blocked);self.assertIn(suppress.id,final.blocked)
        self.assertNotIn(sketch.id,final.blocked);self.assertNotIn(pad.id,final.blocked)
        self.assertEqual(graph.feature_step(sketch.id).parameters,final.feature_step(sketch.id).parameters)
        self.assertEqual(graph.feature_step(pad.id),final.feature_step(pad.id))
        self.assertEqual(graph.body_names[pad.id],final.body_names[pad.id])
        self.assertEqual(graph.results[sketch.id].profile_keys,final.results[sketch.id].profile_keys)
        self.assertAlmostEqual(final.results[pad.id].volume,12*math.pi,places=7)
        self.assertTrue(final.results[pad.id].is_valid)
        self.assertEqual(final.results[unrelated.id].volume,broken.results[unrelated.id].volume)
        self.assertEqual(final.results[unrelated.id].center(),broken.results[unrelated.id].center())
        self.assertEqual(final.results[later.id].origin,broken.results[later.id].origin)
        self.assertFalse(final.link_issues)

    def test_suppressed_datum_recovery_rebuilds_same_authored_pad_and_later_unrelated_plane(self):
        graph,broken,unrelated,old,new,sketch,pad,later,suppress=fixture();before=broken.to_data()
        self.assertTrue(has_lost_sketch_support(broken,sketch.id))
        choices=compatible_redefine_planes(broken,sketch.id)
        self.assertEqual(tuple(choice.identifier for choice in choices),(new.id,))
        options=collect_redefine_support_choices(broken,sketch.id)
        self.assertEqual(options.datums,choices);self.assertFalse(options.later_datums)
        self.assertTrue(options.origins);self.assertTrue(options.faces)
        plan=redefine_sketch_plane(broken,sketch.id,new.id)
        self.assert_recovery(graph,broken,unrelated,old,new,sketch,pad,later,suppress,plan)
        self.assertEqual(plan.graph.feature_step(sketch.id).input_id,new.id)
        self.assertAlmostEqual(plan.graph.results[pad.id].center().Z,5.5,places=7)
        self.assertEqual(broken.to_data(),before)
        for bad in (old.id,later.id,pad.id):
            with self.assertRaises(ValueError):redefine_sketch_plane(broken,sketch.id,bad)
        with TemporaryDirectory() as work:
            path=Path(work,'Lost plane.fcad');save_snapshot(path,broken.latest_solid,[],[],feature_graph=broken)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertTrue(has_lost_sketch_support(restored,sketch.id))
            repaired=redefine_sketch_plane(restored,sketch.id,new.id)
            path2=Path(work,'Recovered plane.fcad');save_snapshot(path2,repaired.graph.latest_solid,[],[],feature_graph=repaired.graph)
            reopened=load_snapshot(path2,include_feature_graph=True)[-1]
        self.assertAlmostEqual(reopened.results[pad.id].volume,12*math.pi,places=7)
        self.assertIn(old.id,reopened.blocked);self.assertNotIn(sketch.id,reopened.blocked)

    def test_actual_face_support_lost_when_its_body_is_suppressed_then_recovers_on_a_real_earlier_face(self):
        graph,broken,unrelated,old,new,sketch,pad,later,suppress=fixture(upstream=True);before=broken.to_data()
        self.assertTrue(has_lost_sketch_support(broken,sketch.id));self.assertIn(old.id,broken.blocked)
        source=broken.results[unrelated.id]
        top,=(i for i,f in enumerate(source.faces()) if f.geom_type==cad.GeomType.PLANE and abs(f.center().Z-2.)<1.e-7)
        choices=collect_redefine_support_choices(broken,sketch.id)
        self.assertIn((unrelated.id,top),[(x.source_id,x.index) for x in choices.faces])
        plan=redefine_sketch_plane_from_face(broken,sketch.id,unrelated.id,top)
        self.assert_recovery(graph,broken,unrelated,old,new,sketch,pad,later,suppress,plan)
        self.assertEqual(plan.support_face.source_id,unrelated.id);self.assertEqual(plan.support_face.index,top)
        anchor=plan.graph.feature_step(plan.graph.feature_step(sketch.id).input_id)
        self.assertEqual(anchor.input_id,unrelated.id);self.assertTrue(anchor.parameters['face']['body_frame'])
        self.assertAlmostEqual(plan.graph.results[pad.id].center().Z,3.5,places=7)
        self.assertEqual(broken.to_data(),before)

    def test_origin_choice_creates_earlier_canonical_support_without_reconstructing_old_pose(self):
        graph,broken,unrelated,old,new,sketch,pad,later,suppress=fixture();before=broken.to_data()
        plan=redefine_sketch_plane_from_origin(broken,sketch.id,'YZ')
        self.assert_recovery(graph,broken,unrelated,old,new,sketch,pad,later,suppress,plan)
        self.assertEqual(plan.origin_plane,'YZ')
        anchor=plan.graph.feature_step(plan.graph.feature_step(sketch.id).input_id)
        self.assertTrue(plan.graph.feature_precedes(anchor.id,sketch.id));self.assertNotEqual(anchor.id,old.id)
        self.assertAlmostEqual(abs(plan.graph.results[pad.id].center().X),1.5,places=7)
        self.assertEqual(broken.to_data(),before)

    def test_suppressed_sketch_is_not_a_lost_support_and_bad_choice_never_mutates_graph(self):
        _,broken,_,old,new,sketch,pad,later,_=fixture();suppressed=broken.with_suppression([sketch.id],True)
        self.assertFalse(has_lost_sketch_support(suppressed,sketch.id));before=suppressed.to_data()
        with self.assertRaises(ValueError):redefine_sketch_plane(suppressed,sketch.id,new.id)
        self.assertEqual(suppressed.to_data(),before)

    def test_explicitly_suppressed_downstream_pad_stays_suppressed(self):
        _,broken,unrelated,old,new,sketch,pad,later,_=fixture()
        intentionally_dormant=broken.with_suppression([pad.id],True);before=intentionally_dormant.to_data()
        plan=redefine_sketch_plane(intentionally_dormant,sketch.id,new.id)
        self.assertEqual(plan.recovered_ids,(sketch.id,))
        self.assertIn(sketch.id,plan.graph.results);self.assertNotIn(pad.id,plan.graph.results)
        self.assertTrue(plan.graph.feature_step(pad.id).suppressed)
        self.assertEqual(plan.graph.blocked[pad.id],'Suppressed')
        self.assertEqual(plan.graph.latest_solid_id,unrelated.id)
        self.assertEqual(intentionally_dormant.to_data(),before)
