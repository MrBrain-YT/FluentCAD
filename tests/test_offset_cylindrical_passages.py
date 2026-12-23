"""Simultaneous offsets of real eccentric bores preserve ownership and radius."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.offset_face_sets_dialog import OffsetFaceSetsDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.offset_cylindrical_passages import CYLINDRICAL_PASSAGE_OFFSET, CYLINDRICAL_PASSAGE_OFFSET_ARCHIVE
from UI.model.offset_face_sets import offset_face_sets, pack_offset_sets
from UI.model.round_surface_support import support_of
from UI.model.snapshot import load_snapshot, save_snapshot
from test_planar_patch_surface import _brep
import test_zz_offset_face_sets as viewport_fixture


CENTERS = ((-5.,0.),(1.,1.),(5.,-1.))
RADII = (1.35,1.8,1.25)
SIZE = (18.,12.,6.)


def pierced(*, blind=False, cone=False):
    stock=cad.Solid.make_box(*SIZE,plane=cad.Plane(origin=(-9.,-6.,0.)))
    tools=[]
    for i,((x,y),radius) in enumerate(zip(CENTERS,RADII,strict=True)):
        if i==0 and cone:
            tools.append(cad.Solid.make_cone(radius,radius+.6,8.,cad.Plane(origin=(x,y,-1.))))
        else:
            tools.append(cad.Solid.make_cylinder(radius,4. if i==0 and blind else 8.,
                                                 cad.Plane(origin=(x,y,3. if i==0 and blind else -1.))))
    return stock.cut(*tools).solids()[0]


def bore_faces(shape, transform=cad.Location()):
    result={}
    for i,face in enumerate(shape.faces()):
        if face.geom_type==cad.GeomType.CYLINDER:
            model=support_of(face)
            for k,(x,y) in enumerate(CENTERS):
                sample=cad.Vertex(x,y,0.).moved(transform).center()
                if (model.center-sample).cross(model.axis).length < 1.e-6:
                    result[k]=(i,model)
    return result


def frozen_graph():
    plate,other=pierced(),cad.Solid.make_box(3.,4.,5.,cad.Plane(origin=(20.,0.,0.)))
    step=Feature.create('Plate and fixture','frozen_body',{'brep':encode_body(cad.Part([plate,other]))})
    return FeatureGraph([step],{'a':'.35 mm','b':'-.45 mm'}),step


def reviewed(graph,source,rows=None):
    shape=graph.results[source.id]
    face=bore_faces(shape)
    rows=rows or [((face[0][0],),'a',False),((face[1][0],),'b',False)]
    args=pack_offset_sets(shape,source.id,graph.body_names[source.id],rows,cylindrical_passages=True)
    return Feature.create('Separate bore offsets','press_pull',args,source.id)


def analytic_volume(radii, height=6.):
    return SIZE[0]*SIZE[1]*height-math.pi*height*sum(r*r for r in radii)


class OffsetNativeCylindricalPassagesTest(unittest.TestCase):
    def test_two_distinct_cylindrical_axes_and_neighbouring_untouched_opening(self):
        for pose in (cad.Location(),cad.Pos(8.,-13.,4.)*cad.Rot(23.,-17.,49.)):
            with self.subTest(pose=pose):
                stock=pierced().moved(pose)
                before=_brep(stock)
                face=bore_faces(stock,pose)
                rows=(((face[0][0],),.35),((face[1][0],),-.45))
                result,touched=offset_face_sets(stock,rows,cylindrical_passages=True)
                self.assertEqual(touched,(0,))
                want=(1.,2.25,1.25)
                self.assertAlmostEqual(result.volume,analytic_volume(want),places=6)
                self.assertAlmostEqual(stock.volume,analytic_volume(RADII),places=6)
                self.assertEqual(_brep(stock),before)
                found=bore_faces(result,pose)
                self.assertCountEqual(found.keys(),(0,1,2))
                for i,radius in enumerate(want):
                    self.assertAlmostEqual(found[i][1].base_radius,radius)
                    self.assertAlmostEqual(found[i][1].end-found[i][1].start,6.)
                caps=[f for f in result.faces() if len(f.inner_wires())==3]
                self.assertEqual(len(caps),2)

    def test_collapse_neighbour_collision_and_outer_breakthrough_fail_untouched(self):
        stock=pierced()
        face=bore_faces(stock)
        before=_brep(stock)
        for rows,reason in (
            (((0,1.35),),'would close'),
            (((1,-2.),),'would touch'),
            (((2,-3.),),'break through'),
            (((0,-1.5),(1,-1.5)),'would touch'),
        ):
            with self.subTest(rows=rows),self.assertRaisesRegex(ValueError,reason):
                offset_face_sets(stock,[((face[i][0],),value) for i,value in rows],cylindrical_passages=True)
            self.assertEqual(_brep(stock),before)

    def test_blind_conic_and_exterior_are_never_treated_as_complete_cylindrical_bores(self):
        for stock,index in ((pierced(blind=True),0),(pierced(cone=True),1)):
            with self.subTest(index=index):
                face=next(i for i,f in enumerate(stock.faces())
                          if f.geom_type==cad.GeomType.CONE) if index else bore_faces(stock)[0][0]
                with self.assertRaises(ValueError):
                    offset_face_sets(stock,[((face,),.2)],cylindrical_passages=True)
        cylinder=cad.Solid.make_cylinder(4.,6.)
        index=next(i for i,f in enumerate(cylinder.faces()) if f.geom_type==cad.GeomType.CYLINDER)
        with self.assertRaises(ValueError):
            offset_face_sets(cylinder,[((index,),.2)],cylindrical_passages=True)

    def test_recipe_archive_and_parameters_keep_body_names_and_fixture_brep(self):
        graph,source=frozen_graph()
        step=reviewed(graph,source)
        original_fixture=graph.latest_solid.solids()[1]
        built=graph.inserting(len(graph.features),[step])
        self.assertEqual(built.body_names[step.id],graph.body_names[source.id])
        self.assertEqual(_brep(built.latest_solid.solids()[1]),_brep(original_fixture))
        self.assertAlmostEqual(built.latest_solid.volume,analytic_volume((1.,2.25,1.25))+60.)
        with TemporaryDirectory() as loc:
            file=Path(loc,'CylindricalPassages.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id).parameters,step.parameters)
            loaded.set_parameters({'a':'.2 mm','b':'-.3 mm'})
            self.assertAlmostEqual(loaded.latest_solid.volume,analytic_volume((1.15,2.1,1.25))+60.)
            checkpoint=loaded.to_data()
            with self.assertRaisesRegex(ValueError,'would close'):
                loaded.set_parameters({'a':'3 mm','b':'-.3 mm'})
            self.assertEqual(loaded.to_data(),checkpoint)
            with ZipFile(file) as previous:
                records={name:previous.read(name) for name in previous.namelist()}
            meta=json.loads(records['manifest.json'])
            self.assertEqual(meta['version'],CYLINDRICAL_PASSAGE_OFFSET_ARCHIVE)
            meta['version']-=1
            records['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in records.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'cylindrical passage offset archive'):
                load_snapshot(file)


class OffsetNativeCylindricalPassagesViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        viewport_fixture.IndependentFaceOffsetsViewportTest.setUp(self)

    def close_dialog(self):
        viewport_fixture.IndependentFaceOffsetsViewportTest.close_dialog(self)

    def test_explicit_mode_preview_cancel_apply_edit_and_one_undo(self):
        owner,manager=self.owner,self.owner.action_manager
        baseline,_=frozen_graph()
        manager.install_parametric_graph(baseline)
        source=manager.parametric_graph
        before=source.to_data()
        base_undo = len(manager.graph_undo)
        indices=bore_faces(manager.current_part)

        def open_and_review():
            manager.selected_face_ids={indices[0][0]}
            manager.selected_face_id=indices[0][0]
            panel=owner.open_offset_face_sets()
            self.assertIsInstance(panel,OffsetFaceSetsDialog)
            self.addCleanup(viewport_fixture.IndependentFaceOffsetsViewportTest.close_and_dispose,self,panel)
            panel.advanced.setChecked(True)
            panel.cylindrical_passages.setChecked(True)
            self.assertFalse(panel.advanced.isChecked())
            self.assertFalse(panel.stepped_round.isChecked())
            self.assertFalse(panel.tapered_passages.isChecked())
            panel.distance.setValue(.35)
            panel.add_set()
            with patch.object(manager,'_get_face_under_mouse',return_value=(indices[1][0],None)):
                manager._on_click()
            panel.distance.setValue(-.45)
            panel.review()
            self.assertTrue(panel.ok.isEnabled(),panel.message.text())
            self.assertIsNotNone(panel.preview_actor)
            self.assertFalse(panel.preview_actor.GetPickable())
            self.assertEqual(manager.parametric_graph.to_data(),before)
            return panel

        panel=open_and_review()
        panel.reject()
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertEqual(len(manager.graph_undo),base_undo)
        self.assertNotIn('offset_face_sets_preview',manager.plotter.actors)
        panel=open_and_review()
        panel.ok.click()
        step=manager.parametric_graph.features[-1]
        self.assertIs(step.parameters[CYLINDRICAL_PASSAGE_OFFSET],True)
        self.assertEqual(len(manager.graph_undo),base_undo+1)
        self.assertAlmostEqual(manager.current_part.volume,analytic_volume((1.,2.25,1.25))+60.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertTrue(manager.redo_solid())
        edit=owner.edit_feature_settings(manager.parametric_graph.features[-1])
        self.assertIsInstance(edit,OffsetFaceSetsDialog)
        self.addCleanup(viewport_fixture.IndependentFaceOffsetsViewportTest.close_and_dispose,self,edit)
        self.assertTrue(edit.cylindrical_passages.isChecked())
        self.assertAlmostEqual(edit.distance.value(),.35)
        edit.select_set(1)
        self.assertAlmostEqual(edit.distance.value(),-.45)
        edit.distance.setValue(-.2)
        edit.accept()
        self.assertEqual(manager.parametric_graph.features[-1].id,step.id)
        self.assertAlmostEqual(manager.current_part.volume,analytic_volume((1.,2.,1.25))+60.)
