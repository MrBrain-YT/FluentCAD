"""One certified closed crease on a native shared Form Box volume."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_box import FACE_AXES, FACE_AXIS_SIGNS, FORM_BOX_AXIS_KNOTS
from UI.model.form_plane import MAX_SPANS
from UI.model.form_shared_box import (
    SHARED_CREASE_ARCHIVE, SHARED_CREASE_CAGE, SHARED_VOLUME_CAGE,
    build_shared_form_box, insert_shared_volume_knot, native_shared_box_face, shared_box_arguments,
    shared_box_chart, shared_box_edge_loop, shared_box_volume, transform_shared_box_cage,
)
from UI.model.shared_box_topology import (
    crease_shared_loop, extend_shared_box_face, shared_crease_anchor,
    uncrease_shared_loop, uncreased_loop_anchor,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def point(adaptor, uv):
    value=adaptor.Value(*uv)
    return np.array([value.X(),value.Y(),value.Z()])


class SharedFormCreaseTest(unittest.TestCase):
    def test_closed_crease_stays_continuous_but_creates_native_tangent_jump_on_four_faces(self):
        for source_side,mode,strength in ((5,'u_loop',.17),(4,'v_loop',-.13),(0,'v_loop',.12)):
            with self.subTest(source_side=source_side,mode=mode,strength=strength):
                params=shared_box_arguments(size=(28.,19.,23.),spans=(2,2,2))
                params=transform_shared_box_cage(params,5,1,1,'vertex',translation=(.08,.04,.12),
                                                 rotation_axis='z',degrees=0.,factor=1.)
                unchanged=deepcopy(params)
                original=shared_box_chart(params)
                result=crease_shared_loop(params,source_side,2,1,mode,strength)
                record=result[SHARED_CREASE_CAGE]
                chart=shared_box_chart(result)
                axis,at=record['axis'],record['at']
                self.assertEqual(chart.knots[axis].count(at),3)
                for other in set(range(3))-{axis}:
                    self.assertEqual(chart.knots[other],original.knots[other])
                anchor=shared_crease_anchor(params,result,source_side,2,1,mode)
                ring=shared_box_edge_loop(chart,source_side,*anchor,mode)
                self.assertTrue(all(key[2-axis]==ring[0][2-axis] for key in ring))
                solid=build_shared_form_box(result)
                self.assertTrue(solid.is_valid)
                self.assertEqual(len(solid.solids()),1)
                self.assertEqual(len(solid.faces()),6)
                self.assertGreater(abs(shared_box_volume(chart)-shared_box_volume(original)),.02)
                for side in range(6):
                    old=BRepAdaptor_Surface(native_shared_box_face(original,side).wrapped)
                    new=BRepAdaptor_Surface(native_shared_box_face(chart,side).wrapped)
                    if axis not in FACE_AXES[side]:
                        if side%2==0:
                            np.testing.assert_allclose(point(old,(.29,.36)),point(new,(.29,.36)),atol=1.e-9)
                        continue
                    dimension=FACE_AXES[side].index(axis)
                    sign=FACE_AXIS_SIGNS[side][dimension]
                    knot=at if sign==1 else 1.-at
                    uv=np.array([.37,.37]);uv[dimension]=knot
                    shift=np.eye(2)[dimension]*1.e-6
                    center=point(new,uv)
                    np.testing.assert_allclose(center,point(old,uv),atol=1.e-9)
                    preserved=uv-np.eye(2)[dimension]*min(at/2.,.09)*sign
                    np.testing.assert_allclose(point(new,preserved),point(old,preserved),atol=1.e-9)
                    self.assertGreater(np.linalg.norm((point(new,uv+shift)+point(new,uv-shift)-2.*center)/1.e-6),.2)
                self.assertEqual(params,unchanged)

    def test_archive_version_and_malformed_crease_records_are_rejected(self):
        source=shared_box_arguments(spans=(1,3,1))
        result=crease_shared_loop(source,5,2,1,'u_loop',.16)
        feature=Feature.create('Sharp native loop','form_box',result)
        graph=FeatureGraph([feature])
        with TemporaryDirectory() as work:
            path=Path(work,'creased-region.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),graph.to_data())
            self.assertEqual(opened.feature_step(feature.id).parameters[SHARED_CREASE_CAGE],result[SHARED_CREASE_CAGE])
            with ZipFile(path) as old:
                files={name:old.read(name) for name in old.namelist()}
            manifest=json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],SHARED_CREASE_ARCHIVE)
            files['manifest.json']=json.dumps({**manifest,'version':607})
            with ZipFile(path,'w') as new:
                for name,value in files.items():
                    new.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'Form archive'):
                load_snapshot(path,include_feature_graph=True)
        for key,value in (('axis',True),('at',.99),('strength',0.),('original_multiplicity',2)):
            with self.subTest(key=key):
                bad=deepcopy(result)
                bad[SHARED_CREASE_CAGE][key]=value
                with self.assertRaises(ValueError):
                    shared_box_chart(bad)
        missing=deepcopy(result)
        missing.pop(SHARED_CREASE_CAGE)
        with self.assertRaises(ValueError):
            shared_box_chart(missing)
        self.assertIn(FORM_BOX_AXIS_KNOTS,result)
        self.assertIn(SHARED_VOLUME_CAGE,result)

    def test_boundary_limit_and_extension_cannot_partially_commit(self):
        base=shared_box_arguments()
        saved=deepcopy(base)
        for amount in (False,0.,.36,float('nan')):
            with self.assertRaisesRegex(ValueError,'strength'):
                crease_shared_loop(base,5,2,1,'u_loop',amount)
        with self.assertRaisesRegex(ValueError,'interior'):
            crease_shared_loop(base,5,0,1,'u_loop',.2)
        with self.assertRaisesRegex(ValueError,'cubic crease'):
            crease_shared_loop(shared_box_arguments(spans=(1,MAX_SPANS,1)),5,2,1,'u_loop',.2)
        result=crease_shared_loop(base,5,2,1,'u_loop',-.12)
        anchor=shared_crease_anchor(base,result,5,2,1,'u_loop')
        with self.assertRaisesRegex(ValueError,'cubic crease'):
            crease_shared_loop(result,5,*anchor,'u_loop',.2)
        with self.assertRaisesRegex(ValueError,'not supported'):
            extend_shared_box_face(result,3,2.)
        self.assertEqual(base,saved)

class SharedFormUncreaseTest(unittest.TestCase):
    def assert_same_native_box(self, expected, actual):
        before,after = map(shared_box_chart,(expected,actual))
        self.assertEqual(before.knots,after.knots)
        self.assertEqual(before.spans,after.spans)
        np.testing.assert_allclose(before.points*before.size,after.points*after.size,atol=1.e-9,rtol=0.)
        self.assertAlmostEqual(shared_box_volume(before),shared_box_volume(after),places=7)
        for side in range(6):
            a=BRepAdaptor_Surface(native_shared_box_face(before,side).wrapped)
            b=BRepAdaptor_Surface(native_shared_box_face(after,side).wrapped)
            for uv in ((.1,.2),(.26,.41),(.49,.53),(.76,.67),(.91,.83)):
                np.testing.assert_allclose(point(a,uv),point(b,uv),atol=1.e-9,rtol=0.)
        self.assertTrue(build_shared_form_box(actual).is_valid)

    def test_inverse_recovers_warped_smooth_body_and_preserves_original_knot(self):
        for spans,row,mult,side,mode,amount in (((2,2,2),1,0,5,'u_loop',.17),
                                               ((2,2,2),2,1,5,'u_loop',-.18),
                                               ((2,2,2),2,1,1,'v_loop',.17)):
            with self.subTest(row=row,mult=mult,side=side,mode=mode,amount=amount):
                original=shared_box_arguments(size=(29.,18.,23.),spans=spans)
                original=transform_shared_box_cage(original,5,1,1,'vertex',translation=(.08,.04,.12),
                                                   rotation_axis='z',degrees=0.,factor=1.)
                sharp=crease_shared_loop(original,side,row,2,mode,amount)
                self.assertEqual(sharp[SHARED_CREASE_CAGE]['original_multiplicity'],mult)
                before=deepcopy(sharp)
                restored=uncrease_shared_loop(sharp)
                self.assertNotIn(SHARED_CREASE_CAGE,restored)
                self.assert_same_native_box(original,restored)
                self.assertEqual(sharp,before)
                self.assertNotIn(FORM_BOX_AXIS_KNOTS,restored)
                anchor=shared_crease_anchor(original,sharp,side,row,2,mode)
                rebased=uncreased_loop_anchor(sharp,restored,side,*anchor,mode)
                self.assertEqual(rebased,(row,2))
                self.assertIsNone(uncreased_loop_anchor(sharp,restored,side,100,2,mode))
                self.assertIsNone(uncreased_loop_anchor(sharp,restored,side,row,2,'vertex'))

    def test_reopened_crease_keeps_later_independent_exact_refinements(self):
        base=shared_box_arguments(size=(29.,18.,23.))
        sharp=crease_shared_loop(base,5,2,1,'u_loop',-.12)
        sharp=insert_shared_volume_knot(insert_shared_volume_knot(sharp,0,.37),1,.71)
        expected=insert_shared_volume_knot(insert_shared_volume_knot(base,0,.37),1,.71)
        graph=FeatureGraph([Feature.create('Native sharp profile','form_box',sharp)])
        with TemporaryDirectory() as work:
            folder=Path(work)
            file=folder/'Existing sharp loop.fcad'
            save_snapshot(file,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(file,include_feature_graph=True)[-1]
            feature=opened.features[0]
            recovered=uncrease_shared_loop(feature.parameters)
            self.assert_same_native_box(expected,recovered)
            self.assertEqual(recovered[FORM_BOX_AXIS_KNOTS],expected[FORM_BOX_AXIS_KNOTS])
            opened.edit(feature.id,parameters=recovered)
            clean=folder/'Smoothed again.fcad'
            save_snapshot(clean,opened.latest_solid,[],[],feature_graph=opened)
            with ZipFile(clean) as archive:
                manifest=json.loads(archive.read('manifest.json'))
                self.assertLess(manifest['version'],SHARED_CREASE_ARCHIVE)
            loaded=load_snapshot(clean,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),opened.to_data())
            self.assertEqual(loaded.body_names[feature.id],graph.body_names[feature.id])

    def test_unrepresentable_subsequent_c0_edit_is_refused_without_changing_cage(self):
        base=shared_box_arguments()
        sharp=crease_shared_loop(base,5,2,1,'u_loop',.12)
        anchor=shared_crease_anchor(base,sharp,5,2,1,'u_loop')
        sharp=transform_shared_box_cage(sharp,5,*anchor,'vertex',translation=(.02,.04,.09),
                                      rotation_axis='z',degrees=0.,factor=1.)
        before=deepcopy(sharp)
        with self.assertRaisesRegex(ValueError,'cannot keep the later cage edits'):
            uncrease_shared_loop(sharp)
        self.assertEqual(sharp,before)
        self.assertTrue(build_shared_form_box(sharp).is_valid)
        with self.assertRaisesRegex(ValueError,'no shared crease'):
            uncrease_shared_loop(base)
