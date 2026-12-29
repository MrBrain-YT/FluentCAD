"""Two terminal arcs keep distinct circular owners and exact intervening material."""
from copy import deepcopy
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.sketch_spline_elliptic_endpoint_rim import elliptic_spline_endpoint_rim_projection
from UI.model.sketch_spline_elliptic_inside_rim import elliptic_spline_inside_rim_projection
from UI.model.sketch_spline_elliptic_multi_rim import elliptic_spline_multiple_rims_projection
from UI.model.sketch_spline_elliptic_two_endpoint_rims import (
    elliptic_spline_two_endpoint_rims_projection, valid_elliptic_spline_two_endpoint_rims_witness,
)
from test_sketch_spline_elliptic_closest import _circle, _face, _spline, _two_spans


def single_span():
    return _spline([(-4.,.75,2.),(.1,1.05,-2.),(4.,.9,3.)],[1.,.96,1.])


def two_owner_face():
    ellipse=cad.Wire([cad.Edge.make_ellipse(1.3,.7,cad.Plane((0.,-2.5,0.)).rotated((0.,0.,22.)))])
    return _face(_circle(-4.,0.,1.5),ellipse,_circle(4.,0.,1.6))


class EllipticSplineTwoEndpointRimsTest(TestCase):
    def assert_exact_nearest_feet(self, source, face, output):
        for t in np.linspace(0.,1.,45):
            vertex=cad.Vertex(*source.position_at(float(t)))
            self.assertAlmostEqual(min(edge.distance_to(vertex) for _,edge in output.edges),
                                   face.distance_to(vertex),places=6)

    def test_same_span_both_native_ports_keep_material_gap_and_reverse_source_order(self):
        face,source=two_owner_face(),single_span()
        first,roles,witness=elliptic_spline_two_endpoint_rims_projection(source,face)
        self.assertEqual(roles,['opening:1','projected','opening:3'])
        self.assertEqual([edge.geom_type.name for _,edge in first.edges],['CIRCLE','BEZIER','CIRCLE'])
        self.assertEqual(witness['degrees'],[2])
        self.assertEqual(witness['openings'],['circle','ellipse','circle'])
        self.assertEqual([entry[0] for entry in witness['ends']],[1,3])
        self.assert_exact_nearest_feet(source,face,first)
        reverse,roles,opposite=elliptic_spline_two_endpoint_rims_projection(source.reversed(),face)
        self.assertEqual(roles,['opening:3','projected','opening:1'])
        self.assertEqual(opposite['ends'],[[owner,-sign] for owner,sign in reversed(witness['ends'])])
        self.assert_exact_nearest_feet(source.reversed(),face,reverse)
        for (_,a),(_,b) in zip(first.edges,reversed(reverse.edges),strict=True):
            self.assertLess((a.position_at(0.)-b.position_at(1.)).length,2.e-8)
            self.assertLess((a.position_at(1.)-b.position_at(0.)).length,2.e-8)

    def test_authored_interior_knot_remains_on_material_and_world_placement_is_exact(self):
        loc=cad.Location((6.,-9.,2.),(19.,34.,17.))
        face=_face(_circle(-8.,0.,2.55),_circle(8.,0.,2.55)).moved(loc)
        source=_two_spans().moved(loc)
        group,roles,witness=elliptic_spline_two_endpoint_rims_projection(source,face)
        self.assertEqual(roles,['opening:1','projected','projected','opening:2'])
        self.assertEqual(witness['degrees'],[2,2])
        expected=cad.Vertex(0.,2.,0.).moved(loc).center()
        self.assertLess((group.edges[1][1].position_at(1.)-expected).length,1.e-8)
        self.assertLess((group.edges[2][1].position_at(0.)-expected).length,1.e-8)
        self.assert_exact_nearest_feet(source,face,group)

    def test_no_hidden_interior_visit_or_ambiguous_endpoint_or_shared_owner(self):
        source=single_span()
        for face in (_face(_circle(-4.,0.,1.5)),
                     _face(_circle(-4.,0.,1.5),_circle(4.,0.,.9)),
                     _face(_circle(-4.,0.,1.5),_circle(4.,0.,1.6),_circle(0.,0.,1.15)),
                     _face(_circle(0.,0.,4.6))):
            with self.subTest(holes=len(face.inner_wires())),self.assertRaisesRegex(ValueError,'different circular openings'):
                elliptic_spline_two_endpoint_rims_projection(source,face)

    def test_previous_modes_do_not_replace_two_terminal_rims(self):
        face,source=two_owner_face(),single_span()
        for method in (elliptic_spline_endpoint_rim_projection,elliptic_spline_inside_rim_projection,
                       elliptic_spline_multiple_rims_projection):
            with self.subTest(method=method.__name__),self.assertRaises(ValueError):
                method(source,face)

    def test_witness_pin_distinct_directed_owners_and_native_material_count(self):
        group,roles,witness=elliptic_spline_two_endpoint_rims_projection(single_span(),two_owner_face())
        topology=[{'closed':closed,'types':list(types)} for closed,types in group.topology]
        self.assertTrue(valid_elliptic_spline_two_endpoint_rims_witness(topology,witness,roles))
        for forged in ({'ends':witness['ends'][::-1]}, {'ends':[witness['ends'][0]]*2},
                       {'ends':[[2,1],witness['ends'][1]]}, {'ends':[[1,True],witness['ends'][1]]},
                       {'degrees':[2,2]}):
            self.assertFalse(valid_elliptic_spline_two_endpoint_rims_witness(topology,{**witness,**forged},roles))
        wrong=deepcopy(topology)
        wrong[0]['types'][1]='CIRCLE'
        self.assertFalse(valid_elliptic_spline_two_endpoint_rims_witness(wrong,witness,roles))
