"""A single terminal span crosses a circular trim exactly once."""
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.sketch_spline_elliptic_endpoint_rim import (
    elliptic_spline_endpoint_rim_projection, valid_elliptic_spline_endpoint_rim_witness,
)
from test_sketch_spline_elliptic_closest import _circle, _face, _spline, _two_spans


class EllipticSplineEndpointRimTest(TestCase):
    def assert_nearest(self, source, face, output):
        for t in np.linspace(0.,1.,31):
            vertex=cad.Vertex(*source.position_at(float(t)))
            self.assertAlmostEqual(min(edge.distance_to(vertex) for _,edge in output.edges),
                                   face.distance_to(vertex),places=6)

    def test_exact_terminal_arc_and_material_are_preserved_in_both_source_directions(self):
        ellipse=cad.Wire([cad.Edge.make_ellipse(1.4,.7,cad.Plane((-5.,-2.,0.)).rotated((0.,0.,21.)))])
        face=_face(ellipse,_circle(3.,0.,2.))
        source=_spline([(-2.,.8,2.),(.25,.9,-1.),(2.2,1.1,3.)],[1.,.88,1.])
        for item,endpoint in ((source,'end'),(source.reversed(),'start')):
            with self.subTest(endpoint=endpoint):
                group,roles,witness=elliptic_spline_endpoint_rim_projection(item,face)
                self.assertEqual((witness['degrees'],witness['opening'],witness['endpoint']),([2],2,endpoint))
                self.assertEqual(roles,['projected','opening:2'] if endpoint=='end' else ['opening:2','projected'])
                arc=group.edges[-1 if endpoint=='end' else 0][1]
                self.assertEqual(arc.geom_type,cad.GeomType.CIRCLE)
                self.assertAlmostEqual(arc.radius,2.,places=8)
                first,second=(edge for _,edge in group.edges)
                self.assertLess((first.position_at(1.)-second.position_at(0.)).length,2.e-8)
                self.assert_nearest(item,face,group)

    def test_weighted_native_knot_remains_on_material_and_tilted_support_works(self):
        loc=cad.Location((18.,-7.,3.),(23.,47.,19.))
        face=_face(_circle(8.,0.,2.5)).moved(loc)
        source=_two_spans().moved(loc)
        projected,roles,witness=elliptic_spline_endpoint_rim_projection(source,face)
        self.assertEqual(witness['degrees'],[2,2])
        self.assertEqual(witness['endpoint'],'end')
        self.assertEqual(roles,['projected','projected','opening:1'])
        self.assert_nearest(source,face,projected)
        a,b,_=(edge for _,edge in projected.edges)
        authored=cad.Vertex(0.,2.,0.).moved(loc).center()
        self.assertLess((a.position_at(1.)-authored).length,1.e-8)
        self.assertLess((b.position_at(0.)-authored).length,1.e-8)

    def test_refuses_inside_knot_a_second_visit_or_a_terminal_touch(self):
        with self.assertRaisesRegex(ValueError,'single circular opening'):
            elliptic_spline_endpoint_rim_projection(_two_spans(),_face(_circle(0.,1.,1.7)))
        source=_spline([(-8.,.8,1.),(0.,.9,1.),(7.,.95,1.)],[1.,.9,1.])
        with self.assertRaisesRegex(ValueError,'single circular opening'):
            elliptic_spline_endpoint_rim_projection(source,_face(_circle(-4.,0.,1.45),_circle(7.,0.,2.)))
        touch=_spline([(-5.,1.,0.),(-2.,1.,1.),(0.,1.,2.)],[1.,1.,1.])
        with self.assertRaisesRegex(ValueError,'single circular opening'):
            elliptic_spline_endpoint_rim_projection(touch,_face(_circle(0.,0.,1.)))

    def test_witness_pins_source_end_and_owner_without_implying_a_through_visit(self):
        source=_spline([(-2.,.8,2.),(.25,.9,-1.),(2.2,1.1,3.)],[1.,.88,1.])
        group,roles,witness=elliptic_spline_endpoint_rim_projection(source,_face(_circle(3.,0.,2.)))
        topology=[{'closed':closed,'types':list(types)} for closed,types in group.topology]
        self.assertTrue(valid_elliptic_spline_endpoint_rim_witness(topology,witness,roles))
        for forged in ({'endpoint':'start'},{'opening':True},{'sense':0},{'degrees':[2,2]},
                       {'openings':['ellipse']}):
            self.assertFalse(valid_elliptic_spline_endpoint_rim_witness(topology,{**witness,**forged},roles))
        self.assertFalse(valid_elliptic_spline_endpoint_rim_witness(topology,witness,['opening:1','projected']))
