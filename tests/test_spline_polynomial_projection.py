"""Directed polynomial restrictions on certified native spline patches."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.GeomConvert import GeomConvert

from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_surface_projection,named_surface_projection_curves
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.spline_iso_vector import project_line_to_spline_iso,SPLINE_ISO_VECTOR_ARCHIVE,SPLINE_ISO_SPLIT_ARCHIVE
from UI.model.split_face_groups import review_split_face_groups
from test_spline_iso_vector import fixture,patch
from test_sheet_base_flange import archive_version

POINTS=((1.8,2.1,5.),(3.,3.8,5.),(4.2,2.7,5.))


def source(weights=None):
    return cad.Edge.make_bezier(*POINTS,weights=weights)


def polynomial_graph():
    graph,base,plane,original,index,step=fixture()
    args={'points':dict(zip('abc',[list(p[:2]) for p in POINTS],strict=True)),
          'entities':[{'type':'nurbs','points':list('abc'),'degree':2,
                       'knots':[0.,0.,0.,1.,1.,1.],'weights':[1.,1.,1.]}]}
    graph.edit(original.id,parameters=args)
    return graph,base,plane,original,index,step


class PolynomialSplineProjectionTest(unittest.TestCase):
    def assert_native_values(self,curve,original,face):
        adapted=BRepAdaptor_Surface(face.wrapped,True)
        geometry,low,high=native_curve(original)
        for t in (0.,.03,.22,.42,.67,.91,1.):
            p=geometry.Value(low+(high-low)*t)
            expected=adapted.Value(p.X()/6.,p.Y()/6.)
            self.assertLess(curve.distance_to(cad.Vertex(*expected.Coord())),2.e-7)

    def test_quadratic_restriction_is_exact_on_nonplanar_bezier_and_bspline(self):
        for target in (patch(),patch(True)):
            original=source()
            result=project_line_to_spline_iso(original,target,(0.,0.,-1.))
            self.assertEqual(result.geom_type,cad.GeomType.BEZIER)
            self.assert_native_values(result,original,target)
            self.assertAlmostEqual(result.position_at(0.).X,1.8)
            self.assertAlmostEqual(result.position_at(1.).X,4.2)
            self.assertNotAlmostEqual(result.position_at(.5).Z,result.position_at(0.).Z)

    def test_joined_polynomial_spans_and_reverse_keep_native_curve(self):
        curve,_,_=native_curve(source())
        bspline=GeomConvert.CurveToBSplineCurve_s(curve)
        bspline.InsertKnot(.38,1,1.e-10)
        edge=cad.Edge(BRepBuilderAPI_MakeEdge(bspline).Edge())
        target=patch()
        result=project_line_to_spline_iso(edge.reversed(),target,(0.,0.,-1.))
        self.assertEqual(result.geom_type,cad.GeomType.BSPLINE)
        self.assert_native_values(result,edge,target)
        self.assertAlmostEqual(result.position_at(0.).X,4.2)
        self.assertAlmostEqual(result.position_at(1.).X,1.8)

    def test_nonpolynomial_oversize_degree_and_backwards_fail_closed(self):
        target=patch()
        with self.assertRaisesRegex(ValueError,'Only polynomial'):
            project_line_to_spline_iso(source([1.,1.4,1.]),target,(0.,0.,-1.))
        cubic=cad.Edge.make_bezier(POINTS[0],(2.4,2.7,5.),(3.6,3.8,5.),POINTS[-1])
        with self.assertRaisesRegex(ValueError,'degree budget'):
            project_line_to_spline_iso(cubic,target,(0.,0.,-1.))
        with self.assertRaisesRegex(ValueError,'first-forward'):
            project_line_to_spline_iso(source(),target,(0.,0.,1.))
        outside=cad.Edge.make_bezier(POINTS[0],(3.,4.8,5.),POINTS[-1])
        with self.assertRaisesRegex(ValueError,'control hull exceeds'):
            project_line_to_spline_iso(outside,target,(0.,0.,-1.))

    def test_actual_split_face_with_authored_polynomial_source_and_archive(self):
        graph,base,_,_,_,step=polynomial_graph()
        result,seams=review_split_face_groups(graph.latest_solid,base.id,graph.body_names[base.id],[step.parameters],graph.results,draft=True)
        self.assertEqual(len(result.faces()),len(graph.latest_solid.faces())+1)
        self.assertAlmostEqual(result.volume,graph.latest_solid.volume)
        self.assertEqual(len(seams),1)
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'split.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),SPLINE_ISO_SPLIT_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)

    def test_sketch_can_link_and_replay_authored_polynomial_source(self):
        graph,base,plane,source_step,index,_=polynomial_graph()
        sketch=graph.results[source_step.id]
        (key,edge),=named_surface_projection_curves(sketch)
        link,geometry=make_surface_projection(source_step.id,sketch,key,base.id,graph.latest_solid,index,
                                              graph.body_names[base.id],(0.,0.,-1.))
        target=graph.latest_solid.faces()[index]
        self.assert_native_values(geometry.edges[0][1],edge,target)
        dest=Feature.create('Polynomial projected curve','planar_sketch',{'entities':[],'links':[link]},plane.id)
        built=graph.inserting(len(graph.features),[dest])
        with TemporaryDirectory() as loc:
            file=Path(loc,'project.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),SPLINE_ISO_VECTOR_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.results[dest.id].linked_edges[0][0],geometry.edges[0][0])
