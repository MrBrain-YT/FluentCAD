"""Refit exact bore walls and both stock ends against the same source."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from PySide6 import QtWidgets

from UI.main.offset_face_sets_dialog import OffsetFaceSetsDialog
from UI.model.feature_graph import Feature
from UI.model.offset_cylindrical_passages import (
    CYLINDRICAL_BORE_CAP_OFFSET, CYLINDRICAL_BORE_CAP_OFFSET_ARCHIVE, CYLINDRICAL_PASSAGE_OFFSET,
)
from UI.model.offset_face_sets import offset_face_sets, pack_offset_sets
from UI.model.round_surface_support import support_of
from UI.model.snapshot import load_snapshot,save_snapshot
from test_offset_cylindrical_passages import analytic_volume,bore_faces,frozen_graph,pierced
from test_offset_tapered_passages import end_caps,stock
from test_planar_patch_surface import _brep
import test_zz_offset_face_sets as viewport_fixture


def index_of(shape, edge_or_face):
    return next(i for i,face in enumerate(shape.faces()) if face.is_same(edge_or_face))


def caps_near(part, pose=cad.Location()):
    normal=(cad.Vertex(0.,0.,1.).moved(pose).center()-cad.Vertex(0.,0.,0.).moved(pose).center()).normalized()
    faces=[face for face in part.faces() if face.geom_type==cad.GeomType.PLANE and face.inner_wires()
           and abs(face.normal_at().dot(normal))>1.-1.e-9]
    return tuple(sorted(faces,key=lambda face:face.center().dot(normal)))


class BoreAndCapGeometryTest(unittest.TestCase):
    def test_move_both_caps_and_two_bores_with_one_review_under_rigid_pose(self):
        for pose in (cad.Location(),cad.Pos(-12.,9.,8.)*cad.Rot(19.,23.,31.)):
            part=pierced().moved(pose)
            raw=_brep(part)
            low,high=caps_near(part,pose)
            indices=bore_faces(part,pose)
            rows=(((indices[0][0],),.35),((index_of(part,high),),1.2),
                  ((index_of(part,low),),-.4),((indices[1][0],),-.45))
            for order in (rows,tuple(reversed(rows))):
                result,touched=offset_face_sets(part,order,bore_caps=True)
                self.assertEqual(touched,(0,))
                transformed=bore_faces(result,pose)
                self.assertAlmostEqual(result.volume,analytic_volume((1.,2.25,1.25),6.8),places=6)
                for slot,radius in enumerate((1.,2.25,1.25)):
                    self.assertAlmostEqual(transformed[slot][1].base_radius,radius)
                    self.assertAlmostEqual(transformed[slot][1].end-transformed[slot][1].start,6.8)
                for cap,z in zip(caps_near(result,pose),(.4,7.2),strict=True):
                    self.assertEqual(len(cap.inner_wires()),3)
                    point=cad.Vertex(0.,0.,z).moved(pose).center()
                    self.assertAlmostEqual((point-cap.center()).dot(cap.normal_at()),0.,places=7)
            self.assertEqual(_brep(part),raw)

    def test_resized_eccentric_bore_keeps_unselected_stepped_conical_passage(self):
        source=stock().solids()[0]
        _,cap=end_caps(source)
        bore=next(i for i,f in enumerate(source.faces()) if f.geom_type==cad.GeomType.CYLINDER
                  and math.isclose(support_of(f).base_radius,.75))
        result,_=offset_face_sets(source,(((bore,),-.35),((index_of(source,cap),),1.2)),bore_caps=True)
        desired=stock(0.,11.2).solids()[0]
        # Independent expected stock: enlarge the neighboring bore using a
        # new exact tool while leaving the original stepped passage intact.
        tool=cad.Solid.make_cylinder(1.1,14.,cad.Plane(origin=(6.,1.,-1.)))
        expected=desired.cut(tool).solids()[0]
        overlap=cad.Compound(BRepAlgoAPI_Common(expected.wrapped,result.wrapped).Shape()).volume
        self.assertAlmostEqual(overlap,expected.volume,places=6)
        self.assertAlmostEqual(result.volume,expected.volume,places=6)
        taper,=tuple(f for f in result.faces() if f.geom_type==cad.GeomType.CONE)
        radii=sorted(edge.radius for edge in taper.edges() if edge.geom_type==cad.GeomType.CIRCLE)
        self.assertAlmostEqual(radii[0],1.6)
        self.assertAlmostEqual(radii[1],1.6+.2*(11.2-5.))

    def test_crossed_caps_taper_transition_and_non_caps_never_apply_partially(self):
        part=pierced()
        raw=_brep(part)
        low,high=caps_near(part)
        side=next(f for f in part.faces() if f.geom_type==cad.GeomType.PLANE and f.normal_at().X>.99)
        wall=((bore_faces(part)[0][0],),.15)
        for rows,reason in (
            ((wall,((index_of(part,low),),-3.),((index_of(part,high),),-3.1)),'cross or collapse'),
            ((wall,((index_of(part,side),),.3)),'no reviewed through passages'),
            ((wall,),'one or both stock end caps'),
        ):
            with self.subTest(rows=rows),self.assertRaisesRegex(ValueError,reason):
                offset_face_sets(part,rows,bore_caps=True)
            self.assertEqual(_brep(part),raw)
        mixed=stock().solids()[0]
        _,top=end_caps(mixed)
        straight=next(i for i,f in enumerate(mixed.faces()) if f.geom_type==cad.GeomType.CYLINDER
                      and math.isclose(support_of(f).base_radius,.75))
        with self.assertRaises(ValueError):
            offset_face_sets(mixed,(((straight,),-.1),((index_of(mixed,top),),-6.1)),bore_caps=True)

    def test_bore_only_recipe_cannot_accept_a_cap_and_combined_archive_is_distinct(self):
        graph,source=frozen_graph()
        part=graph.latest_solid
        _,cap=caps_near(part)
        wall=bore_faces(part)[0][0]
        rows=(((wall,),'a',False),((index_of(part,cap),),'2*a',False))
        trial=pack_offset_sets(part,source.id,graph.body_names[source.id],rows,cylindrical_passages=True)
        invalid=Feature.create('Wrong recipe','press_pull',trial,source.id)
        with self.assertRaisesRegex(ValueError,'complete cylindrical bore'):
            graph.inserting(len(graph.features),[invalid])
        recipe=pack_offset_sets(part,source.id,graph.body_names[source.id],rows,bore_caps=True)
        self.assertNotIn(CYLINDRICAL_PASSAGE_OFFSET,recipe)
        self.assertIs(recipe[CYLINDRICAL_BORE_CAP_OFFSET],True)
        step=Feature.create('Move upper cap and resize left bore','press_pull',recipe,source.id)
        built=graph.inserting(len(graph.features),[step])
        self.assertEqual(built.body_names[step.id],graph.body_names[source.id])
        self.assertAlmostEqual(built.latest_solid.volume,analytic_volume((1.,1.8,1.25),6.7)+60.)
        with TemporaryDirectory() as loc:
            file=Path(loc,'BoresAndCap.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id).parameters,recipe)
            loaded.set_parameters({'a':'.55 mm','b':'-.45 mm'})
            self.assertAlmostEqual(loaded.latest_solid.volume,analytic_volume((.8,1.8,1.25),7.1)+60.)
            with ZipFile(file) as previous:
                records={name:previous.read(name) for name in previous.namelist()}
            meta=json.loads(records['manifest.json'])
            self.assertEqual(meta['version'],CYLINDRICAL_BORE_CAP_OFFSET_ARCHIVE)
            meta['version']-=1
            records['manifest.json']=json.dumps(meta)
            with ZipFile(file,'w') as archive:
                for name,data in records.items():
                    archive.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'cylindrical bore-and-cap offset archive'):
                load_snapshot(file)


class BoreAndCapViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        viewport_fixture.IndependentFaceOffsetsViewportTest.setUp(self)

    def close_dialog(self):
        viewport_fixture.IndependentFaceOffsetsViewportTest.close_dialog(self)

    def dispose(self,panel):
        viewport_fixture.IndependentFaceOffsetsViewportTest.close_and_dispose(self,panel)

    def test_adding_a_cap_switches_recipe_and_keeps_old_geometry_until_apply(self):
        owner,manager=self.owner,self.owner.action_manager
        baseline,_=frozen_graph()
        manager.install_parametric_graph(baseline)
        before=manager.parametric_graph.to_data()
        undo=len(manager.graph_undo)
        shape=manager.current_part
        _,high=caps_near(shape)
        wall=bore_faces(shape)[0][0]
        manager.selected_face_ids={wall}
        manager.selected_face_id=wall
        panel=owner.open_offset_face_sets()
        self.assertIsInstance(panel,OffsetFaceSetsDialog)
        self.addCleanup(self.dispose,panel)
        panel.cylindrical_passages.setChecked(True)
        panel.distance.setValue(.35)
        panel.review()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIn(CYLINDRICAL_PASSAGE_OFFSET,panel.candidate.features[-1].parameters)
        panel.add_set()
        with patch.object(manager,'_get_face_under_mouse',return_value=(index_of(shape,high),None)):
            manager._on_click()
        panel.distance.setValue(1.2)
        panel.review()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIn(CYLINDRICAL_BORE_CAP_OFFSET,panel.candidate.features[-1].parameters)
        self.assertFalse(panel.preview_actor.GetPickable())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        panel.ok.click()
        step=manager.parametric_graph.features[-1]
        self.assertIn(CYLINDRICAL_BORE_CAP_OFFSET,step.parameters)
        self.assertEqual(len(manager.graph_undo),undo+1)
        self.assertAlmostEqual(manager.current_part.volume,analytic_volume((1.,1.8,1.25),7.2)+60.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
        self.assertTrue(manager.redo_solid())
        edit=owner.edit_feature_settings(manager.parametric_graph.features[-1])
        self.assertIsInstance(edit,OffsetFaceSetsDialog)
        self.addCleanup(self.dispose,edit)
        self.assertTrue(edit.cylindrical_passages.isChecked())
        edit.select_set(1)
        self.assertAlmostEqual(edit.distance.value(),1.2)
        edit.reject()
        self.assertEqual(manager.parametric_graph.features[-1],step)
