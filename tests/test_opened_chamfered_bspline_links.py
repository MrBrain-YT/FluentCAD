"""Persist and repair only the separately witnessed chamfer and inner wire."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_opened_chamfered_bspline_point_projection,
    make_opened_chamfered_bspline_ray_projection, validate_surface_projection,
)
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_BSPLINE_POINT_TRIM, OPENED_CHAMFERED_BSPLINE_POINT_ARCHIVE,
    OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST, OPENED_CHAMFERED_BSPLINE_NAMED_POINT_CLOSEST,
    OPENED_CHAMFERED_BSPLINE_TRIM,
)
from UI.model.sketch_chamfered_bspline_ray import (
    OPENED_CHAMFERED_BSPLINE_RAY_ARCHIVE, OPENED_CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE,
    OPENED_CHAMFERED_BSPLINE_RAY_AXIS_DATUM, OPENED_CHAMFERED_BSPLINE_RAY_DATUM,
)
from UI.model.sketch_lost_projections import (
    lost_projections, lost_vertex_projection_repair, relink_lost_projection, reviewed_ray_support_replacement,
)
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_round_vertex_projection import OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot
from test_chamfered_rational_bspline_point_projection import TRIMMED, bevel_query
from test_cone_window_section_links import copy_with_version
from test_exact_spline_bounded_opening_links import body
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_opened_chamfered_bspline_projection import OPENING, SHIFTED_OPENING, design, opening_station
from test_opened_rational_bspline_vertex_links import project as round_vertex
from test_rational_bspline_point_links import top
from test_sheet_base_flange import archive_version
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition


FAMILY = 'rational-bspline-chamfered-with-opening'


def fixture():
    surface,face=design()
    original=body('Скошенная грань с исходным отверстием',face)
    shifted=body('То же число отверстий, изменённое положение',design(SHIFTED_OPENING)[1])
    other_bevel=body('То же отверстие, изменённый наружный скос',
                     design(polygon=(*TRIMMED[:2],(5.82,.54),*TRIMMED[3:]))[1])
    no_hole=body('Исходный скос без отверстия',polygonal_face(surface,TRIMMED))
    moving=Feature.create('Положение проверенной грани','move',{'translation':[0.,0.,0.]},original.id)
    hole_point,hole_query=opening_station(surface,(OPENING[0],.08),'u')
    _,bevel,bevel_query_point=bevel_query(surface,*TRIMMED[2:4],.37)
    datum=Feature.create('Точка для проекции','datum_point',point_params(*hole_query))
    source_plane=Feature.create('Плоскость исходной точки','datum_plane',{'origin':[0.,0.,bevel_query_point.Z]})
    named=Feature.create('Исходный эскиз','planar_sketch',
                         {'entities':[],'points':{'bevel':[bevel_query_point.X,bevel_query_point.Y]}},source_plane.id)
    block=Feature.create('Тело с исходной вершиной','frozen_body',{'brep':encode_body(
        cad.Box(.48,.52,.57,align=(cad.Align.MIN,)*3).translate(hole_query))})
    plane=Feature.create('Принимающая плоскость','datum_plane',{})
    sketch=Feature.create('Проецирование','planar_sketch',{'entities':[]},plane.id)
    axis=Feature.create('Ось к стенке отверстия','datum_axis',axis_definition(*(hole_point-hole_query)))
    graph=FeatureGraph([original,shifted,other_bevel,no_hole,moving,datum,source_plane,named,block,axis,plane,sketch])
    index,=(i for i,v in enumerate(graph.results[block.id].vertices()) if (v.center()-hole_query).length<1.e-8)
    return graph,(original,shifted,other_bevel,no_hole,moving),(datum,named,block,index,axis,plane,sketch),(hole_point,hole_query,bevel)


def project(graph,source,target,*,point_name=None,link_id=None,vector=None):
    info=source.id,graph.results[source.id],target.id,graph.results[target.id],top(graph,target),graph.body_names[target.id]
    if vector is not None:
        return make_opened_chamfered_bspline_ray_projection(
            *info,point_name=point_name,link_id=link_id,vector=list(vector) if isinstance(vector,cad.Vector) else vector)
    return make_opened_chamfered_bspline_point_projection(*info,point_name=point_name,link_id=link_id)


class OpenedChamferedBSplineLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def put(self,graph,receiver,*records):
        graph.edit(receiver.id,parameters={'entities':[],'links':list(records)})

    def reopen(self,graph,version):
        with TemporaryDirectory() as work:
            fresh,old=(Path(work)/name for name in ('bounded hole.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),version)
            copy_with_version(fresh,old,version-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
            return load_snapshot(fresh,include_feature_graph=True)[-1]

    def test_named_datum_and_solid_vertex_share_trim_but_not_source_identity(self):
        graph,(_,_,_,_,moving),(datum,named,block,idx,_,plane,receiver),(wall,_,bevel) = fixture()
        a,av=project(graph,datum,moving)
        b,bv=project(graph,named,moving,point_name='bevel')
        c,cv=round_vertex(graph,block,idx,moving,family=FAMILY)
        self.assertEqual(tuple(row['direction_mode'] for row in (a,b,c)),
                         (OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST,OPENED_CHAMFERED_BSPLINE_NAMED_POINT_CLOSEST,
                          OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST))
        self.assertEqual(a[OPENED_CHAMFERED_BSPLINE_TRIM],b[OPENED_CHAMFERED_BSPLINE_TRIM])
        self.assertEqual(a[OPENED_CHAMFERED_BSPLINE_TRIM],c[OPENED_CHAMFERED_BSPLINE_TRIM])
        for actual,expected in zip((av.points[0],bv.points[0],cv.points[0]),(wall,bevel,wall),strict=True):
            self.assert_point(actual,expected)
        self.put(graph,receiver,a,b,c)
        graph.edit(plane.id,parameters={'origin':[1.,2.,8.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertEqual(set(feature_dependencies(graph.feature_step(receiver.id))),{datum.id,named.id,block.id,moving.id,plane.id})
        restored=self.reopen(graph,OPENED_CHAMFERED_BSPLINE_POINT_ARCHIVE)
        self.assertEqual(restored.to_data(),graph.to_data())
        self.assertFalse(lost_projections(restored,receiver.id))
        for actual,expected in zip(restored.results[receiver.id].linked_points,(wall,bevel,wall),strict=True):
            self.assert_point(actual,expected)
        fork=deepcopy(a)
        fork[CHAMFERED_BSPLINE_POINT_TRIM]=fork.pop(OPENED_CHAMFERED_BSPLINE_TRIM)['outer']
        with self.assertRaisesRegex(ValueError,'Only the reviewed chamfered'):
            validate_surface_projection(fork)

    def test_both_original_boundaries_are_independently_required_for_vertex_repair(self):
        graph,(original,shifted,beveled,no_hole,moving),(_,_,block,idx,_,_,receiver),(wall,_,_) = fixture()
        old,_=round_vertex(graph,block,idx,moving,family=FAMILY)
        self.put(graph,receiver,old)
        for substituted in (shifted,beveled,no_hole):
            with self.subTest(target=substituted.name):
                graph.edit(moving.id,input_id=substituted.id)
                self.assertEqual(lost_vertex_projection_repair(graph,receiver.id,old['id'])[0],'target_face')
                self.assert_point(graph.results[receiver.id].linked_points[0],wall)
        reopened=self.reopen(graph,OPENED_CHAMFERED_BSPLINE_POINT_ARCHIVE)
        before=reopened.to_data()
        for substituted in (shifted,beveled):
            wrong,preview=round_vertex(reopened,block,idx,substituted,family=FAMILY,link_id=old['id'])
            self.assertNotEqual(wrong[OPENED_CHAMFERED_BSPLINE_TRIM],old[OPENED_CHAMFERED_BSPLINE_TRIM])
            with self.assertRaisesRegex(ValueError,'original outer chamfer and rectangular opening'):
                relink_lost_projection(reopened,receiver.id,old['id'],wrong,preview)
        self.assertEqual(reopened.to_data(),before)
        right,preview=round_vertex(reopened,block,idx,original,family=FAMILY,link_id=old['id'])
        repaired=relink_lost_projection(reopened,receiver.id,old['id'],right,preview)
        self.assertFalse(lost_projections(repaired,receiver.id))
        self.assert_point(repaired.results[receiver.id].linked_points[0],wall)

    def test_literal_and_live_axis_rays_have_distinct_versions_and_rebind_requirements(self):
        for construction in (False,True):
            with self.subTest(construction=construction):
                graph,(original,shifted,beveled,_,moving),(datum,_,_,_,axis,_,receiver),(wall,source,_) = fixture()
                direction=(PlanarPointConstructionDirection(make_projection_direction(axis.id,'axis'),graph.results)
                           if construction else wall-source)
                mode=OPENED_CHAMFERED_BSPLINE_RAY_AXIS_DATUM if construction else OPENED_CHAMFERED_BSPLINE_RAY_DATUM
                version=OPENED_CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE if construction else OPENED_CHAMFERED_BSPLINE_RAY_ARCHIVE
                old,preview=project(graph,datum,moving,vector=direction)
                self.assertEqual(old['direction_mode'],mode)
                self.assert_point(preview.points[0],wall)
                self.put(graph,receiver,old)
                graph.edit(moving.id,input_id=shifted.id)
                restored=self.reopen(graph,version)
                row,=lost_projections(restored,receiver.id)
                self.assertTrue(row.can_relink)
                self.assert_point(restored.results[receiver.id].linked_points[0],wall)
                for target in (shifted,beveled):
                    with self.assertRaises(SurfaceProjectionReferenceLost):
                        reviewed_ray_support_replacement(restored,receiver.id,row.identifier,target.id,top(restored,target))
                replacement,expected=reviewed_ray_support_replacement(
                    restored,receiver.id,row.identifier,original.id,top(restored,original))
                for key in ('source_id','direction_reference','vector',OPENED_CHAMFERED_BSPLINE_TRIM):
                    self.assertEqual(replacement.get(key),old.get(key))
                repaired=relink_lost_projection(restored,receiver.id,row.identifier,replacement,expected)
                self.assertFalse(lost_projections(repaired,receiver.id))
                self.assert_point(repaired.results[receiver.id].linked_points[0],wall)
