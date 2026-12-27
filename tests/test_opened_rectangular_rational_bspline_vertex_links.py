"""Solid-vertex links distinguish a true outer trim with holes from a full chart."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.sketch_lost_projections import lost_projections, lost_vertex_projection_repair, relink_lost_projection
from UI.model.sketch_round_vertex_projection import (
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE,
    ROUND_VERTEX_FAMILY, round_vertex_family_for_face,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_opened_rational_bspline_vertex_links import project
from test_opened_rectangular_rational_bspline_links import fixture as points
from test_opened_rectangular_rational_bspline_projection import BOUNDS,HOLES
from test_rational_bspline_point_links import top
from test_sketch_rational_bspline_point_projection import normal_query

FAMILY='rational-bspline-subtrim-with-openings'


def fixture():
    graph,surface,_,receiver,(_,_,full),target,moving=points()
    _,first=normal_query(surface,(2.19,.66),.3)
    _,last=normal_query(surface,(3.67,1.24),.3)
    box=cad.Box(.28,.31,.45,align=(cad.Align.MIN,)*3).translate(first)
    body=Feature.create('Исходная вершина на теле','frozen_body',{'brep':encode_body(box)})
    source=Feature.create('Положение исходной вершины','move',{'translation':[0.,0.,0.]},body.id)
    graph=graph.inserting(len(graph.features)-1,[body,source])
    index,=(idx for idx,v in enumerate(graph.results[source.id].vertices()) if (v.center()-first).length<1.e-8)
    return graph,surface,receiver,full,target,moving,source,index,first,last


class OpenedRectangularRationalBSplineVertexLinksTest(TestCase):
    def test_stable_vertex_crosses_from_outer_trim_to_inner_wall_and_saves_v803(self):
        graph,surface,receiver,_,target,_,source,index,first,last=fixture()
        face=graph.results[target.id].faces()[top(graph,target)]
        self.assertEqual(round_vertex_family_for_face(face),FAMILY)
        link,preview=project(graph,source,index,target,family=FAMILY)
        self.assertEqual((link[ROUND_VERTEX_FAMILY],link['direction_mode']),
                         (FAMILY,OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST))
        self.assertAlmostEqual(preview.points[0].X,surface.Value(BOUNDS[0],.66).X(),places=8)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(source.id,parameters={'translation':list(last-first)})
        self.assertFalse(lost_projections(graph,receiver.id))
        found=graph.results[receiver.id].linked_points[0]
        self.assertAlmostEqual(found.X,surface.Value(HOLES[1][0],1.24).X(),places=8)
        saved,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['source_vertex'],link['source_vertex'])
        with TemporaryDirectory() as directory:
            path,old=(Path(directory)/name for name in ('Вершина на обрезанной грани.fcad','Не v802.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(load_snapshot(path,include_feature_graph=True)[-1].to_data(),graph.to_data())
            with ZipFile(path) as archive,ZipFile(old,'w') as copy:
                for name in archive.namelist():
                    data=archive.read(name)
                    if name=='manifest.json':
                        m=json.loads(data)
                        self.assertEqual(m['version'],OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE)
                        m['version']=OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE-1
                        data=json.dumps(m)
                    copy.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_repair_does_not_substitute_full_chart_with_holes(self):
        graph,_,receiver,full,target,moving,source,index,_,_=fixture()
        link,expected=project(graph,source,index,moving,family=FAMILY)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=full.id)
        self.assertEqual(lost_vertex_projection_repair(graph,receiver.id,link['id'])[0],'target_face')
        self.assertLess((graph.results[receiver.id].linked_points[0]-expected.points[0]).length,2.e-8)
        wrong,candidate=project(graph,source,index,full,family='rational-bspline-two-openings',link_id=link['id'])
        with self.assertRaisesRegex(ValueError,'original surface projection direction and mode'):
            relink_lost_projection(graph,receiver.id,link['id'],wrong,candidate)
        correct,candidate=project(graph,source,index,target,family=FAMILY,link_id=link['id'])
        repaired=relink_lost_projection(graph,receiver.id,link['id'],correct,candidate)
        self.assertFalse(lost_projections(repaired,receiver.id))
