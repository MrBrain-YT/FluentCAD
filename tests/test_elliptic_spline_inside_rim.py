"""Unique Euclidean projection of a weighted spline wholly over a circular void."""
from copy import deepcopy
from unittest import TestCase

import build123d as cad
from UI.model.parallel_sweep_native import _convert_edge
from UI.model.sketch_elliptic_disk_closest import EllipticDisk
from UI.model.sketch_spline_elliptic_circular_rim import elliptic_spline_circular_rim_projection
from UI.model.sketch_spline_elliptic_closest import elliptic_spline_projection
from UI.model.sketch_spline_elliptic_inside_rim import (
    elliptic_spline_inside_rim_projection, valid_elliptic_spline_inside_rim_witness,
)
from UI.model.sketch_spline_elliptic_multi_rim import elliptic_spline_multiple_rims_projection
from test_sketch_spline_elliptic_closest import _circle, _face, _spline, _two_spans


def two_spans():
    return _two_spans().scale(.2).moved(cad.Location((1.,.35,0.)))


class EllipticSplineInsideRimTest(TestCase):
    def assertExactFeet(self, source, face, output):
        group, roles, witness = output
        frame = EllipticDisk.from_face(face,pierced=True,allow_elliptic=True)
        circle = frame.openings[witness['opening']-1]
        normal = face.normal_at()
        for index,(record,span) in enumerate(zip(group.edges,_convert_edge(source),strict=True),1):
            name, arc = record
            self.assertEqual(name,f'section:1:{index}')
            self.assertEqual(arc.geom_type,cad.GeomType.CIRCLE)
            self.assertEqual(roles[index-1],f'opening:{witness["opening"]}')
            self.assertAlmostEqual(arc.radius,circle.major,places=9)
            original = span.edge()
            for station in (0.,.04,.26,.54,.79,.98,1.):
                p=original.position_at(station)
                radial=p-circle.axes.center
                radial-=normal*radial.dot(normal)
                expected=circle.axes.center+radial.normalized()*circle.major
                self.assertLess(arc.distance_to(cad.Vertex(*expected)),2.e-8)
                self.assertAlmostEqual(face.distance_to(cad.Vertex(*p)),(expected-p).length,places=7)
                if station in (0.,1.):
                    self.assertLess((arc.position_at(station)-expected).length,2.e-8)
        return tuple(edge for _,edge in group.edges)

    def test_exact_native_circle_for_each_weighted_span_and_reversed_native_knot(self):
        ellipse=cad.Wire([cad.Edge.make_ellipse(1.3,.7,cad.Plane((-5.,-2.,0.)).rotated((0.,0.,31.)))])
        face=_face(ellipse,_circle(1.,-.5,2.4),_circle(6.,-1.,1.1),_circle(8.,2.,.55))
        source=two_spans()
        projected=elliptic_spline_inside_rim_projection(source,face)
        arcs=self.assertExactFeet(source,face,projected)
        self.assertEqual(projected[2]['degrees'],[2,2])
        self.assertEqual(projected[2]['openings'][projected[2]['opening']-1],'circle')
        self.assertLess((arcs[0].position_at(1.)-arcs[1].position_at(0.)).length,1.e-9)
        reverse=elliptic_spline_inside_rim_projection(source.reversed(),face)
        reversed_arcs=self.assertExactFeet(source.reversed(),face,reverse)
        self.assertEqual(reverse[2]['sense'],-projected[2]['sense'])
        self.assertEqual(reverse[2]['opening'],projected[2]['opening'])
        for forward,back in zip(arcs,reversed_arcs[::-1],strict=True):
            self.assertLess((forward.position_at(0.)-back.position_at(1.)).length,1.e-9)

    def test_tilted_plane_and_off_plane_spline_have_the_same_radial_solution(self):
        loc=cad.Location((18.,-7.,3.),(23.,47.,19.))
        face=_face(_circle(1.,-.5,2.5)).moved(loc)
        source=two_spans().moved(loc)
        result=elliptic_spline_inside_rim_projection(source,face)
        self.assertExactFeet(source,face,result)

    def test_outlying_control_pole_does_not_replace_whole_interval_proof(self):
        face=_face(_circle(0.,0.,2.))
        source=_spline([(-1.3,.75,2.),(0.,3.,-4.),(1.3,.75,3.)],[1.,.14,1.])
        result=elliptic_spline_inside_rim_projection(source,face)
        self.assertExactFeet(source,face,result)
        with self.assertRaisesRegex(ValueError,'strictly over one circular opening'):
            elliptic_spline_inside_rim_projection(
                _spline([(-1.3,.75,2.),(0.,4.,-4.),(1.3,.75,3.)],[1.,1.,1.]),face)

    def test_rejects_center_crossing_and_nonmonotone_radial_turn_with_valid_planar_motion(self):
        face=_face(_circle(0.,0.,3.))
        for controls in ([(-1.5,0.,1.),(0.,0.,-1.),(1.5,0.,2.)],
                         [(0.4,.4,1.),(.9,2.,-1.),(2.,.8,2.)]):
            with self.subTest(controls=controls):
                source=_spline(controls,[1.,1.,1.])
                with self.assertRaisesRegex(ValueError,'one increasing directed station'):
                    elliptic_spline_inside_rim_projection(source,face)

    def test_refuses_boundary_contact_non_circular_opening_and_separate_holes(self):
        tangent=_spline([(-1.,1.,1.),(0.,3.,-1.),(1.,1.,2.)],[1.,1.,1.])
        with self.assertRaisesRegex(ValueError,'strictly over one circular opening'):
            elliptic_spline_inside_rim_projection(tangent,_face(_circle(0.,0.,2.)))
        ellipse=cad.Wire([cad.Edge.make_ellipse(2.4,1.8,cad.Plane((1.,-.5,0.)))])
        with self.assertRaisesRegex(ValueError,'strictly over one circular opening'):
            elliptic_spline_inside_rim_projection(two_spans(),_face(ellipse))
        with self.assertRaisesRegex(ValueError,'strictly over one circular opening'):
            elliptic_spline_inside_rim_projection(two_spans(),_face(_circle(-.5,.4,.7),_circle(2.6,.4,.7)))

    def test_existing_modes_do_not_relabel_a_fully_interior_spline(self):
        face=_face(_circle(1.,-.5,2.4))
        source=_spline([(-.6,.1,2.),(1.,1.,-2.),(2.6,.1,3.)],[1.,.8,1.])
        for method in (elliptic_spline_projection,elliptic_spline_circular_rim_projection,
                       elliptic_spline_multiple_rims_projection):
            with self.subTest(method=method.__name__), self.assertRaises(ValueError):
                method(source,face)

    def test_witness_validates_source_span_count_types_and_the_actual_hole_owner(self):
        face=_face(_circle(1.,-.5,2.4),_circle(6.,0.,1.))
        group,roles,witness=elliptic_spline_inside_rim_projection(two_spans(),face)
        topology=[{'closed':closed,'types':list(types)} for closed,types in group.topology]
        self.assertTrue(valid_elliptic_spline_inside_rim_witness(topology,witness,roles))
        for key,value in (('opening',True),('opening',3-witness['opening']),('degrees',[3]),('sense',False),
                          ('openings',['ellipse','ellipse']),('sense',0)):
            with self.subTest(key=key,value=value):
                self.assertFalse(valid_elliptic_spline_inside_rim_witness(topology,{**witness,key:value},roles))
        for field,value in (('closed',True),('types',['CIRCLE','BEZIER'])):
            wrong=deepcopy(topology)
            wrong[0][field]=value
            self.assertFalse(valid_elliptic_spline_inside_rim_witness(wrong,witness,roles))
        self.assertFalse(valid_elliptic_spline_inside_rim_witness(topology,witness,roles[:1]))
