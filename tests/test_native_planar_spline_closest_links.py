"""Named/datum/solid-vertex nearest points on a weighted native planar trim."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_cylindrical_point_projection_panel as controls
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_planar_vertex_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_planar_native_closest import PLANAR_SPLINE_CLOSEST_ARCHIVE, PLANAR_NATIVE_CLOSEST_ARCHIVE, PLANAR_NATIVE_CLOSEST_REGION
from UI.model.snapshot import load_snapshot,save_snapshot
from test_native_planar_rational_trim import mixed_face
from test_native_planar_spline_closest import rational_trim,station_offset
from test_planar_native_ray_links import design,project,support_args
from test_sketch_planar_datum_projection import point_params


def fixture():
    graph,source,receiver,datum,_,target,_=design()
    seed=graph.feature_step(target.input_id)
    face,top,opening=rational_trim()
    stock=cad.Solid.extrude(face,(0.,0.,-2.))
    graph.edit(seed.id,parameters={'brep':encode_body(stock)})
    datum_source,datum_foot=station_offset(top,.37,.45,cad.Vector(0.,10.,0.))
    named_source,named_foot=station_offset(opening,.41,.13,cad.Vector(0.,0.,0.))
    vertex_source,vertex_foot=station_offset(opening,.88,.13,cad.Vector(0.,0.,0.))
    graph.edit(datum.id,parameters=point_params(datum_source.X,datum_source.Y,4.))
    params=deepcopy(graph.feature_step(source.id).parameters)
    params['points']['alternate']=[named_source.X,named_source.Y]
    graph.edit(source.id,parameters=params)
    vertex=cad.Vector(vertex_source.X,vertex_source.Y,4.)
    solid=Feature.create('Тело с исходной вершиной','frozen_body',
                         {'brep':encode_body(cad.Solid.make_box(1.,1.,1.).translate(vertex))})
    index=next(i for i,step in enumerate(graph.features) if step.id==receiver.id)
    graph=graph.inserting(index,(solid,))
    return graph,source,receiver,datum,seed,target,solid,vertex,(datum_foot,named_foot,vertex_foot)


def vertex_project(graph,solid,point,target):
    body=graph.results[solid.id]
    index,=(i for i,v in enumerate(body.vertices()) if (v.center()-point).length<1.e-7)
    return make_planar_vertex_projection(solid.id,body,graph.body_names[solid.id],index,*support_args(graph,target))


class NativePlanarSplineClosestLinksTest(TestCase):
    def assert_points(self,actual,expected,*,zshift=0.):
        self.assertEqual(len(actual),len(expected))
        for point,origin in zip(actual,expected,strict=True):
            self.assertLess((cad.Vector(point)-origin-cad.Vector(0.,0.,zshift)).length,2.e-7)

    def test_three_typed_sources_replay_native_spline_region_and_gate_archive(self):
        graph,source,receiver,datum,seed,target,solid,vertex,feet=fixture()
        datum_link,datum_result=project(graph,datum,target,None)
        named_link,named_result=project(graph,source,target,None)
        vertex_link,vertex_result=vertex_project(graph,solid,vertex,target)
        links=[datum_link,named_link,vertex_link]
        signatures=[item[PLANAR_NATIVE_CLOSEST_REGION] for item in links]
        self.assertEqual(signatures,[signatures[0]]*3)
        self.assertIn(['BEZIER',False],signatures[0]['outer'])
        self.assertEqual(signatures[0]['openings'],[[['BSPLINE',True]]])
        self.assert_points((datum_result.points[0],named_result.points[0],vertex_result.points[0]),feet)
        graph.edit(receiver.id,parameters={'entities':[],'links':links})
        self.assert_points(graph.results[receiver.id].linked_points,feet)
        graph.edit(target.id,parameters={'translation':[0.,0.,.6]})
        self.assert_points(graph.results[receiver.id].linked_points,feet,zshift=.6)
        with TemporaryDirectory() as work:
            snapshot=Path(work)/'Сплайновые ближайшие точки.fcad'
            save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
            self.assertFalse(lost_projections(opened,receiver.id))
            self.assert_points(opened.results[receiver.id].linked_points,feet,zshift=.6)
            with ZipFile(snapshot) as zipped:
                data={name:zipped.read(name) for name in zipped.namelist()}
            manifest=json.loads(data['manifest.json'])
            self.assertEqual(manifest['version'],PLANAR_SPLINE_CLOSEST_ARCHIVE)
            data['manifest.json']=json.dumps({**manifest,'version':PLANAR_NATIVE_CLOSEST_ARCHIVE})
            old=Path(work)/'Старый заголовок.fcad'
            with ZipFile(old,'w') as archive:
                for name,value in data.items(): archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(old,include_feature_graph=True)
        _,top,_=rational_trim()
        original=deepcopy(graph.feature_step(seed.id).parameters)
        replacement=mixed_face(top,openings=(cad.Wire.make_circle(.8),))
        graph.edit(seed.id,parameters={'brep':encode_body(cad.Solid.extrude(replacement,(0.,0.,-2.)))})
        self.assertEqual(len(lost_projections(graph,receiver.id)),3)
        self.assert_points(graph.results[receiver.id].linked_points,feet,zshift=.6)
        graph.edit(seed.id,parameters=original)
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assert_points(graph.results[receiver.id].linked_points,feet,zshift=.6)


class NativePlanarSplineClosestPanelTest(TestCase):
    assert_points=NativePlanarSplineClosestLinksTest.assert_points
    def test_russian_point_choice_preview_cancel_apply_and_undo(self):
        graph,_,receiver,datum,_,target,_,_,feet=fixture()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        before=manager.history_edit_graph.to_data()
        for apply in (False,True):
            self.assertTrue(owner.start_sketch_surface_projection())
            panel=owner.sketch_modifier_panel
            controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,target.id,
                                                       support_args(graph,target)[2])
            self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
            session=manager.sketch_modifier
            self.assertIn(PLANAR_NATIVE_CLOSEST_REGION,session.review[1])
            self.assertIn('BSPLINE',str(session.review[1][PLANAR_NATIVE_CLOSEST_REGION]))
            self.assertIn('Ближайшая точка',panel.message.text())
            self.assertEqual(manager.history_edit_graph.to_data(),before)
            if apply:
                panel.apply_button.click()
                self.assert_points(manager.history_edit_graph.results[receiver.id].linked_points,(feet[0],))
                self.assertTrue(manager._restore_constraint_change())
            else:
                manager.stop_sketch_modifier()
            self.assertEqual(manager.history_edit_graph.to_data(),before)
