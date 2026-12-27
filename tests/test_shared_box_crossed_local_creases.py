"""Two reciprocal compact carriers share a crossing without knot dependency."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.gp import gp_Pnt
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_shared_box import (
    SHARED_CROSSED_LOCAL_CREASES, SHARED_CROSSED_LOCAL_CREASE_ARCHIVE, SHARED_PAIRED_LOCAL_CREASES,
    build_shared_form_box, insert_shared_volume_knot, native_shared_box_face,
    shared_box_arguments, shared_box_chart, shared_local_crease_records,
)
from UI.model.shared_box_local_crease import (
    crease_shared_local_loop, crossed_local_carrier_candidates, native_shared_local_crease_edges,
    retune_shared_local_crease, uncrease_shared_local_loop,
)
from UI.model.shared_box_topology import crease_shared_loop
from UI.model.snapshot import load_snapshot, save_snapshot
from test_shared_box_crease import point
from test_shared_box_local_crease import face_uv


def design():
    base = shared_box_arguments(size=(30.,22.,26.),spans=(6,6,2))
    along_y = crease_shared_local_loop(base,5,4,4,'u_loop',0,4,.18)
    along_x = crease_shared_local_loop(base,5,4,4,'v_loop',1,4,-.14)
    crossed = crease_shared_local_loop(along_y,5,4,4,'v_loop',1,4,-.14)
    return base,along_x,along_y,crossed


class CrossedLocalCreaseTest(TestCase):
    def test_both_native_faces_share_a_crossing_and_unchanged_exterior(self):
        base,along_x,along_y,crossed=design()
        self.assertTrue(build_shared_form_box(crossed).is_valid)
        self.assertNotIn(SHARED_PAIRED_LOCAL_CREASES,crossed)
        records=shared_local_crease_records(crossed)
        self.assertEqual([r['hinge']['axis'] for r in records],[0,1])
        self.assertEqual([r['carrier_axis'] for r in records],[1,0])
        charts=tuple(map(shared_box_chart,(base,along_x,along_y,crossed)))
        paths=tuple(native_shared_local_crease_edges(charts[-1],record) for record in records)
        for side in (4,5):
            native=[BRepAdaptor_Surface(native_shared_box_face(chart,side).wrapped) for chart in charts]
            for x,y in ((.5,.5),(.58,.55),(.65,.73),(.74,.53),(.9,.9),(.1,.96)):
                uv=face_uv(side,x,y)
                flat,x_only,y_only,paired=[point(face,uv) for face in native]
                np.testing.assert_allclose(paired,x_only+y_only-flat,atol=2.e-9,rtol=0.)
                if x>.84 and y>.84 or x<.15:
                    np.testing.assert_allclose(paired,flat,atol=2.e-9,rtol=0.)
                elif y>.51:
                    self.assertGreater(np.linalg.norm(paired-flat),.002)
            crossing=BRepBuilderAPI_MakeVertex(gp_Pnt(*point(native[-1],face_uv(side,.5,.5)))).Vertex()
            for edges in paths:
                distances=[BRepExtrema_DistShapeShape(edge.wrapped,crossing) for edge in edges]
                self.assertTrue(all(distance.IsDone() for distance in distances))
                self.assertLess(min(distance.Value() for distance in distances),1.e-8)
                self.assertGreater(max(distance.Value() for distance in distances),20.)

    def test_removal_and_signed_retune_do_not_erase_other_field_or_refinement(self):
        _,along_x,along_y,pair=design()
        original=deepcopy(pair)
        refined=insert_shared_volume_knot(pair,2,.32)
        for selected,other in ((0,along_y),(1,along_x)):
            kept=shared_local_crease_records(other)
            expected=shared_box_chart(insert_shared_volume_knot(other,2,.32))
            revised=retune_shared_local_crease(refined,.095,axis=selected,at=.5)
            for candidate in (refined,revised):
                result=uncrease_shared_local_loop(candidate,axis=selected,at=.5)
                self.assertEqual(shared_local_crease_records(result),kept)
                actual=shared_box_chart(result)
                self.assertEqual(actual.knots,expected.knots)
                np.testing.assert_allclose(actual.points*actual.size,expected.points*expected.size,atol=1.e-8,rtol=0.)
        self.assertEqual(pair,original)

    def test_cross_choice_rejects_edge_contact_dependent_carrier_and_mixed_marker(self):
        _,_,first,crossed=design()
        record,=shared_local_crease_records(first)
        chart=shared_box_chart(first)
        self.assertEqual(crossed_local_carrier_candidates(chart,record,0,1./6.),())
        with self.assertRaisesRegex(ValueError,'overlapping independent'):
            crease_shared_local_loop(first,5,2,2,'v_loop',1,4,-.14)
        with self.assertRaisesRegex(ValueError,'at most two creases'):
            crease_shared_loop(crossed,5,3,3,'u_loop',.07)
        bad=deepcopy(crossed)
        bad[SHARED_CROSSED_LOCAL_CREASES][0]['carrier_knots'].insert(6,.5)
        with self.assertRaises(ValueError):
            shared_box_chart(bad)
        bad=deepcopy(crossed)
        bad[SHARED_PAIRED_LOCAL_CREASES]=bad[SHARED_CROSSED_LOCAL_CREASES]
        with self.assertRaisesRegex(ValueError,'own unextended'):
            shared_box_chart(bad)

    def test_crossing_round_trips_and_v798_cannot_read_its_feature_graph(self):
        _,_,_,crossed=design()
        graph=FeatureGraph([Feature.create('Пересекающиеся полосы','form_box',crossed)])
        with TemporaryDirectory() as folder:
            path,old=(Path(folder)/name for name in ('Пересечение.fcad','Старая версия.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(),graph.to_data())
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],SHARED_CROSSED_LOCAL_CREASE_ARCHIVE)
                        manifest['version']=SHARED_CROSSED_LOCAL_CREASE_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'crossed local crease Form archive'):
                load_snapshot(old)
