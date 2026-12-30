"""Linked exterior-line projection retains one specific native Bezier donor."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature
from UI.model.project_to_surface import PLANAR_CLOSEST,make_surface_projection,named_surface_projection_lines
from UI.model.sketch_lost_projections import lost_projections,relink_lost_projection
from UI.model.sketch_planar_native_closest import closest_native_planar_point
from UI.model.sketch_planar_spline_boundary_path import PLANAR_SPLINE_BOUNDARY_ARCHIVE,PLANAR_SPLINE_BOUNDARY_WITNESS
from UI.model.sketch_links import validate_sketch_links
from UI.model.snapshot import load_snapshot,save_snapshot
from test_native_planar_spline_closest_links import fixture as point_fixture
from test_planar_native_ray_links import support_args


def design():
    graph,source,receiver,_,seed,target,*_=point_fixture()
    params={'points':{'a':[-1.,5.6],'b':[1.,5.6]},
            'entities':[{'type':'line','points':['a','b']}]}
    graph.edit(source.id,parameters=params)
    return graph,source,receiver,seed,target,params


def projection(graph,source,target,**options):
    sketch=graph.results[source.id]
    (key,line),=named_surface_projection_lines(sketch)
    link,geometry=make_surface_projection(source.id,sketch,key,*support_args(graph,target),closest=True,**options)
    return link,geometry,line


class PlanarSplineBoundaryPathLinksTest(TestCase):
    def assert_nearest_path(self,graph,source,target,projected):
        (_,line),=named_surface_projection_lines(graph.results[source.id])
        _,shape,index,_=support_args(graph,target)
        face=shape.faces()[index]
        self.assertEqual(projected.geom_type,cad.GeomType.BEZIER)
        for t in (0.,.11,.29,.5,.71,.89,1.):
            foot=closest_native_planar_point(line.position_at(t),face)
            self.assertLess(projected.distance_to(cad.Vertex(*foot)),2.e-7)
            if t in (0.,1.):
                self.assertLess((projected.position_at(t)-foot).length,2.e-7)

    def test_native_link_follows_same_boundary_and_rejects_source_inside_material(self):
        graph,source,receiver,_,target,params=design()
        link,geometry,_=projection(graph,source,target)
        self.assertEqual(link['direction_mode'],PLANAR_CLOSEST)
        ref=link[PLANAR_SPLINE_BOUNDARY_WITNESS]
        self.assertEqual(ref['version'],3)
        self.assertEqual(ref['body_id'],link['target_face']['body_id'])
        self.assertFalse(ref['track_survivors'])
        (name,edge),=geometry.edges
        self.assert_nearest_path(graph,source,target,edge)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        source_update=deepcopy(params)
        source_update['points']={'a':[-.9,5.7],'b':[1.1,5.7]}
        graph.edit(source.id,parameters=source_update)
        graph.edit(target.id,parameters={'translation':[0.,0.,.6]})
        self.assertFalse(lost_projections(graph,receiver.id))
        projected=dict(graph.results[receiver.id].linked_edges)[name]
        self.assert_nearest_path(graph,source,target,projected)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0][PLANAR_SPLINE_BOUNDARY_WITNESS],ref)
        previous=projected
        graph.edit(source.id,parameters={**params,'points':{'a':[-1.,1.4],'b':[1.,1.4]}})
        self.assertTrue(lost_projections(graph,receiver.id))
        retained=dict(graph.results[receiver.id].linked_edges)[name]
        for station in (0.,.3,1.):
            self.assertLess((retained.position_at(station)-previous.position_at(station)).length,2.e-7)
        graph.edit(source.id,parameters=source_update)
        self.assertFalse(lost_projections(graph,receiver.id))
        replacement,_,_=projection(graph,source,target,link_id=link['id'],preserve_planar_spline_boundary=ref)
        self.assertEqual(replacement[PLANAR_SPLINE_BOUNDARY_WITNESS],ref)
        for invalid in ({**replacement,PLANAR_SPLINE_BOUNDARY_WITNESS:{**ref,'body_id':'wrong'}},
                        {**replacement,'direction_mode':'normal'}):
            with self.assertRaises(ValueError):
                validate_sketch_links([invalid])
        with TemporaryDirectory() as work:
            snapshot=Path(work)/'Связь вдоль сплайна.fcad'
            save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
            self.assertFalse(lost_projections(opened,receiver.id))
            self.assert_nearest_path(opened,source,target,dict(opened.results[receiver.id].linked_edges)[name])
            with ZipFile(snapshot) as zipped:
                data={path:zipped.read(path) for path in zipped.namelist()}
            manifest=json.loads(data['manifest.json'])
            self.assertEqual(manifest['version'],PLANAR_SPLINE_BOUNDARY_ARCHIVE)
            data['manifest.json']=json.dumps({**manifest,'version':882})
            previous=Path(work)/'Старый заголовок.fcad'
            with ZipFile(previous,'w') as archive:
                for path,value in data.items(): archive.writestr(path,value)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(previous,include_feature_graph=True)


    def test_explicit_relink_source_preserves_original_physical_boundary(self):
        graph,source,receiver,_,target,params=design()
        replacement=Feature.create('Другая исходная линия','planar_sketch',
                                   {**params,'points':{'a':[-.9,5.7],'b':[.8,5.7]}},source.input_id)
        position=next(i for i,step in enumerate(graph.features) if step.id==receiver.id)
        graph=graph.inserting(position,(replacement,))
        link,_,_=projection(graph,source,target)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(source.id,parameters={**params,'points':{'a':[-1.,1.4],'b':[1.,1.4]}})
        self.assertTrue(lost_projections(graph,receiver.id))
        before=graph.to_data()
        witness=link[PLANAR_SPLINE_BOUNDARY_WITNESS]
        new,proof,_=projection(graph,replacement,target,link_id=link['id'],preserve_planar_spline_boundary=witness)
        modified=deepcopy(new)
        modified.pop(PLANAR_SPLINE_BOUNDARY_WITNESS)
        with self.assertRaisesRegex(ValueError,'original planar spline boundary'):
            relink_lost_projection(graph,receiver.id,link['id'],modified,proof)
        result=relink_lost_projection(graph,receiver.id,link['id'],new,proof)
        self.assertFalse(lost_projections(result,receiver.id))
        self.assertEqual(graph.to_data(),before)
        _,edge=result.results[receiver.id].linked_edges[0]
        self.assert_nearest_path(result,replacement,target,edge)
