"""Exact intersection through a real parametric Trim by Solid and archive replay."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.Geom2d import Geom2d_BezierCurve
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.TColgp import TColgp_Array1OfPnt2d
from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec
from scipy.optimize import brentq
from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.exact_affine_sketch_section import EXACT_NATIVE_CHART_EXTRUDED_ARCHIVE, EXACT_NATIVE_CHART_EXTRUDED_SECTION
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_face_pair_intersection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spline_projection_openings import _straight_native_pcurve
from UI.model.surface_body import SOLID_TRIM_SURFACE_KIND
from test_exact_affine_sketch_intersection import f
from test_exact_composed_extruded_section import live_faces
from test_exact_native_chart_extruded_section import native_endpoints
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as section_fixture


CENTER_U = .51
CENTER_V = -6.85
HALF_U = .21
HALF_V = .90


def solid_cutter(face, outline):
    """Build an exact extruded XY tool from the cubic fixture and UV lines."""
    support = BRep_Tool.Surface_s(face.wrapped)

    def point_and_tangent(at, toward):
        point, u_dir, v_dir = gp_Pnt(), gp_Vec(), gp_Vec()
        support.D1(*at,point,u_dir,v_dir)
        du,dv = (b-a for a,b in zip(at,toward,strict=True))
        direction = cad.Vector(u_dir.Coord())*du + cad.Vector(v_dir.Coord())*dv
        return cad.Vector(point.X(),point.Y(),-3.), cad.Vector(direction.X,direction.Y,0.)

    edges = []
    for a,b in zip(outline,(*outline[1:],outline[0]),strict=True):
        start, start_toward_end = point_and_tangent(a,b)
        end, end_toward_start = point_and_tangent(b,a)
        edges.append(cad.Edge.make_bezier(start,start + start_toward_end/3.,
                                        end + end_toward_start/3.,end))
    return cad.Solid.extrude(cad.Face(cad.Wire(edges)),(0.,0.,12.))


def live_boolean_faces():
    graph, first, second, receiver = live_faces()
    graph.edit(first.id, parameters={**first.parameters,'distance':7.})
    guide = graph.feature_step(second.input_id)
    points = {key:list(value) for key,value in guide.parameters['points'].items()}
    points['p1'] = [3.,4.]
    graph.edit(guide.id, parameters={**guide.parameters,'points':points})
    outline = ((CENTER_U-HALF_U,CENTER_V),(CENTER_U,CENTER_V-HALF_V),
               (CENTER_U+HALF_U,CENTER_V),(CENTER_U,CENTER_V+HALF_V))
    stock = Feature.create('Closed UV diamond cutter','frozen_body',{
        'brep':encode_body(solid_cutter(graph.results[second.id].face,outline)),
    })
    cut_at = len(graph.features)-1
    tool = Feature.create('Move cutter along trim axis','move',{'translation':[0.,'cutterShift',0.]},stock.id)
    graph = graph.inserting(cut_at,[stock,tool],parameters={**graph.parameters,'cutterShift':0.})
    body, = graph.body_names[tool.id]
    trim = Feature.create('Trim native curtain by the closed cutter',SOLID_TRIM_SURFACE_KIND,
                          {'tool':{'feature_id':tool.id,'body_id':body},'operation':'remove'},second.id)
    return graph.inserting(cut_at+2,[trim]), first, second, trim, tool, receiver


def station(u):
    return 2.*(1.-u)**3+9.*u*(1.-u)**2+18.*u*u*(1.-u)+8.*u**3


def margin(u, y_offset=0.):
    return abs(u-CENTER_U)/HALF_U + abs(f(station(u))-8.+y_offset-CENTER_V)/HALF_V-1.


class NativeChartBooleanSectionTest(TestCase):
    def test_cutting_a_real_solid_creates_a_link_that_rebuilds_and_keeps_its_original_version(self):
        graph, first, second, trim, tool, receiver = live_boolean_faces()
        self.assertEqual(feature_dependencies(trim), {second.id,tool.id})
        self.assertEqual(len(graph.results[trim.id].face.inner_wires()),1)
        link, _ = make_face_pair_intersection(first.id,graph.results[first.id],None,0,
                                              trim.id,graph.results[trim.id],None,0,exact_extruded=True)
        self.assertEqual(link['direction_mode'],EXACT_NATIVE_CHART_EXTRUDED_SECTION)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        initial = native_endpoints([edge for _,edge in graph.results[receiver.id].linked_edges])
        left = brentq(margin,.31,.51)
        right = brentq(margin,.51,.72)
        np.testing.assert_allclose(initial,(2.,station(left),station(right),8.),atol=4.e-7)
        self.assertEqual(feature_dependencies(graph.feature_step(receiver.id)),{receiver.input_id,first.id,trim.id})

        with TemporaryDirectory() as folder:
            path = Path(folder,'Trimmed extrusion section.fcad')
            old = Path(folder,'Older header.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with ZipFile(path) as complete, ZipFile(old,'w') as older:
                manifest = json.loads(complete.read('manifest.json'))
                self.assertEqual(manifest['version'],EXACT_NATIVE_CHART_EXTRUDED_ARCHIVE)
                for name in complete.namelist():
                    older.writestr(name,json.dumps({**manifest,'version':EXACT_NATIVE_CHART_EXTRUDED_ARCHIVE-1})
                                   if name == 'manifest.json' else complete.read(name))
            with self.assertRaisesRegex(ValueError,'surface projection archive'):
                load_snapshot(old,include_feature_graph=True)
            reopened = load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),graph.to_data())
        reopened.set_parameters({**reopened.parameters,'amplitude':-.87})
        self.assertFalse(lost_projections(reopened,receiver.id))
        moved = native_endpoints([edge for _,edge in reopened.results[receiver.id].linked_edges])
        self.assertNotAlmostEqual(moved[1],initial[1],places=5)
        self.assertEqual(reopened.feature_step(receiver.id).parameters['links'][0]['direction_mode'],
                         EXACT_NATIVE_CHART_EXTRUDED_SECTION)
        shifted_parameters = {**reopened.parameters,'cutterShift':-3.5}
        reopened.set_parameters(shifted_parameters)
        altered = reopened
        self.assertEqual(len(altered.results[trim.id].face.inner_wires()),1)
        lost, = lost_projections(altered,receiver.id)
        self.assertEqual(lost.identifier,link['id'])
        held = native_endpoints([edge for _,edge in altered.results[receiver.id].linked_edges])
        np.testing.assert_allclose(held,moved,atol=2.e-7)
        altered.set_parameters({**altered.parameters,'cutterShift':0.})
        self.assertFalse(lost_projections(altered,receiver.id))

    def test_real_picker_can_review_each_cut_branch_commit_and_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, _, trim, _, receiver = live_boolean_faces()
        before = graph.to_data()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner, statuses = section_fixture.SectionReviewControlsTest.owner(self,manager)
        manager.status_callback = statuses.append
        section_fixture.SectionReviewControlsTest.choose(self,owner,first,trim,second_title='Choose the Second Body')
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        option = panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactExtrusions')
        self.assertIsNotNone(option)
        option.setChecked(True)
        session = manager.sketch_modifier
        session.source = session.face = 0
        session._preview_faces((0,))
        link, = session.preview_links
        self.assertEqual(link['direction_mode'],EXACT_NATIVE_CHART_EXTRUDED_SECTION)
        self.assertEqual(len(session.review_rows),2)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
        self.assertTrue(any('Exact synchronized section' in message for message in statuses))
        for row in session.review_rows:
            session.highlight_section(row.key)
            self.assertEqual(session.highlighted_section,row.key)
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        result = manager.history_edit_graph.results[receiver.id]
        self.assertEqual([edge.geom_type for _,edge in result.linked_edges],[cad.GeomType.BEZIER]*2)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),before)

    def test_straight_spline_certificate_refuses_even_small_real_bow_and_reversal(self):
        def chart(points):
            poles = TColgp_Array1OfPnt2d(1,len(points))
            for index,point in enumerate(points,1):
                poles.SetValue(index,gp_Pnt2d(*point))
            return Geom2dAdaptor_Curve(Geom2d_BezierCurve(poles))
        self.assertTrue(_straight_native_pcurve(chart(((0.,0.),(.2,.4),(.9,1.8),(1.,2.))),1.e-7))
        self.assertFalse(_straight_native_pcurve(chart(((0.,0.),(.2,.400003),(.9,1.8),(1.,2.))),1.e-7))
        self.assertFalse(_straight_native_pcurve(chart(((0.,0.),(.9,1.8),(.2,.4),(1.,2.))),1.e-7))
