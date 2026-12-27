"""Two bounded shared crease strips retain independent authored fields and exact inverse."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_shared_box import (
    SHARED_LOCAL_CREASE,SHARED_PAIRED_LOCAL_CREASES,SHARED_PAIRED_LOCAL_CREASE_ARCHIVE,
    build_shared_form_box,insert_shared_volume_knot,native_shared_box_face,shared_box_chart,
    shared_face_chart,shared_local_crease_records,
)
from UI.model.shared_box_local_crease import (
    crease_shared_local_loop,native_shared_local_crease_edges,uncrease_shared_local_loop,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_shared_box_crease import point
from test_shared_box_local_crease import design as first_design,face_uv


def design():
    base,first=first_design()
    candidate=len(shared_face_chart(shared_box_chart(first),5).control_rows)-2
    later=crease_shared_local_loop(first,5,candidate,1,'u_loop',0,5,-.15)
    return base,first,later,candidate


class PairedLocalCreasesTest(TestCase):
    def assert_net(self,a,b):
        first,second=map(shared_box_chart,(a,b))
        self.assertEqual(first.knots,second.knots)
        np.testing.assert_allclose(first.points*first.size,second.points*second.size,atol=1.e-8,rtol=0.)

    def test_second_hinge_does_not_move_native_surface_before_its_station_or_outside_its_strip(self):
        base,first,later,_=design()
        records=shared_local_crease_records(later)
        a,b=records
        self.assertEqual(a['hinge']['axis'],b['hinge']['axis'])
        self.assertLess(a['hinge']['at'],b['hinge']['at'])
        self.assertNotEqual(a['basis'],b['basis'])
        self.assertNotIn(SHARED_LOCAL_CREASE,later)
        chart=shared_box_chart(later)
        self.assertTrue(build_shared_form_box(later).is_valid)
        for record in records:
            self.assertEqual(len(native_shared_local_crease_edges(chart,record)),2)
        for side in (4,5):
            before=BRepAdaptor_Surface(native_shared_box_face(shared_box_chart(first),side).wrapped)
            after=BRepAdaptor_Surface(native_shared_box_face(chart,side).wrapped)
            for x,y in ((.5,.7),(.1,.98),(.92,.97),(.6,b['hinge']['at'])):
                uv=face_uv(side,x,y)
                np.testing.assert_allclose(point(before,uv),point(after,uv),atol=2.e-9)
            t=face_uv(side,.6,.98)
            self.assertGreater(np.linalg.norm(point(before,t)-point(after,t)),.025)

    def test_independent_inverse_keeps_other_carrier_and_later_exact_refinement(self):
        base,first,later,_=design()
        a,b=shared_local_crease_records(later)
        only_second=crease_shared_local_loop(base,5,len(shared_face_chart(shared_box_chart(base),5).control_rows)-2,
                                             1,'u_loop',0,5,-.15)
        saved=deepcopy(later)
        self.assertEqual(shared_local_crease_records(only_second),(b,))
        restored=uncrease_shared_local_loop(later,axis=a['hinge']['axis'],at=a['hinge']['at'])
        self.assert_net(only_second,restored)
        refined=insert_shared_volume_knot(later,0,.61)
        expected=insert_shared_volume_knot(first,0,.61)
        restored=uncrease_shared_local_loop(refined,axis=b['hinge']['axis'],at=b['hinge']['at'])
        self.assert_net(expected,restored)
        self.assertEqual(later,saved)
        with self.assertRaisesRegex(ValueError,'Select one recorded local'):
            uncrease_shared_local_loop(later)

    def test_v798_snapshot_rejects_relabeling_as_one_strip_and_older_archive(self):
        _,_,later,_=design()
        malformed=deepcopy(later)
        malformed[SHARED_LOCAL_CREASE]=malformed[SHARED_PAIRED_LOCAL_CREASES][0]
        with self.assertRaisesRegex(ValueError,'own unextended'):
            shared_box_chart(malformed)
        graph=FeatureGraph([Feature.create('Две локальные складки','form_box',later)])
        with TemporaryDirectory() as folder:
            path,old=(Path(folder)/name for name in ('Пара полос.fcad','Не v797.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),graph.to_data())
            self.assert_net(later,opened.features[0].parameters)
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],SHARED_PAIRED_LOCAL_CREASE_ARCHIVE)
                        manifest['version']=SHARED_PAIRED_LOCAL_CREASE_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'paired local crease Form archive'):
                load_snapshot(old)
