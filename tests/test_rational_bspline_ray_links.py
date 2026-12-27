"""Directed native spline links keep their exact ray, archive, and last good point."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

from UI.model.project_to_surface import make_rational_bspline_ray_projection, validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_ray import (
    RATIONAL_BSPLINE_RAY_ARCHIVE,RATIONAL_BSPLINE_RAY_OPENINGS,RATIONAL_BSPLINE_RAY_TRIMMED_DATUM,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_opened_rectangular_rational_bspline_links import fixture
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params


class RationalBSplineRayLinksTest(TestCase):
    def test_live_forward_link_marks_hole_miss_and_keeps_unresolved_last_point(self):
        graph,surface,datum,receiver,_,target,_=fixture()
        def source_at(uv):
            world=cad.Vector(surface.Value(*uv).Coord())
            graph.edit(datum.id,parameters=point_params(*(world+cad.Vector(0,0,3))))
            return world
        expected=source_at((3.3,.1))
        link,witness=make_rational_bspline_ray_projection(
            datum.id,graph.results[datum.id],target.id,graph.results[target.id],top(graph,target),
            graph.body_names[target.id],vector=[0.,0.,-2.],subtrim=True)
        self.assertEqual(link['direction_mode'],RATIONAL_BSPLINE_RAY_TRIMMED_DATUM)
        self.assertEqual(link[RATIONAL_BSPLINE_RAY_OPENINGS],2)
        self.assertEqual(link['vector'],[0.,0.,-1.])
        self.assertLess((witness.points[0]-expected).length,2.e-8)
        with self.assertRaisesRegex(ValueError,'reviewed opening count'):
            validate_surface_projection({**link,RATIONAL_BSPLINE_RAY_OPENINGS:3})
        with self.assertRaisesRegex(ValueError,'stable weighted B-spline face'):
            validate_surface_projection({**link,'kind':'vertex'})
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})

        source_at((3.93,1.2))
        problem,=lost_projections(graph,receiver.id)
        self.assertIn('no verified hit',problem.issue)
        self.assertLess((graph.results[receiver.id].linked_points[0]-expected).length,2.e-8)
        moved=source_at((4.8,1.5))
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertLess((graph.results[receiver.id].linked_points[0]-moved).length,2.e-8)
        saved,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['target_face'],link['target_face'])
        self.assertEqual(saved['vector'],link['vector'])

        with TemporaryDirectory() as folder:
            latest,old=(Path(folder)/name for name in ('Луч.fcad','Не v803.fcad'))
            save_snapshot(latest,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(load_snapshot(latest,include_feature_graph=True)[-1].to_data(),graph.to_data())
            with ZipFile(latest) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],RATIONAL_BSPLINE_RAY_ARCHIVE)
                        manifest['version']=RATIONAL_BSPLINE_RAY_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)
