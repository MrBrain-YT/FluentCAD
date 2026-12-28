"""Stable solid vertices project onto proper weighted trims with three/four holes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost,rebuild_surface_projection,validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections,lost_vertex_projection_repair,relink_lost_projection
from UI.model.sketch_rational_bspline_point_projection import (
    MULTI_RECTANGULAR_BSPLINE_OPENINGS,closest_multi_opened_rectangular_rational_bspline_point,
)
from UI.model.sketch_round_vertex_projection import (
    MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST,MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST_ARCHIVE,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST,ROUND_VERTEX_FAMILY,round_vertex_family_for_face,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_cone_window_section_links import copy_with_version
from test_multi_opened_rectangular_rational_bspline_links import fixture as points
from test_opened_rational_bspline_vertex_links import project as vertex_project
from test_rational_bspline_point_links import top
from test_sketch_rational_bspline_point_projection import normal_query


FAMILY = 'rational-bspline-subtrim-with-multiple-openings'


def fixture(*, fourth=False, dimensions=(.28,.31,.45)):
    graph,surface,_,_,plane,receiver,tri,quad,moving = points()
    _,origin = normal_query(surface,(2.92,2.04),.30) if fourth else normal_query(surface,(5.06,-.81),.24)
    _,new = normal_query(surface,(3.08,.7),.24)
    box = cad.Box(*dimensions,align=(cad.Align.MIN,)*3).translate(origin)
    source = Feature.create('Original solid vertex','frozen_body',{'brep':encode_body(box)})
    located = Feature.create('Adjust original vertex','move',{'translation':[0.,0.,0.]},source.id)
    graph = graph.inserting(len(graph.features)-1,[source,located])
    index, = (i for i,vertex in enumerate(graph.results[located.id].vertices())
              if (vertex.center()-origin).length < 1.e-8)
    return graph,surface,plane,receiver,tri,quad,moving,located,index,origin,new


def project(graph, source, index, target, *, link_id=None):
    return vertex_project(graph,source,index,target,family=FAMILY,link_id=link_id)


class MultiOpenedRectangularBSplineVertexLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def test_vertex_moves_from_fourth_family_wall_to_material_without_repinning(self):
        graph,surface,plane,receiver,tri,quad,_,source,index,origin,new = fixture()
        face = graph.results[quad.id].faces()[top(graph,quad)]
        self.assertEqual(round_vertex_family_for_face(face),FAMILY)
        link,initial = project(graph,source,index,quad)
        other,_ = project(graph,source,index,tri)
        self.assertEqual(other[MULTI_RECTANGULAR_BSPLINE_OPENINGS],3)
        self.assertEqual((link['direction_mode'],link[ROUND_VERTEX_FAMILY],link[MULTI_RECTANGULAR_BSPLINE_OPENINGS]),
                         (MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST,FAMILY,4))
        self.assert_point(initial.points[0],closest_multi_opened_rectangular_rational_bspline_point(origin,face).point)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(source.id,parameters={'translation':list(new-origin)})
        graph.edit(plane.id,parameters={'origin':[1.,2.,9.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertEqual(set(feature_dependencies(graph.feature_step(receiver.id))),{plane.id,source.id,quad.id})
        archived, = graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(archived['source_vertex'],link['source_vertex'])
        expected = surface.Value(3.08,.7).Coord()
        self.assert_point(graph.results[receiver.id].linked_points[0],expected)
        with TemporaryDirectory() as work:
            fresh,old = (Path(work)/name for name in ('vertex.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertEqual(opened.to_data(),graph.to_data())
        self.assertFalse(lost_projections(opened,receiver.id))
        self.assert_point(opened.results[receiver.id].linked_points[0],expected)

    def test_repair_keeps_original_rim_foot_when_a_different_hole_count_exposes_material(self):
        graph,surface,_,receiver,tri,quad,moving,source,index,origin,_ = fixture(fourth=True)
        link,geometry = project(graph,source,index,moving)
        a,b = (cad.Vector(surface.Value(u,1.95).Coord()) for u in (2.62,3.22))
        span = b-a
        fraction = (origin-a).dot(span)/span.dot(span)
        self.assertTrue(0. < fraction < 1.)
        rim = a+span*fraction
        self.assert_point(geometry.points[0],rim)
        self.assertAlmostEqual((rim-origin).length,.313601642,places=8)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=tri.id)
        self.assertEqual(lost_vertex_projection_repair(graph,receiver.id,link['id'])[0],'target_face')
        self.assert_point(graph.results[receiver.id].linked_points[0],rim)
        with TemporaryDirectory() as work:
            fn = Path(work)/'lost rim.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(fn,include_feature_graph=True)[-1]
        self.assertTrue(lost_projections(opened,receiver.id))
        self.assert_point(opened.results[receiver.id].linked_points[0],rim)
        before = opened.to_data()
        wrong,wrong_point = project(opened,source,index,tri,link_id=link['id'])
        interior = cad.Vector(surface.Value(2.92,2.04).Coord())
        self.assert_point(wrong_point.points[0],interior)
        self.assertGreater((interior-rim).length,.09)
        with self.assertRaisesRegex(ValueError,'original opening count'):
            relink_lost_projection(opened,receiver.id,link['id'],wrong,wrong_point)
        self.assertEqual(opened.to_data(),before)
        replacement,point = project(opened,source,index,quad,link_id=link['id'])
        repaired = relink_lost_projection(opened,receiver.id,link['id'],replacement,point)
        self.assertFalse(lost_projections(repaired,receiver.id))
        self.assert_point(repaired.results[receiver.id].linked_points[0],rim)
        self.assertEqual(repaired.feature_step(receiver.id).parameters['links'][0]['source_vertex'],link['source_vertex'])
        self.assertEqual(opened.to_data(),before)

    def test_strict_vertex_schema_does_not_inherit_older_archive_or_false_counts(self):
        graph,_,_,_,_,quad,_,source,index,_,_ = fixture()
        link,_ = project(graph,source,index,quad)
        for actual in (None,2,5,4.,'4',True):
            with self.subTest(count=actual),self.assertRaisesRegex(ValueError,'reviewed count of three or four'):
                validate_surface_projection({**link,MULTI_RECTANGULAR_BSPLINE_OPENINGS:actual})
        with self.assertRaisesRegex(ValueError,'Only the reviewed trimmed B-spline'):
            validate_surface_projection({**link,'direction_mode':OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST})
        tampered = {**link,MULTI_RECTANGULAR_BSPLINE_OPENINGS:3}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'original opening count'):
            rebuild_surface_projection(tampered,graph.results[source.id],graph.results[quad.id],
                                       graph.body_names[quad.id],source_names=graph.body_names[source.id])
