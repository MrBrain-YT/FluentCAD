"""Ordered native diagonal witnesses survive FCAD replay and refuse substitutions."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from UI.model.exact_spline_spline_section import EXACT_DISTINCT_WEIGHT_SPLINE_U,EXACT_DISTINCT_WEIGHT_SPLINE_V
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost,rebuild_surface_projection,validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections,relink_lost_projection
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_section_endpoint_owners import (
    SPLINE_SECTION_ENDPOINT_OWNERS,resolve_spline_endpoint_preview,spline_endpoint_descriptions,
)
from UI.model.spline_section_outer_chamfer import (
    SPLINE_SECTION_OUTER_CHAMFER,SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE,
)
from test_cone_window_section_links import copy_with_version
from test_distinct_weight_spline_intersection import face
from test_exact_spline_bounded_opening_links import body,make,tips
from test_exact_spline_spline_openings import intervals
from test_exact_spline_spline_outer_chamfer import (
    LOWER,UPPER_SWAPPED,lower_crossing,polygonal_face,upper_crossing,
)
from test_sheet_base_flange import archive_version


def setup(*,dual=True):
    original=body('First finite diagonal',polygonal_face(face(False,tiled=True),LOWER))
    changed=body('Different finite diagonal',polygonal_face(face(False,tiled=True),((.65,.10),*LOWER[1:])))
    stock=face(True,tiled=True,swapped=True)
    other=body('Second spline',polygonal_face(stock,UPPER_SWAPPED) if dual else stock)
    moving=Feature.create('Position first spline','move',{'translation':[0.,0.,0.]},original.id)
    shift=Feature.create('Position second spline','move',{'translation':[0.,0.,0.]},other.id)
    plane=Feature.create('Receive world section','datum_plane',{})
    sketch=Feature.create('Reviewed spline chamfer section','planar_sketch',{'entities':[]},plane.id)
    return FeatureGraph([original,changed,other,moving,shift,plane,sketch]),original,changed,moving,shift,sketch


class ExactSplineOuterChamferLinkTest(TestCase):
    def assert_tips(self, actual,expected):
        self.assertEqual(len(actual),len(expected))
        for a,b in zip(actual,expected,strict=True):
            self.assertEqual(a[0],b[0])
            self.assertLess((cad.Vector(a[1])-cad.Vector(b[1])).length,2.e-8)
            self.assertLess((cad.Vector(a[2])-cad.Vector(b[2])).length,2.e-8)

    def test_two_independent_native_diagonals_resolve_under_both_operand_orders(self):
        graph,_,_,first,second,_=setup()
        for source,target,mode in ((first,second,EXACT_DISTINCT_WEIGHT_SPLINE_U),
                                   (second,first,EXACT_DISTINCT_WEIGHT_SPLINE_V)):
            with self.subTest(reversed=source is second):
                record,geometry=make(graph,source,target)
                self.assertEqual(record['direction_mode'],mode)
                self.assertTrue(all(record[SPLINE_SECTION_OUTER_CHAMFER]))
                owners,=record[SPLINE_SECTION_ENDPOINT_OWNERS]
                self.assertIn(owners,([[4,None],[None,4]],[[None,4],[4,None]]))
                lo,hi=intervals([geometry.edges[0][1]])[0]
                self.assertAlmostEqual(lo,lower_crossing(),places=8)
                self.assertAlmostEqual(hi,upper_crossing(),places=8)
                descriptors=spline_endpoint_descriptions(record,1)
                self.assertEqual(tuple(end[0][2] for end in descriptors),(4,4))
                witnesses=resolve_spline_endpoint_preview(graph,record,1,geometry)
                for end,expected in zip(witnesses,(0.,1.),strict=True):
                    self.assertLess((end[0]-geometry.edges[0][1].position_at(expected)).length,2.e-8)
                    self.assertEqual(len(end[1]),1)
                    self.assertLess(end[1][0].distance_to(cad.Vertex(*end[0])),2.e-7)

    def test_move_save_loss_and_original_diagonal_recovery(self):
        graph,original,changed,first,second,sketch=setup()
        record,geometry=make(graph,first,second)
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        graph.edit(second.id,parameters={'translation':[0.,0.,.002]})
        self.assertFalse(lost_projections(graph,sketch.id))
        before=tips(graph.results[sketch.id].linked_edges)
        self.assertGreater((cad.Vector(before[0][1])-cad.Vector(tips(geometry.edges)[0][1])).length,1.e-5)

        graph.edit(first.id,input_id=changed.id)
        self.assertTrue(lost_projections(graph,sketch.id))
        self.assert_tips(tips(graph.results[sketch.id].linked_edges),before)
        replacement,preview=make(graph,changed,second,link_id=record['id'],
                                 preserve_spline_spline=record['direction_mode'])
        self.assertEqual(replacement['section_topology'],record['section_topology'])
        self.assertNotEqual(replacement[SPLINE_SECTION_OUTER_CHAMFER],record[SPLINE_SECTION_OUTER_CHAMFER])
        with self.assertRaisesRegex(ValueError,'retain the original outer chamfer edges'):
            relink_lost_projection(graph,sketch.id,record['id'],replacement,preview)

        with TemporaryDirectory() as work:
            fresh,old=(Path(work)/name for name in ('original diagonals.fcad','old version.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fresh),SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE)
            loaded=load_snapshot(fresh,include_feature_graph=True)[-1]
            copy_with_version(fresh,old,SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE-1)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertTrue(lost_projections(loaded,sketch.id))
        self.assert_tips(tips(loaded.results[sketch.id].linked_edges),before)
        loaded.edit(first.id,input_id=original.id)
        self.assertFalse(lost_projections(loaded,sketch.id))
        self.assert_tips(tips(loaded.results[sketch.id].linked_edges),before)

    def test_one_chamfer_cannot_steal_a_rectangular_side_or_load_without_its_witness(self):
        graph,_,_,first,second,_=setup(dual=False)
        link,_=make(graph,first,second)
        self.assertIsNotNone(link[SPLINE_SECTION_OUTER_CHAMFER][0])
        self.assertIsNone(link[SPLINE_SECTION_OUTER_CHAMFER][1])
        validate_surface_projection(link)
        wrong=deepcopy(link)
        endpoint=next(x for x in wrong[SPLINE_SECTION_ENDPOINT_OWNERS][0] if x[0]==4)
        endpoint[1]=4
        with self.assertRaisesRegex(ValueError,'ordered finite endpoint owners'):
            validate_surface_projection(wrong)
        for record in (None,[None,None],[{},None],[False,True]):
            with self.subTest(record=record),self.assertRaisesRegex(ValueError,'ordered outer chamfer edges'):
                validate_surface_projection({**link,SPLINE_SECTION_OUTER_CHAMFER:record})
        legacy={key:value for key,value in link.items()
                if key not in (SPLINE_SECTION_OUTER_CHAMFER,SPLINE_SECTION_ENDPOINT_OWNERS)}
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(legacy,graph.results[first.id],graph.results[second.id],
                                       graph.body_names[second.id],source_names=graph.body_names[first.id])
