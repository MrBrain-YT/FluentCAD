"""Certified world-station reduction also respects the two finite axial trims."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve
from scipy.optimize import brentq
from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.exact_affine_sketch_section import (
    EXACT_COMPOSED_EXTRUDED_SECTION, EXACT_REDUCED_EXTRUDED_SECTION, EXACT_REDUCED_EXTRUDED_SECTION_ARCHIVE,
    SketchStationLawMismatch, exact_extruded_face_intersection,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRUDE_SURFACE_KIND, SPLINE_SURFACE_EXTRUDE
from test_exact_native_chart_extruded_section import native_endpoints
from test_exact_reduced_sketch_section import ordinate, plan_curve, registered_fixture
from test_spline_projection_openings import with_native_polygon_hole
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as section_fixture


def raised_curve():
    return cad.Edge.make_bezier((1.,0.,0.),(3.,0.,4.),(5.,0.,4.),(11.,0.,0.),
                                weights=(1.,.7,1.8,1.2))


def finite_pair():
    a = cad.Face.extrude(plan_curve().translate((0.,0.,-.2)),(0.,0.,2.2))
    b = cad.Face.extrude(raised_curve().translate((0.,5.,0.)),(0.,-6.,0.))
    return a,b


def registered_faces():
    graph, a, b, receiver = registered_fixture()
    graph.edit(a.input_id,parameters={'origin':[0.,0.,-.2]})
    graph.edit(b.input_id,parameters={'origin':[0.,6.,0.],'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    targets = []
    for sketch, travel in ((a,'travel'),(b,8.)):
        key,_ = graph.results[sketch.id].projectable_curves[0]
        targets.append(Feature.create('Exact finite native surface',EXTRUDE_SURFACE_KIND,{
            'segment_key':key,'distance':travel,SPLINE_SURFACE_EXTRUDE:True,
        },sketch.id))
    first,second = targets
    graph = graph.inserting(len(graph.features)-1,targets,parameters={**graph.parameters,'travel':7.})
    return graph,first,second,receiver


class ExactReducedExtrudedSectionTest(TestCase):
    def test_real_finite_axial_window_and_rectangular_opening_clip_reduced_section(self):
        a,b = finite_pair()
        raised = BRepAdaptor_Curve(raised_curve().wrapped)
        rise = brentq(lambda t: raised.Value(t).Z()-2.,0.,.52)
        fall = brentq(lambda t: raised.Value(t).Z()-2.,.52,1.)
        x = lambda u: raised.Value(u).X()
        u0,u1 = .12,.205
        holed = with_native_polygon_hole(b,((u0,-4.8),(u1,-4.8),(u1,-2.),(u0,-2.)))
        self.assertLess(u1,rise)
        self.assertLess(x(fall),10.)
        with self.assertRaises(SketchStationLawMismatch):
            exact_extruded_face_intersection(a,holed,allow_composed=True)
        pose = cad.Pos(20.,-13.,8.)*cad.Rot(31.,-12.,41.)
        result = exact_extruded_face_intersection(a.moved(pose),holed.moved(pose),allow_station_reduction=True)
        self.assertEqual(len(result),3)
        np.testing.assert_allclose(native_endpoints(result,pose.inverse()),
                                   (1.,x(u0),x(u1),x(rise),x(fall),10.),atol=5.e-7)
        for parameter in (.05,.213,.9):
            pos = raised.Value(parameter)
            if pos.X() <= 10. and pos.Z() <= 2.:
                point = cad.Vertex(pos.X(),ordinate(pos.X()),pos.Z()).moved(pose)
                self.assertLess(min(piece.distance_to(point) for piece in result),3.e-7)
        sample = raised.Value(.18)
        cutout = cad.Vertex(sample.X(),ordinate(sample.X()),sample.Z()).moved(pose)
        self.assertGreater(min(piece.distance_to(cutout) for piece in result),.1)

    def test_new_extrusion_recipe_round_trips_and_recomputes_after_lateral_parameter_edit(self):
        graph,first,second,receiver = registered_faces()
        def make(**kwargs):
            return make_face_pair_intersection(first.id,graph.results[first.id],None,0,
                       second.id,graph.results[second.id],None,0,exact_extruded=True,**kwargs)
        link, geometry = make()
        self.assertEqual(link['direction_mode'],EXACT_REDUCED_EXTRUDED_SECTION)
        with self.assertRaises(SketchStationLawMismatch):
            make(preserve_exact_extruded=EXACT_COMPOSED_EXTRUDED_SECTION)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        self.assertEqual(feature_dependencies(graph.feature_step(receiver.id)),{receiver.input_id,first.id,second.id})
        with TemporaryDirectory() as directory:
            path = Path(directory,'Finite station-reduced crossing.fcad')
            legacy = Path(directory,'Legacy finite section.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with ZipFile(path) as archive, ZipFile(legacy,'w') as old:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'],EXACT_REDUCED_EXTRUDED_SECTION_ARCHIVE)
                for name in archive.namelist():
                    old.writestr(name,json.dumps({**manifest,'version':EXACT_REDUCED_EXTRUDED_SECTION_ARCHIVE-1})
                                 if name == 'manifest.json' else archive.read(name))
            with self.assertRaisesRegex(ValueError,'surface projection archive'):
                load_snapshot(legacy,include_feature_graph=True)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
        reopened.set_parameters({**reopened.parameters,'drift':'1 mm'})
        self.assertFalse(lost_projections(reopened,receiver.id))
        ((name,edge),) = reopened.results[receiver.id].linked_edges
        self.assertEqual(name,geometry.edges[0][0])
        self.assertEqual(reopened.feature_step(receiver.id).parameters['links'][0]['direction_mode'],
                         EXACT_REDUCED_EXTRUDED_SECTION)
        point = edge.position_at(.4)
        self.assertAlmostEqual(point.Y,ordinate(point.X)+1.,places=7)

    def test_face_intersection_preview_applies_the_exact_new_recipe_once(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,first,second,receiver = registered_faces()
        before = graph.to_data()
        manager,_ = viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner,statuses = section_fixture.SectionReviewControlsTest.owner(self,manager)
        manager.status_callback = statuses.append
        section_fixture.SectionReviewControlsTest.choose(self,owner,first,second,second_title='Choose the Second Body')
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        option = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactExtrusions')
        self.assertIsNotNone(option)
        option.setChecked(True)
        session = manager.sketch_modifier
        session.source = session.face = 0
        session._preview_faces((0,))
        link, = session.preview_links
        self.assertEqual(link['direction_mode'],EXACT_REDUCED_EXTRUDED_SECTION)
        self.assertIn('Exact synchronized section. Native edges: 1.',statuses[-1])
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        stored, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(stored['direction_mode'],EXACT_REDUCED_EXTRUDED_SECTION)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)
