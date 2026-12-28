"""Reviewed three/four-opening closest point links on a proper native subtrim."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_multi_opened_rectangular_rational_bspline_point_projection,
    rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections,relink_lost_projection
from UI.model.sketch_rational_bspline_point_projection import (
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE,MULTI_RECTANGULAR_BSPLINE_OPENINGS,
    closest_multi_opened_rectangular_rational_bspline_point,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_cone_window_section_links import copy_with_version
from test_multi_opened_rectangular_rational_bspline_projection import design
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query


def fixture():
    surface,one = design(3)
    _,two = design(4)
    stocks = [Feature.create(f'Finite trimmed support with {count} holes','frozen_body',
                             {'brep':encode_body(cad.Solid.extrude(face,(0.,0.,-3.)))})
              for count,face in ((3,one),(4,two))]
    tri,quad = stocks
    moving = Feature.create('Referenced finite face','move',{'translation':[0.,0.,0.]},quad.id)
    p = normal_query(surface,(5.06,-.81),.24)[1]
    q = normal_query(surface,(3.08,.7),.20)[1]
    datum = Feature.create('Source datum','datum_point',point_params(*p))
    source_plane = Feature.create('Named point plane','datum_plane',{'origin':[0.,0.,q.Z]})
    named = Feature.create('Standalone source','planar_sketch',
                           {'points':{'mark':[q.X,q.Y]},'entities':[]},source_plane.id)
    plane = Feature.create('Receiving workplane','datum_plane',{})
    sketch = Feature.create('Projected marks','planar_sketch',{'entities':[]},plane.id)
    graph = FeatureGraph([*stocks,moving,datum,source_plane,named,plane,sketch])
    return graph,surface,datum,named,plane,sketch,tri,quad,moving


def project(graph, source, target, **settings):
    return make_multi_opened_rectangular_rational_bspline_point_projection(
        source.id,graph.results[source.id],target.id,graph.results[target.id],
        top(graph,target),graph.body_names[target.id],**settings)


class MultiOpenedRectangularRationalBSplineLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def test_both_point_kinds_replay_after_source_and_receiving_plane_edits_and_reopen(self):
        graph,surface,datum,named,plane,sketch,tri,quad,_ = fixture()
        first,foot = project(graph,datum,quad)
        second,named_foot = project(graph,named,tri,point_name='mark')
        self.assertEqual((first['direction_mode'],second['direction_mode']),(
            MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
            MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
        ))
        self.assertEqual((first[MULTI_RECTANGULAR_BSPLINE_OPENINGS],second[MULTI_RECTANGULAR_BSPLINE_OPENINGS]),(4,3))
        self.assertEqual(first['target_face']['version'],3)
        face = graph.results[quad.id].faces()[top(graph,quad)]
        source = normal_query(surface,(5.06,-.81),.24)[1]
        self.assert_point(foot.points[0],closest_multi_opened_rectangular_rational_bspline_point(source,face).point)
        graph.edit(sketch.id,parameters={'entities':[],'links':[first,second]})
        expected,query = normal_query(surface,(3.08,.7),.24)
        graph.edit(datum.id,parameters=point_params(*query))
        graph.edit(plane.id,parameters={'origin':[1.,2.,9.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertFalse(lost_projections(graph,sketch.id))
        self.assertEqual({datum.id,named.id,plane.id,tri.id,quad.id},set(feature_dependencies(graph.feature_step(sketch.id))))
        actual = graph.results[sketch.id].linked_points
        self.assert_point(actual[0],expected)
        self.assert_point(actual[1],named_foot.points[0])
        with TemporaryDirectory() as work:
            fresh,old = (Path(work)/name for name in ('trimmed.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            opened = load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertEqual(opened.to_data(),graph.to_data())
        self.assertFalse(lost_projections(opened,sketch.id))
        for a,b in zip(actual,opened.results[sketch.id].linked_points,strict=True):
            self.assert_point(a,b)

    def test_changed_opening_count_loses_link_and_explicit_repair_must_preserve_count(self):
        graph,_,datum,_,_,sketch,tri,quad,moving = fixture()
        record,geometry = project(graph,datum,moving)
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        graph.edit(moving.id,input_id=tri.id)
        row, = lost_projections(graph,sketch.id)
        self.assert_point(graph.results[sketch.id].linked_points[0],geometry.points[0])
        invalid,candidate = project(graph,datum,tri,link_id=record['id'])
        self.assertEqual(invalid[MULTI_RECTANGULAR_BSPLINE_OPENINGS],3)
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError,'original opening count'):
            relink_lost_projection(graph,sketch.id,row.identifier,invalid,candidate)
        self.assertEqual(graph.to_data(),before)
        replacement,expected = project(graph,datum,quad,link_id=record['id'])
        fixed = relink_lost_projection(graph,sketch.id,row.identifier,replacement,expected)
        self.assertFalse(lost_projections(fixed,sketch.id))
        self.assert_point(fixed.results[sketch.id].linked_points[0],geometry.points[0])
        self.assertEqual(graph.to_data(),before)

    def test_untyped_opening_count_is_rejected_and_valid_but_wrong_count_cannot_rebuild(self):
        graph,_,datum,_,_,_,_,quad,_ = fixture()
        record,_ = project(graph,datum,quad)
        for count in (None,2,5,4.,'4',True):
            with self.subTest(count=count),self.assertRaisesRegex(ValueError,'reviewed count of three or four'):
                invalid = {**record,MULTI_RECTANGULAR_BSPLINE_OPENINGS:count}
                validate_surface_projection(invalid)
        forged = {**record,MULTI_RECTANGULAR_BSPLINE_OPENINGS:3}
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'original opening count'):
            rebuild_surface_projection(forged,graph.results[datum.id],graph.results[quad.id],graph.body_names[quad.id])
