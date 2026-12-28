"""Archived directed ray records keep their topology, source and physical direction."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost,make_multi_opened_rectangular_rational_bspline_ray_projection,
    validate_surface_projection,
)
from UI.model.sketch_lost_projections import (
    lost_projections,relink_lost_projection,reviewed_ray_support_replacement,
)
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_bspline_ray import (
    MULTI_RECTANGULAR_BSPLINE_RAY_NAMED,MULTI_RECTANGULAR_BSPLINE_RAY_DATUM,
    MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_DATUM,MULTI_RECTANGULAR_BSPLINE_RAY_ARCHIVE,
    MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_ARCHIVE,RATIONAL_BSPLINE_RAY_OPENINGS,
    RATIONAL_BSPLINE_RAY_TRIMMED_DATUM,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_cone_window_section_links import copy_with_version
from test_multi_opened_rectangular_rational_bspline_links import fixture
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition


def project(graph, source, target, **settings):
    return make_multi_opened_rectangular_rational_bspline_ray_projection(
        source.id,graph.results[source.id],target.id,graph.results[target.id],
        top(graph,target),graph.body_names[target.id],**settings)


class MultiRectangularBSplineRayLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def verify_archive(self, graph, version):
        with TemporaryDirectory() as work:
            fresh,old = (Path(work)/name for name in ('ray.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,version-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertEqual(opened.to_data(),graph.to_data())
        return opened

    def test_fixed_vector_records_accept_named_and_datum_points_and_keep_the_same_vector(self):
        graph,surface,datum,named,plane,sketch,tri,quad,_ = fixture()
        desired = cad.Vector(surface.Value(3.08,.7).Coord())
        query = desired+cad.Vector(0,0,3.)
        graph.edit(datum.id,parameters=point_params(*query))
        link,point = project(graph,datum,quad,vector=(0,0,-1))
        named_link,named_point = project(graph,named,tri,vector=(0,0,-1),point_name='mark')
        self.assertEqual((link['direction_mode'],named_link['direction_mode']),(
            MULTI_RECTANGULAR_BSPLINE_RAY_DATUM,MULTI_RECTANGULAR_BSPLINE_RAY_NAMED))
        self.assertEqual((link[RATIONAL_BSPLINE_RAY_OPENINGS],named_link[RATIONAL_BSPLINE_RAY_OPENINGS]),(4,3))
        self.assert_point(point.points[0],desired)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link,named_link]})
        graph.edit(plane.id,parameters={'origin':[1.,2.,9.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        opened = self.verify_archive(graph,MULTI_RECTANGULAR_BSPLINE_RAY_ARCHIVE)
        self.assertFalse(lost_projections(opened,sketch.id))
        for actual,expected in zip(opened.results[sketch.id].linked_points,(desired,named_point.points[0]),strict=True):
            self.assert_point(actual,expected)
        for invalid in (2,5,4.,'4',True):
            with self.subTest(count=invalid),self.assertRaisesRegex(ValueError,'reviewed opening count'):
                validate_surface_projection({**link,RATIONAL_BSPLINE_RAY_OPENINGS:invalid})
        with self.assertRaisesRegex(ValueError,'reviewed opening count'):
            validate_surface_projection({**link,'direction_mode':RATIONAL_BSPLINE_RAY_TRIMMED_DATUM})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'no verified hit'):
            project(graph,datum,quad,vector=(0,0,1))

    def test_live_axis_miss_retains_last_foot_through_archive_and_a_valid_edit_restores_it(self):
        graph,surface,datum,_,_,sketch,_,quad,_ = fixture()
        opening = cad.Vector(surface.Value(4.9,-.85).Coord())
        source = opening+cad.Vector(0,0,3.)
        initial = cad.Vector(surface.Value(3.3,.7).Coord())
        graph.edit(datum.id,parameters=point_params(*source))
        axis = Feature.create('Live projection axis','datum_axis',axis_definition(*(initial-source)))
        graph = graph.inserting(len(graph.features)-1,[axis])
        ref = make_projection_direction(axis.id,'axis')
        link,geometry = project(graph,datum,quad,vector=PlanarPointConstructionDirection(ref,graph.results))
        self.assertEqual(link['direction_mode'],MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_DATUM)
        self.assertEqual(link['direction_reference'],ref)
        self.assert_point(geometry.points[0],initial)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        self.assertTrue({axis.id,datum.id,quad.id} <= set(feature_dependencies(graph.feature_step(sketch.id))))
        graph.edit(axis.id,parameters=axis_definition(0.,0.,-3.))
        issue, = lost_projections(graph,sketch.id)
        self.assertIn('no verified hit',issue.issue)
        self.assertFalse(issue.can_relink)
        self.assert_point(graph.results[sketch.id].linked_points[0],initial)
        restored = self.verify_archive(graph,MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_ARCHIVE)
        self.assertTrue(lost_projections(restored,sketch.id))
        self.assert_point(restored.results[sketch.id].linked_points[0],initial)
        expected = cad.Vector(surface.Value(5.08,-.81).Coord())
        restored.edit(axis.id,parameters=axis_definition(*(expected-source)))
        self.assertFalse(lost_projections(restored,sketch.id))
        self.assert_point(restored.results[sketch.id].linked_points[0],expected)
        record, = restored.feature_step(sketch.id).parameters['links']
        self.assertEqual(record['direction_reference'],ref)
        self.assertNotEqual(record['vector'],link['vector'])

    def test_repair_keeps_original_direction_and_refuses_a_three_hole_replacement(self):
        graph,surface,datum,_,_,sketch,tri,quad,moving = fixture()
        point = cad.Vector(surface.Value(3.08,.7).Coord())
        graph.edit(datum.id,parameters=point_params(*(point+cad.Vector(0,0,3.))))
        record,_ = project(graph,datum,moving,vector=(0.,0.,-1.))
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        graph.edit(moving.id,input_id=tri.id)
        row, = lost_projections(graph,sketch.id)
        self.assertTrue(row.can_relink)
        self.assert_point(graph.results[sketch.id].linked_points[0],point)
        before = graph.to_data()
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'reviewed number of openings'):
            reviewed_ray_support_replacement(graph,sketch.id,row.identifier,tri.id,top(graph,tri))
        replacement,geometry = reviewed_ray_support_replacement(graph,sketch.id,row.identifier,quad.id,top(graph,quad))
        self.assertEqual(replacement['source_id'],record['source_id'])
        self.assertEqual(replacement['vector'],record['vector'])
        self.assertEqual(replacement[RATIONAL_BSPLINE_RAY_OPENINGS],4)
        after = relink_lost_projection(graph,sketch.id,row.identifier,replacement,geometry)
        self.assertFalse(lost_projections(after,sketch.id))
        self.assert_point(after.results[sketch.id].linked_points[0],point)
        self.assertEqual(graph.to_data(),before)
