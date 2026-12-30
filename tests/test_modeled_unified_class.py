"""Historical class edits change actual BREP pitch width on the same stock."""
from copy import deepcopy
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.modeled_unified_class import (
    MODELED_UNIFIED_CLASS,NBS_PITCH_MIDPOINT,MODELED_UNIFIED_CLASS_ARCHIVE,_ROOT_MAX,
    modeled_class_available,modeled_class_profile,axial_material_intervals,verify_modeled_class,
)
from UI.model.solid_details import thread_face,thread_span
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.unified_external_classes import unified_external_class
from UI.model.unified_internal_classes import unified_internal_class
from test_elliptic_spline_projection_links import rewrite_manifest
from test_sheet_base_flange import archive_version
from test_tracked_generic_trim_sections import frozen
from test_unified_external_thread_class import stock,thread_feature


def design(*,internal=False):
    if internal:
        body=cad.Solid.make_box(12.,12.,12.,cad.Plane(origin=(-6.,-6.,0.))).cut(cad.Solid.make_cylinder(2.55,12.))
        cylinder=frozen('Заготовка отверстия',body)
        graph=FeatureGraph([cylinder])
        index=next(i for i,f in enumerate(graph.latest_solid.faces()) if f.geom_type==cad.GeomType.CYLINDER)
    else:
        graph,cylinder,index=stock(6.25)
    ref=make_reference(cylinder.id,graph.latest_solid,'face',index,graph.body_names[cylinder.id],body_frame=True)
    tag='2B' if internal else '2A'
    params={'faces':[{'kind':'face','reference':ref}],'designation':'1/4-20 UNC','thread_standard':'unified_inch',
            'tolerance':tag,MODELED_UNIFIED_CLASS:NBS_PITCH_MIDPOINT,'offset':1.,'length':7.62,'modeled':True}
    feature=Feature.create('Историческая резьба','thread',params,cylinder.id)
    return graph,cylinder,index,feature


def native_common_width(shape,frame,radius,angle,lo=.6,hi=7.):
    """Independent BRep Common oracle, different from production line classifier."""
    point=frame.origin+frame.x_dir*(radius*math.cos(angle))+frame.y_dir*(radius*math.sin(angle))+frame.z_dir*lo
    edge=cad.Edge.make_line(point,point+frame.z_dir*(hi-lo))
    algo=BRepAlgoAPI_Common(shape.wrapped,edge.wrapped);algo.Build()
    if not algo.IsDone():raise AssertionError('Native curve/solid Common failed')
    result=cad.Compound(algo.Shape())
    full=[]
    for e in result.edges():
        a,b=sorted((vertex.center()-frame.origin).dot(frame.z_dir) for vertex in e.vertices())
        if a>lo+1.e-5 and b<hi-1.e-5:full.append(e.length)
    return tuple(full)


class ModeledUnifiedClassTest(TestCase):
    def test_all_directly_reviewed_historical_sizes_have_constrained_midpoint_profiles(self):
        for designation in _ROOT_MAX:
            for internal in (False,True):
                for tag in ('1B','2B','3B') if internal else ('1A','2A','3A'):
                    with self.subTest(designation=designation,tag=tag):
                        limits=unified_internal_class(designation,tag) if internal else unified_external_class(designation,tag)
                        lo,hi=(limits.minor_minimum,limits.minor_maximum) if internal else (limits.major_minimum,limits.major_maximum)
                        spec=modeled_class_profile(designation,tag,internal,(lo+hi)/2)
                        self.assertEqual(spec.target_pitch,(limits.pitch_minimum+limits.pitch_maximum)/2)
                        self.assertLess(spec.root_minimum,spec.target_root)
                        self.assertLess(spec.target_root,spec.root_maximum)
                        self.assertGreater(spec.root_half,0)
                        self.assertLess(spec.crest_half,spec.pitch/2)
        self.assertFalse(modeled_class_available('1/2-13 UNC','2A',False))
        self.assertFalse(modeled_class_available('#10-24 UNC','2A',False))

    def test_external_same_node_class_edit_native_shared_radius_width_and_archive(self):
        graph,cylinder,index,feature=design()
        result=graph.inserting(1,[feature]);old=result.latest_solid
        first=modeled_class_profile('1/4-20 UNC','2A',False,6.25)
        second=modeled_class_profile('1/4-20 UNC','3A',False,6.25)
        self.assertAlmostEqual(first.target_pitch,.21455*25.4,places=7)
        self.assertAlmostEqual(second.target_pitch,.2161*25.4,places=7)
        common=(first.target_pitch+second.target_pitch)/4
        axis,start,*_=thread_span(graph.latest_solid.faces()[index],None,None,1.,7.62,designation=first.designation,standard='unified_inch',tolerance='2A',cosmetic=True)
        frame=cad.Plane(start,z_dir=axis.direction)
        a=native_common_width(old,frame,common,.77)
        self.assertGreaterEqual(len(a),3)
        expected_a=first.pitch/2-(second.target_pitch-first.target_pitch)/(2*math.sqrt(3))
        self.assertTrue(all(abs(w-expected_a)<1.5e-4 for w in a),a)
        baseline=result.to_data()
        result.edit(feature.id,parameters={**feature.parameters,'tolerance':'3A'})
        new=result.latest_solid
        self.assertEqual(result.features[-1].id,feature.id)
        self.assertEqual(result.body_names[feature.id],graph.body_names[cylinder.id])
        self.assertTrue(new.is_valid)
        self.assertGreater(new.volume,old.volume+1.)
        b=native_common_width(new,frame,common,.77)
        expected_b=second.pitch/2+(second.target_pitch-first.target_pitch)/(2*math.sqrt(3))
        self.assertTrue(all(abs(w-expected_b)<1.5e-4 for w in b),b)
        self.assertAlmostEqual(sum(b)/len(b)-sum(a)/len(a),.02273,places=4)
        with TemporaryDirectory() as work:
            path,invalid=Path(work,'history.fcad'),Path(work,'old.fcad')
            save_snapshot(path,new,[],[],feature_graph=result)
            self.assertEqual(archive_version(path),MODELED_UNIFIED_CLASS_ARCHIVE)
            rewrite_manifest(path,invalid,lambda m:m.update(version=907))
            with self.assertRaisesRegex(ValueError,'historical modeled class archive'):
                load_snapshot(invalid,include_feature_graph=True)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),result.to_data())
        self.assertAlmostEqual(reopened.latest_solid.volume,new.volume,places=5)
        # Exact pre-edit recipe is still distinct; no class is silently
        # converted to historical modeled geometry when old archives reopen.
        self.assertEqual(baseline['features'][-1]['parameters']['tolerance'],'2A')

    def test_internal_left_hand_and_reverse_start_actual_axial_geometry(self):
        graph,cylinder,index,feature=design(internal=True)
        feature=Feature.create(feature.name,'thread',{**feature.parameters,'left':True,'thread_reverse_start':True},cylinder.id)
        result=graph.inserting(1,[feature])
        body=result.latest_solid
        self.assertTrue(body.is_valid)
        self.assertLess(body.volume,graph.latest_solid.volume)
        face=graph.latest_solid.faces()[index]
        axis,start,*_=thread_span(face,None,None,1.,7.62,designation='1/4-20 UNC',standard='unified_inch',
                                  tolerance='2B',reverse=True,cosmetic=True)
        spec=modeled_class_profile('1/4-20 UNC','2B',True,5.1)
        frame=cad.Plane(start,z_dir=axis.direction)
        intervals=axial_material_intervals(body,frame,spec.target_pitch/2,.83,.4*spec.pitch,7.62-.4*spec.pitch)
        complete=[b-a for a,b in intervals if a>.4*spec.pitch+1.e-5 and b<7.62-.4*spec.pitch-1.e-5]
        self.assertGreaterEqual(len(complete),2)
        self.assertTrue(all(abs(w-spec.pitch/2)<1.5e-4 for w in complete))
        # A valid BREP with wrong handedness must fail the independent class proof.
        with self.assertRaisesRegex(ValueError,'native axial'):
            verify_modeled_class(body,spec,frame,7.62,False)

    def test_legacy_cosmetic_control_and_bad_marker_stock_and_length_refused(self):
        graph,cylinder,index,feature=design()
        old=graph.latest_solid
        cosmetic=thread_feature(graph,cylinder,index,tolerance='2A',modeled=False)
        model=graph.inserting(1,[cosmetic])
        model.edit(cosmetic.id,parameters={**cosmetic.parameters,'tolerance':'3A'})
        self.assertTrue(model.latest_solid.solids()[0].is_same(old.solids()[0]))
        for changes in (
            {MODELED_UNIFIED_CLASS:True},{'modeled':False},{'length':2.},
            {'thread_face_set':True},{'tolerance':'2B'},{'designation':'1/2-13 UNC'},
            {'designation':['1/4-20 UNC']},
        ):
            cast=Feature.create('Invalid','thread',{**feature.parameters,**changes},cylinder.id)
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                graph.inserting(1,[cast])
        with self.assertRaises(ValueError):
            modeled_class_profile('1/4-20 UNC','2A',False,6.35)
        with self.assertRaisesRegex(ValueError,'cosmetic threads on shafts'):
            thread_face(old,old.faces()[index],None,None,1.,7.62,
                        designation='1/4-20 UNC',standard='unified_inch',tolerance='2A')
