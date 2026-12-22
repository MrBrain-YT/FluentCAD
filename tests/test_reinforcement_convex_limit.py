import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
from scipy.integrate import quad
from PySide6 import QtCore,QtWidgets

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.reinforcement import scoped_reinforcement
from UI.model.reinforcement_round_limit import (
    CONVEX_RIB_WEB_STOP,CONVEX_RIB_WEB_STOP_ARCHIVE,certified_convex_planar_stock,
)
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.main.reinforcement_dialog import ReinforcementDialog
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version


def wedge():
    points=[(4.,-5.,-3.),(2.,0.,-3.),(4.,5.,-3.),(12.,5.,-3.),(12.,-5.,-3.)]
    return cad.Solid.extrude(cad.Face(cad.Wire.make_polygon(points,close=True)),(0.,0.,6.))


def arc():
    return cad.Edge.make_three_point_arc((0.,-2.,0.),(-1.,0.,0.),(0.,2.,0.))


def rib(target,**options):
    source=cad.Part([target])
    return scoped_reinforcement(source,[arc()],cad.Plane.XY,1.,0.,method='rib',
                              operation='new_body',target_index=0,to_next=True,exact_convex=True,**options)


class ConvexReinforcementLimitTest(unittest.TestCase):
    def test_convex_polyhedral_stop_joins_two_native_front_planes_without_flattening(self):
        target=wedge()
        stock=cad.Part([target])
        before=_brep(target)
        path=arc()
        result=scoped_reinforcement(stock,[path],cad.Plane.XY,1.,0.,method='rib',
                          operation='new_body',target_index=0,to_next=True,exact_convex=True)
        added=result.shape.solids()[-1]
        self.assertTrue(certified_convex_planar_stock(target))
        self.assertEqual(_brep(target),before)
        self.assertTrue(result.shape.solids()[0].is_same(target))
        expected=quad(lambda y:2.+.4*abs(y)-(1.5-math.sqrt(6.25-y*y)),-2.,2.,epsabs=1.e-10)[0]
        self.assertAlmostEqual(added.volume,expected,places=6)
        stops=[face for face in added.faces() if face.geom_type==cad.GeomType.PLANE and
               (common:=face.intersect(target)) is not None and
               abs(sum(part.area for part in common.faces())-face.area)<1.e-6]
        self.assertEqual(len(stops),2)
        self.assertLess(stops[0].normal_at().dot(stops[1].normal_at()),.9)

    def test_convex_support_certificate_refuses_reentrant_stock_and_partial_coverage(self):
        target=wedge()
        notched=target.cut(cad.Solid.make_box(4.,2.,8.,cad.Plane((2.,-1.,-4.))))
        self.assertFalse(certified_convex_planar_stock(notched))
        self.assertRaisesRegex(ValueError,'reviewed convex',rib,notched)
        small=cad.Solid.make_box(2,2,6,cad.Plane((4.,-1.,-3.)))
        self.assertTrue(certified_convex_planar_stock(small))
        self.assertRaisesRegex(ValueError,'fully separate|full advancing',rib,small)

    def test_curved_web_exact_first_contact_to_sphere_and_reverse(self):
        sphere=cad.Solid.make_sphere(5.,cad.Plane((0.,0.,10.)))
        path=cad.Edge.make_three_point_arc((-2.,0.,0.),(0.,1.,0.),(2.,0.,0.))
        scene=cad.Part([sphere])
        result=scoped_reinforcement(scene,[path],cad.Plane.XY,.5,0.,method='web',
                          operation='new_body',target_index=0,to_next=True,exact_convex=True)
        web=result.shape.solids()[-1]
        self.assertTrue(web.is_valid)
        stop=[face for face in web.faces() if face.geom_type==cad.GeomType.SPHERE]
        self.assertEqual(len(stop),1)
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        self.assertAlmostEqual(BRepAdaptor_Surface(stop[0].wrapped,True).Sphere().Radius(),5.)
        overlaps=web.intersect(sphere)
        self.assertFalse(overlaps and overlaps.solids())
        below=sphere.mirror(cad.Plane.XY)
        flipped=scoped_reinforcement(cad.Part([below]),[path],cad.Plane.XY,.5,0.,method='web',
                      operation='new_body',target_index=0,to_next=True,reverse=True,exact_convex=True)
        self.assertAlmostEqual(flipped.shape.solids()[-1].volume,web.volume,places=6)

    def test_multiple_independent_web_profiles_join_one_stock(self):
        target=cad.Solid.make_cylinder(6.,4.,cad.Plane((0.,0.,8.)))
        paths=(cad.Edge.make_line((-2.,-2.,0.),(2.,-2.,0.)),cad.Edge.make_line((-2.,2.,0.),(2.,2.,0.)))
        result=scoped_reinforcement(cad.Part([target]),paths,cad.Plane.XY,1.,0.,method='web',
                     operation='join',target_index=0,to_next=True,exact_convex=True)
        self.assertTrue(result.shape.is_valid)
        self.assertEqual(len(result.shape.solids()),1)
        self.assertAlmostEqual(result.shape.volume-target.volume,64.,places=6)

    def test_graph_archive_replays_profile_parameters_and_named_target(self):
        target=wedge()
        stock=Feature.create('Stock','frozen_body',{'brep':encode_body(target)})
        plane=Feature.create('Plane','datum_plane',{})
        entity={'type':'nurbs','points':['A','B','C'],'degree':2,'knots':[0.]*3+[1.]*3,'weights':[1.,1.,1.]}
        curve=Feature.create('Rib profile','planar_sketch',{'points':{'A':[0.,-2.],'B':[-2.,0.],'C':[0.,2.]},
                               'entities':[entity]},plane.id)
        graph=FeatureGraph([stock,plane,curve],{'wall':1.})
        name=graph.body_names[stock.id][0]
        rib_feature=Feature.create('Rib','rib',{'curves':[[curve.id,sketch_curve_name(entity,0)]],
                    'thickness':'wall','operation':'new_body','to_next':True,'flip':False,'angle':0.,
                    'reinforcement':{'wall':'center','target':name,CONVEX_RIB_WEB_STOP:True}},stock.id)
        built=graph.inserting(3,[rib_feature])
        initial=built.latest_solid.solids()[-1].volume
        with TemporaryDirectory() as loc:
            path=Path(loc,'convex.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),CONVEX_RIB_WEB_STOP_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        loaded.set_parameters({'wall':1.5})
        self.assertAlmostEqual(loaded.latest_solid.solids()[-1].volume,initial*1.5,places=6)
        self.assertEqual(loaded.body_names[rib_feature.id],built.body_names[rib_feature.id])

    def test_web_dialog_contextual_convex_mode_and_preview_edit(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock=Feature.create('Stock','frozen_body',{'brep':encode_body(cad.Solid.make_sphere(5.,cad.Plane((0.,0.,10.))))})
        plane=Feature.create('Plane','datum_plane',{})
        line={'type':'line','points':['A','B']}
        curve=Feature.create('Web profile','planar_sketch',{'points':{'A':[-2.,0.],'B':[2.,0.]},'entities':[line]},plane.id)
        graph=FeatureGraph([stock,plane,curve])
        manager=ActionManager(None)
        manager.parametric_graph=graph
        manager.plotter=Mock()
        manager.plotter.actors={'main_part':Mock()}
        manager.plotter.add_mesh.side_effect=lambda *a,**kw:Mock()
        manager.selected_sketch_operation_inputs=Mock(return_value=([],[(curve.id,sketch_curve_name(line,0))]))
        manager.selected_body_index=Mock(return_value=0)
        dialog=ReinforcementDialog(manager,'web')
        self.addCleanup(dialog.deleteLater)
        dialog.extent.setCurrentIndex(dialog.extent.findData(True))
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_body'))
        dialog.timer.stop()
        dialog.refresh()
        self.assertTrue(dialog.form.isRowVisible(dialog.convex_stop))
        self.assertFalse(dialog.form.isRowVisible(dialog.round_stop))
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertTrue(dialog.parameters()['reinforcement'][CONVEX_RIB_WEB_STOP])
        candidate=dialog.candidate
        feature=candidate.features[-1]
        dialog.reject()
        manager.parametric_graph=candidate
        editor=ReinforcementDialog(manager,'web',editing=feature)
        self.addCleanup(editor.deleteLater)
        self.assertTrue(editor.convex_stop.isChecked())
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
