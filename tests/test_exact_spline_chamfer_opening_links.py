"""The linked spline section keeps two distinct native boundary inventories."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np
from scipy.optimize import brentq

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost,rebuild_surface_projection,validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections,relink_lost_projection
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.spline_section_boundary_identity import SPLINE_SECTION_BOUNDARY_IDENTITY
from UI.model.spline_section_endpoint_owners import (
    SPLINE_SECTION_ENDPOINT_OWNERS,resolve_spline_endpoint_preview,spline_endpoint_descriptions,
)
from UI.model.spline_section_outer_chamfer import (
    SPLINE_SECTION_CHAMFER_OPENINGS_ARCHIVE,SPLINE_SECTION_OUTER_CHAMFER,SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE,
)
from test_cone_window_section_links import copy_with_version
from test_distinct_weight_spline_intersection import expected,face
from test_exact_spline_bounded_opening_links import body,make,tips
from test_exact_spline_spline_bounded_conic_openings import arc_hole
from test_exact_spline_spline_openings import intervals
from test_exact_spline_spline_outer_chamfer import LOWER,UPPER_SWAPPED,lower_crossing,polygonal_face,upper_crossing
from test_sheet_base_flange import archive_version
from test_spline_projection_openings import with_openings


def setup(*,curved=False,pierced=True):
    near=polygonal_face(face(False,tiled=True),LOWER)
    far=polygonal_face(face(True,tiled=True,swapped=True),UPPER_SWAPPED)
    if pierced:
        first=(arc_hole(near,(.335,.495),(.078,.078),(math.pi*.5,math.pi*1.5),chord=True)
               if curved else with_openings(near,((.24,.44,.55,.63),)))
    else:
        first=near
    original=body('Original chamfer and trim',first)
    changed=body('Same outline with changed internal trim',with_openings(
        near,((.24,.44,.56,.64),) if pierced else ((.72,.80,.52,.57),)))
    other=body('Independent far chamfer',far)
    moving=Feature.create('Position original spline','move',{'translation':[0.,0.,0.]},original.id)
    shift=Feature.create('Position other spline','move',{'translation':[0.,0.,0.]},other.id)
    plane=Feature.create('Receive fixed spatial curves','datum_plane',{})
    sketch=Feature.create('Native outer and hole sections','planar_sketch',{'entities':[]},plane.id)
    return FeatureGraph([original,changed,other,moving,shift,plane,sketch]),original,changed,moving,shift,sketch


class ExactSplineChamferOpeningLinkTest(TestCase):
    def assert_tips(self, actual,expected):
        self.assertEqual(len(actual),len(expected))
        for a,b in zip(actual,expected,strict=True):
            self.assertEqual(a[0],b[0])
            self.assertLess((cad.Vector(a[1])-cad.Vector(b[1])).length,2.e-8)
            self.assertLess((cad.Vector(a[2])-cad.Vector(b[2])).length,2.e-8)

    def test_scoped_mode_distinguishes_two_physical_diagonals_and_polygon_hole(self):
        graph,_,_,first,second,_=setup()
        for source,target in ((first,second),(second,first)):
            with self.subTest(reversed=source is second):
                record,geometry=make(graph,source,target)
                self.assertTrue(all(record[SPLINE_SECTION_OUTER_CHAMFER]))
                holes=record[SPLINE_SECTION_BOUNDARY_IDENTITY]
                self.assertEqual(sorted(len(support) for support in holes),[0,1])
                self.assertEqual([kind for support in holes for wire in support for kind,_ in wire],['line']*4)
                np.testing.assert_allclose(intervals([edge for _,edge in geometry.edges]),
                    ((lower_crossing(),.55),(.63,upper_crossing())),atol=2.e-7,rtol=0.)
                for branch in (1,2):
                    labels=spline_endpoint_descriptions(record,branch)
                    self.assertEqual({end[0][1] for end in labels},{'outer','line'})
                    self.assertEqual([slot for end in labels for _,role,slot,_ in end if role=='outer'],[4])
                    for point,edges in resolve_spline_endpoint_preview(graph,record,branch,geometry):
                        self.assertEqual(len(edges),1)
                        self.assertLess(edges[0].distance_to(cad.Vertex(*point)),2.e-7)

    def test_combined_chord_arc_opening_and_outer_clips_keep_three_native_branches(self):
        graph,_,_,first,second,_=setup(curved=True)
        record,geometry=make(graph,first,second)
        self.assertEqual([kind for kind,_ in record[SPLINE_SECTION_BOUNDARY_IDENTITY][0][0]],
                         ['circle','line'])
        self.assertEqual(len(record[SPLINE_SECTION_ENDPOINT_OWNERS]),3)
        def arc(v):
            return math.dist((expected(v)[0]/8.,v),(.335,.495))-.078

        def chord(v):
            return expected(v)[0]/8.-.335

        lo,hi=brentq(arc,.40,.423),brentq(arc,.565,.59)
        begin,end=brentq(chord,.42,.48),brentq(chord,.50,.58)
        self.assertLess(lo,begin)
        self.assertLess(end,hi)
        np.testing.assert_allclose(intervals([edge for _,edge in geometry.edges]),
            ((lower_crossing(),lo),(begin,end),(hi,upper_crossing())),atol=2.e-7,rtol=0.)
        all_kinds=[kind for branch in (1,2,3) for ends in spline_endpoint_descriptions(record,branch)
                   for _,kind,_,_ in ends]
        self.assertEqual(sorted(all_kinds),['circle','circle','line','line','outer','outer'])

    def test_same_outer_witness_with_replaced_hole_keeps_last_good_geometry_until_restore(self):
        graph,original,alternate,first,second,sketch=setup()
        record,_=make(graph,first,second)
        graph.edit(sketch.id,parameters={'entities':[],'links':[record]})
        graph.edit(second.id,parameters={'translation':[0.,0.,.002]})
        self.assertFalse(lost_projections(graph,sketch.id))
        before=tips(graph.results[sketch.id].linked_edges)
        graph.edit(first.id,input_id=alternate.id)
        self.assertTrue(lost_projections(graph,sketch.id))
        self.assert_tips(tips(graph.results[sketch.id].linked_edges),before)
        replacement,preview=make(graph,alternate,second,link_id=record['id'],
                                 preserve_spline_spline=record['direction_mode'])
        self.assertEqual(replacement[SPLINE_SECTION_OUTER_CHAMFER],record[SPLINE_SECTION_OUTER_CHAMFER])
        self.assertEqual(replacement['section_topology'],record['section_topology'])
        with self.assertRaisesRegex(ValueError,'retain the original bounded spline opening'):
            relink_lost_projection(graph,sketch.id,record['id'],replacement,preview)

        with TemporaryDirectory() as work:
            fn,old=(Path(work)/name for name in ('chamfer and holes.fcad','old version.fcad'))
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fn),SPLINE_SECTION_CHAMFER_OPENINGS_ARCHIVE)
            loaded=load_snapshot(fn,include_feature_graph=True)[-1]
            copy_with_version(fn,old,SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE)
            with self.assertRaisesRegex(ValueError,'surface projection archive data'):
                load_snapshot(old)
        self.assertTrue(lost_projections(loaded,sketch.id))
        self.assert_tips(tips(loaded.results[sketch.id].linked_edges),before)
        loaded.edit(first.id,input_id=original.id)
        self.assertFalse(lost_projections(loaded,sketch.id))
        self.assert_tips(tips(loaded.results[sketch.id].linked_edges),before)

    def test_v840_hole_free_replay_cannot_adopt_an_unreviewed_distant_opening(self):
        graph,_,alternate,first,second,sketch=setup(pierced=False)
        link,_=make(graph,first,second)
        self.assertNotIn(SPLINE_SECTION_BOUNDARY_IDENTITY,link)
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        with TemporaryDirectory() as work:
            fn=Path(work)/'no opening.fcad'
            save_snapshot(fn,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(fn),SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE)
            restored=load_snapshot(fn,include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(restored,sketch.id))
        before=tips(restored.results[sketch.id].linked_edges)
        restored.edit(first.id,input_id=alternate.id)
        self.assertTrue(lost_projections(restored,sketch.id))
        self.assert_tips(tips(restored.results[sketch.id].linked_edges),before)
        current,_=make(restored,first,second,link_id=link['id'],preserve_spline_spline=link['direction_mode'])
        self.assertEqual(current[SPLINE_SECTION_OUTER_CHAMFER],link[SPLINE_SECTION_OUTER_CHAMFER])
        self.assertEqual(current['section_topology'],link['section_topology'])
        validate_surface_projection(current)
        malformed={**current,SPLINE_SECTION_BOUNDARY_IDENTITY:[[],[]]}
        with self.assertRaisesRegex(ValueError,'original bounded opening'):
            validate_surface_projection(malformed)
        with self.assertRaises(SurfaceProjectionReferenceLost):
            rebuild_surface_projection(link,restored.results[first.id],restored.results[second.id],
                                       restored.body_names[second.id],source_names=restored.body_names[first.id])
