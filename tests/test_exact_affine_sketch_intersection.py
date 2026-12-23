"""Exact native intersections of different finite polynomial sketch curtains."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
import json
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GeomConvert import GeomConvert
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.curve_spans import make_curve_edge
from UI.model.exact_affine_sketch_section import (
    EXACT_AFFINE_SKETCH_SECTION, EXACT_AFFINE_SKETCH_SECTION_ARCHIVE, exact_affine_sketch_intersection,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import make_sketch_curve_intersection, named_surface_projection_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as section_fixture


def curves():
    xy = cad.Edge.make_bezier((0.,2.,0.), (5.,-1.,0.), (10.,4.,0.))
    xz = cad.Edge.make_bezier((2.,0.,1.), (4.,0.,-3.), (6.,0.,7.), (8.,0.,4.))
    return xy, xz


def f(x):
    t = x/10.
    return 2.*(1.-t)**2 - 2.*t*(1.-t) + 4.*t*t


def g(x):
    t = (x-2.)/6.
    return (1.-t)**3 - 9.*t*(1.-t)**2 + 21.*t*t*(1.-t) + 4.*t**3


def _rational_controls(station_start, station_length, weight, lateral):
    """Independent coefficient conversion for known power polynomials."""
    from numpy.polynomial import Polynomial

    denominator = Polynomial(weight)
    numerator = Polynomial([station_start,station_length])*denominator
    degree = max(len(numerator.coef),len(lateral),len(weight))-1

    def bernstein(coefficients):
        return [math.fsum(coefficients[k]*math.comb(i,k)/math.comb(degree,k)
                          for k in range(min(len(coefficients),i+1))) for i in range(degree+1)]

    weights = bernstein(weight)
    axial, transverse = bernstein(numerator.coef),bernstein(lateral)
    return [(x/w,y/w) for x,y,w in zip(axial,transverse,weights,strict=True)],weights


def _weighted_sources():
    a, wa = _rational_controls(0.,10.,[1.,.4],[2.,-6.,8.])
    b, wb = _rational_controls(2.,6.,[1.,-.28,.22],[1.,-9.,20.,-7.])
    return a,wa,b,wb


def fixture():
    xy = Feature.create('First sketch plane','datum_plane',{})
    xz = Feature.create('Second sketch plane','datum_plane',{'normal':[0.,-1.,0.],'x_dir':[1.,0.,0.]})
    dest = Feature.create('3D section recipient plane','datum_plane',{'origin':[0.,0.,20.]})

    def draft(name, plane, points, degree):
        labels = [f'p{i}' for i in range(len(points))]
        return Feature.create(name,'planar_sketch',{
            'points':dict(zip(labels,points,strict=True)),
            'entities':[{'type':'nurbs','degree':degree,'points':labels,'weights':[1.]*(degree+1),
                         'knots':[0.]*(degree+1)+[1.]*(degree+1)}],
        }, plane.id)

    a = draft('Quadratic plan curve',xy,[[0.,2.],['middle_x','amplitude'],[10.,4.]],2)
    b = draft('Cubic elevation curve',xz,[[2.,1.],[4.,-3.],[6.,7.],[8.,4.]],3)
    target = Feature.create('Linked spatial section','planar_sketch',{'entities':[]},dest.id)
    graph = FeatureGraph([xy,xz,dest,a,b,target],{'middle_x':5.,'amplitude':-1.})
    return graph,a,b,target


def build_link(graph,a,b):
    source, target = graph.results[a.id], graph.results[b.id]
    (first,_), = named_surface_projection_curves(source)
    (second,_), = named_surface_projection_curves(target)
    return make_sketch_curve_intersection(a.id,source,first,b.id,target,second,exact_affine=True)


class ExactAffineSectionModelTest(unittest.TestCase):
    def test_exact_mixed_degree_curves_are_trimmed_to_both_sources_with_direction(self):
        p,q = curves()
        pose = cad.Pos(17.,-3.,35.) * cad.Rot(37.,-12.,71.)
        location = cad.Vertex(0.,0.,0.).moved(pose).center()
        original_axes = tuple(cad.Vertex(*axis).moved(pose).center()-location for axis in ((0.,0.,1.),(0.,-1.,0.)))
        for reverse in (False,True):
            a = p.reversed() if reverse else p
            section, = exact_affine_sketch_intersection(a.moved(pose),original_axes[0],
                                                        q.moved(pose),original_axes[1])
            self.assertEqual(section.geom_type,cad.GeomType.BEZIER)
            def world(point):
                return cad.Vertex(*point).moved(pose)
            for x in (2.,2.09,2.96,4.58,6.,7.81,8.):
                self.assertLess(section.distance_to(world((x,f(x),g(x)))),2.e-7)
            first,last = (8.,2.) if reverse else (2.,8.)
            self.assertLess(world((first,f(first),g(first))).distance_to(cad.Vertex(*section.position_at(0.))),2.e-7)
            self.assertLess(world((last,f(last),g(last))).distance_to(cad.Vertex(*section.position_at(1.))),2.e-7)

    def test_native_knots_on_either_side_produce_sorted_certified_section_pieces(self):
        p,q = curves()
        a,b = (GeomConvert.CurveToBSplineCurve_s(BRepAdaptor_Curve(edge.wrapped).Bezier()) for edge in (p,q))
        a.InsertKnot(.39,2,1.e-10,True)
        b.InsertKnot(.71,3,1.e-10,True)
        pieces = exact_affine_sketch_intersection(make_curve_edge(a),(0.,0.,1.),
                                                  make_curve_edge(b).reversed(),(0.,-1.,0.))
        self.assertEqual(len(pieces),3)
        stations = [pieces[0].position_at(0.).X,*[edge.position_at(1.).X for edge in pieces]]
        for actual, expected in zip(stations,(2.,3.9,2.+.71*6.,8.),strict=True):
            self.assertAlmostEqual(actual,expected,places=7)
        for left,right in zip(pieces,pieces[1:]):
            self.assertLess((left.position_at(1.)-right.position_at(0.)).length,2.e-7)
        for x in (2.01,3.9,5.2,6.26,7.99):
            self.assertLess(min(edge.distance_to(cad.Vertex(x,f(x),g(x))) for edge in pieces),2.e-7)

    def test_oblique_normals_solve_both_constraints_instead_of_assuming_cartesian_planes(self):
        a,b = curves()
        cosine,sine = .6,.8
        angle = math.degrees(math.atan2(sine,cosine))
        # First sketch is XY; second's normal is (0,-sin(angle),cos(angle)).
        # Its second in-plane direction is (0,cos(angle),sin(angle)).
        other = cad.Edge.make_bezier((2.,cosine*1.,sine*1.),(4.,cosine*-3.,sine*-3.),
                                     (6.,cosine*7.,sine*7.),(8.,cosine*4.,sine*4.))
        edge, = exact_affine_sketch_intersection(a,(0,0,1),other,(0,-sine,cosine))
        for x in (2.,2.7,4.,5.3,7.2,8.):
            z = (g(x)-cosine*f(x))/sine
            self.assertLess(edge.distance_to(cad.Vertex(x,f(x),z)),2.e-7)

    def test_exact_rational_intersection_uses_the_product_of_native_denominators(self):
        a, wa, b, wb = _weighted_sources()
        p = cad.Edge.make_bezier(*((x,y,0.) for x,y in a),weights=wa)
        q = cad.Edge.make_bezier(*((x,0.,z) for x,z in b),weights=wb)
        section, = exact_affine_sketch_intersection(p,(0.,0.,1.),q.reversed(),(0.,-1.,0.))
        native = BRepAdaptor_Curve(section.wrapped).Bezier()
        self.assertTrue(native.IsRational())
        self.assertEqual(native.Degree(),len(wa)+len(wb)-2)
        for x in (2.,2.1,3.6,4.9,6.2,7.88,8.):
            t,u = x/10.,(x-2.)/6.
            y = (2.-6.*t+8.*t*t)/(1.+.4*t)
            z = (1.-9.*u+20.*u*u-7.*u**3)/(1.-.28*u+.22*u*u)
            self.assertLess(section.distance_to(cad.Vertex(x,y,z)),2.e-7)

    def test_rational_sketch_pair_can_be_saved_and_rebuilt_with_exact_weights(self):
        graph,a,b,dest = fixture()
        a_rows,a_weights,b_rows,b_weights = _weighted_sources()
        for feature,rows,weights in ((a,a_rows,a_weights),(b,b_rows,b_weights)):
            entity = dict(feature.parameters['entities'][0])
            entity['weights'] = weights
            points = {name:list(point) for name,point in zip(entity['points'],rows,strict=True)}
            graph.edit(feature.id, parameters={**feature.parameters,'points':points,'entities':[entity]})
        link, geometry = build_link(graph,a,b)
        graph.edit(dest.id,parameters={'entities':[],'links':[link]})
        native = geometry.edges[0][1]
        self.assertTrue(BRepAdaptor_Curve(native.wrapped).Bezier().IsRational())
        with TemporaryDirectory() as loc:
            file = Path(loc,'weighted-section.fcad')
            save_snapshot(file,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(file),EXACT_AFFINE_SKETCH_SECTION_ARCHIVE)
            loaded = load_snapshot(file,include_feature_graph=True)[-1]
        archived = loaded.results[dest.id].linked_edges[0][1]
        self.assertTrue(BRepAdaptor_Curve(archived.wrapped).Bezier().IsRational())
        self.assertAlmostEqual(archived.length,native.length,places=7)

    def test_identical_nonaffine_station_laws_are_solved_without_refitting(self):
        p = cad.Edge.make_bezier((0.,2.,0.),(1.,-3.,0.),(10.,6.,0.))
        q = cad.Edge.make_bezier((0.,0.,-4.),(1.,0.,2.),(10.,0.,7.))
        out, = exact_affine_sketch_intersection(p,(0,0,1),q.reversed(),(0,-1,0))
        for t in (0.,.09,.26,.47,.75,1.):
            x=2.*t+8.*t*t
            y=2.*(1.-t)**2-6.*t*(1.-t)+6.*t*t
            z=-4.*(1.-t)**2+4.*t*(1.-t)+7.*t*t
            self.assertLess(out.distance_to(cad.Vertex(x,y,z)),2.e-7)
        other = cad.Edge.make_bezier((0.,0.,-4.),(2.,0.,2.),(10.,0.,7.))
        with self.assertRaisesRegex(ValueError,'same native station law'):
            exact_affine_sketch_intersection(p,(0,0,1),other,(0,-1,0))
        retreat = cad.Edge.make_bezier((0.,2.,0.),(15.,-2.,0.),(-10.,1.,0.),(10.,3.,0.))
        with self.assertRaisesRegex(ValueError,'turning back'):
            exact_affine_sketch_intersection(retreat,(0,0,1),q,(0,-1,0))

    def test_shared_weighted_nonaffine_station_is_not_resampled_at_arclength(self):
        weights=[1.,.61,1.46]
        a = cad.Edge.make_bezier((0.,2.,0.),(1.,-3.,0.),(10.,6.,0.),weights=weights)
        b = cad.Edge.make_bezier((0.,0.,-4.),(1.,0.,2.),(10.,0.,7.),weights=weights)
        result, = exact_affine_sketch_intersection(a,(0,0,1),b,(0,-1,0))
        native=BRepAdaptor_Curve(result.wrapped).Bezier()
        self.assertTrue(native.IsRational())
        for t in (.06,.19,.48,.85):
            basis=[(1.-t)**2,2.*t*(1.-t),t*t]
            mass=sum(w*u for w,u in zip(weights,basis,strict=True))
            points=[(0.,2.,-4.),(1.,-3.,2.),(10.,6.,7.)]
            point=[math.fsum(pt[i]*w*u for pt,w,u in zip(points,weights,basis,strict=True))/mass
                   for i in range(3)]
            self.assertLess(result.distance_to(cad.Vertex(*point)),2.e-7)

    def test_refuses_nonaffine_rational_parallel_and_empty_common_interval(self):
        p,q = curves()
        n1,n2=(0.,0.,1.),(0.,-1.,0.)
        with self.assertRaisesRegex(ValueError,'station law'):
            exact_affine_sketch_intersection(cad.Edge.make_bezier((0.,2.,0.),(6.,-1.,0.),(10.,4.,0.)),n1,q,n2)
        with self.assertRaisesRegex(ValueError,'station law'):
            exact_affine_sketch_intersection(cad.Edge.make_bezier((0.,2.,0.),(5.,-1.,0.),(10.,4.,0.),
                                                                weights=[1.,.5,1.]),n1,q,n2)
        with self.assertRaisesRegex(ValueError,'nonparallel'):
            exact_affine_sketch_intersection(p,n1,q,n1)
        with self.assertRaisesRegex(ValueError,'finite common station'):
            exact_affine_sketch_intersection(p,n1,q.translate((8.,0.,0.)),n2)
        with self.assertRaisesRegex(ValueError,'own sketch plane'):
            exact_affine_sketch_intersection(p,n1,cad.Edge.make_line((2.,0.,0.),(8.,.5,0.)),n2)

    def test_link_archive_and_sketch_parametric_change_do_not_switch_algorithms(self):
        graph, a,b,target = fixture()
        link, geometry = build_link(graph,a,b)
        self.assertEqual(link['direction_mode'],EXACT_AFFINE_SKETCH_SECTION)
        self.assertEqual(link['section_topology'],[{'closed':False,'types':['BEZIER']}])
        graph.edit(target.id,parameters={'entities':[],'links':[link]})
        self.assertEqual(feature_dependencies(graph.feature_step(target.id)),{target.input_id,a.id,b.id})
        with TemporaryDirectory() as loc:
            path = Path(loc,'affine-section.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),EXACT_AFFINE_SKETCH_SECTION_ARCHIVE)
            loaded = load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),graph.to_data())
            with ZipFile(path) as source:
                files={name:source.read(name) for name in source.namelist()}
            manifest=json.loads(files['manifest.json'])
            manifest['version']=EXACT_AFFINE_SKETCH_SECTION_ARCHIVE-1
            files['manifest.json']=json.dumps(manifest)
            with ZipFile(path,'w') as old:
                for name,data in files.items():
                    old.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Exact Sketch Intersection archive'):
                load_snapshot(path,include_feature_graph=True)
        names = [key for key,_ in loaded.results[target.id].linked_edges]
        loaded.set_parameters({'middle_x':5.,'amplitude':1.})
        self.assertEqual([key for key,_ in loaded.results[target.id].linked_edges],names)
        moved = loaded.results[target.id].linked_edges[0][1]
        self.assertLess(moved.distance_to(cad.Vertex(5.,f(5.)+1.,g(5.))),2.e-7)
        loaded.set_parameters({'middle_x':6.,'amplitude':1.})
        cached = loaded.results[target.id].linked_edges[0][1]
        self.assertLess((cached.position_at(.5)-moved.position_at(.5)).length,2.e-7)
        self.assertIn(link['id'],loaded.link_issues[target.id])
        self.assertEqual(loaded.feature_step(target.id).parameters['links'][0]['direction_mode'],EXACT_AFFINE_SKETCH_SECTION)
        loaded.set_parameters({'middle_x':5.,'amplitude':2.})
        self.assertNotIn(target.id,loaded.link_issues)
        self.assertLess(loaded.results[target.id].linked_edges[0][1].distance_to(cad.Vertex(5.,f(5.)+1.5,g(5.))),2.e-7)


class ExactAffineSectionViewportTest(unittest.TestCase):
    owner = section_fixture.SectionReviewControlsTest.owner
    choose = section_fixture.SectionReviewControlsTest.choose

    def test_exact_toggle_actual_review_apply_and_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,a,b,target = fixture()
        manager,_ = viewport_fixture.SketchSceneConstraintsTest.viewport(self,target,graph)
        owner,errors = self.owner(manager)
        self.choose(owner,a,b,second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        control = panel.findChild(QtWidgets.QCheckBox,'sketchIntersectionExactAffine')
        self.assertIsNotNone(control)
        control.setChecked(True)
        session = manager.sketch_modifier
        session._picked_source = lambda:next(iter(session.lines))
        session._picked_target = lambda:next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertEqual(session.preview_link['direction_mode'],EXACT_AFFINE_SKETCH_SECTION)
        review=panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(),1)
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(graph.results[target.id].linked_edges,())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[target.id].linked_edges),1)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[target.id].linked_edges,())
