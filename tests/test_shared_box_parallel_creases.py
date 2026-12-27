"""Two exact cubic C0 loops on one shared box, each removable independently."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_box import FACE_AXES, FACE_AXIS_SIGNS, FORM_BOX_AXIS_KNOTS
from UI.model.form_shared_box import (
    SHARED_CREASE_CAGE, SHARED_PARALLEL_CREASE_ARCHIVE, SHARED_PARALLEL_CREASES, build_shared_form_box,
    native_shared_box_face, shared_box_arguments, shared_box_chart, shared_box_edge_loop, shared_box_volume,
    shared_crease_records, shared_face_chart, transform_shared_box_cage,
)
from UI.model.shared_box_topology import crease_shared_loop, shared_crease_anchor, uncrease_shared_loop, uncreased_loop_anchor
from UI.model.snapshot import load_snapshot, save_snapshot
from test_shared_box_crease import point


def design():
    base=shared_box_arguments(size=(28.,22.,26.))
    base=transform_shared_box_cage(base,5,1,1,'vertex',translation=(.12,.06,.11),
                                   rotation_axis='z',degrees=0.,factor=1.)
    once=crease_shared_loop(base,5,1,1,'u_loop',.13)
    row=len(shared_face_chart(shared_box_chart(once),5).control_rows)-2
    twice=crease_shared_loop(once,5,row,1,'u_loop',-.09)
    return base,once,twice,(row,1)


class ParallelSharedCreasesTest(TestCase):
    def assert_same(self, left, right):
        a,b=map(shared_box_chart,(left,right))
        self.assertEqual(a.knots,b.knots)
        np.testing.assert_allclose(a.points*a.size,b.points*b.size,atol=1.e-8,rtol=0.)
        self.assertAlmostEqual(shared_box_volume(a),shared_box_volume(b),places=7)

    def test_two_loops_are_exact_c0_on_four_common_faces_and_keep_first_region(self):
        base,once,closed,selection=design()
        records=shared_crease_records(closed)
        axis=records[0]['axis']
        self.assertEqual([r['axis'] for r in records],[axis,axis])
        self.assertNotIn(SHARED_CREASE_CAGE,closed)
        chart=shared_box_chart(closed)
        before=shared_box_chart(once)
        for record in records:
            self.assertEqual(chart.knots[axis].count(record['at']),3)
        anchor=shared_crease_anchor(once,closed,5,*selection,'u_loop')
        ring=shared_box_edge_loop(chart,5,*anchor,'u_loop')
        self.assertTrue(all(key[2-axis]==ring[0][2-axis] for key in ring))
        solid=build_shared_form_box(closed)
        self.assertTrue(solid.is_valid)
        self.assertEqual(len(solid.faces()),6)
        for side in range(6):
            if axis not in FACE_AXES[side]:
                continue
            direction=FACE_AXES[side].index(axis)
            sign=FACE_AXIS_SIGNS[side][direction]
            original=BRepAdaptor_Surface(native_shared_box_face(before,side).wrapped)
            amended=BRepAdaptor_Surface(native_shared_box_face(chart,side).wrapped)
            for record in records:
                uv=np.array([.35,.35])
                at=record['at']
                uv[direction]=at if sign>0 else 1.-at
                eps=np.eye(2)[direction]*1.e-6
                center=point(amended,uv)
                np.testing.assert_allclose(center,point(original,uv),atol=2.e-9)
                jump=np.linalg.norm((point(amended,uv+eps)+point(amended,uv-eps)-2.*center)/1.e-6)
                self.assertGreater(jump,.1)

    def test_either_hinge_can_be_removed_without_changing_the_other_one(self):
        base,once,closed,selection=design()
        first,second=shared_crease_records(closed)
        expected=crease_shared_loop(base,5,len(shared_face_chart(shared_box_chart(base),5).control_rows)-2,1,'u_loop',
                                    second['strength'])
        reversed_only=uncrease_shared_loop(closed,axis=first['axis'],at=first['at'])
        self.assertEqual(shared_crease_records(expected),shared_crease_records(reversed_only))
        self.assert_same(expected,reversed_only)
        normal_only=uncrease_shared_loop(closed,axis=second['axis'],at=second['at'])
        self.assert_same(once,normal_only)
        self.assert_same(base,uncrease_shared_loop(normal_only))
        self.assert_same(base,uncrease_shared_loop(reversed_only))
        anchor=shared_crease_anchor(once,closed,5,*selection,'u_loop')
        self.assertIsNotNone(uncreased_loop_anchor(closed,normal_only,5,*anchor,'u_loop'))

    def test_invalid_parallel_recipe_and_unspecified_removal_are_refused_atomically(self):
        _,once,closed,_=design()
        baseline=deepcopy(closed)
        with self.assertRaisesRegex(ValueError,'Select one recorded'):
            uncrease_shared_loop(closed)
        with self.assertRaisesRegex(ValueError,'at most two'):
            crease_shared_loop(closed,5,2,1,'u_loop',.1)
        for mutate in ('wrong_axis','reverse_order','missing_marker','unrelated_C0'):
            with self.subTest(mutate=mutate):
                bad=deepcopy(closed)
                records=bad[SHARED_PARALLEL_CREASES]
                if mutate=='wrong_axis':
                    records[1]['axis']=(records[0]['axis']+1)%3
                elif mutate=='reverse_order':
                    records.reverse()
                elif mutate=='missing_marker':
                    bad.pop(SHARED_PARALLEL_CREASES)
                else:
                    axis=records[0]['axis']
                    knots=bad[FORM_BOX_AXIS_KNOTS][axis]
                    knots[0]=knots[1]
                    records[0]['at']=.24
                with self.assertRaises(ValueError):
                    shared_box_chart(bad)
        self.assertEqual(closed,baseline)

    def test_pair_has_its_own_archive_guard_and_restores_exact_separate_records(self):
        _,_,closed,_=design()
        graph=FeatureGraph([Feature.create('Две параллельные складки','form_box',closed)])
        with TemporaryDirectory() as work:
            path,old=(Path(work)/name for name in ('Две складки.fcad','Не v794.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(),graph.to_data())
            self.assert_same(closed,restored.features[0].parameters)
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],SHARED_PARALLEL_CREASE_ARCHIVE)
                        manifest['version']=SHARED_PARALLEL_CREASE_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'parallel shared crease Form archive'):
                load_snapshot(old)
