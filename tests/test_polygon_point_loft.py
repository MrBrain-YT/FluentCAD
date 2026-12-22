"""Convex named-corner Point Tangent, analytic morph certificates and replay."""
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from scipy.integrate import quad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.polygon_point_loft import (
    POLYGON_POINT_ARCHIVE, POLYGON_POINT_TIPS, certify_polygon_interval, polygon_point_tangent_loft,
)
from UI.model.sketch_loft import build_sketch_loft
from UI.model.snapshot import load_snapshot, save_snapshot


def volume(solid):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid.wrapped, props, 1.e-9)
    return props.Mass()


def polygon(face_points, z, frame=None):
    frame = frame or cad.Plane.XY
    vertices = [frame.from_local_coords((x, y, z)) for x,y in face_points]
    return cad.Face(cad.Wire.make_polygon(vertices, close=True)), vertices[0]


def example():
    return (((0.,0.),(4.,0.),(4.,3.),(0.,3.)),
            ((1.,-.5),(6.,.2),(5.5,4.),(.5,3.8)),
            ((-1.,-1.),(3.,-1.),(3.2,2.),(-1.,2.)))


def point_graph():
    features, sections, refs = [], [], []
    for z, row in zip((0.,6.,12.), example(), strict=True):
        plane = Feature.create('Section plane', 'datum_plane', {'origin':[0.,0.,z]})
        names = ('a','b','c','d')
        points = {name:list(xy) for name,xy in zip(names,row,strict=True)}
        if z == 12.:
            points['c'][0] = 'last_width'
        sketch = Feature.create('Polygon', 'planar_sketch',
            {'points':points,'entities':[{'type':'line','points':[*names,names[0]]}]},plane.id)
        features.extend((plane,sketch))
        sections.append({'sketch_id':sketch.id,'profile_index':0})
        refs.append({'kind':'sketch_point','feature_id':sketch.id,'name':'a'})
    plane = Feature.create('Point plane','datum_plane',{'origin':[0.,0.,18.]})
    apex = Feature.create('Point','planar_sketch',{'points':{'tip':[1.,2.]},'entities':[]},plane.id)
    point = {'kind':'sketch_point','feature_id':apex.id,'name':'tip','mode':'point_tangent','weight':'end_weight'}
    loft = Feature.create('Polygon loft','loft',{'sections':sections, 'loft_corner_refs':refs,
                          POLYGON_POINT_TIPS:True,'loft_point_tips':{'end':point}})
    return FeatureGraph([*features,plane,apex], {'last_width':3.2,'end_weight':1.}), loft, apex


class PolygonPointGeometryTest(unittest.TestCase):
    def assert_rim(self, result, face):
        for edge in face.edges():
            for fraction in (0., .33, .71):
                p = cad.Vertex(*edge.position_at(fraction))
                self.assertLess(min(skin.distance_to(p) for skin in result.faces()), 2.e-6)

    def test_exact_varying_convex_polygons_tilted_parallel_planes_two_rounded_ends(self):
        frame = cad.Plane((3.,-2.,4.),(1.,1.,0.),(1.,-1.,2.))
        rows = example()
        profiles, corners = zip(*(polygon(row,z,frame) for row,z in zip(rows,(0.,6.,12.),strict=True)))
        tip_a, tip_b = frame.from_local_coords((-4.,1.,-5.)), frame.from_local_coords((4.,-3.,18.))
        tips = {'start':('point_tangent',tip_a,1.),'end':('point_tangent',tip_b,1.)}
        result = polygon_point_tangent_loft(profiles, corners, tips)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.faces()),16)
        self.assertTrue(all(face.geom_type == cad.GeomType.BEZIER for face in result.faces()))
        for face in profiles:
            self.assert_rim(result,face)
        def area(points):
            return .5*sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(points,(*points[1:],points[0]),strict=True))
        expected = 0.
        for index,(left,right) in enumerate(zip(rows,rows[1:])):
            def blended(t):
                f = 10*t**3-15*t**4+6*t**5
                return [(a+(c-a)*f,b+(d-b)*f) for (a,b),(c,d) in zip(left,right,strict=True)]
            expected += 6.*quad(lambda t:area(blended(t)),0,1)[0]
            for t in (.15,.5,.81):
                face,_ = polygon(blended(t),6*(index+t),frame)
                self.assert_rim(result,face)
        factor = quad(lambda t:(1-1.5*t*t+.5*t**3)**2*(1.5-1.5*t*t),0,1)[0]
        expected += (5.*area(rows[0])+6.*area(rows[-1]))*factor
        self.assertAlmostEqual(volume(result),expected,delta=2.e-5)
        for tip in (tip_a,tip_b):
            self.assertLess(min(v.distance_to(cad.Vertex(*tip)) for v in result.vertices()),2.e-6)
            near=[]
            for face in result.faces():
                p = min((face.position_at(.37,v) for v in (.00001,.99999)),key=lambda p:(p-tip).length)
                if (p-tip).length < .005:
                    near.append(abs(face.normal_at(p).dot(frame.z_dir)))
            self.assertEqual(len(near),4)
            self.assertGreater(min(near),.999)
        reversed_result=polygon_point_tangent_loft(profiles[::-1],corners[::-1],
                                                     {'start':tips['end'],'end':tips['start']})
        self.assertAlmostEqual(volume(reversed_result), volume(result),delta=2.e-5)

    def test_triangular_sections_one_cap_and_mixed_tip_modes(self):
        profiles,corners=zip(polygon(((0.,0.),(3.,0.),(1.,4.)),0.),
                             polygon(((1.,1.),(5.,2.),(2.,6.)),6.))
        end=cad.Vector(3.,2.,12.)
        solid=polygon_point_tangent_loft(profiles,corners,{'end':('point_tangent',end,1.)})
        self.assertEqual(sum(f.geom_type==cad.GeomType.PLANE for f in solid.faces()),1)
        self.assert_rim(solid,profiles[0])
        self.assert_rim(solid,profiles[1])
        both=polygon_point_tangent_loft(profiles,corners,{'start':('sharp',cad.Vector(-2.,-3.,-4.),None),
                                                          'end':('point_tangent',end,1.)})
        self.assertEqual(len(both.faces()),9)
        self.assertTrue(both.is_valid)
        self.assertGreater(volume(both),volume(solid))

    def test_rejects_convex_endpoints_with_invalid_interior_correspondence_and_concave_input(self):
        row=((0.,0.),(4.,0.),(4.,3.),(0.,3.))
        a,c0=polygon(row,0.)
        b,c1=polygon(row,6.)
        tips={'end':('point_tangent',cad.Vector(2.,1.,12.),1.)}
        with self.assertRaisesRegex(ValueError,'collapse or cross'):
            polygon_point_tangent_loft([a,b],[c0,cad.Vector(4.,3.,6.)],tips)
        concave,c2=polygon(((0.,0.),(4.,0.),(1.,1.),(0.,3.)),6.)
        with self.assertRaisesRegex(ValueError,'collapse or cross'):
            polygon_point_tangent_loft([a,concave],[c0,c2],tips)
        triangle,c3=polygon(((0.,0.),(4.,0.),(1.,3.)),6.)
        with self.assertRaisesRegex(ValueError,'side count'):
            polygon_point_tangent_loft([a,triangle],[c0,c3],tips)
        with self.assertRaisesRegex(ValueError,'one corner'):
            build_sketch_loft([a,b],point_tips=tips,polygon_point_tangent=True)
        with self.assertRaisesRegex(ValueError,'other end conditions'):
            build_sketch_loft([a,b],point_tips=tips,polygon_point_tangent=True,
                              matched_corners=[c0,c1],takeoff={'start':(45.,1.)})
        with self.assertRaisesRegex(ValueError,'beyond'):
            polygon_point_tangent_loft([a,b],[c0,c1],{'end':('point_tangent',cad.Vector(2.,1.,3.),1.)})

    def test_certification_rejects_exact_half_plane_collapse_instead_of_sampling(self):
        # Both endpoints are strictly convex with corresponding edges; a
        # half turn reverses every edge at lambda=.5. Exact quadratic minima
        # catch collapse even on a narrow transition between sampled stations.
        first=((0.,0.),(2.,0.),(2.,1.),(0.,1.))
        last=((2.05,1.05),(.05,1.05),(.05,.05),(2.05,.05))
        with self.assertRaisesRegex(ValueError,'collapse or cross'):
            certify_polygon_interval(first,last,1.e-8)
        certify_polygon_interval(first,((1.,1.),(3.,1.),(4.,2.),(1.,2.)),1.e-8)


class PolygonPointGraphTest(unittest.TestCase):
    def test_named_corners_replay_parameters_suppression_version_and_legacy_guard(self):
        graph, loft, apex=point_graph()
        result=graph.inserting(len(graph.features),[loft])
        self.assertTrue(result.latest_solid.is_valid)
        before=volume(result.latest_solid)
        self.assertIn(apex.id,feature_dependencies(loft))
        self.assertIn(loft.id,result.with_suppression([apex.id],True).blocked)
        with self.assertRaisesRegex(ValueError,'without guides or end conditions'):
            result.replacing(replace(loft,parameters={**loft.parameters,POLYGON_POINT_TIPS:False}))
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/'polygon.fcad'
            for live,history in ((result,None),(graph,{'undo':[],'redo':[result.to_data()]})):
                kwargs={} if history is None else {'graph_history':history}
                save_snapshot(file,live.latest_solid,[],[],feature_graph=live,**kwargs)
                restored=load_snapshot(file,include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(),live.to_data())
                with ZipFile(file) as archive:
                    contents={key:archive.read(key) for key in archive.namelist()}
                    manifest=json.loads(contents['manifest.json'])
                    self.assertEqual(manifest['version'],POLYGON_POINT_ARCHIVE)
                manifest['version']=336
                contents['manifest.json']=json.dumps(manifest)
                with ZipFile(file,'w') as archive:
                    for key,data in contents.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'polygon Point Tangent archive'):
                    load_snapshot(file,include_feature_graph=True)
        result.set_parameters({'last_width':4.2,'end_weight':2.})
        self.assertGreater(volume(result.latest_solid),before)
        self.assertEqual(result.features[-1],loft)
        with self.assertRaises(ValueError):
            result.set_parameters({'last_width':-4.,'end_weight':2.})


class PolygonPointDialogTest(unittest.TestCase):
    def test_actual_corner_picker_preview_and_timeline_edit(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.loft_dialog import LoftDialog
        from UI.model.ActionManager import ActionManager

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,loft,apex=point_graph()
        plotter=pv.Plotter(off_screen=True,window_size=(600,440))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,allow_empty=True,record=False)
        plotter.show(auto_close=False)
        selected=[(entry['sketch_id'],entry['profile_index']) for entry in loft.parameters['sections']]
        with patch.object(manager,'selected_sketch_operation_inputs',return_value=(selected,[])):
            dialog=LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.tip_form.isRowVisible(dialog.polygon_point))
        picker,mode,_=dialog.tip_widgets['end']
        picker.setCurrentIndex(picker.findData({'kind':'sketch_point','feature_id':apex.id,'name':'tip'}))
        mode.setCurrentIndex(mode.findData('point_tangent'))
        dialog.polygon_point.setChecked(True)
        self.assertTrue(dialog.match_corners.isChecked())
        self.assertFalse(dialog.ok.isEnabled())
        for row,ref in enumerate(loft.parameters['loft_corner_refs']):
            dialog.order.setCurrentRow(row)
            self.assertGreater(dialog.corner_choices.findData(ref),0)
            dialog.corner_choices.setCurrentIndex(dialog.corner_choices.findData(ref))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertFalse(dialog.preview.GetPickable())
        self.assertIs(manager.parametric_graph,graph)
        candidate=dialog.candidate
        self.assertTrue(candidate.features[-1].parameters[POLYGON_POINT_TIPS])
        self.assertEqual(candidate.features[-1].parameters['loft_corner_refs'],loft.parameters['loft_corner_refs'])
        dialog.variable_axial.setChecked(True)
        self.assertFalse(dialog.polygon_point.isChecked())
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIsNone(dialog.candidate)
        dialog.polygon_point.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)
        manager.install_parametric_graph(candidate,record=False)
        saved=candidate.features[-1]
        edit=LoftDialog(manager,feature_id=saved.id)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.polygon_point.isChecked())
        self.assertTrue(edit.match_corners.isChecked())
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        self.assertEqual(edit.candidate.features[-1].id,saved.id)
        edit.reject()
        app.sendPostedEvents()
