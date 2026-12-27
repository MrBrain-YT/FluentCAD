"""Two transverse station loops retain exact C0 traces on their crossing faces."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_box import FACE_AXES, FACE_AXIS_SIGNS
from UI.model.form_shared_box import (
    SHARED_CROSSED_CREASES, SHARED_CROSSED_CREASE_ARCHIVE, SHARED_PARALLEL_CREASES, build_shared_form_box,
    native_shared_box_face, native_shared_crease_edges, shared_box_arguments, shared_box_chart,
    shared_box_volume, shared_crease_records, transform_shared_box_cage,
)
from UI.model.shared_box_topology import crease_shared_loop, shared_crease_anchor, uncrease_shared_loop
from UI.model.snapshot import load_snapshot, save_snapshot
from test_shared_box_crease import point


def design():
    base=shared_box_arguments(size=(28.,22.,26.))
    base=transform_shared_box_cage(base,5,1,1,'vertex',translation=(.12,.06,.11),
                                   rotation_axis='z',degrees=0.,factor=1.)
    y=crease_shared_loop(base,5,1,1,'u_loop',.13)
    x=crease_shared_loop(base,5,1,2,'v_loop',-.11)
    crossed=crease_shared_loop(y,5,1,2,'v_loop',-.11)
    return base,x,y,crossed


class CrossedSharedCreaseTest(TestCase):
    def assert_same(self,left,right):
        a,b=map(shared_box_chart,(left,right))
        self.assertEqual(a.knots,b.knots)
        np.testing.assert_allclose(a.points*a.size,b.points*b.size,atol=1.e-8,rtol=0.)
        self.assertAlmostEqual(shared_box_volume(a),shared_box_volume(b),places=7)

    def test_two_crossed_native_sharp_loops_remain_continuous_and_transverse(self):
        base,_,y,crossed=design()
        first,second=shared_crease_records(crossed)
        self.assertEqual((first['axis'],second['axis']),(0,1))
        self.assertNotIn(SHARED_PARALLEL_CREASES,crossed)
        chart=shared_box_chart(crossed)
        self.assertTrue(build_shared_form_box(crossed).is_valid)
        self.assertEqual(len(build_shared_form_box(crossed).faces()),6)
        self.assertIsNotNone(shared_crease_anchor(y,crossed,5,1,2,'v_loop'))
        for record in (first,second):
            axis,at=record['axis'],record['at']
            self.assertEqual(chart.knots[axis].count(at),3)
            self.assertEqual(len(native_shared_crease_edges(chart,axis,at)),4)
        for side in (4,5):
            old=BRepAdaptor_Surface(native_shared_box_face(shared_box_chart(base),side).wrapped)
            new=BRepAdaptor_Surface(native_shared_box_face(chart,side).wrapped)
            actual={r['axis']:r['at'] for r in (first,second)}
            uv=np.array([actual[axis] if sign==1 else 1.-actual[axis]
                         for axis,sign in zip(FACE_AXES[side],FACE_AXIS_SIGNS[side],strict=True)])
            pos=point(new,uv)
            np.testing.assert_allclose(pos,point(old,uv),atol=2.e-9)
            for d in (0,1):
                h=np.eye(2)[d]*1.e-6
                self.assertGreater(np.linalg.norm(point(new,uv+h)+point(new,uv-h)-2.*pos)/1.e-6,.1)

    def test_removing_either_axis_keeps_the_other_native_shape(self):
        base,x,y,crossed=design()
        a,b=shared_crease_records(crossed)
        saved=deepcopy(crossed)
        only_y=uncrease_shared_loop(crossed,axis=a['axis'],at=a['at'])
        only_x=uncrease_shared_loop(crossed,axis=b['axis'],at=b['at'])
        self.assert_same(only_x,x)
        self.assert_same(only_y,y)
        self.assert_same(uncrease_shared_loop(only_x),base)
        self.assertEqual(crossed,saved)
        wrong=deepcopy(crossed)
        wrong[SHARED_PARALLEL_CREASES]=wrong.pop(SHARED_CROSSED_CREASES)
        with self.assertRaisesRegex(ValueError,'parallel'):
            shared_box_chart(wrong)

    def test_crossed_pair_save_and_reopen_has_its_own_version(self):
        _,_,_,crossed=design()
        graph=FeatureGraph([Feature.create('Пересекающиеся складки','form_box',crossed)])
        with TemporaryDirectory() as folder:
            path,old=(Path(folder)/name for name in ('Две оси.fcad','Не v795.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),graph.to_data())
            self.assert_same(crossed,opened.features[0].parameters)
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],SHARED_CROSSED_CREASE_ARCHIVE)
                        manifest['version']=SHARED_CROSSED_CREASE_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'crossed shared crease Form archive'):
                load_snapshot(old)
