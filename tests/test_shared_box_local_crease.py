"""A sharp Form Box edit can end smoothly in an independently certified interior strip."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_box import FACE_AXES,FACE_AXIS_SIGNS
from UI.model.form_shared_box import (
    SHARED_LOCAL_CREASE,SHARED_LOCAL_CREASE_ARCHIVE,build_shared_form_box,insert_shared_volume_knot,
    native_shared_box_face,shared_box_arguments,shared_box_chart,shared_box_volume,transform_shared_box_cage,
)
from UI.model.shared_box_local_crease import (
    crease_shared_local_loop,shared_local_carrier_candidates,uncrease_shared_local_loop,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_shared_box_crease import point


def design():
    base=shared_box_arguments(size=(30.,22.,26.),spans=(7,2,2))
    base=transform_shared_box_cage(base,5,1,1,'vertex',translation=(.08,.04,.09),
                                   rotation_axis='z',degrees=0.,factor=1.)
    bounded=crease_shared_local_loop(base,5,2,1,'u_loop',0,4,.21)
    return base,bounded


def face_uv(side,x,y):
    coordinates={0:x,1:y}
    return tuple(coordinates[a] if sign==1 else 1.-coordinates[a]
                 for a,sign in zip(FACE_AXES[side],FACE_AXIS_SIGNS[side],strict=True))


class LocalSharedCreaseTest(TestCase):
    def assert_cage(self,a,b):
        a,b=map(shared_box_chart,(a,b))
        self.assertEqual(a.knots,b.knots)
        np.testing.assert_allclose(a.points*a.size,b.points*b.size,atol=1.e-8,rtol=0.)
        self.assertAlmostEqual(shared_box_volume(a),shared_box_volume(b),places=7)

    def test_outline_is_unchanged_outside_carrier_and_jump_exists_inside_only(self):
        base,bounded=design()
        before,after=map(shared_box_chart,(base,bounded))
        record=bounded[SHARED_LOCAL_CREASE]
        self.assertIn((0,4,(1./7.,5./7.)),shared_local_carrier_candidates(before,1))
        self.assertEqual(after.knots[1].count(.5),3)
        self.assertEqual(record['carrier_axis'],0)
        part=build_shared_form_box(bounded)
        self.assertTrue(part.is_valid)
        self.assertEqual(len(part.faces()),6)
        for side in (4,5):
            source=BRepAdaptor_Surface(native_shared_box_face(before,side).wrapped)
            target=BRepAdaptor_Surface(native_shared_box_face(after,side).wrapped)
            def sample(surface,x,y):
                return point(surface,face_uv(side,x,y))
            for x,y in ((.02,.74),(.9,.9),(.38,.33),(1./7.,.82),(5./7.,.82)):
                with self.subTest(side=side,x=x,y=y):
                    np.testing.assert_allclose(sample(source,x,y),sample(target,x,y),atol=2.e-9)
            self.assertGreater(np.linalg.norm(sample(source,.4,.82)-sample(target,.4,.82)),.09)
            for x,has_jump in ((.4,True),(.85,False)):
                jump=np.linalg.norm((sample(target,x,.500001)+sample(target,x,.499999)
                                     -2.*sample(target,x,.5))/1.e-6)
                if has_jump:
                    self.assertGreater(jump,.2)
                else:
                    self.assertLess(jump,1.e-3)

    def test_exact_removal_preserves_later_refinement_on_the_carrier_and_other_axis(self):
        base,bounded=design()
        expected=insert_shared_volume_knot(insert_shared_volume_knot(base,0,.61),2,.73)
        local=insert_shared_volume_knot(insert_shared_volume_knot(bounded,0,.61),2,.73)
        restored=uncrease_shared_local_loop(local)
        self.assertNotIn(SHARED_LOCAL_CREASE,restored)
        self.assert_cage(expected,restored)
        self.assert_cage(base,uncrease_shared_local_loop(bounded))

    def test_reopened_local_crease_is_archived_and_does_not_accept_outside_carrier(self):
        base,bounded=design()
        invalid=deepcopy(bounded)
        invalid[SHARED_LOCAL_CREASE]['basis']=0
        with self.assertRaisesRegex(ValueError,'interior cubic basis'):
            shared_box_chart(invalid)
        with self.assertRaisesRegex(ValueError,'two interior support boundaries'):
            crease_shared_local_loop(base,5,2,1,'u_loop',0,0,.21)
        graph=FeatureGraph([Feature.create('Локальная складка формы','form_box',bounded)])
        with TemporaryDirectory() as folder:
            path,old=(Path(folder)/name for name in ('Локальная складка.fcad','Не v796.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(),graph.to_data())
            self.assert_cage(base,uncrease_shared_local_loop(reopened.features[0].parameters))
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],SHARED_LOCAL_CREASE_ARCHIVE)
                        manifest['version']=SHARED_LOCAL_CREASE_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'bounded local crease Form archive'):
                load_snapshot(old)
