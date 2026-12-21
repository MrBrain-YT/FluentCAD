"""Exact sheet annotations, revision safety, native PDF and hosted review."""

from base64 import b64encode
from copy import deepcopy
from dataclasses import replace
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from PySide6.QtPdf import QPdfDocument

from UI.main.drawing_annotation_canvas import DrawingAnnotationCanvas
from UI.main.drawing_annotation_editor import DrawingAnnotationEditor, open_drawing_annotations
from UI.main.drawing_from_design import export_drawing_pdf, update_drawing_views
from UI.main.drawing_pdf_export import render_reviewed_pdf, write_reviewed_drawing_pdf
from UI.main.drawing_sheet_dialog import sheet_svg
from UI.main.drawing_svg_dialog import DrawingSvgDialog
from UI.model.body_visibility import describe_body
from UI.model.drawing_annotation_anchors import (
    drawing_anchors, paper_anchor, projection_frame, resolve_drawing_anchor,
)
from UI.model.drawing_annotation_geometry import dimension_caption
from UI.model.drawing_annotations import DRAWING_ANNOTATIONS_KIND, rebuild_drawing_annotations
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND
from UI.model.drawing_refresh import refreshed_drawing_results
from UI.model.drawing_svg import NS, drawing_svg
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot

import test_sheet_bend_relief as fixture


def bore_plate(radius=2.):
    base=cad.Solid.make_box(48.,30.,5.)
    bores=[cad.Solid.make_cylinder(value,5.,cad.Plane(origin=(x,y,0.)))
           for x,y,value in ((10.,8.,radius),(23.,21.,3.),(35.,12.,2.5))]
    return base.cut(*bores).solids()[0]


def source_parameters(body):
    return {'brep':encode_body(cad.Part([body])),
            'body_lineage':[{'name':'plate-fixture','reference':describe_body(body)}]}



def model(*,scale='1:1',child=False,radius=2.):
    frozen=Feature.create('Plate','frozen_body',source_parameters(bore_plate(radius)))
    stock=FeatureGraph([frozen])
    base=Feature.create('Top sheet',DRAWING_BASE_VIEW_KIND,
                        {'body_id':stock.body_names[frozen.id][0],'orientation':'top','scale':scale},frozen.id)
    root=stock.inserting(1,[base])
    if not child:
        return root,base,frozen
    projected=Feature.create('Right projection',DRAWING_PROJECTED_VIEW_KIND,{'placement':'right','gap':25.},base.id)
    return root.inserting(2,[projected]),base,projected


def anchor(view,xy,kind='vertex'):
    return next(point for point in drawing_anchors(view) if point.kind==kind and math.dist(point.xy,xy)<1.e-6)


def style(unit='mm',precision=2,tolerance=None):
    return {'unit':unit,'precision':precision,'tolerance':tolerance or {'kind':'none'}}


def row(view,kind,picks,*,identity='mark',source=None,units=None,**extra):
    return {'id':identity,'mode':kind,'view_id':source,'frame':projection_frame(view),
            'anchors':[p.reference for p in picks],'style':units or style(),**extra}


def note(caption,x=-30.,y=-68.,*,identity='note'):
    return {'id':identity,'mode':'note','caption':caption,'paper':[x,y]}


def title(name='Плита',*,identity='frame',lang='ru'):
    return {'id':identity,'mode':'title','fields':{'title':name,'number':'FC-032','revision':'B',
                                                'author':'FluentCAD','language':lang}}


def stage(graph,base,records):
    feature=Feature.create('Annotations',DRAWING_ANNOTATIONS_KIND,{'annotations':records},base.id)
    return graph.inserting(len(graph.features),[feature]),feature


def rectangular(view):
    return tuple(anchor(view,p) for p in ((0.,0.),(48.,0.),(0.,30.),(48.,30.)))


def circles(view):
    return tuple(point for point in drawing_anchors(view) if point.kind=='circle')


def table_for(view,*,position=(-80.,-36.),first=10,prefix='P'):
    return row(view,'table',circles(view),identity='tab',origin=rectangular(view)[0].reference,
               paper=list(position),first=first,prefix=prefix)


def body_bytes(body):
    target=io.BytesIO()
    cad.export_brep(body,target)
    return target.getvalue()


class DrawingAnchorTest(unittest.TestCase):
    def test_vertices_circles_on_model_plane_and_paper_scale_are_independent(self):
        for scale,factor in [('1:2',.5),('1:1',1.),('2:1',2.)]:
            with self.subTest(scale=scale):
                graph,base,_=model(scale=scale)
                view=graph.results[base.id]
                self.assertEqual(len(rectangular(view)),4)
                c=circles(view)
                self.assertEqual([tuple(round(v,5) for v in x.xy) for x in c],[(10.,8.),(23.,21.),(35.,12.)])
                self.assertEqual([round(x.radius,5) for x in c],[2.,3.,2.5])
                self.assertAlmostEqual(paper_anchor(view,rectangular(view)[0].xy)[0],-24.*factor,places=6)
                self.assertAlmostEqual(paper_anchor(view,rectangular(view)[0].xy)[1],-15.*factor,places=6)
                for point in (*rectangular(view),*c):
                    self.assertEqual(resolve_drawing_anchor(drawing_anchors(view),point.reference),point)

    def test_hidden_and_concentric_curves_are_not_resolved_by_guessing(self):
        graph,base,_=model()
        view=graph.results[base.id]
        point=circles(view)[0]
        concentric=cad.Edge.make_circle(3.2,cad.Plane(origin=(*point.xy,0.)))
        hidden_only=replace(view,hidden=(concentric,))
        self.assertEqual(circles(hidden_only),circles(view))
        ambiguous=replace(view,visible=(*view.visible,concentric))
        self.assertEqual(len(circles(ambiguous)),2)
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            resolve_drawing_anchor(drawing_anchors(ambiguous),point.reference)

    def test_duplicate_visible_rim_and_kernel_edge_reordering_are_stable(self):
        g,b,_=model()
        v=g.results[b.id]
        a=circles(v)[0]
        twin=cad.Edge.make_circle(a.radius,cad.Plane(origin=(*a.xy,0.)))
        reordered=replace(v,visible=(twin,*reversed(v.visible)))
        result=resolve_drawing_anchor(drawing_anchors(reordered),a.reference)
        self.assertAlmostEqual(result.radius,a.radius)
        self.assertEqual(result.reference,a.reference)

    def test_invalid_or_off_plane_witness_refuses_to_make_screen_dimensions(self):
        g,b,_=model()
        v=g.results[b.id]
        bad=replace(v,visible=(cad.Edge.make_line((0.,0.,1.),(5.,0.,1.)),))
        with self.assertRaisesRegex(ValueError,'projection plane'):
            drawing_anchors(bad)
        for ref in ({}, {'kind':'vertex','xy':[float('nan'),0.],'incident':['line']},
                    {'kind':'vertex','xy':[0.,0.],'incident':['line','line','ellipse','circle']}):
            with self.subTest(ref=ref),self.assertRaises(ValueError):
                resolve_drawing_anchor(drawing_anchors(v),ref)


class AnnotationGeometryTest(unittest.TestCase):
    def test_horizontal_and_aligned_annotations_measure_space_not_paper_units(self):
        for scale in ('1:2','1:1','2:1'):
            g,b,_=model(scale=scale)
            v=g.results[b.id]
            left,right,_,diagonal=rectangular(v)
            single=row(v,'horizontal',[left,right],side='bottom',offset=8.)
            linear=rebuild_drawing_annotations(v,{'annotations':[single]},{}).items[0]
            align=row(v,'aligned',[left,diagonal],side='far',offset=8.)
            slope=rebuild_drawing_annotations(v,{'annotations':[align]},{}).items[0]
            self.assertAlmostEqual(linear.values_mm[0],48.,places=7)
            self.assertAlmostEqual(slope.values_mm[0],math.hypot(48.,30.),places=7)
            self.assertEqual(linear.texts[0].caption,'48.00 mm')
            self.assertEqual(slope.texts[0].caption,'56.60 mm')
            svg=ET.fromstring(drawing_svg(v,(),annotations=rebuild_drawing_annotations(v,{'annotations':[single]},{})))
            group=svg.find(".//s:g[@id='annotation-mark']",NS)
            self.assertEqual(group.attrib['data-model-mm'],'48')

    def test_exact_angular_arc_from_common_visible_vertex_includes_reflex_choice(self):
        g,b,_=model()
        v=g.results[b.id]
        p,q,r,diagonal=rectangular(v)
        for reflex,expected,large in [(False,90.,'0'),(True,270.,'1')]:
            spec=row(v,'angle',[p,q,r],offset=8.,reflex=reflex)
            draw=rebuild_drawing_annotations(v,{'annotations':[spec]}, {})
            self.assertEqual(draw.items[0].values_mm,(expected,))
            xml=ET.fromstring(drawing_svg(v,(),annotations=draw))
            layer=xml.find(".//s:g[@id='annotation-mark']",NS)
            self.assertEqual(layer.attrib['data-model-deg'],str(int(expected)))
            native=next(path.attrib['d'] for path in layer.findall('s:path',NS) if ' A ' in path.attrib['d'])
            self.assertIn(f' A 8 8 0 {large} ',native)
        bad=row(v,'angle',[p,q,diagonal],offset=8.,reflex=False)
        with self.assertRaisesRegex(ValueError,'two visible straight'):
            rebuild_drawing_annotations(v,{'annotations':[bad]}, {})


    def test_circular_diameter_and_inch_tolerance_convert_both_values(self):
        g,b,_=model()
        v=g.results[b.id]
        spec=row(v,'diameter',[circles(v)[1]],angle=34.,offset=11.,
                 units=style('in',3,{'kind':'symmetric','amount':.0254}))
        annot=rebuild_drawing_annotations(v,{'annotations':[spec]},{}).items[0]
        self.assertAlmostEqual(annot.values_mm[0],6.)
        self.assertEqual(annot.texts[0].caption,'⌀0.236 ±0.001 in')
        self.assertEqual(dimension_caption(25.4,style('in',3,{'kind':'deviation','plus':.254,'minus':.127})),
                         '1.000 +0.010/−0.005 in')
        with self.assertRaisesRegex(ValueError,'precision'):
            rebuild_drawing_annotations(v,{'annotations':[row(v,'radius',[circles(v)[0]],angle=0.,offset=5.,
                                                               units=style('in',2,{'kind':'symmetric','amount':.01}))]},{})

    def test_chain_baseline_and_ordinate_use_stable_datum_and_signed_coordinates(self):
        g,b,_=model()
        v=g.results[b.id]
        p,q,r=circles(v)
        cases=(('chain',(13.,12.)),('baseline',(12.,13.)),('ordinate',(-13.,0.,12.)))
        for kind,numbers in cases:
            with self.subTest(kind=kind):
                spec=row(v,kind,[q,r,p],side='bottom',offset=8.,pitch=7.)
                sheet=rebuild_drawing_annotations(v,{'annotations':[spec]}, {})
                self.assertEqual(tuple(round(x,6) for x in sheet.items[0].values_mm),numbers)
                self.assertTrue(drawing_svg(v,(),annotations=sheet))
        spec=row(v,'baseline',[rectangular(v)[0],rectangular(v)[2]],side='bottom',offset=8.,pitch=7.)
        with self.assertRaisesRegex(ValueError,'different coordinates'):
            rebuild_drawing_annotations(v,{'annotations':[spec]},{})

    def test_circle_table_uses_explicit_origin_numbering_and_does_not_claim_hole_depth(self):
        g,b,_=model()
        v=g.results[b.id]
        args=table_for(v,first=15,prefix='Р')
        draw=rebuild_drawing_annotations(v,{'annotations':[args]}, {})
        tab=draw.items[0]
        self.assertEqual(tab.values_mm,(10.,8.,4.,23.,21.,6.,35.,12.,5.))
        self.assertEqual([tag.caption for tag in tab.ticks],['Р15','Р16','Р17'])
        self.assertEqual([x.caption for x in tab.texts[:4]],['ID','X (mm)','Y (mm)','⌀ (mm)'])
        tree=ET.fromstring(drawing_svg(v,(),annotations=draw))
        items=tree.findall(".//s:g[@id='annotation-tab']/s:text",NS)
        self.assertIn('Р17',[value.text for value in items])
        self.assertNotIn('depth',str([value.text for value in items]).lower())

    def test_text_notes_and_bilingual_title_are_rendered_as_text_not_markup(self):
        g,b,_=model()
        v=g.results[b.id]
        for lang,wanted in [('ru','Название'),('en','Title')]:
            spec={'annotations':[note('Лист A < B & C'),title('Plate <5>',lang=lang)]}
            annotations=rebuild_drawing_annotations(v,spec,{})
            xml=drawing_svg(v,(),annotations=annotations)
            self.assertIn(b'&lt;',xml)
            doc=ET.fromstring(xml)
            txt=doc.find(".//s:g[@id='annotation-note']/s:text",NS)
            self.assertEqual(txt.text,'Лист A < B & C')
            title_fields=[label.text for label in doc.findall(".//s:g[@id='annotation-frame']/s:text",NS)]
            self.assertTrue({wanted,'Plate <5>','FC-032','B','1:1','FluentCAD','1 / 1'}<=set(title_fields))
            self.assertFalse(doc.findall('.//s:script',NS))

    def test_outer_margin_label_overlap_and_note_and_table_coverage_are_enforced(self):
        g,b,_=model()
        v=g.results[b.id]
        configs=(
            ([note('Too far',135.,0.)],'paper area'),
            ([note('In view',0.,0.)],'outside every'),
            ([table_for(v,position=(-8.,4.))],'outside every'),
            ([note('Alpha',-60.,-60.),note('Beta',-60.,-60.,identity='second')],'labels overlap'),
            ([table_for(v,position=(53.,-62.)),title()],'overlaps another annotation'),
        )
        for records,why in configs:
            with self.subTest(why=why),self.assertRaisesRegex(ValueError,why):
                annotations=rebuild_drawing_annotations(v,{'annotations':records},{})
                drawing_svg(v,(),annotations=annotations)

    def test_record_validation_refuses_unsafe_defaults_and_duplicate_title(self):
        g,b,_=model()
        v=g.results[b.id]
        args=table_for(v)
        bad=([],[note('control\u2028next')],[title(''),title('Second',identity='other')],[title(),title('Alternate',identity='other')],
             [note('a'),note('b')],[{**args,'prefix':'x0'}],[{**args,'first':0}],
             [{**args,'style':style('cm')}],[{**args,'anchors':[rectangular(v)[0].reference]}])
        for rows in bad:
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                rebuild_drawing_annotations(v,{'annotations':rows},{})


class DrawingAnnotationHistoryTest(unittest.TestCase):
    def test_follow_native_radius_at_same_visible_centre_without_touching_solid(self):
        base_graph,b,source=model()
        v=base_graph.results[b.id]
        diameter=row(v,'diameter',[circles(v)[0]],angle=28.,offset=8.)
        graph,ann=stage(base_graph,b,[diameter])
        original=body_bytes(graph.latest_solid)
        self.assertEqual(graph.results[ann.id].items[0].values_mm,(4.,))
        bigger=replace(source,parameters=source_parameters(bore_plate(2.4)))
        another=graph.replacing(bigger)
        self.assertAlmostEqual(another.results[ann.id].items[0].values_mm[0],4.8,places=7)
        self.assertEqual(body_bytes(graph.latest_solid),original)

    def test_missing_source_and_reorientation_fail_closed(self):
        graph,b,source=model()
        v=graph.results[b.id]
        graph,ann=stage(graph,b,[row(v,'radius',[circles(v)[0]],angle=0.,offset=8.)])
        with self.assertRaisesRegex(RebuildError,'direction changed'):
            graph.replacing(replace(b,parameters={**b.parameters,'orientation':'bottom'}))
        block=cad.Solid.make_box(48.,30.,5.)
        with self.assertRaisesRegex(RebuildError,'anchor moved'):
            graph.replacing(replace(source,parameters=source_parameters(block)))
        self.assertIn(ann.id,graph.results)

    def test_child_layer_dependency_suppression_and_export_subset(self):
        graph,base,projected=model(child=True)
        child=graph.results[projected.id]
        view=child.child
        unique=tuple(drawing_anchors(view))
        by_x=sorted(unique,key=lambda p:p.xy[0])
        mark=row(view,'horizontal',[by_x[0],by_x[-1]],source=projected.id,side='top',offset=9.)
        built,ann=stage(graph,base,[mark])
        self.assertEqual(feature_dependencies(ann),{base.id,projected.id})
        self.assertEqual([step.id for step in built.deletion_order(projected.id)],[projected.id,ann.id])
        current=built.results[ann.id]
        self.assertIs(current.items[0].view,built.results[projected.id].child)
        self.assertIn(b'data-mode="horizontal"',sheet_svg(built,base.id))
        with self.assertRaisesRegex(ValueError,'Include every annotated'):
            drawing_svg(built.results[base.id],(),annotations=current)
        hidden=built.with_suppression((projected.id,),True)
        self.assertIn(ann.id,hidden.blocked)
        with self.assertRaisesRegex(ValueError,'Repair the blocked'):
            sheet_svg(hidden,base.id)
        self.assertIn(ann.id,built.results)
        refreshed=refreshed_drawing_results(built)
        self.assertIs(refreshed[ann.id].items[0].view,refreshed[projected.id].child)
        self.assertIs(refreshed[ann.id].parent,refreshed[base.id])

    def test_annotations_do_not_allow_a_child_from_a_second_base_sheet(self):
        graph,base,seed=model()
        other=Feature.create('Other sheet',DRAWING_BASE_VIEW_KIND,{**base.parameters,'orientation':'bottom'},seed.id)
        child=Feature.create('Separate projection',DRAWING_PROJECTED_VIEW_KIND,{'placement':'right','gap':25.},other.id)
        graph=graph.inserting(len(graph.features),(other,child))
        view=graph.results[child.id].child
        ends=sorted(drawing_anchors(view),key=lambda p:p.xy[0])
        args=row(view,'horizontal',[ends[0],ends[-1]],source=child.id,offset=8.,side='top')
        with self.assertRaisesRegex(RebuildError,'dependent view of this same'):
            stage(graph,base,[args])

    def test_format_258_supports_active_and_redo_archives(self):
        g,b,_=model()
        built,f=stage(g,b,[table_for(g.results[b.id]),title(),note('Review',-100.,62.)])
        for redo in (False,True):
            with self.subTest(redo=redo),TemporaryDirectory() as work:
                path=Path(work)/'sheet.fcad'
                active=g if redo else built
                extras={'graph_history':{'undo':[],'redo':[built.to_data()]}} if redo else {}
                save_snapshot(path,active.latest_solid,[],[],feature_graph=active,**extras)
                with ZipFile(path) as a:
                    files={name:a.read(name) for name in a.namelist()}
                manifest=json.loads(files['manifest.json'])
                self.assertEqual(manifest['version'],258)
                if redo:
                    *_, history=load_snapshot(path,include_feature_graph=True,include_graph_history=True)
                    reopened=FeatureGraph.from_data(history['redo'][0])
                else:
                    reopened=load_snapshot(path,include_feature_graph=True)[-1]
                self.assertEqual(reopened.feature_step(f.id).parameters,f.parameters)
                self.assertEqual(sheet_svg(reopened,b.id),sheet_svg(built,b.id))
                manifest['version']=144
                files['manifest.json']=json.dumps(manifest)
                with ZipFile(path,'w') as archive:
                    for key,data in files.items():
                        archive.writestr(key,data)
                with self.assertRaisesRegex(ValueError,'native drawing archive'):
                    load_snapshot(path,include_feature_graph=True,include_graph_history=True)


class DrawingVectorPdfTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def source(self):
        g,b,_=model()
        graph,_=stage(g,b,[table_for(g.results[b.id]),title(),note('Проверка 48 мм',-75.,51.)])
        return sheet_svg(graph,b.id)

    def test_pdf_bootstraps_fonts_before_parsing_svg(self):
        svg=self.source()
        with TemporaryDirectory() as work, \
                patch('UI.main.drawing_pdf_export.bootstrap_windows_ui_font') as bootstrap, \
                patch('UI.main.drawing_pdf_export.QSvgRenderer') as renderer:
            def parse(_data):
                bootstrap.assert_called_once_with()
                return Mock(isValid=lambda:False)
            renderer.side_effect=parse
            with self.assertRaisesRegex(ValueError,'cannot be rendered'):
                render_reviewed_pdf(Path(work)/'sheet.pdf',svg)

    def test_pdf_reopens_one_landscape_a4_vector_page_with_expected_text(self):
        with TemporaryDirectory() as work:
            path=Path(work)/'sheet.pdf'
            write_reviewed_drawing_pdf(path,self.source(),lambda:None)
            data=path.read_bytes()
            self.assertTrue(data.startswith(b'%PDF-'))
            self.assertNotIn(b'/Subtype /Image',data)
            # Qt PDF may defer closing its private QFile on Windows. The
            # export is already on disk; let the parser read its exact bytes.
            device=QtCore.QBuffer()
            device.setData(QtCore.QByteArray(data))
            self.assertTrue(device.open(QtCore.QIODevice.OpenModeFlag.ReadOnly))
            reader=QPdfDocument()
            try:
                reader.load(device)
                self.assertEqual(reader.error(),QPdfDocument.Error.None_)
                self.assertEqual(reader.status(),QPdfDocument.Status.Ready)
                self.assertEqual(reader.pageCount(),1)
                size=reader.pagePointSize(0)
                self.assertAlmostEqual(size.width()/72.*25.4,297.,delta=.32)
                self.assertAlmostEqual(size.height()/72.*25.4,210.,delta=.32)
                with self.subTest(check='searchable text'):
                    text=reader.getAllText(0).text()
                    expected=('Проверка','FC-032','P10')
                    if any(label not in text for label in expected):
                        # This is a fixed synthetic sheet, never a user's PDF.
                        # Preserve bounded bytes so a second reader can check
                        # a failing runner's output without rerunning export.
                        if len(data)<=48*1024:
                            encoded=b64encode(data).decode('ascii')
                            for offset in range(0,len(encoded),3072):
                                print(f'FluentCAD synthetic PDF base64[{offset}]: {encoded[offset:offset+3072]}',flush=True)
                        print(f'PDF bytes={len(data)}, platform={self.app.platformName()}, '
                              f'Qt font families={len(QtGui.QFontDatabase.families())}',flush=True)
                    for label in expected:
                        self.assertIn(label,text)
                with self.subTest(check='visible vector geometry'):
                    image=reader.render(0,QtCore.QSize(594,420))
                    self.assertFalse(image.isNull())
                    painted=sum(1 for y in range(175,235) for x in range(245,350)
                                if image.pixelColor(x,y).alpha()>0 and image.pixelColor(x,y).value()<120)
                    self.assertGreater(painted,150)
            finally:
                reader.close()
                device.close()

    def test_pdf_atomically_rejects_replaced_target_or_non_a4_input(self):
        with TemporaryDirectory() as work:
            path=Path(work)/'sheet.pdf'
            path.write_bytes(b'old PDF placeholder')
            def replaced():
                raise ValueError('destination changed during review')
            with self.assertRaisesRegex(ValueError,'destination changed'):
                write_reviewed_drawing_pdf(path,self.source(),replaced)
            self.assertEqual(path.read_bytes(),b'old PDF placeholder')
            self.assertEqual(list(Path(work).iterdir()),[path])
            with self.assertRaisesRegex(ValueError,'landscape A4'):
                render_reviewed_pdf(Path(work)/'bad.pdf',b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 99 99"/>')
            self.assertEqual(list(Path(work).iterdir()),[path])


class DrawingAnnotationViewportTest(unittest.TestCase):
    _hosted_owner=fixture.StraightBendReliefDockTests._hosted_owner

    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _invoke(self,owner,action,callback):
        failures=[]
        def run():
            panel=owner.panel_inputs.active_dialog
            try:
                callback(panel)
            except BaseException as exc:
                failures.append(exc)
                if panel is not None:
                    panel.reject()
        QtCore.QTimer.singleShot(0,run)
        result=action()
        if failures:
            raise failures[0]
        return result

    def _editor(self):
        owner=self._hosted_owner()
        graph,base,_=model()
        owner.action_manager.install_parametric_graph(graph,reset_history=True)
        return owner,graph,base

    def _add_horizontal(self,panel,anchors):
        self.assertIsInstance(panel,DrawingAnnotationEditor)
        self.assertFalse(panel.isWindow())
        self.assertTrue(panel.property('anchorUnderCube'))
        self.assertFalse(panel.ok.isEnabled())
        a,b=anchors
        for selected in (a,b):
            idx=panel.anchor_rows.index(selected)
            panel.anchor.setCurrentIndex(panel.anchor.findData(idx))
            panel.add.click()
        self.assertTrue(panel.stage_row(),panel.message.text())
        self.assertTrue(panel.ok.isEnabled())

    def test_nested_preview_commit_and_single_undo_cancel_and_reopen(self):
        owner,g,b=self._editor()
        m=owner.action_manager
        a,other,*_=rectangular(g.results[b.id])
        def fill(panel,apply):
            self._add_horizontal(panel,(a,other))
            self.assertIs(m.parametric_graph,g)
            if apply:
                panel.mode.setCurrentIndex(panel.mode.findData('note'))
                panel.rows_box.setCurrentIndex(0)
                self.assertNotEqual(panel.rows_box.currentIndex(),0)  # dirty row not discarded
                panel.reset_row.click()
                self.assertTrue(panel.ok.isEnabled())
                panel.accept()
            else:
                panel.reject()
        self.assertFalse(self._invoke(owner,lambda:open_drawing_annotations(owner),lambda p:fill(p,False)))
        self.assertFalse(m.graph_undo)
        self.assertTrue(self._invoke(owner,lambda:open_drawing_annotations(owner),lambda p:fill(p,True)))
        built=m.parametric_graph
        f=built.features[-1]
        self.assertEqual(f.kind,DRAWING_ANNOTATIONS_KIND)
        self.assertEqual(len(m.graph_undo),1)
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(),g.to_data())
        self.assertTrue(m.redo_solid())
        def clear(panel):
            self.assertEqual(panel.identity,f.parameters['annotations'][0]['id'])
            self.assertTrue(panel.remove_row())
            self.assertTrue(panel.ok.isEnabled())
            panel.accept()
        self.assertTrue(self._invoke(owner,lambda:open_drawing_annotations(owner,edit_id=f.id),clear))
        self.assertNotIn(f.id,m.parametric_graph.results)

    def test_editor_repairs_old_annotation_position_when_a_new_view_was_added_later(self):
        owner,g,b=self._editor()
        m=owner.action_manager
        with_note,ann=stage(g,b,[note('Review',-75.,53.)])
        new=Feature.create('New projection',DRAWING_PROJECTED_VIEW_KIND,{'placement':'right','gap':25.},b.id)
        built=with_note.inserting(len(with_note.features),[new])
        m.install_parametric_graph(built,reset_history=True)
        def edit(panel):
            panel.rows_box.setCurrentIndex(0)
            panel.view.setCurrentIndex(panel.view.findData(new.id))
            by_x=sorted(panel.anchor_rows,key=lambda p:p.xy[0])
            panel.pick_anchor(by_x[0]);panel.pick_anchor(by_x[-1])
            panel.side.setCurrentIndex(panel.side.findData('top'))
            self.assertTrue(panel.stage_row(),panel.message.text())
            panel.accept()
        self.assertTrue(self._invoke(owner,lambda:open_drawing_annotations(owner,edit_id=ann.id),edit))
        self.assertEqual([step.id for step in m.parametric_graph.features][-2:],[new.id,ann.id])
        self.assertEqual(len(m.parametric_graph.results[ann.id].items),2)
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.parametric_graph.to_data(),built.to_data())

    def test_review_pins_the_document_and_never_commits_after_tab_switch(self):
        owner,g,b=self._editor()
        m=owner.action_manager
        owner.documents=Mock()
        original=owner.documents.current
        starts=rectangular(g.results[b.id])[:2]
        def review(panel):
            self._add_horizontal(panel,starts)
            owner.documents.current=Mock()
            panel.accept()
            self.assertNotEqual(panel.result(),QtWidgets.QDialog.Accepted)
            self.assertIn('drawing changed',panel.message.text())
            panel.reject()
        self.assertFalse(self._invoke(owner,lambda:open_drawing_annotations(owner),review))
        owner.documents.current=original
        self.assertIs(m.parametric_graph,g)
        self.assertFalse(m.graph_undo)

    def test_export_pdf_review_includes_annotations_without_changing_the_graph(self):
        owner,g,b=self._editor()
        graph,_=stage(g,b,[table_for(g.results[b.id]),title()])
        owner.action_manager.install_parametric_graph(graph,reset_history=True)
        with TemporaryDirectory() as work:
            target=Path(work)/'approved.pdf'
            def review(panel):
                self.assertIsInstance(panel,DrawingSvgDialog)
                self.assertEqual(panel.objectName(),'drawingPdfDialog')
                panel.preview_button.click()
                self.assertTrue(panel.ok.isEnabled(),panel.message.text())
                data,_=panel.reviewed
                self.assertIn(b'annotation-tab',data)
                panel.accept()
            with (patch.object(QtWidgets.QFileDialog,'exec',return_value=QtWidgets.QDialog.Accepted),
                  patch.object(QtWidgets.QFileDialog,'selectedFiles',return_value=[str(target)])):
                self.assertTrue(self._invoke(owner,lambda:export_drawing_pdf(owner),review))
            self.assertTrue(target.read_bytes().startswith(b'%PDF'))
        self.assertIs(owner.action_manager.parametric_graph,graph)
        self.assertFalse(owner.action_manager.graph_undo)

    def test_screen_picker_rejects_tied_anchors_and_numeric_paper_mapping_inverts(self):
        g,b,_=model()
        v=g.results[b.id]
        widget=DrawingAnnotationCanvas()
        self.addCleanup(widget.deleteLater)
        widget.resize(600,420)
        vertex=rectangular(v)[0]
        circle=circles(v)[0]
        paper=paper_anchor(v,vertex.xy)
        widget.set_picks(v,(0.,0.),[vertex,circle])
        screen=widget.screen_at(paper)
        self.assertAlmostEqual(widget.paper_from(screen)[0],paper[0],places=8)
        self.assertAlmostEqual(widget.paper_from(screen)[1],paper[1],places=8)
        self.assertEqual(widget.closest(screen),(vertex,False))
        received=[]
        widget.anchorPicked.connect(received.append)
        QtTest.QTest.mouseClick(widget,QtCore.Qt.LeftButton,pos=screen.toPoint())
        self.assertEqual(received,[vertex])
        widget.picks=((vertex,paper),(circle,paper))
        self.assertEqual(widget.closest(screen),(None,True))


if __name__=='__main__':
    unittest.main()
