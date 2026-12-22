"""Native axial guide scaling through rational curves, not sampled section lofts."""
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from numpy.polynomial import Polynomial
from PySide6 import QtWidgets

from UI.main.sweep_dialog import SweepDialog
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.sketch_sweep import build_sketch_sweep,sweep_curves
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.sweep_curved_rail import CURVED_RAIL_SCALE,CURVED_RAIL_SCALE_ARCHIVE,curved_rail_law,exact_curved_rail_sweep,rail_prefix
from UI.model.sweep_model_rail import MODEL_GUIDE_RAIL,native_guide_references
from test_zz_sweep_native_guides import frozen
import test_zz_sweep_native_guides as native_fixture
from test_parallel_sweep_native import volume
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def sample_profile(frame=cad.Plane.XY):
    return cad.Face(cad.Wire.make_circle(2.,frame),
                    [cad.Wire.make_circle(.7,cad.Plane(frame.from_local_coords((.4,.2,0)),
                                                      x_dir=frame.x_dir,z_dir=frame.z_dir))])


def line(frame=cad.Plane.XY,length=10.):
    return cad.Edge.make_line(frame.origin,frame.origin+frame.z_dir*length)


def guide(frame=cad.Plane.XY):
    return cad.Edge.make_bezier(*(frame.from_local_coords(p) for p in ((4,0,0),(7,0,5),(5,0,10))))


def expected(area,fraction,mode):
    law=Polynomial([1.,1.5,-1.25])
    integral=(law**(2 if mode=='scale' else 1)).integ()
    return area*10.*(integral(fraction)-integral(0.))


def fixture_graph(*,native=False):
    stock=None
    features=[]
    if native:
        curve=guide()
        a,b=curve.position_at(0.),curve.position_at(1.)
        wire=cad.Wire([curve,cad.Edge.make_line(b,(12,0,10)),cad.Edge.make_line((12,0,10),(12,0,0)),
                       cad.Edge.make_line((12,0,0),a)])
        stock=frozen('Rail stock',cad.Solid.extrude(cad.Face(wire),(0,3,0)))
        features.append(stock)
    plane=Feature.create('Profile plane','datum_plane',{})
    profile=Feature.create('Annular section','planar_sketch',{'points':{'c':[0.,0.],'h':[.4,.2]},
                 'entities':[{'type':'circle','center':'c','radius':'radius'},{'type':'circle','center':'h','radius':.7}]},plane.id)
    axial=Feature.create('Axial plane','datum_plane',{'normal':[0,-1,0],'x_dir':[1,0,0]})
    path=Feature.create('Path','planar_sketch',{'points':{'a':[0,0],'b':[0,10]},
                        'entities':[{'type':'line','points':['a','b']}]},axial.id)
    features.extend((plane,profile,axial,path))
    rail=None
    if not native:
        rail=Feature.create('Curve guide','planar_sketch',{'points':{'a':[4,0],'b':['width',5],'c':[5,10]},
                'entities':[{'type':'nurbs','points':['a','b','c'],'degree':2,
                            'knots':[0.]*3+[1.]*3,'weights':[1.,1.,1.]}]},axial.id)
        features.append(rail)
    graph=FeatureGraph(features,{'radius':2.,'width':7.,'travel':.55})
    section=next(i for i,f in enumerate(graph.results[profile.id].profiles) if f.inner_wires())
    key=next(key for key,_ in sweep_curves(graph.results) if key[0]==path.id)
    if native:
        solid=graph.results[stock.id]
        guide_index=next(i for i,e in enumerate(solid.edges())
                         if e.geom_type in (cad.GeomType.BEZIER,cad.GeomType.BSPLINE) and abs(e.position_at(.5).Y)<1.e-6)
        selection={MODEL_GUIDE_RAIL:native_guide_references(solid,stock.id,graph.body_names[stock.id],[guide_index]),
                   'base_id':stock.id}
        rail_key=guide_index
    else:
        rail_key=next(key for key,_ in sweep_curves(graph.results) if key[0]==rail.id)
        selection={'guide':[list(rail_key)]}
    step=Feature.create('Curved guide sweep','sweep',{'profile':section,'path':[list(key)],'fraction':'travel',
                   'rail_scaling':'scale',CURVED_RAIL_SCALE:True,**selection},profile.id)
    return graph,step,profile,key,rail_key,stock,rail


class CurvedRailNativeGeometryTest(unittest.TestCase):
    def assert_section_boundary(self,solid,profile,frame,station,scale,mode):
        for wire in (profile.outer_wire(),*profile.inner_wires()):
            for edge in wire.edges():
                for fraction in (0.,.21,.51,.86):
                    point=frame.to_local_coords(edge.position_at(fraction))
                    actual=frame.from_local_coords((point.X*scale,point.Y*(scale if mode=='scale' else 1.),station))
                    vertex=cad.Vertex(*actual)
                    self.assertLess(min(face.distance_to(vertex) for face in solid.faces()),3.e-6)

    def test_exact_scale_and_stretch_follow_every_polynomial_station_including_hole(self):
        frame=cad.Plane((3,-6,9),x_dir=(1,1,0),z_dir=(1,-1,2))
        profile=sample_profile(frame)
        path=[line(frame)]
        rail=[guide(frame).reversed()]
        for mode in ('scale','stretch'):
            for fraction in (.55,1.):
                with self.subTest(mode=mode,fraction=fraction):
                    result=exact_curved_rail_sweep(profile,path,rail,mode,fraction)
                    self.assertTrue(result.is_valid)
                    self.assertEqual(len(result.solids()),1)
                    self.assertAlmostEqual(volume(result),expected(profile.area,fraction,mode),delta=2.e-5)
                    self.assertEqual(sum(bool(face.inner_wires()) for face in result.faces()),2)
                    for t in (0.,.17,.48,fraction):
                        scale=1.+1.5*t-1.25*t*t
                        self.assert_section_boundary(result,profile,frame,10.*t,scale,mode)
                        if 0.<t<fraction:
                            self.assertFalse(result.is_inside(frame.from_local_coords((.4*scale,.2*(scale if mode=='scale' else 1.),10*t))))

    def test_native_rational_guide_chain_and_station_prefix_preserve_world_curve(self):
        frame=cad.Plane.XY
        profile=sample_profile(frame)
        first=cad.Edge.make_bezier((4,0,0),(7,0,1.5),(6,0,4),weights=[1.,.6,1.])
        second=cad.Edge.make_bezier((6,0,4),(8,0,6),(5,0,10),weights=[1.,1.7,1.])
        path=[line(length=4),cad.Edge.make_line((0,0,4),(0,0,10))]
        law=curved_rail_law(profile,path,[first,second])
        kept=rail_prefix(law,.7)
        self.assertEqual(len(kept),2)
        last=kept[-1].poles[-1]
        self.assertAlmostEqual(last.Z,7.,delta=1.e-8)
        self.assertLess(second.distance_to(cad.Vertex(*last)),1.e-7)
        output=build_sketch_sweep(profile,[],{},model_path=path,model_guide=[first,second],
                                  curved_rail_scale=True,scaling='stretch',fraction=.7)
        self.assert_section_boundary(output,profile,frame,7.,last.X/4.,'stretch')
        for edge in (first,second):
            for t in (.15,.45):
                q=edge.position_at(t)
                if q.Z<7.:
                    self.assert_section_boundary(output,profile,frame,q.Z,q.X/4.,'stretch')
        boundary=rail_prefix(law,.4)
        self.assertEqual(len(boundary),1)
        self.assertAlmostEqual(boundary[-1].poles[-1].Z,4.)
        self.assertNotEqual(len(rail_prefix(law,.40001)),len(boundary))

    def test_rejects_rotating_crossing_reverse_height_and_conflicting_modes(self):
        profile=sample_profile()
        path=[line()]
        cases=[
            ([cad.Edge.make_bezier((4,0,0),(7,1,5),(5,0,10))],'axial plane'),
            ([cad.Edge.make_bezier((4,0,0),(-8,0,5),(5,0,10))],'intersects|positive'),
            ([cad.Edge.make_bezier((4,0,0),(5,0,16),(5,0,-8),(5,0,10))],'advance'),
            ([cad.Edge.make_line((4,0,0),(5,0,9))],'planes'),
        ]
        for rail,message in cases:
            with self.subTest(message=message),self.assertRaisesRegex(ValueError,message):
                exact_curved_rail_sweep(profile,path,rail,'scale')
        for mode in ({'circular_rail':True},{'rail_prefix':True},{'scaling':'none'},{'twist':25.}):
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                build_sketch_sweep(profile,[],{},model_path=path,model_guide=[guide()],
                                  **{'curved_rail_scale':True,'scaling':'scale',**mode})

    def test_straight_rail_matches_existing_exact_linear_case(self):
        profile=sample_profile()
        path=[line()]
        rail=[cad.Edge.make_line((4,0,0),(6,0,10))]
        for mode in ('scale','stretch'):
            legacy=build_sketch_sweep(profile,[],{},model_path=path,model_guide=rail,scaling=mode)
            exact=build_sketch_sweep(profile,[],{},model_path=path,model_guide=rail,scaling=mode,curved_rail_scale=True)
            self.assertAlmostEqual(volume(legacy),volume(exact),delta=2.e-5)


class CurvedRailGraphTest(unittest.TestCase):
    def test_sketch_rail_parameter_replay_and_native_rail_body_identity(self):
        for native in (False,True):
            with self.subTest(native=native):
                graph,step,profile,key,railkey,stock,rail=fixture_graph(native=native)
                built=graph.inserting(len(graph.features),[step])
                expected_volume=expected(math.pi*(4.-.49),.55,'scale')
                self.assertAlmostEqual(volume(built.latest_solid.solids()[-1]),expected_volume,delta=2.e-5)
                self.assertIn(stock.id if native else rail.id,feature_dependencies(step))
                self.assertIn(step.id,built.with_suppression([stock.id if native else rail.id],True).blocked)
                if native:
                    self.assertTrue(built.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
                with TemporaryDirectory() as loc:
                    file=Path(loc,'curved-rail.fcad')
                    save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
                    self.assertEqual(archive_version(file),CURVED_RAIL_SCALE_ARCHIVE)
                    loaded=load_snapshot(file,include_feature_graph=True)[-1]
                    with ZipFile(file) as original:
                        payload={name:original.read(name) for name in original.namelist()}
                    manifest=json.loads(payload['manifest.json'])
                    manifest['version']=CURVED_RAIL_SCALE_ARCHIVE-1
                    payload['manifest.json']=json.dumps(manifest)
                    with ZipFile(file,'w') as destination:
                        for name,data in payload.items():
                            destination.writestr(name,data)
                    with self.assertRaisesRegex(ValueError,'exact curved rail archive'):
                        load_snapshot(file,include_feature_graph=True)
                loaded.set_parameters({**loaded.parameters,'travel':.75,'radius':2.4})
                self.assertAlmostEqual(volume(loaded.latest_solid.solids()[-1]),
                                       expected(math.pi*(2.4**2-.49),.75,'scale'),delta=3.e-5)
                if not native:
                    previous=loaded.latest_solid.volume
                    loaded.set_parameters({**loaded.parameters,'width':8.})
                    self.assertGreater(loaded.latest_solid.volume,previous)
                before=loaded.to_data()
                with self.assertRaises(ValueError):
                    loaded.replacing(replace(step,parameters={**step.parameters,CURVED_RAIL_SCALE:False}))
                self.assertEqual(loaded.to_data(),before)


class CurvedRailViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    fixture=native_fixture.NativeGuideViewportTest.fixture
    pick=staticmethod(native_fixture.NativeGuideViewportTest.pick)

    def test_native_rail_picker_exact_scaling_preview_commit_edit_and_clear(self):
        graph,step,profile,key,rail_index,stock,_=fixture_graph(native=True)
        manager=self.fixture(graph)
        original=graph.to_data()
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=([(profile.id,step.parameters['profile'])],[key])):
            dialog=SweepDialog(manager)
        self.addCleanup(dispose_viewport_test_widget,dialog)
        dialog.native_rail_button.click()
        self.pick(dialog,rail_index)
        self.assertTrue(dialog.finish_rail.isEnabled())
        dialog.finish_rail.click()
        dialog.exact_curved_rail.setChecked(True)
        self.assertEqual(dialog.scaling.currentData(),'scale')
        dialog.fraction.setValue(.55)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIsNotNone(dialog.preview)
        self.assertTrue(dialog.edited_feature.parameters[CURVED_RAIL_SCALE])
        self.assertNotIn('synchronized_rail_prefix',dialog.edited_feature.parameters)
        dialog.scaling.setCurrentIndex(dialog.scaling.findData('stretch'))
        self.assertAlmostEqual(volume(dialog.result_shape.solids()[-1]),
                               expected(math.pi*(4.-.49),.55,'stretch'),delta=2.e-5)
        dialog.show_preview.setChecked(False)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIsNone(dialog.preview)
        self.assertIs(manager.parametric_graph,graph)
        candidate,saved=dialog.candidate,dialog.edited_feature
        dialog.accept()
        manager.install_parametric_graph(candidate,record=True)
        editor=SweepDialog(manager,feature=saved)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.exact_curved_rail.isChecked())
        self.assertEqual(editor.scaling.currentData(),'stretch')
        editor.clear_rail.click()
        self.assertFalse(editor.exact_curved_rail.isChecked())
        self.assertFalse(editor.model_guide)
        self.assertTrue(editor.path)
        editor.reject()
        self.assertIs(manager.parametric_graph,candidate)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),original)
