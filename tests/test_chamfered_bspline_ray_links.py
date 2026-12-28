"""Directed native chamfer links preserve ray, trim and project version."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_chamfered_rational_bspline_ray_projection,
    validate_surface_projection,
)
from UI.model.sketch_chamfered_bspline_point_projection import CHAMFERED_BSPLINE_POINT_TRIM
from UI.model.sketch_chamfered_bspline_ray import (
    CHAMFERED_BSPLINE_RAY_ARCHIVE, CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE, CHAMFERED_BSPLINE_RAY_AXIS_DATUM,
    CHAMFERED_BSPLINE_RAY_AXIS_NAMED, CHAMFERED_BSPLINE_RAY_DATUM, CHAMFERED_BSPLINE_RAY_NAMED,
)
from UI.model.sketch_lost_projections import (
    lost_projections, relink_lost_projection, reviewed_ray_support_replacement,
)
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection, named_planar_source_point
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_OPENINGS
from UI.model.snapshot import load_snapshot, save_snapshot
from test_chamfered_rational_bspline_point_links import fixture, project as point_project
from test_cone_window_section_links import copy_with_version
from test_rational_bspline_point_links import top
from test_sheet_base_flange import archive_version
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_sketch_rational_bspline_point_projection import chart


def project(graph, source, target, vector, **options):
    return make_chamfered_rational_bspline_ray_projection(
        source.id,graph.results[source.id],target.id,graph.results[target.id],
        top(graph,target),graph.body_names[target.id],vector=list(vector) if isinstance(vector,cad.Vector) else vector,**options)


class ChamferedBSplineRayLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def save_and_reopen(self, graph, version):
        with TemporaryDirectory() as work:
            fresh,old = (Path(work)/name for name in ('chamfered ray.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),version)
            copy_with_version(fresh,old,version-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
            return load_snapshot(fresh,include_feature_graph=True)[-1]

    def test_literal_named_and_datum_links_replay_and_miss_without_snap(self):
        graph,(_,_,_,_,moving),(datum,named,plane,sketch),(edge,inside,source) = fixture()
        direction=edge-source
        mark=named_planar_source_point(graph.results[named.id],'source')
        a, geometry=project(graph,datum,moving,direction)
        b, named_geometry=project(graph,named,moving,inside-mark,point_name='source')
        self.assertEqual((a['direction_mode'],b['direction_mode']),
                         (CHAMFERED_BSPLINE_RAY_DATUM,CHAMFERED_BSPLINE_RAY_NAMED))
        self.assertEqual(a[CHAMFERED_BSPLINE_POINT_TRIM],b[CHAMFERED_BSPLINE_POINT_TRIM])
        self.assertNotIn(RATIONAL_BSPLINE_RAY_OPENINGS,a)
        self.assert_point(geometry.points[0],edge)
        self.assert_point(named_geometry.points[0],inside)
        graph.edit(sketch.id,parameters={'entities':[],'links':[a,b]})
        graph.edit(plane.id,parameters={'origin':[1.,2.,8.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        unclipped=cad.Vector(chart().Value(5.4,2.1).Coord())
        graph.edit(datum.id,parameters=point_params(*(unclipped-direction)))
        row,=lost_projections(graph,sketch.id)
        self.assertIn('no verified hit',row.issue)
        self.assertFalse(row.can_relink)
        self.assert_point(graph.results[sketch.id].linked_points[0],edge)
        self.assert_point(graph.results[sketch.id].linked_points[1],inside)
        reopened=self.save_and_reopen(graph,CHAMFERED_BSPLINE_RAY_ARCHIVE)
        self.assertEqual(reopened.to_data(),graph.to_data())
        self.assert_point(reopened.results[sketch.id].linked_points[0],edge)
        reopened.edit(datum.id,parameters=point_params(*source))
        self.assertFalse(lost_projections(reopened,sketch.id))
        self.assert_point(reopened.results[sketch.id].linked_points[0],edge)

    def test_construction_direction_relinks_only_the_original_finite_chamfer(self):
        graph,(original,changed,rect,opened,moving),(datum,named,_,sketch),(edge,inside,source) = fixture()
        vector=edge-source
        mark=named_planar_source_point(graph.results[named.id],'source')
        driver=Feature.create('Directed spline ray axis','datum_axis',axis_definition(*vector))
        named_axis=Feature.create('Named point ray axis','datum_axis',axis_definition(*(inside-mark)))
        graph=graph.inserting(len(graph.features)-1,[driver,named_axis])
        reference=make_projection_direction(driver.id,'axis')
        guide=PlanarPointConstructionDirection(reference,graph.results)
        named_guide=PlanarPointConstructionDirection(make_projection_direction(named_axis.id,'axis'),graph.results)
        authored,geometry=project(graph,datum,moving,guide)
        named_link,named_geometry=project(graph,named,original,named_guide,point_name='source')
        self.assertEqual(authored['direction_mode'],CHAMFERED_BSPLINE_RAY_AXIS_DATUM)
        self.assertEqual(named_link['direction_mode'],CHAMFERED_BSPLINE_RAY_AXIS_NAMED)
        self.assert_point(named_geometry.points[0],inside)
        self.assert_point(geometry.points[0],edge)
        graph.edit(sketch.id,parameters={'entities':[],'links':[authored,named_link]})
        self.assertTrue({moving.id,driver.id,datum.id,named.id,named_axis.id,original.id}
                        <= set(feature_dependencies(graph.feature_step(sketch.id))))
        graph.edit(moving.id,input_id=changed.id)
        self.assertTrue(lost_projections(graph,sketch.id)[0].can_relink)
        reopened=self.save_and_reopen(graph,CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE)
        row,=lost_projections(reopened,sketch.id)
        self.assertTrue(row.can_relink)
        self.assert_point(reopened.results[sketch.id].linked_points[0],edge)
        for target in (changed,rect,opened):
            with self.subTest(target=target.name),self.assertRaises(SurfaceProjectionReferenceLost):
                reviewed_ray_support_replacement(reopened,sketch.id,row.identifier,target.id,top(reopened,target))
        replacement, preview=reviewed_ray_support_replacement(
            reopened,sketch.id,row.identifier,original.id,top(reopened,original))
        self.assertEqual(replacement['direction_reference'],reference)
        self.assertEqual(replacement['source_id'],datum.id)
        self.assertEqual(replacement[CHAMFERED_BSPLINE_POINT_TRIM],authored[CHAMFERED_BSPLINE_POINT_TRIM])
        with self.assertRaisesRegex(ValueError,'original construction direction'):
            relink_lost_projection(reopened,sketch.id,row.identifier,
                                   {**replacement,'direction_reference':named_link['direction_reference']},preview)
        repaired=relink_lost_projection(reopened,sketch.id,row.identifier,replacement,preview)
        self.assertFalse(lost_projections(repaired,sketch.id))
        self.assert_point(repaired.results[sketch.id].linked_points[0],edge)
        other=cad.Vector(chart().Value(4.5,.4).Coord())
        repaired.edit(driver.id,parameters=axis_definition(*(other-source)))
        self.assertFalse(lost_projections(repaired,sketch.id))
        self.assert_point(repaired.results[sketch.id].linked_points[0],other)

    def test_typed_trim_requires_direction_specific_fields_and_never_uses_count(self):
        graph,(original,_,_,_,_),(datum,_,_,_),(edge,_,source) = fixture()
        record,_=project(graph,datum,original,edge-source)
        closest,_=point_project(graph,datum,original)
        with self.assertRaisesRegex(ValueError,'verified outer chamfer'):
            validate_surface_projection({k:v for k,v in record.items() if k != CHAMFERED_BSPLINE_POINT_TRIM})
        with self.assertRaisesRegex(ValueError,'Unexpected fields'):
            validate_surface_projection({**record,RATIONAL_BSPLINE_RAY_OPENINGS:0})
        with self.assertRaisesRegex(ValueError,'Unexpected fields'):
            validate_surface_projection({**closest,'vector':record['vector']})
        with self.assertRaisesRegex(ValueError,'construction direction reference'):
            validate_surface_projection({**record,'direction_mode':CHAMFERED_BSPLINE_RAY_AXIS_DATUM})
