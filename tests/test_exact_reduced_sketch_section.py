"""A certified linear-station polynomial can replace only its parameter clock."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import numpy as np
from numpy.polynomial import Polynomial
from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.exact_affine_sketch_section import (
    EXACT_COMPOSED_SKETCH_SECTION, EXACT_REDUCED_SKETCH_SECTION, EXACT_REDUCED_SKETCH_SECTION_ARCHIVE,
    SketchStationLawMismatch, exact_affine_sketch_intersection,
)
from UI.model.project_to_surface import named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_affine_sketch_intersection import fixture
from test_exact_composed_sketch_intersection import NORMALS, named_pair, rational_nonlinear
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as owner_fixture


def parabolic_controls(*, curvature=4., bowed=False):
    numerator = Polynomial([0.,.57,.38])
    denominator = Polynomial([1.,-.18,.13])
    weights_poly = denominator**2
    x_poly = 10.*numerator*denominator
    y_poly = 2.*weights_poly - 3.*numerator*denominator + curvature*numerator**2

    def bernstein(poly):
        return [math.fsum(poly.coef[i]*math.comb(k,i)/math.comb(4,i)
                          for i in range(min(k+1,len(poly.coef)))) for k in range(5)]

    weights = bernstein(weights_poly)
    controls = [(px/w,py/w) for px,py,w in zip(bernstein(x_poly),bernstein(y_poly),weights,strict=True)]
    if bowed:
        x,y = controls[2]
        controls[2] = x,y+.004
    return controls, weights


def ordinate(x):
    r = x/10.
    return 2.-3.*r+4.*r*r


def plan_curve(*, curvature=4., bowed=False):
    controls, weights = parabolic_controls(curvature=curvature,bowed=bowed)
    return cad.Edge.make_bezier(*((x,y,0.) for x,y in controls),weights=weights)


def registered_fixture():
    graph,a,b,receiver = fixture()
    points, weights = parabolic_controls()
    labels = [f'v{i}' for i in range(len(points))]
    controls = {name:[x,f'{y:.17g} mm + drift'] for name,(x,y) in zip(labels,points,strict=True)}
    graph.set_parameters({**graph.parameters,'drift':0.})
    graph.edit(a.id,parameters={'points':controls,'entities':[{
        'type':'nurbs','degree':4,'points':labels,'weights':weights,'knots':[0.]*5+[1.]*5,
    }]})
    graph.edit(b.id,parameters={'points':{'w0':[1.,1.],'w1':[3.,-3.],'w2':[5.,8.],'w3':[11.,4.]},
                               'entities':[{'type':'nurbs','degree':3,'points':['w0','w1','w2','w3'],
                                            'weights':[1.,.7,1.8,1.2],'knots':[0.]*4+[1.]*4}]})
    return graph,a,b,receiver


class ReducedStationSectionTest(TestCase):
    def test_exact_rational_parabola_changes_the_clock_but_not_the_geometry(self):
        plan, elevation = plan_curve(), rational_nonlinear()
        with self.assertRaises(SketchStationLawMismatch):
            exact_affine_sketch_intersection(plan,NORMALS[0],elevation,NORMALS[1],allow_composed=True)
        direct, = exact_affine_sketch_intersection(plan,NORMALS[0],elevation,NORMALS[1],allow_station_reduction=True)
        reversed_, = exact_affine_sketch_intersection(elevation.reversed(),NORMALS[1],plan,NORMALS[0],
                                                      allow_station_reduction=True)
        self.assertEqual(direct.geom_type,cad.GeomType.BEZIER)
        self.assertAlmostEqual(direct.position_at(0.).X,1.,places=7)
        self.assertAlmostEqual(direct.position_at(1.).X,10.,places=7)
        self.assertAlmostEqual(reversed_.position_at(0.).X,10.,places=7)
        for t in (0.,.14,.29,.51,.73,.88):
            p = elevation.position_at(t)
            if p.X <= 10.:
                exact = cad.Vertex(p.X,ordinate(p.X),p.Z)
                self.assertLess(direct.distance_to(exact),3.e-7)
                self.assertLess(reversed_.distance_to(exact),3.e-7)

    def test_two_geometrically_linear_native_spans_keep_one_true_line(self):
        p = plan_curve(curvature=0.)
        q = cad.Edge.make_bezier((1.,0.,.5),(5.5,0.,2.75),(10.5,0.,5.25),weights=(1.,.78,1.1))
        with self.assertRaises(SketchStationLawMismatch):
            exact_affine_sketch_intersection(p,NORMALS[0],q,NORMALS[1],allow_composed=True)
        line, = exact_affine_sketch_intersection(p,NORMALS[0],q,NORMALS[1],allow_station_reduction=True)
        self.assertEqual(line.geom_type,cad.GeomType.LINE)
        np.testing.assert_allclose(tuple(line.position_at(0.)),(1.,1.7,.5),atol=2.e-7)
        np.testing.assert_allclose(tuple(line.position_at(1.)),(10.,-1.,5.),atol=2.e-7)

    def test_small_real_bow_is_not_replaced_with_a_fitted_parabola(self):
        elevation = rational_nonlinear()
        with self.assertRaises(SketchStationLawMismatch):
            exact_affine_sketch_intersection(plan_curve(bowed=True),NORMALS[0],elevation,NORMALS[1],
                                             allow_station_reduction=True)

    def test_link_reopens_then_updates_the_certified_lateral_law(self):
        graph,a,b,receiver = registered_fixture()
        link, geometry = named_pair(graph,a,b)
        self.assertEqual(link['direction_mode'],EXACT_REDUCED_SKETCH_SECTION)
        self.assertEqual(len(geometry.edges),1)
        with self.assertRaises(SketchStationLawMismatch):
            named_pair(graph,a,b,preserve_exact_mode=EXACT_COMPOSED_SKETCH_SECTION)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        with TemporaryDirectory() as folder:
            archive = Path(folder,'Exact station-reduced intersection.fcad')
            downgraded = Path(folder,'Older station law.fcad')
            save_snapshot(archive,graph.latest_solid,[],[],feature_graph=graph)
            with ZipFile(archive) as current, ZipFile(downgraded,'w') as old:
                manifest = json.loads(current.read('manifest.json'))
                self.assertEqual(manifest['version'],EXACT_REDUCED_SKETCH_SECTION_ARCHIVE)
                for name in current.namelist():
                    old.writestr(name,json.dumps({**manifest,'version':EXACT_REDUCED_SKETCH_SECTION_ARCHIVE-1})
                                 if name == 'manifest.json' else current.read(name))
            with self.assertRaisesRegex(ValueError,'surface projection archive'):
                load_snapshot(downgraded,include_feature_graph=True)
            loaded = load_snapshot(archive,include_feature_graph=True)[-1]
        loaded.set_parameters({**loaded.parameters,'drift':'1.5 mm'})
        self.assertFalse(lost_projections(loaded,receiver.id))
        ((name, edge),) = loaded.results[receiver.id].linked_edges
        self.assertEqual(name,geometry.edges[0][0])
        raised = rational_nonlinear().position_at(.45)
        point = cad.Vertex(raised.X,ordinate(raised.X)+1.5,raised.Z)
        self.assertLess(edge.distance_to(point),3.e-7)
        self.assertEqual(loaded.feature_step(receiver.id).parameters['links'][0]['direction_mode'],
                         EXACT_REDUCED_SKETCH_SECTION)

    def test_preview_and_apply_identify_native_station_reduced_section_and_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,a,b,receiver = registered_fixture()
        before = graph.to_data()
        manager,_ = viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner,_ = owner_fixture.SectionReviewControlsTest.owner(self,manager)
        owner_fixture.SectionReviewControlsTest.choose(self,owner,a,b,second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        option = panel.findChild(QtWidgets.QCheckBox,'sketchIntersectionExactAffine')
        option.setChecked(True)
        session = manager.sketch_modifier
        statuses = []
        manager.status_callback = statuses.append
        session.source, = session.lines
        (key,_), = named_surface_projection_curves(graph.results[b.id])
        session.face = key
        session._preview_faces((key,))
        preview, = session.preview_links
        self.assertEqual(preview['direction_mode'],EXACT_REDUCED_SKETCH_SECTION)
        self.assertIn('Exact synchronized section. Native edges: 1.',statuses[-1])
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        stored, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(stored['direction_mode'],EXACT_REDUCED_SKETCH_SECTION)
        self.assertEqual(stored['target_sketch']['feature_id'],b.id)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
