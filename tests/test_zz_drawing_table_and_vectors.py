"""Vector strokes and guarded model-unit table export from linked drawings."""

from dataclasses import replace
import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from xml.etree import ElementTree as ET

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_BezierCurve
from OCP.GeomConvert import GeomConvert
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.gp import gp_Pnt
from PySide6 import QtCore,QtWidgets
from PySide6.QtPdf import QPdfDocument

from UI.main.drawing_from_design import export_drawing_pdf
from UI.main.drawing_sheet_dialog import DrawingSheetDialog,sheet_svg
from UI.main.drawing_table_csv_dialog import DrawingTableReview,export_drawing_table_csv
from UI.model.drawing_flat_pattern import FLAT_DRAWING_KIND,flat_drawing_arguments,read_flat_drawing_source
from UI.model.drawing_polynomial_edges import polynomial_drawing_pieces,straight_polynomial_ends
from UI.model.drawing_svg import NS,drawing_svg
from UI.model.drawing_table_csv import circular_table_csv,circular_table_rows,write_circular_table_csv
from UI.model.feature_graph import Feature,FeatureGraph
import test_drawing_flat_pattern as flat_fixture
import test_sheet_bend_relief as fixture
import test_zz_drawing_annotations as drawings


def bezier(points):
    values=TColgp_Array1OfPnt(1,len(points))
    for i,point in enumerate(points,1):
        values.SetValue(i,gp_Pnt(*point))
    return Geom_BezierCurve(values)


class ExactPolynomialDrawingTest(unittest.TestCase):
    def test_trimmed_cubic_preserves_boundary_and_cubic_controls_in_svg(self):
        native=bezier(((0.,0.,0.),(1.,4.,0.),(7.,4.,0.),(9.,0.,0.)))
        edge=cad.Edge(BRepBuilderAPI_MakeEdge(native,.1,.8).Edge())
        original=tuple(native.Pole(i).Coord() for i in range(1,5))
        spans=polynomial_drawing_pieces(edge)
        self.assertEqual(len(spans),1)
        self.assertEqual(len(spans[0]),4)
        self.assertAlmostEqual(spans[0][0][0],native.Value(.1).X(),places=8)
        self.assertAlmostEqual(spans[-1][-1][1],native.Value(.8).Y(),places=8)
        self.assertEqual(tuple(native.Pole(i).Coord() for i in range(1,5)),original)
        g,b,_=drawings.model()
        v=replace(g.results[b.id],visible=(edge,),bounds=(0.,9.,0.,4.))
        xml=ET.fromstring(drawing_svg(v,()))
        value=xml.find(".//s:g[@id='base']/s:path",NS).get('d')
        self.assertIn(' C ',value)
        self.assertNotIn(' L ',value)
        self.assertEqual(tuple(native.Pole(i).Coord() for i in range(1,5)),original)

    def test_exact_linear_b_spline_is_eligible_for_endpoint_anchors(self):
        native=bezier(((1.,2.,0.),(7.,8.,0.)))
        curve=GeomConvert.CurveToBSplineCurve_s(native)
        edge=cad.Edge(BRepBuilderAPI_MakeEdge(curve).Edge())
        self.assertEqual(straight_polynomial_ends(edge),((1.,2.,0.),(7.,8.,0.)))
        g,b,_=drawings.model()
        v=replace(g.results[b.id],visible=(edge,),bounds=(0.,8.,0.,8.))
        witness=drawings.anchor(v,(1.,2.))
        self.assertEqual(witness.witness,('line',))
        data=drawing_svg(v,())
        self.assertIn(b' L ',data)

    def test_nonplanar_polynomial_or_degree_above_cubic_fails_closed(self):
        for points in (((0.,0.,0.),(1.,2.,.01),(4.,0.,0.)),
                       ((0.,0.,0.),(1.,2.,0.),(3.,4.,0.),(4.,2.,0.),(5.,0.,0.))):
            with self.subTest(points=points),self.assertRaisesRegex(ValueError,'polynomial'):
                polynomial_drawing_pieces(cad.Edge(BRepBuilderAPI_MakeEdge(bezier(points)).Edge()))


class TableCsvModelTest(unittest.TestCase):
    def test_cyrillic_labels_and_numeric_mm_ignore_paper_unit_and_precision(self):
        g,b,_=drawings.model(scale='1:2')
        v=g.results[b.id]
        spec=drawings.table_for(v,first=15,prefix='Р')
        spec['style']=drawings.style('in',1)
        built,step=drawings.stage(g,b,[spec])
        sg=built.results[step.id]
        self.assertEqual(sg.items[0].texts[1].caption,'X (in)')
        rows=circular_table_rows(sg)
        self.assertEqual(rows[0],(1,'Р15',10.,8.,4.))
        encoded=circular_table_csv(rows)
        self.assertTrue(encoded.startswith(b'\xef\xbb\xbf'))
        decoded=list(csv.reader(io.StringIO(encoded.decode('utf-8-sig'))))
        self.assertEqual(decoded[0],['table','id','x_mm','y_mm','diameter_mm'])
        self.assertEqual(decoded[1],['1','Р15','10','8','4'])
        self.assertEqual(decoded[-1],['1','Р17','35','12','5'])

    def test_two_tables_have_separate_counters_without_writing_notes(self):
        g,b,_=drawings.model()
        v=g.results[b.id]
        first=drawings.table_for(v,first=1,prefix='P',position=(-85.,-28.))
        first['anchors']=first['anchors'][:1]
        second=drawings.table_for(v,first=1,prefix='P',position=(50.,-28.))
        second.update(id='another')
        second['anchors']=second['anchors'][1:]
        built,step=drawings.stage(g,b,[first,drawings.note('=SUM(3+4)',-50.,65.),second])
        rows=circular_table_rows(built.results[step.id])
        self.assertEqual([x[:2] for x in rows],[(1,'P1'),(2,'P1'),(2,'P2')])
        self.assertNotIn(b'SUM',circular_table_csv(rows))

    def test_destination_race_preserves_user_bytes_and_cleans_temporary_file(self):
        with TemporaryDirectory() as work:
            target=Path(work)/'table.csv'
            target.write_bytes(b'original')
            def guard():
                target.write_bytes(b'edited elsewhere')
                raise ValueError('destination changed')
            with self.assertRaisesRegex(ValueError,'destination changed'):
                write_circular_table_csv(target,((1,'P1',2.,3.,5.),),guard)
            self.assertEqual(target.read_bytes(),b'edited elsewhere')
            self.assertEqual(list(Path(work).iterdir()),[target])


class DrawingTableAndFlatPdfViewportTest(unittest.TestCase):
    _hosted_owner=fixture.StraightBendReliefDockTests._hosted_owner
    _invoke=drawings.DrawingAnnotationViewportTest._invoke

    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_review_csv_cancel_stale_and_export_do_not_modify_the_document(self):
        owner=self._hosted_owner()
        graph,base,_=drawings.model()
        built,_=drawings.stage(graph,base,[drawings.table_for(graph.results[base.id])])
        owner.action_manager.install_parametric_graph(built,reset_history=True)
        owner.documents=Mock()
        original=owner.documents.current
        with TemporaryDirectory() as work:
            path=Path(work)/'circle table.csv'
            def review(panel,action):
                self.assertIsInstance(panel,DrawingTableReview)
                self.assertEqual(panel.table.rowCount(),3)
                self.assertEqual(panel.table.item(0,1).text(),'P10')
                if action=='switch':
                    owner.documents.current=Mock()
                if action=='cancel':
                    panel.reject()
                else:
                    panel.accept()
            for action in ('cancel','switch','accept'):
                owner.documents.current=original
                with (patch.object(QtWidgets.QFileDialog,'exec',return_value=QtWidgets.QDialog.Accepted),
                      patch.object(QtWidgets.QFileDialog,'selectedFiles',return_value=[str(path)])):
                    self.assertEqual(self._invoke(owner,lambda:export_drawing_table_csv(owner),
                                                   lambda p,a=action:review(p,a)),action=='accept')
                self.assertEqual(path.exists(),action=='accept')
            self.assertIn('P10,10,8,4',path.read_text(encoding='utf-8-sig'))
        self.assertIs(owner.action_manager.parametric_graph,built)
        self.assertFalse(owner.action_manager.graph_undo)

    def test_pinned_flat_sheet_exports_pdf_without_accessing_saved_source_again(self):
        owner=self._hosted_owner()
        graph,pattern=flat_fixture.source_design()
        with TemporaryDirectory() as work:
            src=Path(work)/'source.fcad'
            flat_fixture.save_design(src,graph)
            source=read_flat_drawing_source(src)
            step=Feature.create('Flat view',FLAT_DRAWING_KIND,flat_drawing_arguments(source,pattern.id,'1:2'))
            pinned=FeatureGraph([step])
            owner.action_manager.install_parametric_graph(pinned,allow_empty=True,reset_history=True)
            src.unlink()
            path=Path(work)/'flat.pdf'
            def review(panel):
                self.assertIsInstance(panel,DrawingSheetDialog)
                self.assertTrue(panel.paper.renderer().isValid())
                self.assertIn(b'flat-bend-centers',sheet_svg(pinned,step.id))
                panel.accept()
            with (patch.object(QtWidgets.QFileDialog,'exec',return_value=QtWidgets.QDialog.Accepted),
                  patch.object(QtWidgets.QFileDialog,'selectedFiles',return_value=[str(path)])):
                self.assertTrue(self._invoke(owner,lambda:export_drawing_pdf(owner),review))
            # Parse the written bytes without retaining a Windows file lock.
            device=QtCore.QBuffer()
            device.setData(QtCore.QByteArray(path.read_bytes()))
            self.assertTrue(device.open(QtCore.QIODevice.OpenModeFlag.ReadOnly))
            pdf=QPdfDocument()
            try:
                pdf.load(device)
                self.assertEqual(pdf.error(),QPdfDocument.Error.None_)
                self.assertEqual(pdf.status(),QPdfDocument.Status.Ready)
                self.assertEqual(pdf.pageCount(),1)
                self.assertAlmostEqual(pdf.pagePointSize(0).width()*25.4/72.,297.,delta=.32)
            finally:
                pdf.close()
                device.close()
        self.assertIs(owner.action_manager.parametric_graph,pinned)


if __name__ == '__main__':
    unittest.main()
