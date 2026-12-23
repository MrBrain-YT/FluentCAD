"""Two finite native spline extrusions section without a fitted curve."""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import math
import unittest

import build123d as cad
from scipy.optimize import brentq
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_affine_sketch_section import (
    EXACT_EXTRUDED_FACE_SECTION, EXACT_EXTRUDED_FACE_SECTION_ARCHIVE, exact_extruded_face_intersection,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from UI.model.project_to_surface import make_face_pair_intersection, named_surface_projection_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_affine_sketch_intersection import curves, f, fixture
from test_sheet_base_flange import archive_version
from test_spline_projection_openings import with_native_polygon_hole
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as section_fixture


def face_graph(*, clipped=False):
    graph, a, b, dest = fixture()
    graph.edit(a.input_id, parameters={'origin':[0.,0.,-.2 if clipped else -8.]})
    graph.edit(b.input_id, parameters={'origin':[0.,8.,0.],'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    for draft, high, low in ((a,10.,0.),(b,8.,2.)):
        points=dict(draft.parameters['points'])
        if draft is b:
            points.update({'p0':[2.,0.],'p1':[4.,4.],'p2':[6.,4.],'p3':[8.,0.]}
                          if clipped else {'p1':[4.,2.],'p2':[6.,4.],'p3':[8.,5.]})
        entity=draft.parameters['entities'][0]
        end=entity['points'][-1]
        points.update({'u':[high,-10.],'v':[low,-10.]})
        graph.edit(draft.id,parameters={'points':points,
                                      'entities':[entity,{'type':'line','points':[end,'u','v','p0']}]})
    stocks = [Feature.create('Finite spline stock','extrude',
                              {'profile_index':0,'along_sketch_normal':True,'distance':1.2 if clipped and draft is a else 'travel','operation':'new_body'},
                              draft.id) for draft in (a,b)]
    graph=graph.inserting(len(graph.features)-1,stocks,parameters={**graph.parameters,'travel':16.})
    surfaces=[]
    for stock, limit in zip(stocks, (stocks[1],dest), strict=True):
        prefix=graph.before(limit.id)
        index,= (i for i,face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.EXTRUSION)
        surfaces.append(Feature.create('Finite native spline face',EXTRACT_SOLID_FACE_KIND,
                                       {'face':solid_face_extraction_reference(prefix,index)},stock.id))
    graph=graph.inserting(len(graph.features)-1,surfaces)
    return graph,*surfaces,dest


def ellipse_hole(face, center, angle, major, minor):
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakeWire
    from OCP.BRepLib import BRepLib
    from OCP.Geom2d import Geom2d_Ellipse
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax2d,gp_Dir2d,gp_Pnt2d

    ellipse=Geom2d_Ellipse(gp_Ax2d(gp_Pnt2d(*center),gp_Dir2d(math.cos(angle),math.sin(angle))),major,minor)
    edge=BRepBuilderAPI_MakeEdge(ellipse,BRep_Tool.Surface_s(face.wrapped),0.,math.tau).Edge()
    hole=BRepBuilderAPI_MakeWire(edge).Wire()
    builder=BRepBuilderAPI_MakeFace(face.wrapped)
    builder.Add(TopoDS.Wire_s(hole.Reversed()))
    native=builder.Face()
    if not BRepLib.BuildCurves3d_s(native):
        raise AssertionError('Ellipse fixture lacks valid native pcurves.')
    return cad.Face(native)


class ExtrudedFaceIntersectionTest(unittest.TestCase):
    def test_exact_faces_preserve_native_curvature_and_world_placements(self):
        p,_ = curves()
        q=cad.Edge.make_bezier((2.,0.,1.),(4.,0.,2.),(6.,0.,4.),(8.,0.,5.))
        first = cad.Face.extrude(p.translate((0.,0.,-8.)),(0.,0.,16.))
        second = cad.Face.extrude(q.translate((0.,8.,0.)),(0.,-16.,0.))
        pose = cad.Pos(-7.,21.,6.)*cad.Rot(18.,22.,51.)
        result, = exact_extruded_face_intersection(first.moved(pose),second.moved(pose))
        self.assertEqual(result.geom_type,cad.GeomType.BEZIER)
        for x in (2.,2.6,4.2,6.4,7.6,8.):
            u=(x-2.)/6.
            z=(1.-u)**3+6.*u*(1.-u)**2+12.*u*u*(1.-u)+5.*u**3
            point = cad.Vertex(x,f(x),z).moved(pose)
            self.assertLess(result.distance_to(point),2.e-7)
            self.assertLess(first.moved(pose).distance_to(point),2.e-7)
            self.assertLess(second.moved(pose).distance_to(point),2.e-7)

    def test_axial_trim_coverage_is_certified_inside_the_interval_not_only_at_ends(self):
        p = cad.Edge.make_bezier((0.,1.,0.),(5.,3.,0.),(10.,2.,0.))
        q = cad.Edge.make_bezier((0.,0.,0.),(5.,0.,4.),(10.,0.,0.))
        narrow = cad.Face.extrude(p.translate((0.,0.,-.2)),(0.,0.,1.2))
        sufficient = cad.Face.extrude(p.translate((0.,0.,-.2)),(0.,0.,2.3))
        other = cad.Face.extrude(q.translate((0.,5.,0.)),(0.,-6.,0.))
        result, = exact_extruded_face_intersection(sufficient,other)
        self.assertLess(result.distance_to(cad.Vertex(5.,2.25,2.)),2.e-7)
        sections=exact_extruded_face_intersection(narrow,other)
        self.assertEqual(len(sections),2)
        locations=sorted(p.X for edge in sections for p in (edge.position_at(0.),edge.position_at(1.)))
        roots=(0.,5.-5.*math.sqrt(.5),5.+5.*math.sqrt(.5),10.)
        for x,wanted in zip(locations,roots,strict=True):
            self.assertAlmostEqual(x,wanted,places=6)
        for segment in sections:
            self.assertLessEqual(segment.bounding_box(optimal=True).max.Z,1.+2.e-7)

    def test_tangency_without_curve_is_not_saved_and_tangent_trim_does_not_split(self):
        p=cad.Edge.make_bezier((0.,1.,0.),(5.,3.,0.),(10.,2.,0.))
        q=cad.Edge.make_bezier((0.,0.,0.),(5.,0.,4.),(10.,0.,0.))
        other=cad.Face.extrude(q.translate((0.,5.,0.)),(0.,-6.,0.))
        touch_only=cad.Face.extrude(p.translate((0.,0.,2.)),(0.,0.,1.))
        with self.assertRaisesRegex(ValueError,'no nondegenerate'):
            exact_extruded_face_intersection(touch_only,other)
        contained=cad.Face.extrude(p.translate((0.,0.,-.2)),(0.,0.,2.2))
        edge,=exact_extruded_face_intersection(contained,other)
        self.assertAlmostEqual(edge.bounding_box(optimal=True).max.Z,2.,places=6)


    def test_native_rectangular_openings_on_either_face_clip_three_world_space_branches(self):
        p,_ = curves()
        q=cad.Edge.make_bezier((2.,0.,1.),(4.,0.,2.),(6.,0.,4.),(8.,0.,5.))
        first = cad.Face.extrude(p.translate((0.,0.,-8.)),(0.,0.,16.))
        second = cad.Face.extrude(q.translate((0.,8.,0.)),(0.,-16.,0.))
        first = with_native_polygon_hole(first,((.31,-14.),(.52,-14.),(.52,-7.),(.31,-7.)))
        second = with_native_polygon_hole(second,((.66,-10.),(.78,-10.),(.78,-3.),(.66,-3.)))
        pose = cad.Pos(3.,-7.,18.)*cad.Rot(18.,31.,-9.)
        a,b = first.moved(pose),second.moved(pose)
        branches = exact_extruded_face_intersection(a,b)
        self.assertEqual(len(branches),3)
        inverse = pose.inverse()
        ends = sorted(cad.Vertex(*point).moved(inverse).center().X
                      for edge in branches for point in (edge.position_at(0.),edge.position_at(1.)))
        for result,expected in zip(ends,(2.,3.1,5.2,5.96,6.68,8.),strict=True):
            self.assertAlmostEqual(result,expected,places=6)
        for edge in branches:
            for fraction in (.15,.5,.8):
                point = cad.Vertex(*edge.position_at(fraction))
                self.assertLess(a.distance_to(point),2.e-6)
                self.assertLess(b.distance_to(point),2.e-6)

    def test_opening_requires_both_uv_bounds_and_keeps_concave_notch(self):
        p,_ = curves()
        q=cad.Edge.make_bezier((2.,0.,1.),(4.,0.,2.),(6.,0.,4.),(8.,0.,5.))
        a = cad.Face.extrude(p.translate((0.,0.,-8.)),(0.,0.,16.))
        b = cad.Face.extrude(q.translate((0.,8.,0.)),(0.,-16.,0.))
        offset=with_native_polygon_hole(a,((.31,-3.),(.52,-3.),(.52,-1.),(.31,-1.)))
        first, = exact_extruded_face_intersection(a,b)
        second, = exact_extruded_face_intersection(offset,b)
        self.assertAlmostEqual(first.length,second.length,places=7)
        concave=with_native_polygon_hole(a,((.25,-14.5),(.75,-14.5),(.75,-13.3),(.45,-13.3),(.45,-9.),(.25,-9.)))
        branches=exact_extruded_face_intersection(concave,b)
        self.assertEqual(len(branches),2)
        ends=sorted(point.X for edge in branches for point in (edge.position_at(0.),edge.position_at(1.)))
        for expected,measured in zip((2.,2.5,4.5,8.),ends,strict=True):
            self.assertAlmostEqual(measured,expected,places=6)
        # At x=5 the result lies inside the UV bounding box of the opening
        # but in the concave corner that is actual material.
        self.assertLess(min(edge.distance_to(cad.Vertex(5.,f(5.),3.)) for edge in branches),2.e-7)

    def test_oblique_opening_clips_at_exact_curve_crossings_not_bounding_box(self):
        p,_ = curves()
        q=cad.Edge.make_bezier((2.,0.,1.),(4.,0.,2.),(6.,0.,4.),(8.,0.,5.))
        first=cad.Face.extrude(p.translate((0.,0.,-8.)),(0.,0.,16.))
        b=cad.Face.extrude(q.translate((0.,8.,0.)),(0.,-16.,0.))
        a=with_native_polygon_hole(first,((.38,-11.),(.5,-11.9),(.62,-11.),(.5,-10.1)))
        poses=(cad.Location(),cad.Pos(3.,-4.,12.)*cad.Rot(12.,28.,-9.))

        def distance(x):
            v=(x-2.)/6.
            z=(1.-v)**3+6.*v*(1.-v)**2+12.*v*v*(1.-v)+5.*v**3
            return abs((x/10.-.5)/.12)+abs((z-3.)/.9)-1.

        expected=(2.,brentq(distance,3.8,5.),brentq(distance,5.,6.2),8.)
        self.assertGreater(expected[1],3.8)
        self.assertLess(expected[2],6.2)
        for pose in poses:
            result=exact_extruded_face_intersection(a.moved(pose),b.moved(pose))
            self.assertEqual(len(result),2)
            ends=sorted(cad.Vertex(*pt).moved(pose.inverse()).center().X
                        for piece in result for pt in (piece.position_at(0),piece.position_at(1)))
            for actual,wanted in zip(ends,expected,strict=True):
                self.assertAlmostEqual(actual,wanted,places=6)

    def test_oblique_openings_require_proved_affine_u_but_rectangles_do_not(self):
        p=cad.Edge.make_bezier((0.,1.,0.),(1.,2.,0.),(10.,2.,0.))
        q=cad.Edge.make_bezier((0.,0.,1.),(1.,0.,3.),(10.,0.,4.))
        first=cad.Face.extrude(p.translate((0.,0.,-8.)),(0.,0.,16.))
        b=cad.Face.extrude(q.translate((0.,8.,0.)),(0.,-16.,0.))
        rect=with_native_polygon_hole(first,((.31,-15.),(.52,-15.),(.52,-6.),(.31,-6.)))
        result=exact_extruded_face_intersection(rect,b)
        self.assertEqual(len(result),2)
        oblique=with_native_polygon_hole(first,((.38,-11.),(.5,-11.9),(.62,-11.),(.5,-10.1)))
        with self.assertRaisesRegex(ValueError,'affine native U'):
            exact_extruded_face_intersection(oblique,b)

    def test_tilted_native_ellipse_trims_exact_polynomial_curve_in_uv(self):
        p,_=curves()
        q=cad.Edge.make_bezier((2.,0.,1.),(4.,0.,2.),(6.,0.,4.),(8.,0.,5.))
        first=cad.Face.extrude(p.translate((0.,0.,-8.)),(0.,0.,16.))
        second=cad.Face.extrude(q.translate((0.,8.,0.)),(0.,-16.,0.))
        angle,major,minor=1.51,1.06,.115
        face=ellipse_hole(first,(.5,-11.),angle,major,minor)
        self.assertTrue(face.is_valid)
        pieces=exact_extruded_face_intersection(face,second)
        self.assertEqual(len(pieces),2)

        def boundary(x):
            t=(x-2.)/6.
            z=(1.-t)**3+6.*t*(1.-t)**2+12.*t*t*(1.-t)+5.*t**3
            u,v=x/10.-.5,3.-z
            along=(u*math.cos(angle)+v*math.sin(angle))/major
            across=(-u*math.sin(angle)+v*math.cos(angle))/minor
            return along*along+across*across-1.

        expected=(2.,brentq(boundary,2.,5.),brentq(boundary,5.,8.),8.)
        found=sorted(point.X for edge in pieces for point in (edge.position_at(0.),edge.position_at(1.)))
        for actual,want in zip(found,expected,strict=True):
            self.assertAlmostEqual(actual,want,places=6)
        for edge in pieces:
            for t in (.05,.4,.95):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))),2.e-6)

    def test_face_dependencies_archive_and_trim_invalidation(self):
        graph,a,b,dest = face_graph()
        pair, shape = make_face_pair_intersection(a.id,graph.results[a.id],None,0,b.id,graph.results[b.id],None,0,
                                                   exact_extruded=True)
        self.assertEqual(pair['direction_mode'],EXACT_EXTRUDED_FACE_SECTION)
        graph.edit(dest.id,parameters={'entities':[],'links':[pair]})
        self.assertEqual(feature_dependencies(graph.feature_step(dest.id)),{a.id,b.id,dest.input_id})
        with TemporaryDirectory() as loc:
            path=Path(loc,'extrusions.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),EXACT_EXTRUDED_FACE_SECTION_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),graph.to_data())
            with ZipFile(path) as original:
                files={name:original.read(name) for name in original.namelist()}
            manifest=json.loads(files['manifest.json'])
            manifest['version']=EXACT_EXTRUDED_FACE_SECTION_ARCHIVE-1
            files['manifest.json']=json.dumps(manifest)
            with ZipFile(path,'w') as downgraded:
                for name,data in files.items():
                    downgraded.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Exact Extruded Face Intersection archive'):
                load_snapshot(path,include_feature_graph=True)
        loaded.set_parameters({**loaded.parameters,'travel':8.})
        self.assertIn(pair['id'],loaded.link_issues[dest.id])
        loaded.set_parameters({**loaded.parameters,'travel':16.})
        self.assertNotIn(dest.id,loaded.link_issues)


class ExtrudedFaceIntersectionViewportTest(unittest.TestCase):
    owner=section_fixture.SectionReviewControlsTest.owner
    choose=section_fixture.SectionReviewControlsTest.choose

    def test_exact_extrusions_checkbox_real_panel_review_commit_and_undo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,a,b,dest=face_graph(clipped=True)
        manager,_=viewport_fixture.SketchSceneConstraintsTest.viewport(self,dest,graph)
        owner,errors=self.owner(manager)
        self.choose(owner,a,b,second_title='Choose the Second Body')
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
        self.assertEqual(session.preview_link['direction_mode'],EXACT_EXTRUDED_FACE_SECTION)
        self.assertEqual(panel.findChild(SketchIntersectionReview).rows.topLevelItemCount(),2)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[dest.id].linked_edges),2)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[dest.id].linked_edges,())
