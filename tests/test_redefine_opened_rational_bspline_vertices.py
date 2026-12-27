"""Plane redefinition preserves holed-surface feet and rejects a lost trim family."""
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_multi_opened_rational_bspline_point_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from test_opened_rational_bspline_vertex_links import fixture,project
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query
from test_sketch_redefine_rational_bspline_points import receiving_planes


class RedefineOpenedRationalBSplineVerticesTest(TestCase):
    def test_distinct_datum_and_vertex_feet_stay_on_their_walls_after_tilt(self):
        graph,surface,receiver,_,_,stock,_,vertex,index,source,destination=fixture()
        graph,(_,tilted)=receiving_planes(graph,receiver)
        _,query=normal_query(surface,(2.42,1.36),.21)
        datum=Feature.create('Точка у верхнего отверстия','datum_point',point_params(*query))
        graph=graph.inserting(len(graph.features)-1,[datum])
        named,named_foot=make_multi_opened_rational_bspline_point_projection(
            datum.id,graph.results[datum.id],stock.id,graph.results[stock.id],top(graph,stock),graph.body_names[stock.id])
        solid,solid_foot=project(graph,vertex,index,stock,family='rational-bspline-multiple-openings')
        graph.edit(receiver.id,parameters={'entities':[],'links':[named,solid]})
        before=graph.to_data()
        review=redefine_sketch_plane(graph,receiver.id,tilted.id,allow_reorient=True)
        self.assertEqual(review.fixed_bspline_projection_points,(named['id'],solid['id']))
        self.assertFalse(review.reprojected_links)
        self.assertEqual(graph.to_data(),before)
        after=review.graph
        unchanged=after.results[receiver.id].linked_points
        for actual,expected in zip(unchanged,(named_foot.points[0],solid_foot.points[0]),strict=True):
            self.assertLess((cad.Vector(actual)-expected).length,2.e-8)
        after.edit(vertex.id,parameters={'translation':list(destination-source)})
        self.assertFalse(lost_projections(after,receiver.id))
        moved=after.results[receiver.id].linked_points
        self.assertLess((moved[0]-unchanged[0]).length,2.e-8)
        self.assertAlmostEqual(moved[1].X,surface.Value(5.35,1.1).X(),places=8)
        self.assertEqual(after.feature_step(receiver.id).parameters['links'][1]['source_vertex'],solid['source_vertex'])

    def test_redefine_refuses_when_pose_now_points_to_a_different_hole_family(self):
        graph,_,receiver,_,two,_,moving,vertex,index,_,_=fixture()
        graph,(alternate,_)=receiving_planes(graph,receiver)
        old,expected=project(graph,vertex,index,moving,family='rational-bspline-multiple-openings')
        graph.edit(receiver.id,parameters={'entities':[],'links':[old]})
        graph.edit(moving.id,input_id=two.id)
        before=graph.to_data()
        self.assertTrue(lost_projections(graph,receiver.id))
        self.assertLess((graph.results[receiver.id].linked_points[0]-expected.points[0]).length,2.e-8)
        with self.assertRaisesRegex(ValueError,'Restore the live B-spline-face point projection'):
            redefine_sketch_plane(graph,receiver.id,alternate.id,allow_reorient=True,allow_reproject=True)
        self.assertEqual(graph.to_data(),before)
