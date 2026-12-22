import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.reinforcement import scoped_reinforcement
from UI.model.reinforcement_round_limit import ROUND_RIB_STOP,ROUND_RIB_STOP_ARCHIVE
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot,save_snapshot
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version


def arc():
    return cad.Edge.make_three_point_arc((0.,-2.,0.),(-1.,0.,0.),(0.,2.,0.))


def cylinder():
    return cad.Solid.make_cylinder(4.,8.,cad.Plane(origin=(9.,0.,-4.)))


def execute(target,path=None,**kwargs):
    return scoped_reinforcement(cad.Part([target]),[arc() if path is None else path],cad.Plane.XY,
                    1.,0.,method='rib',operation='new_body',target_index=0,to_next=True,
                    exact_round=True,**kwargs)


class RoundRibStopTest(unittest.TestCase):
    def assert_contact(self,stock,added,kind):
        faces=[face for face in added.faces() if face.geom_type==kind]
        stop=[face for face in faces if face.intersect(stock) is not None
              and abs(sum(f.area for f in face.intersect(stock).faces())-face.area)<1.e-6]
        self.assertTrue(stop)
        self.assertTrue(added.is_valid)
        self.assertLess(sum(s.volume for s in added.intersect(stock).solids())
                        if added.intersect(stock) is not None else 0.,1.e-6)
        return stop

    def test_curved_rib_first_cylindrical_stop_preserves_native_source_and_stock(self):
        target=cylinder()
        curve=arc()
        scene=cad.Part([target])
        before,path_before=_brep(target),_brep(curve)
        result=scoped_reinforcement(scene,[curve],cad.Plane.XY,1.,0.,method='rib',
                    operation='new_body',target_index=0,to_next=True,exact_round=True)
        added=result.shape.solids()[-1]
        self.assertEqual(result.origins,(0,None))
        self.assertTrue(result.shape.solids()[0].is_same(target))
        self.assertEqual(_brep(target),before)
        self.assertEqual(_brep(curve),path_before)
        stop=self.assert_contact(target,added,cad.GeomType.CYLINDER)
        self.assertAlmostEqual(added.bounding_box().max.X,9.-math.sqrt(16.-4.),places=5)
        for face in stop:
            support=BRepAdaptor_Surface(face.wrapped,True).Cylinder()
            self.assertAlmostEqual(support.Radius(),4.)
        self.assertAlmostEqual(added.bounding_box().min.X,-1.)
        def disk_strip(radius):
            return 2.*math.sqrt(radius*radius-4.)+radius*radius*math.asin(2./radius)
        expected=30.-disk_strip(4.)+disk_strip(2.5)
        self.assertAlmostEqual(added.volume,expected,places=6)

    def test_sphere_reverse_and_frustum_contacts(self):
        sphere=cad.Solid.make_sphere(4.,cad.Plane(origin=(-9.,0.,0.)))
        result=execute(sphere,arc().mirror(cad.Plane.YZ),reverse=True,wall='side_1')
        stop=self.assert_contact(sphere,result.shape.solids()[-1],cad.GeomType.SPHERE)
        self.assertAlmostEqual(BRepAdaptor_Surface(stop[0].wrapped,True).Sphere().Radius(),4.)
        frustum=cad.Solid.make_cone(3.,5.,8.,cad.Plane(origin=(10.,0.,-4.)))
        result=execute(frustum)
        self.assert_contact(frustum,result.shape.solids()[-1],cad.GeomType.CONE)

    def test_partial_coverage_and_nonmonotone_curve_refuse(self):
        small=cad.Solid.make_cylinder(1.5,8.,cad.Plane(origin=(9.,0.,-4.)))
        with self.assertRaisesRegex(ValueError,'fully separate|full advancing'):
            execute(small)
        line=cad.Edge.make_line((0.,0.,0.),(1.,0.,0.))
        with self.assertRaisesRegex(ValueError,'folds back'):
            execute(cylinder(),line)
        crossing=cad.Edge.make_bezier((0.,-2.,0.),(-1.,5.,0.),(-1.,-5.,0.),(0.,2.,0.))
        with self.assertRaisesRegex(ValueError,'folds back'):
            execute(cylinder(),crossing)

    def test_graph_archive_edit_preserves_target_and_result_identity(self):
        body=cylinder()
        other=cad.Solid.make_box(2,2,2,cad.Plane((30.,0.,0.)))
        stock=Feature.create('Stock','frozen_body',{'brep':encode_body(cad.Part([body,other]))})
        frame=Feature.create('Plane','datum_plane',{})
        entity={'type':'nurbs','points':['A','B','C'],'degree':2,'knots':[0.]*3+[1.]*3,'weights':[1.,1.,1.]}
        sketch=Feature.create('Sketch','planar_sketch',{'points':{'A':[0.,-2.],'B':[-2.,0.],'C':[0.,2.]},
                               'entities':[entity]},frame.id)
        prefix=FeatureGraph([stock,frame,sketch],{'wall':1.})
        names=prefix.body_names[stock.id]
        rib=Feature.create('Rib','rib',{'curves':[[sketch.id,sketch_curve_name(entity,0)]],
                    'thickness':'wall','operation':'new_body','to_next':True,'flip':False,'angle':0.,
                    'reinforcement':{'wall':'center','target':names[0],ROUND_RIB_STOP:True}},stock.id)
        graph=prefix.inserting(3,[rib])
        self.assertEqual(graph.body_names[rib.id][:2],names)
        initial=graph.latest_solid.solids()[-1].volume
        with TemporaryDirectory() as loc:
            path=Path(loc,'round-rib.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),ROUND_RIB_STOP_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertAlmostEqual(loaded.latest_solid.solids()[-1].volume,initial)
        loaded.set_parameters({'wall':1.5})
        self.assertAlmostEqual(loaded.latest_solid.solids()[-1].volume,initial*1.5,places=5)
        self.assertTrue(loaded.latest_solid.solids()[1].is_same(loaded.results[stock.id].solids()[1]))
        self.assertEqual(loaded.body_names[rib.id],graph.body_names[rib.id])

    def test_dialog_preview_cancel_and_timeline_setting(self):
        from unittest.mock import Mock
        from PySide6 import QtCore,QtWidgets
        from UI.main.reinforcement_dialog import ReinforcementDialog
        from UI.model.ActionManager import ActionManager

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        stock=Feature.create('Stock','frozen_body',{'brep':encode_body(cylinder())})
        plane=Feature.create('Plane','datum_plane',{})
        entity={'type':'nurbs','points':['A','B','C'],'degree':2,'knots':[0.]*3+[1.]*3,'weights':[1.,1.,1.]}
        curve=Feature.create('Rib profile','planar_sketch',{'points':{'A':[0.,-2.],'B':[-2.,0.],'C':[0.,2.]},
                               'entities':[entity]},plane.id)
        graph=FeatureGraph([stock,plane,curve])
        manager=ActionManager(None)
        manager.parametric_graph=graph
        manager.plotter=Mock()
        manager.plotter.actors={'main_part':Mock()}
        manager.plotter.add_mesh.side_effect=lambda *a,**kw:Mock()
        manager.selected_sketch_operation_inputs=Mock(return_value=([],[(curve.id,sketch_curve_name(entity,0))]))
        manager.selected_body_index=Mock(return_value=0)
        dialog=ReinforcementDialog(manager,'rib')
        self.addCleanup(dialog.deleteLater)
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_body'))
        dialog.extent.setCurrentIndex(dialog.extent.findData(True))
        dialog.timer.stop()
        dialog.refresh()
        self.assertTrue(dialog.round_stop.isChecked())
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIs(manager.parametric_graph,graph)
        self.assertTrue(dialog.parameters()['reinforcement'][ROUND_RIB_STOP])
        candidate=dialog.candidate
        dialog.show_result_preview.setChecked(False)
        self.assertIsNone(dialog._result_actor)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume,candidate.latest_solid.volume)
        dialog.show_result_preview.setChecked(True)
        self.assertIsNotNone(dialog._result_actor)
        feature=candidate.features[-1]
        dialog.round_stop.setChecked(False)
        dialog.timer.stop()
        dialog.refresh()
        self.assertFalse(dialog.ok.isEnabled())
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)
        manager.parametric_graph=candidate
        edit=ReinforcementDialog(manager,'rib',editing=feature)
        self.addCleanup(edit.deleteLater)
        self.assertTrue(edit.round_stop.isChecked())
        self.assertTrue(edit.ok.isEnabled(),edit.message.text())
        edit.fields['thickness'].setValue(1.5)
        edit.timer.stop()
        edit.refresh()
        self.assertGreater(edit.result_shape.volume,candidate.latest_solid.volume)
        edit.accept()
        self.assertEqual(edit.result(),QtWidgets.QDialog.DialogCode.Accepted)
        self.assertEqual(edit.candidate.features[-1].id,feature.id)
        self.assertTrue(edit.candidate.features[-1].parameters['reinforcement'][ROUND_RIB_STOP])
