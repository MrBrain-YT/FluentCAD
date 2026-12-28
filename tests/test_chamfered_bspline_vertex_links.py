"""One real solid vertex links to the original finite rational chamfer."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, validate_surface_projection
from UI.model.sketch_chamfered_bspline_point_projection import CHAMFERED_BSPLINE_POINT_TRIM
from UI.model.sketch_lost_projections import lost_projections, lost_vertex_projection_repair, relink_lost_projection
from UI.model.sketch_round_vertex_projection import (
    CHAMFERED_RATIONAL_BSPLINE_VERTEX_ARCHIVE, CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST,
    ROUND_VERTEX_FAMILY, round_vertex_family_for_face,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_chamfered_rational_bspline_point_links import fixture as points
from test_chamfered_rational_bspline_point_projection import TRIMMED, bevel_query
from test_cone_window_section_links import copy_with_version
from test_opened_rational_bspline_vertex_links import project as round_project
from test_rational_bspline_point_links import top
from test_sheet_base_flange import archive_version
from test_sketch_rational_bspline_point_projection import chart, normal_query


FAMILY = 'rational-bspline-chamfered'


def fixture():
    graph,targets,(_,_,plane,receiver),(expected,_,query) = points()
    body = Feature.create('Исходное тело с вершиной','frozen_body',{'brep':encode_body(
        cad.Box(.24,.28,.46,align=(cad.Align.MIN,)*3).translate(query))})
    source = Feature.create('Положение исходной вершины','move',{'translation':[0.,0.,0.]},body.id)
    graph = graph.inserting(len(graph.features)-1,[body,source])
    vertex, = (i for i,v in enumerate(graph.results[source.id].vertices()) if (v.center()-query).length<1.e-8)
    return graph,targets,(body,source,vertex,plane,receiver),(expected,query)


def project(graph, source, index, target, *, link_id=None, family=FAMILY):
    return round_project(graph,source,index,target,family=family,link_id=link_id)


class ChamferedBSplineVertexLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def reopen(self, graph):
        with TemporaryDirectory() as work:
            fresh,old = (Path(work)/name for name in ('vertex trim.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),CHAMFERED_RATIONAL_BSPLINE_VERTEX_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,CHAMFERED_RATIONAL_BSPLINE_VERTEX_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        return loaded

    def test_exact_pinned_vertex_moves_between_bevel_and_true_interior(self):
        graph,(_,_,_,_,moving),(_,source,vertex,plane,receiver),(expected,query) = fixture()
        face = graph.results[moving.id].faces()[top(graph,moving)]
        self.assertEqual(round_vertex_family_for_face(face),FAMILY)
        link,preview=project(graph,source,vertex,moving)
        self.assertEqual(link[ROUND_VERTEX_FAMILY],FAMILY)
        self.assertEqual(link['direction_mode'],CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST)
        self.assertEqual(link['source_vertex']['feature_id'],source.id)
        self.assert_point(preview.points[0],expected)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        interior, nearby=normal_query(chart(),(3.41,.2),.2)
        shift=cad.Vector(.12,-.07,.05)
        graph.edit(moving.id,parameters={'translation':list(shift)})
        graph.edit(source.id,parameters={'translation':list(nearby+shift-query)})
        graph.edit(plane.id,parameters={'origin':[1.,2.,8.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertEqual(set(feature_dependencies(graph.feature_step(receiver.id))),{source.id,moving.id,plane.id})
        self.assert_point(graph.results[receiver.id].linked_points[0],interior+shift)
        saved,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['source_vertex'],link['source_vertex'])
        self.assertEqual(saved[CHAMFERED_BSPLINE_POINT_TRIM],link[CHAMFERED_BSPLINE_POINT_TRIM])
        reopened=self.reopen(graph)
        self.assertEqual(reopened.to_data(),graph.to_data())
        self.assert_point(reopened.results[receiver.id].linked_points[0],interior+shift)
        _,edge,next_query=bevel_query(chart(),*TRIMMED[2:4],.72)
        reopened.edit(source.id,parameters={'translation':list(next_query+shift-query)})
        self.assertFalse(lost_projections(reopened,receiver.id))
        self.assert_point(reopened.results[receiver.id].linked_points[0],edge+shift)

    def test_repair_keeps_original_vertex_and_refuses_new_diagonal(self):
        graph,(original,changed,rect,opened,moving),(body,source,vertex,_,receiver),(expected,_) = fixture()
        record,_ = project(graph,source,vertex,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[record]})
        for wrong in (changed,rect,opened):
            with self.subTest(wrong=wrong.name):
                graph.edit(moving.id,input_id=wrong.id)
                self.assertEqual(lost_vertex_projection_repair(graph,receiver.id,record['id'])[0],'target_face')
                self.assert_point(graph.results[receiver.id].linked_points[0],expected)
        graph.edit(moving.id,input_id=changed.id)
        loaded=self.reopen(graph)
        before=loaded.to_data()
        self.assertTrue(lost_projections(loaded,receiver.id)[0].can_relink)
        self.assert_point(loaded.results[receiver.id].linked_points[0],expected)
        wrong, candidate=project(loaded,source,vertex,changed,link_id=record['id'])
        self.assertNotEqual(wrong[CHAMFERED_BSPLINE_POINT_TRIM],record[CHAMFERED_BSPLINE_POINT_TRIM])
        with self.assertRaisesRegex(ValueError,'original outer chamfer'):
            relink_lost_projection(loaded,receiver.id,record['id'],wrong,candidate)
        other, candidate=project(loaded,body,vertex,original,link_id=record['id'])
        with self.assertRaisesRegex(ValueError,'original solid vertex'):
            relink_lost_projection(loaded,receiver.id,record['id'],other,candidate)
        right,candidate=project(loaded,source,vertex,original,link_id=record['id'])
        repaired=relink_lost_projection(loaded,receiver.id,record['id'],right,candidate)
        self.assertFalse(lost_projections(repaired,receiver.id))
        self.assert_point(repaired.results[receiver.id].linked_points[0],expected)
        self.assertEqual(loaded.to_data(),before)

    def test_missing_source_can_be_rebound_without_substituting_a_same_trim_face(self):
        graph,(original,_,_,_,moving),(body,source,vertex,_,receiver),(expected,_) = fixture()
        record,_=project(graph,source,vertex,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[record]})
        data=graph.to_data()
        data['features']=[step for step in data['features'] if step['id']!=source.id]
        missing=FeatureGraph.from_data(data)
        self.assertEqual(lost_vertex_projection_repair(missing,receiver.id,record['id'])[0],'source_vertex')
        self.assert_point(missing.results[receiver.id].linked_points[0],expected)
        wrong,preview=project(missing,body,vertex,original,link_id=record['id'])
        self.assertEqual(wrong[CHAMFERED_BSPLINE_POINT_TRIM],record[CHAMFERED_BSPLINE_POINT_TRIM])
        with self.assertRaisesRegex(ValueError,'original target face'):
            relink_lost_projection(missing,receiver.id,record['id'],wrong,preview)
        right,preview=project(missing,body,vertex,moving,link_id=record['id'])
        repaired=relink_lost_projection(missing,receiver.id,record['id'],right,preview)
        self.assertFalse(lost_projections(repaired,receiver.id))
        self.assert_point(repaired.results[receiver.id].linked_points[0],expected)

    def test_record_requires_the_typed_chamfer_and_exact_curved_family(self):
        graph,(original,_,rect,_,_),(_,source,vertex,_,_),_ = fixture()
        link,_=project(graph,source,vertex,original)
        with self.assertRaisesRegex(ValueError,'verified outer chamfer'):
            validate_surface_projection({k:v for k,v in link.items() if k != CHAMFERED_BSPLINE_POINT_TRIM})
        with self.assertRaisesRegex(ValueError,'saved surface family'):
            validate_surface_projection({**link,ROUND_VERTEX_FAMILY:'rational-bspline-subtrim'})
        with self.assertRaises(SurfaceProjectionReferenceLost):
            project(graph,source,vertex,rect)
        rectangular,_=project(graph,source,vertex,rect,family='rational-bspline-subtrim')
        with self.assertRaisesRegex(ValueError,'Only the reviewed chamfered'):
            validate_surface_projection({**rectangular,CHAMFERED_BSPLINE_POINT_TRIM:link[CHAMFERED_BSPLINE_POINT_TRIM]})
