"""Saved spline-pair sections cannot substitute a differently bounded trim."""
from copy import deepcopy
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.exact_spline_spline_section import EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE,DISTINCT_WEIGHT_SPLINE_MODES
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost,make_face_pair_intersection,rebuild_surface_projection,validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections,relink_lost_projection
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_section_endpoint_owners import (
    SPLINE_SECTION_ENDPOINT_ARCHIVE,SPLINE_SECTION_ENDPOINT_OWNERS,
)
from UI.model.spline_section_boundary_identity import (
    SPLINE_SECTION_BOUNDARY_ARCHIVE,SPLINE_SECTION_BOUNDARY_IDENTITY,
)
from test_cone_window_section_links import copy_with_version
from test_distinct_weight_spline_intersection import face
from test_exact_spline_spline_bounded_conic_openings import arc_hole
from test_sheet_base_flange import archive_version
from test_spline_projection_openings import with_native_conic_hole


def spline_cap(*,split=False,seam=None):
    limits=(math.pi*.5,math.pi,math.pi*1.5) if split else (math.pi*.5,math.pi*1.5)
    if seam is not None:
        limits=(math.pi*.5,seam,math.pi*1.5)
    return arc_hole(face(False,tiled=True),(.335,.48),(.10,.10),limits,chord=True)


def body(name,support):
    return Feature.create(name,'frozen_body',{'brep':encode_body(cad.Solid.extrude(support,(0.,0.,-3.)))})


def fixture(*,legacy=False,seam=None):
    original=(with_native_conic_hole(face(False,tiled=True),center=(.328,.48),radii=(.087,.071),rotation=.34)
              if legacy else spline_cap(seam=seam))
    first=body('Opening on original spline',original)
    alternate=body('Equivalent area with resegmented arc',spline_cap(split=True))
    other=body('Second weighted spline',face(True,tiled=True,swapped=True))
    moving=Feature.create('Position original support','move',{'translation':[0.,0.,0.]},first.id)
    shift=Feature.create('Fine position of other support','move',{'translation':[0.,0.,0.]},other.id)
    plane=Feature.create('Receiving workplane','datum_plane',{})
    sketch=Feature.create('Three exact branches','planar_sketch',{'entities':[]},plane.id)
    graph=FeatureGraph([first,alternate,other,moving,shift,plane,sketch])
    return graph,first,alternate,moving,shift,sketch


def arguments(graph,first,second):
    def support(step):
        shape=graph.results[step.id]
        idx,=(i for i,f in enumerate(shape.faces()) if f.geom_type==cad.GeomType.BSPLINE and f.center().Z>.10)
        return step.id,shape,graph.body_names[step.id],idx
    return (*support(first),*support(second))


def make(graph,first,second,**kwargs):
    return make_face_pair_intersection(*arguments(graph,first,second),exact_spline_spline=True,**kwargs)


def tips(geometry):
    return [(name,tuple(edge.position_at(0.)),tuple(edge.position_at(1.))) for name,edge in geometry]


class ExactSplineBoundedOpeningLinkTest(TestCase):
    def assert_tips(self, actual,expected):
        self.assertEqual(len(actual),len(expected))
        for a,b in zip(actual,expected,strict=True):
            self.assertEqual(a[0],b[0])
            self.assertLess((cad.Vector(a[1])-cad.Vector(b[1])).length,2.e-8)
            self.assertLess((cad.Vector(a[2])-cad.Vector(b[2])).length,2.e-8)

    def test_move_reopen_and_true_original_trim_recovery(self):
        graph,original,alternate,moving,other,sketch=fixture()
        record,geometry=make(graph,moving,other)
        self.assertIn(record['direction_mode'],DISTINCT_WEIGHT_SPLINE_MODES)
        first,second=record[SPLINE_SECTION_BOUNDARY_IDENTITY]
        self.assertEqual([[kind for kind,_ in loop] for loop in first],[['circle','line']])
        self.assertEqual(second,[])
        self.assertEqual(len(geometry.edges),3)
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        graph.edit(other.id,parameters={'translation':[0.,0.,.0001]})
        self.assertFalse(lost_projections(graph,sketch.id))
        before=tips(graph.results[sketch.id].linked_edges)
        self.assertEqual([x[0] for x in before],[x[0] for x in tips(geometry.edges)])
        self.assertGreater((cad.Vector(before[1][1])-cad.Vector(tips(geometry.edges)[1][1])).length,1.e-6)
        graph.edit(moving.id,input_id=alternate.id)
        self.assertEqual([row.identifier for row in lost_projections(graph,sketch.id)],[record['id']])
        self.assert_tips(tips(graph.results[sketch.id].linked_edges),before)

        with TemporaryDirectory() as work:
            fresh,old=(Path(work)/name for name in ('bounded arcs.fcad','old version.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),SPLINE_SECTION_ENDPOINT_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,SPLINE_SECTION_ENDPOINT_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertTrue(lost_projections(loaded,sketch.id))
        self.assert_tips(tips(loaded.results[sketch.id].linked_edges),before)
        replacement,preview=make(loaded,alternate,other,link_id=record['id'],
                                 preserve_spline_spline=record['direction_mode'])
        self.assertEqual(replacement['section_topology'],record['section_topology'])
        with self.assertRaisesRegex(ValueError,'retain the original bounded spline opening edges'):
            relink_lost_projection(loaded,sketch.id,record['id'],replacement,preview)
        loaded.edit(moving.id,input_id=original.id)
        self.assertFalse(lost_projections(loaded,sketch.id))
        self.assert_tips(tips(loaded.results[sketch.id].linked_edges),before)

    def test_typed_identity_cannot_be_ignored_by_legacy_mode_or_invalid_metadata(self):
        graph,_,_,first,second,_=fixture()
        record,_=make(graph,first,second)
        legacy=dict(record)
        del legacy[SPLINE_SECTION_BOUNDARY_IDENTITY]
        del legacy[SPLINE_SECTION_ENDPOINT_OWNERS]
        args=(graph.results[first.id],graph.results[second.id],graph.body_names[second.id])
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(legacy,*args,source_names=graph.body_names[first.id])
        wrong=deepcopy(record)
        wrong[SPLINE_SECTION_BOUNDARY_IDENTITY][0][0][0][1][2][0]+=10
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'lost its original bounded opening edges'):
            rebuild_surface_projection(wrong,*args,source_names=graph.body_names[first.id])
        validate_surface_projection(record)
        for value in (None,[],[[],[]],[True,False],[[[['circle',[[0,0]]]]],[]]):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'original bounded opening'):
                validate_surface_projection({**record,SPLINE_SECTION_BOUNDARY_IDENTITY:value})
        with self.assertRaisesRegex(ValueError,'Only exact spline pairs'):
            validate_surface_projection({**record,'direction_mode':'section_face_pair'})

    def test_single_closed_ellipse_keeps_previous_archive_without_new_field(self):
        graph,_,_,first,other,sketch=fixture(legacy=True)
        record,geometry=make(graph,first,other)
        self.assertNotIn(SPLINE_SECTION_BOUNDARY_IDENTITY,record)
        self.assertEqual(len(geometry.edges),2)
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        with TemporaryDirectory() as work:
            fn=Path(work)/'legacy ellipse.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fn),EXACT_DISTINCT_WEIGHT_SPLINE_ARCHIVE)
            self.assertFalse(lost_projections(load_snapshot(fn,include_feature_graph=True)[-1],sketch.id))
