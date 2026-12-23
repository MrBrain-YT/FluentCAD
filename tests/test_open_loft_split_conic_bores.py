"""Segmented native hole contours are identified by their complete analytic locus."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad

from UI.model.feature_graph import FeatureGraph
from UI.model.loft_section_sources import _positive_period, _conic_bore_identity
from UI.model.snapshot import load_snapshot, save_snapshot
from test_elliptical_polygon_native_bores import select_face
from test_open_loft_native_bores import cap, fixture, reviewed, target_caps
from test_parallel_sweep_native import volume
import test_zz_sweep_native_guides as viewport


def split_holes(z, centers, circle_cuts, ellipse_cuts):
    exterior = cad.Wire.make_rect(14.,14.,cad.Plane(origin=(0.,0.,z)))
    axis = cad.Vector(math.cos(math.radians(21.)),math.sin(math.radians(21.)),0.)
    support = cad.Plane((*centers[1],z), x_dir=axis, z_dir=(0.,0.,1.))
    circle_plane = cad.Plane(origin=(*centers[0],z))
    circles = [cad.Edge.make_circle(.42,circle_plane,start_angle=a,end_angle=b)
               for a,b in zip(circle_cuts[:-1],circle_cuts[1:],strict=True)]
    ellipses = [cad.Edge.make_ellipse(.55,.34,plane=support,start_angle=a,end_angle=b)
                for a,b in zip(ellipse_cuts[:-1],ellipse_cuts[1:],strict=True)]
    return cad.Face(exterior,[cad.Wire(circles),cad.Wire(ellipses)])


class ConicPeriodWitnessTest(unittest.TestCase):
    def test_accepts_exact_cover_across_authored_seam_but_not_overlaps_or_a_gap(self):
        starts = ((.41,1.3),(1.71,2.1),(3.81,math.tau-3.4))
        self.assertTrue(_positive_period(starts,1.e-9))
        # Equal total span cannot hide overlap on one side and a gap on another.
        self.assertFalse(_positive_period((starts[0],(1.71+.1,2.1),starts[2]),1.e-9))
        self.assertFalse(_positive_period(((0.,math.pi),(.01,math.pi)),1.e-9))
        self.assertFalse(_positive_period(((0.,math.pi),(math.pi,math.pi-.001)),1.e-9))
        self.assertFalse(_positive_period(((0.,math.tau),(0.,math.tau)),1.e-9))

    def test_different_partitions_reversed_direction_and_rotated_locators_keep_one_key(self):
        centers = ((-3.,0.),(3.,0.))
        original = cap(0.,centers)
        separated = split_holes(0.,centers,(35.,122.,265.,395.),(61.,203.,421.))
        pose = cad.Pos(18.,-3.,13.) * cad.Rot(44.,-16.,25.)
        for source,target in zip(original.inner_wires(),separated.inner_wires(),strict=True):
            token = _conic_bore_identity(source,cad.Location())
            self.assertIsNotNone(token)
            self.assertEqual(_conic_bore_identity(target,cad.Location()),token)
            reversed_wire = cad.Wire(tuple(edge.reversed() for edge in reversed(target.order_edges())))
            self.assertEqual(_conic_bore_identity(reversed_wire,cad.Location()),token)
            self.assertEqual(_conic_bore_identity(target.moved(pose),pose.inverse()),token)
        # One mixed circle and ellipse, though topologically joined, is no
        # longer interchangeable with the location's original round hole.
        edge = cad.Edge.make_circle(1.,start_angle=0.,end_angle=180.)
        altered = cad.Edge.make_ellipse(1.,.7,start_angle=180.,end_angle=360.)
        self.assertIsNone(_conic_bore_identity(cad.Wire((edge,altered)),cad.Location()))


class SplitConicLoftTest(unittest.TestCase):
    def test_open_loft_replays_the_same_native_matches_on_different_step_seams(self):
        graph, operation, stock, _ = fixture()
        ordinary = graph.inserting(len(graph.features),[operation])
        first = split_holes(0.,((-3.,0.),(3.,0.)),(25.,174.,276.,385.),(11.,196.,278.,371.))
        last = split_holes(10.,((0.,3.),(0.,-3.)),(10.,209.,370.),(48.,155.,249.,408.))
        prisms = (cad.Solid.extrude(first,(0,0,-.8)),cad.Solid.extrude(last,(0,0,.8)))
        amended_stock = viewport.frozen('Imported native arc seams',cad.Compound(prisms))
        revised = FeatureGraph([amended_stock])
        body = revised.results[amended_stock.id]
        names = revised.body_names[amended_stock.id]
        caps = [select_face(body,cad.Vector(0,0,z)) for z in (0.,10.)]
        records = [reviewed(body,amended_stock.id,names,index) for index in caps]
        pairs = [[0,records[0][1][kind],records[1][1][kind]] for kind in ('CIRCLE','ELLIPSE')]
        self.assertEqual(pairs,operation.parameters['hole_matches'])
        reselected = replace(operation,parameters={**operation.parameters,'sections':[row[0] for row in records]})
        loft = revised.inserting(len(revised.features),[reselected])
        result = loft.latest_solid.solids()[-1]
        baseline = ordinary.latest_solid.solids()[-1]
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(volume(result),volume(baseline),delta=2.e-5)
        for t in (.15,.45,.83):
            self.assertTrue(result.is_inside(cad.Vector(0.,0.,10.*t)))
            self.assertFalse(result.is_inside(cad.Vector(-3.+3.*t,3.*t,10.*t)))
            self.assertFalse(result.is_inside(cad.Vector(3.-3.*t,-3.*t,10.*t)))
        with TemporaryDirectory() as loc:
            file = Path(loc, 'imported-conic-seams.fcad')
            save_snapshot(file,loft.latest_solid,[],[],feature_graph=loft)
            opened = load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(opened.feature_step(operation.id),reselected)
            self.assertAlmostEqual(volume(opened.latest_solid.solids()[-1]),volume(result),delta=1.e-7)
