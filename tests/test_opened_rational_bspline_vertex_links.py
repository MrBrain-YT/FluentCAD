"""A body-local solid vertex can link onto separate holed B-spline families."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_round_vertex_projection
from UI.model.sketch_lost_projections import lost_projections, lost_vertex_projection_repair, relink_lost_projection
from UI.model.sketch_round_vertex_projection import (
    OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE, ROUND_VERTEX_FAMILY,
    round_vertex_family_for_face,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_multi_opened_rational_bspline_point_links import setup_links
from test_multi_opened_rational_bspline_point_projection import HOLES
from test_rational_bspline_point_links import top
from test_sketch_rational_bspline_point_projection import face,normal_query
from test_spline_projection_openings import with_openings


def fixture():
    graph,surface,_,receiver,two,multiple,moving=setup_links()
    one=Feature.create('Одно отверстие','frozen_body',{'brep':encode_body(
        cad.Solid.extrude(with_openings(face(surface),HOLES[:1]),(0,0,-3)))})
    _,source=normal_query(surface,(3.03,-.7),.21)
    _,destination=normal_query(surface,(5.33,1.1),.21)
    box=cad.Box(.25,.3,.4,align=(cad.Align.MIN,)*3).translate(source)
    seed=Feature.create('Вершина на независимом теле','frozen_body',{'brep':encode_body(box)})
    vertex=Feature.create('Перенос источника','move',{'translation':[0.,0.,0.]},seed.id)
    graph=graph.inserting(len(graph.features)-1,[one,seed,vertex])
    index,=(i for i,corner in enumerate(graph.results[vertex.id].vertices()) if (corner.center()-source).length<1.e-8)
    return graph,surface,receiver,one,two,multiple,moving,vertex,index,source,destination


def project(graph,vertex,index,target,*,family,link_id=None):
    return make_round_vertex_projection(
        vertex.id,graph.results[vertex.id],graph.body_names[vertex.id],index,target.id,graph.results[target.id],
        top(graph,target),graph.body_names[target.id],family=family,link_id=link_id)


class OpenedRationalBSplineVertexLinksTest(TestCase):
    def test_all_three_hole_categories_have_distinct_selector_and_exact_source_body_identity(self):
        graph,surface,receiver,one,two,multi,_,vertex,index,source,destination=fixture()
        for target,family in ((one,'rational-bspline-one-opening'),(two,'rational-bspline-two-openings'),
                              (multi,'rational-bspline-multiple-openings')):
            with self.subTest(family=family):
                native_face=graph.results[target.id].faces()[top(graph,target)]
                self.assertEqual(round_vertex_family_for_face(native_face),family)
                link,preview=project(graph,vertex,index,target,family=family)
                self.assertEqual((link['direction_mode'],link[ROUND_VERTEX_FAMILY]),
                                 (OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST,family))
                self.assertEqual(link['source_vertex']['body_id'],graph.body_names[vertex.id][0])
                self.assertAlmostEqual((preview.points[0]-source).length,
                                       native_face.distance_to(cad.Vertex(*source)),places=8)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(vertex.id,parameters={'translation':list(destination-source)})
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertAlmostEqual(graph.results[receiver.id].linked_points[0].X,surface.Value(5.35,1.1).X(),places=8)
        restored_link,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(restored_link['source_vertex'],link['source_vertex'])
        with TemporaryDirectory() as folder:
            latest,old=(Path(folder)/name for name in ('Вершина и отверстия.fcad','Не v800.fcad'))
            save_snapshot(latest,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(load_snapshot(latest,include_feature_graph=True)[-1].to_data(),graph.to_data())
            with ZipFile(latest) as read,ZipFile(old,'w') as write:
                for entry in read.namelist():
                    data=read.read(entry)
                    if entry=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE)
                        manifest['version']=OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE-1
                        data=json.dumps(manifest)
                    write.writestr(entry,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_face_repair_refuses_relabeling_as_two_openings_even_with_same_vertex(self):
        graph,_,receiver,_,two,multi,moving,vertex,index,_,_=fixture()
        family='rational-bspline-multiple-openings'
        link,preview=project(graph,vertex,index,moving,family=family)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=two.id)
        self.assertEqual(lost_vertex_projection_repair(graph,receiver.id,link['id'])[0],'target_face')
        self.assertLess((graph.results[receiver.id].linked_points[0]-preview.points[0]).length,2.e-8)
        wrong,foot=project(graph,vertex,index,two,family='rational-bspline-two-openings',link_id=link['id'])
        with self.assertRaisesRegex(ValueError,'original round vertex face family'):
            relink_lost_projection(graph,receiver.id,link['id'],wrong,foot)
        right,foot=project(graph,vertex,index,multi,family=family,link_id=link['id'])
        repaired=relink_lost_projection(graph,receiver.id,link['id'],right,foot)
        self.assertFalse(lost_projections(repaired,receiver.id))
        self.assertTrue(lost_projections(graph,receiver.id))
