"""Independently closed regions keep exact faces and stable per-shell identities."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import build123d as cad

from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.independent_surface_stitch import (
    INDEPENDENT_STITCH_ARCHIVE,INDEPENDENT_STITCH_MODE,stitch_independent_shells,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from test_cavity_surface_stitch import surfaces
from test_round_face_modifications import _brep,_frozen
from test_sheet_base_flange import archive_version


def stock():
    left=cad.Box(4.,3.,2.).moved(cad.Pos(-8.,0.,0.))
    right=cad.Box(5.,4.,6.).moved(cad.Pos(9.,0.,0.))
    return left,right


def model():
    body=_frozen(cad.Part(stock()))
    graph=FeatureGraph([body])
    faces=tuple(Feature.create(f'Stock face {index+1}',EXTRACT_SOLID_FACE_KIND,
                              {'face':solid_face_extraction_reference(graph,index)},body.id)
                for index in range(len(graph.latest_solid.faces())))
    return graph.inserting(len(graph.features),faces),tuple(item.id for item in faces)


class IndependentSurfaceStitchTest(unittest.TestCase):
    def test_two_unconnected_closed_regions_create_two_native_solids_and_keep_sources(self):
        left,right=stock()
        inputs=surfaces(right,left)
        identifiers=tuple(f'face{i}' for i in range(len(inputs)))
        before=tuple(_brep(item.face) for item in inputs)
        result=stitch_independent_shells(inputs,identifiers)
        self.assertEqual(result.anchors,('face0','face6'))
        self.assertEqual([round(s.volume,6) for s in result.shape.solids()],[120.,24.])
        self.assertTrue(result.shape.solids()[0].is_inside((9.,0.,0.)))
        self.assertTrue(result.shape.solids()[1].is_inside((-8.,0.,0.)))
        self.assertEqual(tuple(_brep(item.face) for item in inputs),before)

    def test_nested_touching_and_open_groups_refuse_without_partial_result(self):
        outer=cad.Box(14.,14.,14.)
        for bodies,error in (
                ((outer,cad.Box(2.,2.,2.)), 'enclosed cavity'),
                ((outer,cad.Box(2.,3.,4.).moved(cad.Pos(7.,0.,0.))),'touch|intersect|clearance'),
        ):
            selected=surfaces(*bodies)
            with self.subTest(error=error), self.assertRaisesRegex(ValueError,error):
                stitch_independent_shells(selected,tuple(map(str,range(len(selected)))))
        opened=surfaces(*stock())[:-1]
        with self.assertRaisesRegex(ValueError,'closed exterior'):
            stitch_independent_shells(opened,tuple(map(str,range(len(opened)))))

    def test_timeline_body_names_follow_first_authored_face_not_selection_order(self):
        graph,ids=model()
        op=Feature.create('Separate closed solids',CLOSED_STITCH_KIND,
                          {'base_id':graph.latest_solid_id,'mode':INDEPENDENT_STITCH_MODE,
                           'surface_ids':list(ids[:0:-1])},ids[0])
        result=graph.inserting(len(graph.features),[op])
        old=graph.latest_solid.solids()
        self.assertEqual(len(result.latest_solid.solids()),4)
        self.assertTrue(all(body.is_same(given) for body,given in zip(result.latest_solid.solids(),old)))
        expected=(*graph.body_names[graph.latest_solid_id],
                  f'body:{op.id}:shell:{ids[0]}',f'body:{op.id}:shell:{ids[6]}')
        self.assertEqual(result.body_names[op.id],expected)
        ordered=replace(op,input_id=ids[-1],parameters={**op.parameters,'surface_ids':list(ids[:-1])})
        edited=result.replacing(ordered)
        self.assertEqual(edited.body_names[op.id],expected)
        self.assertEqual([round(body.volume,6) for body in edited.latest_solid.solids()],[24.,120.,24.,120.])
        self.assertIn(op.id,edited.with_suppression([ids[4]],True).blocked)
        with tempfile.TemporaryDirectory() as directory:
            location=Path(directory)/'independent-shells.fcad'
            save_snapshot(location,edited.latest_solid,[],[],feature_graph=edited)
            self.assertEqual(archive_version(location),INDEPENDENT_STITCH_ARCHIVE)
            *_,restored=load_snapshot(location,include_feature_graph=True)
            self.assertEqual(restored.to_data(),edited.to_data())
            self.assertEqual(restored.body_names[op.id],expected)
