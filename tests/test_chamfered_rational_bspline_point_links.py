"""Finite chamfer identity is part of the authored and reparable point recipe."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_chamfered_rational_bspline_point_projection,
    make_rectangular_rational_bspline_point_projection, rebuild_surface_projection, validate_surface_projection,
)
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_BSPLINE_POINT_TRIM, CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    CHAMFERED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, CHAMFERED_RATIONAL_BSPLINE_POINT_ARCHIVE,
)
from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection
from UI.model.snapshot import load_snapshot, save_snapshot
from test_chamfered_rational_bspline_point_projection import TRIMMED, bevel_query
from test_cone_window_section_links import copy_with_version
from test_exact_spline_bounded_opening_links import body
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_rational_bspline_point_links import top
from test_sheet_base_flange import archive_version
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import chart, face, normal_query
from test_spline_projection_openings import with_openings


CHANGED = (*TRIMMED[:2], (5.82,.54), *TRIMMED[3:])


def fixture():
    surface = chart()
    native = polygonal_face(surface, TRIMMED)
    original = body('Original finite rational chamfer', native)
    changed = body('Changed finite rational chamfer',polygonal_face(surface, CHANGED))
    rect = body('Similar rectangular spline face',face(surface,(2.18,5.82,-1.5,2.7)))
    opened = body('Similar chamfer with new opening',with_openings(native,((2.44,2.66,-.8,-.4),)))
    moving = Feature.create('Referenced finite chamfer support','move',{'translation':[0.,0.,0.]},original.id)
    _, edge, source = bevel_query(surface,*TRIMMED[2:4],.43)
    inner, named_source = normal_query(surface,(3.,.18),.2)
    datum = Feature.create('Standalone datum source','datum_point',point_params(*source))
    source_plane = Feature.create('Independent source plane','datum_plane',{'origin':[0.,0.,named_source.Z]})
    named = Feature.create('Standalone named point','planar_sketch',
                           {'points':{'source':[named_source.X,named_source.Y]},'entities':[]},source_plane.id)
    plane = Feature.create('Receiving workplane','datum_plane',{})
    sketch = Feature.create('Projected marks','planar_sketch',{'entities':[]},plane.id)
    graph = FeatureGraph([original,changed,rect,opened,moving,datum,source_plane,named,plane,sketch])
    return graph,(original,changed,rect,opened,moving),(datum,named,plane,sketch),(edge,inner,source)


def project(graph, source, target, *, builder=make_chamfered_rational_bspline_point_projection, **settings):
    return builder(source.id,graph.results[source.id],target.id,graph.results[target.id],
                   top(graph,target),graph.body_names[target.id],**settings)


class ChamferedRationalBSplinePointLinksTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def test_named_and_datum_links_keep_physical_feet_through_edits_and_archive(self):
        graph,(_,_,_,_,moving),(datum,named,plane,sketch),(edge,inside,source) = fixture()
        first, a = project(graph,datum,moving)
        second, b = project(graph,named,moving,point_name='source')
        self.assertEqual((first['direction_mode'], second['direction_mode']), (
            CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, CHAMFERED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
        ))
        self.assertEqual(first[CHAMFERED_BSPLINE_POINT_TRIM],second[CHAMFERED_BSPLINE_POINT_TRIM])
        self.assertEqual(first['target_face']['version'],3)
        self.assert_point(a.points[0],edge)
        self.assert_point(b.points[0],inside)
        graph.edit(sketch.id,parameters={'entities':[],'links':[first,second]})
        offset = cad.Vector(.09,.04,-.05)
        graph.edit(moving.id,parameters={'translation':list(offset)})
        graph.edit(datum.id,parameters=point_params(*(source+offset)))
        graph.edit(plane.id,parameters={'origin':[1.,2.,9.],'normal':[0.,1.,1.],'x_dir':[1.,0.,0.]})
        self.assertFalse(lost_projections(graph,sketch.id))
        self.assertEqual(set(feature_dependencies(graph.feature_step(sketch.id))),{datum.id,named.id,plane.id,moving.id})
        points=graph.results[sketch.id].linked_points
        self.assert_point(points[0],edge+offset)
        self.assertGreater((cad.Vector(points[1])-inside).length,.03)
        with TemporaryDirectory() as work:
            fresh,old = (Path(work)/name for name in ('chamfered.fcad','old.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),CHAMFERED_RATIONAL_BSPLINE_POINT_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,CHAMFERED_RATIONAL_BSPLINE_POINT_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertEqual(loaded.to_data(),graph.to_data())
        self.assertFalse(lost_projections(loaded,sketch.id))
        for actual, expected in zip(loaded.results[sketch.id].linked_points,points,strict=True):
            self.assert_point(actual,expected)

    def test_same_family_chamfer_substitution_preserves_cached_point_and_denies_relink(self):
        graph,(original,changed,rect,opened,moving),(datum,_,_,sketch),_ = fixture()
        record,geometry = project(graph,datum,moving)
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        for incompatible in (changed,rect,opened):
            with self.subTest(target=incompatible.name):
                graph.edit(moving.id,input_id=incompatible.id)
                row, = lost_projections(graph,sketch.id)
                self.assert_point(graph.results[sketch.id].linked_points[0],geometry.points[0])
                self.assertEqual(row.identifier,record['id'])
        graph.edit(moving.id,input_id=changed.id)
        wrong, wrong_geometry = project(graph,datum,changed,link_id=record['id'])
        self.assertNotEqual(record[CHAMFERED_BSPLINE_POINT_TRIM],wrong[CHAMFERED_BSPLINE_POINT_TRIM])
        self.assertGreater((cad.Vector(wrong_geometry.points[0])-cad.Vector(geometry.points[0])).length,.02)
        with TemporaryDirectory() as work:
            fresh = Path(work)/'lost chamfer.fcad'
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            row,=lost_projections(loaded,sketch.id)
            self.assert_point(loaded.results[sketch.id].linked_points[0],geometry.points[0])
            before=loaded.to_data()
            with self.assertRaisesRegex(ValueError,'original outer chamfer'):
                relink_lost_projection(loaded,sketch.id,row.identifier,wrong,wrong_geometry)
            self.assertEqual(loaded.to_data(),before)
            right, expected=project(loaded,datum,original,link_id=row.identifier)
            repaired=relink_lost_projection(loaded,sketch.id,row.identifier,right,expected)
            self.assertFalse(lost_projections(repaired,sketch.id))
            self.assert_point(repaired.results[sketch.id].linked_points[0],geometry.points[0])
            loaded.edit(moving.id,input_id=original.id)
            self.assertFalse(lost_projections(loaded,sketch.id))

    def test_only_exact_typed_modes_accept_chamfer_identity(self):
        graph,(original,changed,rect,_,_),(datum,_,_,_),_ = fixture()
        record,_=project(graph,datum,original)
        witness=record[CHAMFERED_BSPLINE_POINT_TRIM]
        changed_record,_=project(graph,datum,changed)
        changed_witness=changed_record[CHAMFERED_BSPLINE_POINT_TRIM]
        wrong_order=deepcopy(witness)
        wrong_order['diagonal'].reverse()
        bool_bound=deepcopy(witness)
        bool_bound['bounds'][0]=True
        for invalid in (None, {}, [witness], wrong_order, bool_bound, {**witness,'unexpected':1}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError,'verified outer chamfer'):
                validate_surface_projection({**record,CHAMFERED_BSPLINE_POINT_TRIM:invalid})
        with self.assertRaisesRegex(ValueError,'verified outer chamfer'):
            validate_surface_projection({key:value for key,value in record.items() if key != CHAMFERED_BSPLINE_POINT_TRIM})
        legacy,_=project(graph,datum,rect,builder=make_rectangular_rational_bspline_point_projection)
        with self.assertRaisesRegex(ValueError,'Only the reviewed chamfered'):
            validate_surface_projection({**legacy,CHAMFERED_BSPLINE_POINT_TRIM:witness})
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'original outer chamfer'):
            rebuild_surface_projection({**record,CHAMFERED_BSPLINE_POINT_TRIM:changed_witness},
                                       graph.results[datum.id],graph.results[original.id],graph.body_names[original.id])
