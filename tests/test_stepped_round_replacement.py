import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.stepped_round_offsets import (
    replace_stepped_round_stock,STEPPED_ROUND_REPLACEMENT,STEPPED_ROUND_REPLACEMENT_ARCHIVE,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_round_face_modifications import _brep,_frozen
from test_stepped_round_offsets import turned,face_at,frustum
from test_sheet_base_flange import archive_version


def conical_tool(plane=cad.Plane.XY,height=4.):
    return next(face for face in cad.Solid.make_cone(4.5,4.5+.125*height,height,plane).faces()
                if face.geom_type==cad.GeomType.CONE)


def selections(body,plane=cad.Plane.XY):
    old=body.faces()[face_at(body,cad.GeomType.CYLINDER,radius=4.)]
    shoulder=body.faces()[face_at(body,cad.GeomType.PLANE,station=4.,plane=plane)]
    return old,shoulder


class SteppedRoundReplacementTest(unittest.TestCase):
    def assert_replaced(self,result,plane=cad.Plane.XY):
        cones=[face for face in result.faces() if face.geom_type==cad.GeomType.CONE]
        self.assertEqual(len(cones),2)
        stations=[round((f.center()-plane.origin).dot(plane.z_dir),6) for f in result.faces()
                  if f.geom_type==cad.GeomType.PLANE]
        self.assertEqual(sorted(stations),[0.,3.,8.,14.])
        expected=frustum(3.,4.5,4.875)+math.pi*6.**2*7.+frustum(4.,6.,5.)-math.pi*2.**2*6.
        self.assertAlmostEqual(result.volume,expected,places=6)

    def test_exact_cylinder_to_cone_and_perpendicular_shoulder_replacement(self):
        for plane in (cad.Plane.XY,cad.Plane((3.,7.,11.),z_dir=(.2,.4,1.))):
            body=turned(plane)
            before=_brep(body)
            old,shoulder=selections(body,plane)
            replacement=conical_tool(plane)
            target=cad.Plane(plane.origin+plane.z_dir*3.,z_dir=plane.z_dir)
            result=replace_stepped_round_stock(body,[(old,replacement,False),(shoulder,target,True)])
            self.assertTrue(result.is_valid)
            self.assertEqual(len(result.faces()),len(body.faces()))
            self.assert_replaced(result,plane)
            self.assertEqual(_brep(body),before)
            reverse=replace_stepped_round_stock(body,[(shoulder,target,True),(old,replacement,False)])
            self.assertAlmostEqual(result.volume,reverse.volume,places=6)

    def test_finite_coverage_and_extend_preserve_exact_replacement_slope(self):
        body=turned()
        old,_=selections(body)
        short=conical_tool(height=2.)
        with self.assertRaisesRegex(ValueError,'finite replacement face'):
            replace_stepped_round_stock(body,[(old,short,False)])
        result=replace_stepped_round_stock(body,[(old,short,True)])
        slopes=sorted(round(abs(math.tan(BRepAdaptor_Surface(face.wrapped,True).Cone().SemiAngle())),6)
                      for face in result.faces() if face.geom_type==cad.GeomType.CONE)
        self.assertEqual(slopes,[.125,.25])

    def test_misaligned_axis_or_collapsed_shoulder_are_refused(self):
        body=turned()
        old,shoulder=selections(body)
        wrong=conical_tool(cad.Plane((1.,0.,0.)))
        with self.assertRaisesRegex(ValueError,'shared axis'):
            replace_stepped_round_stock(body,[(old,wrong,True)])
        with self.assertRaisesRegex(ValueError,'perpendicular'):
            replace_stepped_round_stock(body,[(shoulder,cad.Plane((0.,0.,3.),z_dir=(0.,1.,1.)),True)])
        with self.assertRaisesRegex(ValueError,'reverse|collapse'):
            replace_stepped_round_stock(body,[(shoulder,cad.Plane((0.,0.,-2.)),True)])

    def test_associated_groups_replay_named_surface_and_plane_version(self):
        body=turned()
        tool=cad.Solid.make_cone(4.5,5.,4.)
        stock=_frozen(body,tool)
        target_plane=Feature.create('New shoulder','datum_plane',{'origin':[0.,0.,3.]})
        graph=FeatureGraph([stock,target_plane])
        shape=graph.latest_solid
        names=graph.body_names[stock.id]
        old=next(i for i,f in enumerate(shape.faces()) if f.is_same(selections(shape.solids()[0])[0]))
        shoulder=next(i for i,f in enumerate(shape.faces()) if f.is_same(selections(shape.solids()[0])[1]))
        cone=next(i for i,f in enumerate(shape.faces()) if any(f.is_same(g) for g in shape.solids()[1].faces()) and f.geom_type==cad.GeomType.CONE)
        def ref(i):
            return {**make_reference(stock.id,shape,'face',i,names,body_frame=True),'track_survivors':False}
        params={STEPPED_ROUND_REPLACEMENT:True,'replacement_sets':[
                    {'target_faces':[ref(old)],'replacement':{'kind':'face','reference':ref(cone)},'extend_replacement':True},
                    {'target_faces':[ref(shoulder)],'replacement':{'kind':'plane','feature_id':target_plane.id},'extend_replacement':True}]}
        step=Feature.create('Turned replacement','replace_face',params,stock.id)
        built=graph.inserting(2,[step])
        self.assert_replaced(built.latest_solid.solids()[0])
        self.assertTrue(built.latest_solid.solids()[1].is_same(shape.solids()[1]))
        self.assertEqual(built.body_names[step.id],names)
        with TemporaryDirectory() as loc:
            path=Path(loc,'replace-turn.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),STEPPED_ROUND_REPLACEMENT_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        loaded.edit(target_plane.id,parameters={'origin':[0.,0.,3.5]})
        self.assertFalse(loaded.blocked)
        self.assertIn(3.5,[round(f.center().Z,6) for f in loaded.latest_solid.solids()[0].faces()
                           if f.geom_type==cad.GeomType.PLANE])
        self.assertIn(step.id,loaded.with_suppression([target_plane.id],True).blocked)

    def test_native_replace_face_panel_independent_turned_sets_reopen_undo(self):
        from unittest.mock import patch
        from PySide6 import QtWidgets
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        stock=_frozen(turned(),cad.Solid.make_cone(4.5,5.,4.))
        target_plane=Feature.create('New shoulder','datum_plane',{'origin':[0.,0.,3.]})
        graph=FeatureGraph([stock,target_plane])
        manager.install_parametric_graph(graph,reset_history=True)
        shape=manager.current_part
        old,shoulder=selections(shape.solids()[0])
        old_id,shoulder_id=(next(i for i,f in enumerate(shape.faces()) if f.is_same(face))
                            for face in (old,shoulder))
        cone_id=next(i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.CONE
                     and any(f.is_same(g) for g in shape.solids()[1].faces()))
        manager.selected_face_ids={old_id}
        manager.selected_face_id=old_id
        panel=owner.open_face_edit('replace_face')
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.stepped_round.setChecked(True)
        panel.replacement.setCurrentIndex(panel.replacement.findData('pick_face'))
        with patch.object(manager,'_get_face_under_mouse',return_value=(cone_id,None)):
            panel.scene_click()
        panel.extend.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        panel.set_list.add_button.click()
        with patch.object(manager,'_get_face_under_mouse',return_value=(shoulder_id,None)):
            panel.scene_click()
        panel.replacement.setCurrentIndex(panel.replacement.findData({'kind':'plane','feature_id':target_plane.id}))
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertEqual(len(panel.parameters()['replacement_sets']),2)
        self.assert_replaced(panel.result_shape.solids()[0])
        self.assertIs(manager.current_part,shape)
        panel.ok.click()
        feature=manager.parametric_graph.features[-1]
        self.assertTrue(feature.parameters[STEPPED_ROUND_REPLACEMENT])
        editor=owner.open_face_edit('replace_face',editing=feature)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.stepped_round.isChecked())
        self.assertEqual(len(editor.face_sets),2)
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
