"""Complementary section intervals preserve the selected endpoint identities."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import numpy as np
from PySide6 import QtWidgets

from UI.main.mesh_section_dialog import MeshSectionDialog
from UI.model.document_mesh import MeshBody,TriangleGeometry
from UI.model.document_mesh_section import mesh_section_features
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_section_fit import SectionFitRequest,fit_mesh_section_batch,fit_mesh_section_curve,section_interval
from UI.model.snapshot import load_snapshot,save_snapshot


def contour():
    angles=np.linspace(0.,2.*np.pi,25)
    points=4.*np.column_stack((np.cos(angles),np.sin(angles)))+(12.,-7.)
    points[-1]=points[0]
    return points


class MeshSectionAlternateIntervalTest(unittest.TestCase):
    def test_complement_accepts_the_same_start_and_end_including_a_wrapping_default_arc(self):
        path=contour()
        for first,last in ((0,6),(20,2)):
            with self.subTest(first=first,last=last):
                direct=section_interval(path,first,last)
                alternate=section_interval(path,first,last,alternate=True)
                np.testing.assert_array_equal(alternate[[0,-1]],path[[first,last]])
                np.testing.assert_array_equal(direct[[0,-1]],path[[first,last]])
                self.assertEqual(len(direct)+len(alternate)-2,len(path)-1)
                fit1=fit_mesh_section_curve(path,first,last,'arc',.06)
                fit2=fit_mesh_section_curve(path,first,last,'arc',.06,alternate=True)
                np.testing.assert_array_equal(fit1.points[:2],fit2.points[:2])
                self.assertGreater(np.linalg.norm(np.subtract(fit1.points[2],fit2.points[2])),7.99)
                self.assertLessEqual(max(fit1.deviation,fit2.deviation),.06)

    def test_two_arcs_cover_distinct_source_edges_and_share_exact_editable_endpoints_on_reopen(self):
        path=contour()
        one=SectionFitRequest(0,0,6,'arc',.06)
        other=SectionFitRequest(0,0,6,'arc',.06,alternate=True)
        proof=fit_mesh_section_batch((path,),(one,other))
        self.assertEqual(len(proof),2)
        with self.assertRaisesRegex(ValueError,'not contour edges'):
            fit_mesh_section_batch((path,),(one,other,other))
        datum,sketch=mesh_section_features('Complementary arcs','XY',2.,(path,),requests=(one,other))
        left,right=sketch.parameters['entities'][-2:]
        self.assertEqual((left['type'],right['type']),('arc','arc'))
        self.assertEqual(left['points'][:2],right['points'][:2])
        self.assertNotEqual(left['points'][2],right['points'][2])
        graph=FeatureGraph([datum,sketch])
        with TemporaryDirectory() as work:
            snapshot=Path(work)/'Complementary fitted arcs.fcad'
            save_snapshot(snapshot,None,[],[],feature_graph=graph)
            _,_,_,reopened=load_snapshot(snapshot,include_feature_graph=True)
            self.assertEqual(reopened.features[-1].parameters,sketch.parameters)
            self.assertIsNotNone(reopened.results[sketch.id])

    def test_other_side_refused_for_open_contours_and_full_circle(self):
        path=contour()
        with self.assertRaisesRegex(ValueError,'only on a closed'):
            section_interval(path[:-1],0,6,alternate=True)
        with self.assertRaisesRegex(ValueError,'does not have a second'):
            fit_mesh_section_curve(path,0,6,'circle',.06,alternate=True)
        with self.assertRaisesRegex(ValueError,'valid side'):
            fit_mesh_section_curve(path,0,6,'arc',.06,alternate=1)

    def test_dialog_previews_complement_without_moving_endpoints_and_stores_both_requests(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        raw=TriangleGeometry(np.array(((0.,0.,0.),(1.,0.,0.),(0.,1.,0.)),dtype='<f8').tobytes(),
                             np.array(((0,1,2),),dtype='<u4').tobytes())
        source=MeshBody(uuid4().hex,'Source',raw)
        path=contour()
        open_path=np.array(((0.,0.),(1.,0.),(2.,0.)))
        dialog=MeshSectionDialog(None,source,'mm',str,lambda _:(path,open_path))
        self.addCleanup(dialog.deleteLater)
        dialog.preview()
        dialog.fit_kind.setCurrentIndex(dialog.fit_kind.findData('arc'))
        dialog.last.setValue(7)
        dialog.tolerance.setValue(.06)
        self.assertFalse(dialog.alternate.isHidden())
        self.assertTrue(dialog.alternate.isEnabled())
        self.assertIsNotNone(dialog.fit,dialog.status.text())
        endpoints=dialog.fit.points[:2]
        original_mid=dialog.fit.points[2]
        dialog.queue_fit()
        dialog.alternate.click()
        self.assertEqual((dialog.first.value(),dialog.last.value()),(1,7))
        np.testing.assert_array_equal(dialog.fit.points[:2],endpoints)
        self.assertGreater(np.linalg.norm(np.subtract(dialog.fit.points[2],original_mid)),7.99)
        dialog.queue_fit()
        self.assertEqual([request.alternate for request in dialog.fit_requests],[False,True])
        self.assertIn('Other side',dialog.fit_table.item(1).text())
        dialog.contour.setCurrentIndex(1)
        self.assertTrue(dialog.alternate.isHidden())
        self.assertFalse(dialog.alternate.isChecked())
        app.processEvents()
