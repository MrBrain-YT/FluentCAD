"""Exercise a native extrusion round slot through actual archive replay."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.exact_affine_sketch_section import EXACT_ROUND_SLOT_EXTRUDED_SECTION
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from UI.model.trim_extrusion_round_slot import (
    TRIM_EXTRUSION_ROUND_SLOT_ARCHIVE, TRIM_EXTRUSION_ROUND_SLOT_KIND, trim_extrusion_round_slot,
)
from test_exact_extruded_face_intersection import face_graph
from test_exact_round_slot_extruded_section import faces
from test_sheet_base_flange import archive_version


def slot_args(**updates):
    return {'u':.5,'v':-11.,'angle':0.,'length':.16,'radius':.07,**updates}


def slot_graph():
    graph,first,second,receiver=face_graph()
    slot=Feature.create('Exact extrusion round slot',TRIM_EXTRUSION_ROUND_SLOT_KIND,slot_args(),first.id)
    graph=graph.inserting(len(graph.features)-1,[slot])
    return graph,slot,second,receiver


def section(graph,slot,second,receiver):
    link,geometry=make_face_pair_intersection(
        slot.id,graph.results[slot.id],None,0,second.id,graph.results[second.id],None,0,exact_extruded=True)
    graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
    return link,geometry


def endpoints(geometry):
    return sorted(edge.position_at(t).X for _,edge in geometry for t in (0.,1.))


class TrimExtrusionRoundSlotTest(unittest.TestCase):
    def test_source_face_remains_untouched_and_orientation_placement_survive(self):
        raw,_=faces((3.,3.,3.,3.))
        baseline=trim_extrusion_round_slot(SurfaceBody(raw),slot_args(angle=25.)).face
        transform=cad.Pos(13.,-7.,5.)*cad.Rot(21.,-9.,37.)
        moved=-raw.moved(transform)
        result=trim_extrusion_round_slot(SurfaceBody(moved),slot_args(angle=25.)).face
        self.assertEqual(result.geom_type,cad.GeomType.EXTRUSION)
        self.assertEqual(result.wrapped.Orientation(),moved.wrapped.Orientation())
        self.assertTrue(result.wrapped.Location().IsEqual(moved.wrapped.Location()))
        self.assertEqual(len(result.inner_wires()),1)
        self.assertEqual(len(result.inner_wires()[0].edges()),4)
        self.assertAlmostEqual(result.area,baseline.area,places=6)
        self.assertFalse(raw.inner_wires())
        self.assertGreater(raw.area,baseline.area)
        for edge in baseline.inner_wires()[0].edges():
            for t in (.1,.5,.9):
                point=cad.Vertex(*edge.position_at(t)).moved(transform)
                self.assertLess(result.inner_wires()[0].distance_to(point),3.e-6)

    def test_parameter_validation_never_clips_a_crossing_slot_at_the_outline(self):
        raw,_=faces((3.,3.,3.,3.))
        body=SurfaceBody(raw)
        for params in (slot_args(radius=True),slot_args(angle=float('nan')),slot_args(length=0.),
                       slot_args(u=.04),slot_args(v=-.02),slot_args(radius=1.e-10)):
            with self.subTest(params=params),self.assertRaises(ValueError):
                trim_extrusion_round_slot(body,params)
        trimmed=trim_extrusion_round_slot(body,slot_args())
        with self.assertRaisesRegex(ValueError,'without openings'):
            trim_extrusion_round_slot(trimmed,slot_args(u=.7))
        with self.assertRaisesRegex(ValueError,'native extrusion'):
            trim_extrusion_round_slot(SurfaceBody(cad.Face.make_rect(2,2)),slot_args())

    def test_real_graph_round_trip_and_parametric_link_refresh(self):
        graph,slot,other,receiver=slot_graph()
        link,_=section(graph,slot,other,receiver)
        self.assertEqual(link['direction_mode'],EXACT_ROUND_SLOT_EXTRUDED_SECTION)
        self.assertEqual(feature_dependencies(graph.feature_step(receiver.id)),{slot.id,other.id,receiver.input_id})
        known=endpoints(graph.results[receiver.id].linked_edges)
        self.assertEqual(len(known),4)
        with TemporaryDirectory() as directory:
            path=Path(directory,'round-slot.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),TRIM_EXTRUSION_ROUND_SLOT_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),graph.to_data())
            self.assertEqual(endpoints(loaded.results[receiver.id].linked_edges),known)
            with ZipFile(path) as original:
                files={name:original.read(name) for name in original.namelist()}
            manifest=json.loads(files['manifest.json'])
            manifest['version']=TRIM_EXTRUSION_ROUND_SLOT_ARCHIVE-1
            files['manifest.json']=json.dumps(manifest)
            with ZipFile(path,'w') as downgraded:
                for name,data in files.items():
                    downgraded.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface archive'):
                load_snapshot(path,include_feature_graph=True)
        loaded.edit(slot.id,parameters=slot_args(v=-11.045))
        current=endpoints(loaded.results[receiver.id].linked_edges)
        self.assertEqual(len(current),4)
        self.assertGreater(current[1],known[1]+.01)
        self.assertGreater(current[2],known[2]+.01)
        loaded.edit(slot.id,parameters=slot_args(v=-2.))
        self.assertIn(link['id'],loaded.link_issues[receiver.id])
        loaded.edit(slot.id,parameters=slot_args())
        self.assertNotIn(receiver.id,loaded.link_issues)


class RoundSlotCommandTest(unittest.TestCase):
    def test_exact_face_command_reviews_then_commits_the_live_slot_link_once(self):
        from PySide6 import QtCore, QtTest, QtWidgets

        from UI.main.sketch_intersection_review import SketchIntersectionReview
        from test_exact_extruded_face_intersection import ExtrudedFaceIntersectionViewportTest
        from test_sketch_scene_constraints import SketchSceneConstraintsTest

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertIsNotNone(app)
        graph,slot,other,receiver=slot_graph()
        manager,_=SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner,errors=ExtrudedFaceIntersectionViewportTest.owner(self,manager)
        ExtrudedFaceIntersectionViewportTest.choose(self,owner,slot,other,second_title='Choose the Second Body')
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel=owner.sketch_modifier_panel
        exact=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactExtrusions')
        self.assertIsNotNone(exact)
        exact.setChecked(True)
        session=manager.sketch_modifier
        session._picked_source=lambda:0
        session._picked_target=lambda:0
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'],EXACT_ROUND_SLOT_EXTRUDED_SECTION)
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(),2)
        self.assertFalse(manager.history_edit_graph.results[receiver.id].linked_edges)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[receiver.id].linked_edges),2)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.history_edit_graph.results[receiver.id].linked_edges)
