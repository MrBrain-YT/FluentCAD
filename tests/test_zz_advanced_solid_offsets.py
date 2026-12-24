"""Normal Offset Face on complete toroidal rings and pierced prismatic bodies."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep,_frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_prismatic_side_walls import stock,wall
from UI.model.advanced_solid_offsets import (
    ADVANCED_SOLID_OFFSETS,ADVANCED_SOLID_OFFSETS_VERSION,PRISMATIC_OFFSET_PROFILE,
    offset_closed_torus,offset_prismatic_side_and_cap_sets,
)
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.offset_face_sets import offset_face_sets,pack_offset_sets
from UI.model.snapshot import load_snapshot,save_snapshot


def torus():
    return cad.Solid.make_torus(10.,3.,plane=cad.Plane(origin=(48.,0.,5.),z_dir=(1.,2.,3.)))


def tube_support(model):
    face,=(f for f in model.faces() if f.geom_type==cad.GeomType.TORUS)
    return BRepAdaptor_Surface(face.wrapped).Torus()


class AdvancedOffsetTest(unittest.TestCase):
    def test_exact_torus_minor_offset_preserves_axis_major_radius_and_input(self):
        body=torus()
        old=tube_support(body)
        before=_brep(body)
        for offset in (-1.25,1.8):
            with self.subTest(offset=offset):
                result=offset_closed_torus(body,body.faces()[0],offset)
                support=tube_support(result)
                self.assertAlmostEqual(support.MajorRadius(),old.MajorRadius())
                self.assertAlmostEqual(support.MinorRadius(),old.MinorRadius()+offset)
                self.assertAlmostEqual(cad.Vector(support.Axis().Direction().Coord()).cross(
                    cad.Vector(old.Axis().Direction().Coord())).length,0.)
                self.assertEqual(support.Location().Coord(),old.Location().Coord())
                self.assertAlmostEqual(result.volume,2.*math.pi**2*10.*(3.+offset)**2,places=6)
        for invalid in (-3.,7.):
            with self.assertRaisesRegex(ValueError,'pinch|zero'):
                offset_closed_torus(body,body.faces()[0],invalid)
        self.assertEqual(_brep(body),before)

    def test_one_side_and_two_caps_share_pierced_profile_without_convex_hull(self):
        body=stock()
        low,high=sorted((f for f in body.faces() if f.inner_wires()),key=lambda f:f.center().Z)
        edited=offset_prismatic_side_and_cap_sets(body,[(wall(body),2.),(low,1.5),(high,-2.)])
        self.assertAlmostEqual(edited.bounding_box().min.Z,-1.5)
        self.assertAlmostEqual(edited.bounding_box().max.Z,8.)
        self.assertAlmostEqual(edited.bounding_box().max.X,10.)
        self.assertAlmostEqual(edited.volume,(208.-math.pi)*9.5,places=6)
        self.assertFalse(edited.is_inside((-4.,-4.,4.)))
        self.assertFalse(edited.is_inside((4.,4.,4.)))
        self.assertTrue(edited.is_inside((9.,-4.,4.)))

    def test_same_operation_offsets_torus_and_standard_box_without_prism_flag(self):
        model=cad.Part([torus(),cad.Solid.make_box(4.,4.,4.)])
        rings=next(i for i,f in enumerate(model.faces()) if f.geom_type==cad.GeomType.TORUS)
        cap=next(i for i,f in enumerate(model.faces()) if f.geom_type==cad.GeomType.PLANE and f.normal_at().Z>.999)
        result,touched=offset_face_sets(model,[([rings],1.),([cap],2.)],advanced=True)
        self.assertEqual(touched,(0,1))
        self.assertAlmostEqual(result.solids()[1].volume,96.)
        self.assertAlmostEqual(tube_support(result).MinorRadius(),4.)

    def test_archive_roundtrip_prismatic_offset_formula_retains_names(self):
        root=_frozen(stock(),torus())
        graph=FeatureGraph([root],{'platedistance':'2 mm'})
        names=graph.body_names[root.id]
        source=graph.latest_solid
        side=next(i for i,f in enumerate(source.faces()) if f.is_same(wall(source)))
        ring=next(i for i,f in enumerate(source.faces()) if f.geom_type==cad.GeomType.TORUS)
        args=pack_offset_sets(source,root.id,names,[([side],'platedistance',False),([ring],1.,False)],
                              advanced=True,prismatic=True)
        feature=Feature.create('Reviewed walls and ring','press_pull',args,root.id)
        built=graph.inserting(1,[feature])
        built.set_parameters({'platedistance':'3 mm'})
        self.assertEqual(built.body_names[feature.id],names)
        self.assertAlmostEqual(built.latest_solid.solids()[0].volume,(216.-math.pi)*10.,places=6)
        with TemporaryDirectory() as work:
            path=Path(work)/'Independent native offsets.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files={name:archive.read(name) for name in archive.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],ADVANCED_SOLID_OFFSETS_VERSION)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(restored.body_names[feature.id],names)
            self.assertAlmostEqual(tube_support(restored.latest_solid).MinorRadius(),4.)
            manifest['version']-=1
            files['manifest.json']=json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'advanced solid Offset Face archive'):
                load_snapshot(path,include_feature_graph=True)


class AdvancedOffsetViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self,dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        if dialog is not None:
            dispose_viewport_test_widget(dialog)

    def test_native_offset_sets_prismatic_branch_stays_associative(self):
        root=_frozen(stock())
        graph=FeatureGraph([root])
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        source=manager.current_part
        i=next(i for i,f in enumerate(source.faces()) if f.is_same(wall(source)))
        manager.selected_face_ids={i}
        manager.selected_face_id=i
        panel=owner.open_offset_face_sets()
        self.addCleanup(self.close_owned,panel)
        before_source=_brep(source)
        panel.distance.setValue(2.)
        panel.review()
        # With the original outward orientation retained on the copied face,
        # ordinary offset also proves this wall as a finite axial end.
        # It must preserve the bore and must not silently enable profile mode.
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        standard=panel.candidate.features[-1]
        self.assertNotIn(PRISMATIC_OFFSET_PROFILE,standard.parameters)
        self.assertNotIn(ADVANCED_SOLID_OFFSETS,standard.parameters)
        self.assertAlmostEqual(panel.result_shape.bounding_box().max.X,10.)
        self.assertAlmostEqual(panel.result_shape.volume,(208.-math.pi)*10.,places=6)
        self.assertFalse(panel.result_shape.is_inside((-4.,-4.,4.)))
        self.assertTrue(panel.result_shape.is_inside((9.,-4.,4.)))
        self.assertEqual(_brep(source),before_source)
        panel.advanced.setChecked(True)
        panel.review()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIs(manager.current_part,source)
        self.assertAlmostEqual(panel.result_shape.volume,(208.-math.pi)*10.,places=6)
        panel.ok.click()
        step=manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[ADVANCED_SOLID_OFFSETS])
        self.assertTrue(step.parameters[PRISMATIC_OFFSET_PROFILE])
        editor=owner.open_offset_face_sets(editing=step)
        self.addCleanup(self.close_owned,editor)
        self.assertTrue(editor.advanced.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
