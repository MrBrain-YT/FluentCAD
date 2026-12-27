"""Along Construction Direction updates the native spline ray, never the last good point on failure."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.project_to_surface import make_rational_bspline_ray_projection,validate_surface_projection
from UI.model.sketch_lost_projections import detach_sketch_links,lost_projections
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction,make_projection_line_direction
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_AXIS_ARCHIVE,RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_DATUM
from UI.model.snapshot import load_snapshot,save_snapshot
from test_opened_rectangular_rational_bspline_links import fixture
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition


def design():
    graph,surface,datum,receiver,_,target,_=fixture()
    opening=cad.Vector(surface.Value(2.8,-.24).Coord())
    origin=opening+cad.Vector(0,0,3.)
    expected=cad.Vector(surface.Value(3.3,.1).Coord())
    graph.edit(datum.id,parameters=point_params(*origin))
    driver=Feature.create('Ось для проекции','datum_axis',axis_definition(*(expected-origin)))
    receiver_index=next(i for i,step in enumerate(graph.features) if step.id==receiver.id)
    graph=graph.inserting(receiver_index,[driver])
    return graph,surface,datum,receiver,target,driver,origin,expected


def project(graph,datum,target,reference):
    vector=PlanarPointConstructionDirection(reference,graph.results)
    return make_rational_bspline_ray_projection(
        datum.id,graph.results[datum.id],target.id,graph.results[target.id],top(graph,target),
        graph.body_names[target.id],vector=vector,subtrim=True)


class RationalBSplineRayAxisLinksTest(TestCase):
    def test_axis_edits_miss_recover_and_keep_direction_dependency(self):
        graph,surface,datum,receiver,target,driver,origin,expected=design()
        ref=make_projection_direction(driver.id,'axis')
        link,geometry=project(graph,datum,target,ref)
        self.assertEqual(link['direction_mode'],RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_DATUM)
        self.assertEqual(link['direction_reference'],ref)
        self.assertLess((geometry.points[0]-expected).length,2.e-8)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        self.assertTrue({driver.id,datum.id,target.id}<=set(feature_dependencies(graph.feature_step(receiver.id))))
        graph.edit(driver.id,parameters=axis_definition(0.,0.,-3.))
        issue,=lost_projections(graph,receiver.id)
        self.assertIn('no verified hit',issue.issue)
        self.assertTrue(issue.can_break)
        self.assertFalse(issue.can_relink)
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['vector'],link['vector'])
        self.assertLess((graph.results[receiver.id].linked_points[0]-expected).length,2.e-8)
        detached=detach_sketch_links(graph,receiver.id,(link['id'],))
        self.assertLess((detached.results[receiver.id].detached_points[0]-expected).length,2.e-8)
        recovered=cad.Vector(surface.Value(4.8,1.5).Coord())
        graph.edit(driver.id,parameters=axis_definition(*(recovered-origin)))
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertLess((graph.results[receiver.id].linked_points[0]-recovered).length,2.e-8)
        saved,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_reference'],ref)
        self.assertNotEqual(saved['vector'],link['vector'])

    def test_axis_archive_and_validation_keep_missing_direction_visible_without_guessing(self):
        graph,_,datum,receiver,target,driver,_,expected=design()
        ref=make_projection_direction(driver.id,'axis')
        link,_=project(graph,datum,target,ref)
        with self.assertRaisesRegex(ValueError,'construction direction reference'):
            validate_surface_projection({key:value for key,value in link.items() if key!='direction_reference'})
        with self.assertRaisesRegex(ValueError,'construction axis'):
            project(graph,datum,target,make_projection_line_direction(datum.id,'curve'))
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        payload=graph.to_data()
        payload['features']=[row for row in payload['features'] if row['id']!=driver.id]
        missing=FeatureGraph.from_data(payload)
        issue,=lost_projections(missing,receiver.id)
        self.assertIn('construction feature',issue.issue)
        self.assertLess((missing.results[receiver.id].linked_points[0]-expected).length,2.e-8)
        with TemporaryDirectory() as folder:
            latest,old=(Path(folder)/name for name in ('Луч по оси.fcad','Не v804.fcad'))
            save_snapshot(latest,missing.latest_solid,[],[],feature_graph=missing)
            restored=load_snapshot(latest,include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(),missing.to_data())
            self.assertTrue(lost_projections(restored,receiver.id))
            with ZipFile(latest) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        row=json.loads(data)
                        self.assertEqual(row['version'],RATIONAL_BSPLINE_RAY_AXIS_ARCHIVE)
                        row['version']=RATIONAL_BSPLINE_RAY_AXIS_ARCHIVE-1
                        data=json.dumps(row)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)
