"""Non-iso rational paths are certified over their complete native domain."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.Geom import Geom_ConicalSurface, Geom_CylindricalSurface, Geom_SphericalSurface, Geom_ToroidalSurface
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt

from UI.main.sweep_dialog import SweepDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_projection_support import surface_support_reference
from UI.model.sketch_sweep import build_sketch_sweep, sweep_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.sweep_guide_certificate import CERTIFIED_GUIDE_SURFACE
from UI.model.sweep_interior_guide import INTERIOR_GUIDE, certify_interior_guide
from UI.model.sweep_round_guide_path import ROUND_GUIDE_PATH, ROUND_GUIDE_PATH_ARCHIVE, certify_round_guide_path
from test_analytic_isocurve_trim import trimmed
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_zz_sweep_native_guides as viewport


def cylinder(u=(0.,math.tau), v=(0.,10.), holes=()):
    return trimmed(Geom_CylindricalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0,0,1),gp_Dir(1,0,0)),5.),u,v,holes)


def oblique_cylinder_arc(height=5., slope=.4, start=15., stop=130., radius=5.):
    plane=cad.Plane((0,0,height),x_dir=(1,0,slope),z_dir=(-slope,0,1))
    return cad.Edge.make_ellipse(radius*math.hypot(1.,slope),radius,plane,start_angle=start,end_angle=stop)


def oblique_cone_arc(radius=5., slope=.3, height=3., tilt=.4):
    a=1.-(slope*tilt)**2
    b=radius+slope*height
    x=b*slope*tilt/a
    plane=cad.Plane((x,0,height+tilt*x), x_dir=(1,0,tilt), z_dir=(-tilt,0,1))
    return cad.Edge.make_ellipse(b*math.hypot(1.,tilt)/a,b/math.sqrt(a),plane,start_angle=25,end_angle=147)


class RoundGuideGeometryTest(unittest.TestCase):
    def test_native_oblique_path_preserves_hole_and_real_fraction(self):
        support=cylinder()
        arc=oblique_cylinder_arc()
        before=(_brep(support),_brep(arc))
        with self.assertRaisesRegex(ValueError,'isocurve'):
            certify_interior_guide([arc],support)
        certify_round_guide_path([arc],support)
        start=cad.Plane(arc.position_at(0.),z_dir=arc.tangent_at(0.))
        section=cad.Face(cad.Wire.make_circle(.34,start),[cad.Wire.make_circle(.12,start)])
        result=build_sketch_sweep(section,[],{},model_path=[arc],support=support,
                                  certified_surface=True,round_guide_path=True,fraction=.64)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()),1)
        self.assertAlmostEqual(result.volume,.64*arc.length*math.pi*(.34**2-.12**2),delta=1.e-5)
        self.assertFalse(result.is_inside(arc.position_at(.30)))
        self.assertEqual((_brep(support),_brep(arc)),before)

    def test_major_angular_union_and_axial_reentry_rejected_despite_good_endpoints(self):
        face=cylinder((0.,1.5*math.pi))
        # One major-wedge branch alone is insufficient during this motion.
        certify_round_guide_path([oblique_cylinder_arc(start=10.,stop=250.)],face)
        long_arc=oblique_cylinder_arc(start=250.,stop=375.)
        for t in (0.,1.):
            self.assertLess(face.distance_to(cad.Vertex(*long_arc.position_at(t))),1.e-7)
        with self.assertRaisesRegex(ValueError,'angular trim'):
            certify_round_guide_path([long_arc],face)
        # Both endpoints lie below the top, but the center crosses it.
        low=cylinder(v=(0.,6.))
        hump=oblique_cylinder_arc(start=300.,stop=420.)
        for t in (0.,1.):
            self.assertLess(low.distance_to(cad.Vertex(*hump.position_at(t))),1.e-7)
        with self.assertRaisesRegex(ValueError,'axial'):
            certify_round_guide_path([hump],low)

    def test_holes_detached_near_match_and_rotated_conic_chart(self):
        with self.assertRaisesRegex(ValueError,'without holes'):
            certify_round_guide_path([oblique_cylinder_arc()],cylinder(holes=((.8,5.,.35),)))
        with self.assertRaisesRegex(ValueError,'exact round guide surface'):
            certify_round_guide_path([oblique_cylinder_arc(radius=5.00001)],cylinder())
        slope=.3
        surface=Geom_ConicalSurface(gp_Ax3(gp_Pnt(),gp_Dir(0,0,1),gp_Dir(1,0,0)),math.atan(slope),5.)
        face=trimmed(surface,(.1,3.),(0.,8.),())
        edge=oblique_cone_arc()
        pose=cad.Pos(24.,-31.,45.)*cad.Rot(23.,-19.,42.)
        for support in (face.moved(pose),-face.moved(pose)):
            certify_round_guide_path([edge.moved(pose).reversed()],support)
        with self.assertRaisesRegex(ValueError,'exact round guide surface'):
            certify_round_guide_path([edge.translate((0,0,.001))],face)


def round_frame():
    return gp_Ax3(gp_Pnt(),gp_Dir(0,0,1),gp_Dir(1,0,0))


def sphere_path(radius=6.,start=15.,end=130.):
    return cad.Edge.make_circle(radius,cad.Plane((0,0,0),x_dir=(1,0,.7),z_dir=(-.7,0,1)),
                                start_angle=start,end_angle=end)


def villarceau(start=15.,end=130.,major=8.,minor=2.):
    ray = cad.Vector(math.sqrt(major**2-minor**2)/major,0.,minor/major)
    normal = ray.cross(cad.Vector(0,1,0))
    plane = cad.Plane((0,minor,0),x_dir=ray,z_dir=normal)
    return cad.Edge.make_circle(major,plane,start_angle=start,end_angle=end)


class SphericalToroidalGuideTest(unittest.TestCase):
    def assert_pipe(self, path, support, fraction=.69):
        original = _brep(path), _brep(support)
        plane=cad.Plane(path.position_at(0.), z_dir=path.tangent_at(0.))
        section=cad.Face(cad.Wire.make_circle(.2,plane),[cad.Wire.make_circle(.08,plane)])
        swept=build_sketch_sweep(section,[],{},model_path=[path],support=support,
                                  certified_surface=True,round_guide_path=True,fraction=fraction)
        self.assertTrue(swept.is_valid)
        self.assertEqual(len(swept.solids()),1)
        self.assertAlmostEqual(swept.volume,section.area*path.length*fraction,delta=9.e-6)
        self.assertFalse(swept.is_inside(path.position_at(.25)))
        self.assertEqual((_brep(path),_brep(support)),original)

    def test_spherical_great_circle_on_full_longitude_band_and_true_axial_exit(self):
        surface=Geom_SphericalSurface(round_frame(),6.)
        support=trimmed(surface,(0.,math.tau),(-.8,.8),())
        pose=cad.Pos(4.,-7.,11.)*cad.Rot(18.,-30.,57.)
        edge=sphere_path().moved(pose)
        certify_round_guide_path([edge],support.moved(pose))
        self.assert_pipe(edge,support.moved(pose))
        limited=trimmed(surface,(0.,math.tau),(-.45,.45),())
        crossing=sphere_path(start=310.,end=410.)
        for t in (0.,1.):
            self.assertLess(limited.distance_to(cad.Vertex(*crossing.position_at(t))),1.e-7)
        with self.assertRaisesRegex(ValueError,'axial or angular'):
            certify_round_guide_path([crossing],limited)
        pole=trimmed(surface,(0.,math.tau),(-math.pi*.5,.8),())
        with self.assertRaisesRegex(ValueError,'away from singularities'):
            certify_round_guide_path([sphere_path()],pole)
        with self.assertRaisesRegex(ValueError,'exact round guide surface'):
            certify_round_guide_path([sphere_path(radius=6.0001)],support)

    def test_villarceau_circle_retains_bore_and_both_periodic_trims_are_independent(self):
        surface=Geom_ToroidalSurface(round_frame(),8.,2.)
        full=trimmed(surface,(0.,math.tau),(0.,math.tau),())
        edge=villarceau()
        with self.assertRaisesRegex(ValueError,'isocurve'):
            certify_interior_guide([edge],full)
        self.assert_pipe(edge,full)
        partial=trimmed(surface,(0.,math.tau),(-math.pi*.5,math.radians(100.)),())
        certify_round_guide_path([edge],partial)
        for u,v,curve in (
                ((math.radians(100.),math.radians(400.)),(0.,math.tau),villarceau(5.,175.)),
                ((0.,math.tau),(math.pi*.5,math.pi*1.5),villarceau(-40.,220.))):
            patch=trimmed(surface,u,v,())
            for t in (0.,1.):
                self.assertLess(patch.distance_to(cad.Vertex(*curve.position_at(t))),1.e-7)
            with self.assertRaisesRegex(ValueError,'axial or angular'):
                certify_round_guide_path([curve],patch)
        pierced=trimmed(surface,(0.,math.tau),(0.,math.tau),((.6,1.3,.15),))
        with self.assertRaisesRegex(ValueError,'without holes'):
            certify_round_guide_path([edge],pierced)
        with self.assertRaisesRegex(ValueError,'exact round guide surface'):
            certify_round_guide_path([edge.translate((0,0,.001))],full)


def fixture():
    support_plane=Feature.create('Support sketch plane','datum_plane',{})
    border=Feature.create('Half circle','planar_sketch',{'points':{
        'a':[5.,0.],'b':[-5.,0.],'m':[0.,5.]},
        'entities':[{'type':'arc','points':['a','b','m']}]},support_plane.id)
    slant=Feature.create('Oblique sketch plane','datum_plane',{
        'origin':[0.,0.,5.],'normal':[-.4,0.,1.],'x_dir':[1.,0.,.4]})
    curve=Feature.create('Native elliptical arc','planar_sketch',{'points':{'c':[0.,0.]},
        'entities':[{'type':'ellipse','center':'c','radius_x':5.*math.hypot(1.,.4),'radius_y':5.,
                     'curve_spans':{'0':[['arc',15./360.,130./360.]]}}]},slant.id)
    prefix=FeatureGraph([support_plane,border,slant,curve],{'fraction':.5})
    border_key=next(key[1] for key,_ in sweep_curves(prefix.results) if key[0]==border.id)
    support=Feature.create('Independent half cylinder','extrude_surface',{
        'segment_key':border_key,'distance':10.},border.id)
    key,edge=next((key,edge) for key,edge in sweep_curves(prefix.results) if key[0]==curve.id)
    frame=cad.Plane(edge.position_at(0.),z_dir=edge.tangent_at(0.))
    section_plane=Feature.create('Start frame','datum_plane',{'origin':list(frame.origin),
                                    'normal':list(frame.z_dir),'x_dir':list(frame.x_dir)})
    section=Feature.create('Tube cross-section','planar_sketch',{'points':{'c':[0.,0.]},
        'entities':[{'type':'circle','center':'c','radius':.2}]},section_plane.id)
    graph=prefix.inserting(len(prefix.features),[support,section_plane,section])
    ref=surface_support_reference(support.id,graph.results[support.id],0)
    step=Feature.create('Round guide path','sweep',{
        'profile':0,'path':[list(key)],'guide_surface':{'kind':'surface','reference':ref},
        'fraction':'fraction',CERTIFIED_GUIDE_SURFACE:True,ROUND_GUIDE_PATH:True},section.id)
    return graph,support,step,edge


class RoundGuideHistoryTest(unittest.TestCase):
    def test_exact_independent_support_recompute_suppression_and_archive_gate(self):
        graph,support,step,edge=fixture()
        self.assertIn(support.id,feature_dependencies(step))
        result=graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(result.latest_solid.volume,.5*edge.length*math.pi*.2**2,delta=5.e-6)
        broken=result.with_suppression([support.id],True)
        self.assertIn(step.id,broken.blocked)
        self.assertIsNone(broken.latest_solid)
        result.set_parameters({'fraction':.75})
        self.assertAlmostEqual(result.latest_solid.volume,.75*edge.length*math.pi*.2**2,delta=5.e-6)
        for args in ({INTERIOR_GUIDE:True},{CERTIFIED_GUIDE_SURFACE:False}):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError,'Round Guide Path'):
                graph.inserting(len(graph.features),[replace(step,parameters={**step.parameters,**args})])
        with TemporaryDirectory() as loc:
            file=Path(loc,'round-guide.fcad')
            save_snapshot(file,result.latest_solid,[],[],feature_graph=result)
            self.assertEqual(archive_version(file),ROUND_GUIDE_PATH_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertAlmostEqual(loaded.latest_solid.volume,result.latest_solid.volume,delta=1.e-7)
            with ZipFile(file) as old:
                files={name:old.read(name) for name in old.namelist()}
            meta=json.loads(files['manifest.json'])
            meta['version']=ROUND_GUIDE_PATH_ARCHIVE-1
            files['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as new:
                for name,data in files.items():
                    new.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Round Guide Path Sweep archive'):
                load_snapshot(file)




class RoundGuideViewportTest(unittest.TestCase):
    setUpClass=classmethod(viewport.NativeGuideViewportTest.setUpClass.__func__)
    fixture=viewport.NativeGuideViewportTest.fixture

    def test_live_torus_body_reference_authors_non_iso_circle(self):
        tool=viewport.frozen('Torus',cad.Solid.make_torus(8.,2.))
        edge=villarceau()
        points=[edge.position_at(t) for t in (0.,.5,1.)]
        local_frame=cad.Plane(points[0],x_dir=(points[-1]-points[0]),z_dir=(points[1]-points[0]).cross(points[-1]-points[0]))
        path_plane=Feature.create('Oblique circular section','datum_plane',{
            'origin':list(local_frame.origin),'normal':list(local_frame.z_dir),'x_dir':list(local_frame.x_dir)})
        curve=Feature.create('Villarceau path','planar_sketch',{'points':{
            name:list(local_frame.to_local_coords(p))[:2] for name,p in zip('pms',points,strict=True)},
            'entities':[{'type':'arc','points':['p','s','m']}]},path_plane.id)
        start=cad.Plane(edge.position_at(0.),z_dir=edge.tangent_at(0.))
        section_plane=Feature.create('Cross section plane','datum_plane',{
            'origin':list(start.origin),'normal':list(start.z_dir),'x_dir':list(start.x_dir)})
        section=Feature.create('Circular cross section','planar_sketch',{'points':{'c':[0.,0.]},
            'entities':[{'type':'circle','center':'c','radius':.2}]},section_plane.id)
        graph=FeatureGraph([tool,path_plane,curve,section_plane,section])
        shape=graph.latest_solid
        ref=make_reference(tool.id,shape,'face',0,graph.body_names[tool.id],body_frame=True)
        ref['track_survivors']=False
        key=next(key for key,_ in sweep_curves(graph.results) if key[0]==curve.id)
        step=Feature.create('Torus path sweep','sweep',{
            'profile':0,'path':[list(key)],'guide_surface':{'kind':'face','reference':ref},
            'base_id':tool.id,'fraction':.5,CERTIFIED_GUIDE_SURFACE:True,ROUND_GUIDE_PATH:True},section.id)
        built=graph.inserting(len(graph.features),[step])
        self.assertEqual(len(built.latest_solid.solids()),2)
        self.assertTrue(built.latest_solid.solids()[0].is_same(shape.solids()[0]))
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume,
                               math.pi * .2**2 * edge.length * .5,delta=7.e-6)
        manager=self.fixture(built)
        dialog=SweepDialog(manager,feature=step)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertTrue(dialog.form.isRowVisible(dialog.round_guide_path))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.reject()


    def test_saved_round_option_preserves_selected_path_and_rejects_without_proof(self):
        graph,support,step,edge=fixture()
        built=graph.inserting(len(graph.features),[step])
        manager=self.fixture(built)
        dialog=SweepDialog(manager,feature=step)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertTrue(dialog.form.isRowVisible(dialog.round_guide_path))
        self.assertTrue(dialog.round_guide_path.isChecked())
        self.assertFalse(dialog.interior_guide.isEnabled())
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.round_guide_path.setChecked(False)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertEqual(dialog.path,[tuple(step.parameters['path'][0])])
        dialog.interior_guide.setChecked(True)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.round_guide_path.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertFalse(dialog.interior_guide.isChecked())
        dialog.fraction.setValue(.65)
        self.assertAlmostEqual(dialog.result_shape.volume,.65*edge.length*math.pi*.2**2,delta=5.e-6)
        self.assertIs(manager.parametric_graph,built)
        dialog.reject()
        self.assertFalse(manager.graph_undo)
