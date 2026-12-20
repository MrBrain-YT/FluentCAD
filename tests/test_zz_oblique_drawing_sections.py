"""Model-space two-point section, hatch and transactional sheet picking."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import math
from zipfile import ZipFile
import json
import unittest
from xml.etree import ElementTree as ET

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.drawing_annotation_canvas import DrawingAnnotationCanvas
from UI.main.drawing_child_dialog import open_drawing_child
from UI.main.drawing_sheet_dialog import sheet_svg
from UI.model.drawing_annotation_anchors import paper_anchor,projection_frame
from UI.model.drawing_section_view import DRAWING_SECTION_VIEW_KIND, rebuild_section_view
from UI.model.drawing_svg import NS, drawing_svg
from UI.model.feature_graph import Feature, RebuildError
from UI.model.snapshot import load_snapshot,save_snapshot

import test_sheet_bend_relief as fixture
import test_zz_drawing_annotations as annotation_fixture


def section_args(view,*,side=1,placement='bottom',points=((2.,4.),(45.,26.)),gap=14.):
    return {'axis':'oblique','frame':projection_frame(view),'points':list(map(list,points)),
            'side':side,'placement':placement,'gap':gap}


class ObliqueSectionGeometryTest(unittest.TestCase):
    def test_exact_native_plane_does_not_move_when_paper_scale_changes(self):
        records=[]
        for scale in ('1:2','1:1','2:1'):
            graph,base,_=annotation_fixture.model(scale=scale)
            view=graph.results[base.id]
            section=rebuild_section_view(view,graph.latest_solid,graph.body_names[base.input_id],
                                         section_args(view,placement='bottom'))
            normal,along=map(cad.Vector,section.child.frame)
            direction=cad.Vector(43.,22.,0.).normalized()
            self.assertLess((along-direction).length,1.e-9)
            self.assertLess((normal-cad.Vector(0,0,1).cross(direction)).length,1.e-9)
            self.assertEqual(len(section.arrows),6)
            self.assertTrue(section.hatch)
            self.assertAlmostEqual(section.child.bounds[3]-section.child.bounds[2],5.,places=6)
            records.append(section.child.bounds)
        for actual in records[1:]:
            for a,b in zip(actual,records[0]):
                self.assertAlmostEqual(a,b,places=7)

    def test_section_angle_flipped_side_reverses_normal_and_arrows_not_line(self):
        graph,base,_=annotation_fixture.model()
        v=graph.results[base.id]
        make=lambda side:rebuild_section_view(v,graph.latest_solid,graph.body_names[base.input_id],
                                               section_args(v,side=side))
        first,second=map(make,(1,-1))
        self.assertEqual(first.cut_line,second.cut_line)
        self.assertLess((cad.Vector(first.child.frame[0])+cad.Vector(second.child.frame[0])).length,1.e-9)
        self.assertEqual(first.child.frame[1],second.child.frame[1])
        self.assertEqual(first.arrows[0],tuple(reversed(second.arrows[0])))
        xml=ET.fromstring(drawing_svg(v,(first,)))
        self.assertEqual(len(xml.findall(".//s:g[@id='section-direction-arrows']/s:path",NS)),6)

    def test_exact_hatch_is_clipped_around_a_through_bore_on_cut_plane(self):
        graph,base,_=annotation_fixture.model()
        v=graph.results[base.id]
        args=section_args(v,points=((2.,8.),(46.,8.)))
        view=rebuild_section_view(v,graph.latest_solid,graph.body_names[base.input_id],args)
        mid=(view.child.bounds[0]+view.child.bounds[1])*.5
        # The first circular bore is centred at x=10 and radius=2 on this
        # cut plane. No hatch reaches the middle of its five-mm tall void.
        for pair in view.hatch:
            xmin,xmax=sorted(p[0]+mid for p in pair)
            self.assertFalse(xmin<11.9 and xmax>8.1)
        self.assertGreater(len(view.hatch),5)

    def test_line_anchors_can_slide_along_the_same_section_plane_without_rebuild_drift(self):
        graph,base,_=annotation_fixture.model()
        v=graph.results[base.id]
        first=section_args(v)
        shifted=section_args(v,points=((45.,26.),(88.,48.)))
        a,b=[rebuild_section_view(v,graph.latest_solid,graph.body_names[base.input_id],spec)
             for spec in (first,shifted)]
        self.assertEqual(a.child.frame,b.child.frame)
        for p,q in zip(a.child.bounds,b.child.bounds):
            self.assertAlmostEqual(p,q,places=7)
        for p,q in zip(a.cut_line,b.cut_line):
            self.assertLess(math.dist(p,q),1.e-7)

    def test_tangent_outside_degenerate_and_incompatible_frame_refuse(self):
        graph,base,_=annotation_fixture.model()
        v=graph.results[base.id]
        cases=(
            (section_args(v,points=((3.,3.),(3.,3.))),'different points'),
            (section_args(v,points=((1.,0.),(40.,0.))),'view interior'),
            (section_args(v,points=((1.,-10.),(40.,-2.))),'view interior'),
            ({**section_args(v),'frame':[[0.,0.,-1.],[1.,0.,0.]]},'direction changed'),
            ({**section_args(v),'placement':'missing'},'paper side'),
        )
        for params,why in cases:
            with self.subTest(why=why),self.assertRaisesRegex(ValueError,why):
                rebuild_section_view(v,graph.latest_solid,graph.body_names[base.input_id],params)

    def test_oblique_archive_without_any_new_annotation_still_requires_version_258(self):
        graph,base,_=annotation_fixture.model()
        record=Feature.create('Oblique',DRAWING_SECTION_VIEW_KIND,section_args(graph.results[base.id]),base.id)
        built=graph.inserting(len(graph.features),[record])
        with TemporaryDirectory() as loc:
            path=Path(loc)/'model.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            with ZipFile(path) as a:
                self.assertEqual(json.loads(a.read('manifest.json'))['version'],258)
            ready=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(sheet_svg(built,base.id),sheet_svg(ready,base.id))
            self.assertTrue(ready.results[record.id].arrows)
            with self.assertRaisesRegex(RebuildError,'direction changed'):
                built.replacing(replace(base,parameters={**base.parameters,'orientation':'bottom'}))


class ObliqueSectionViewportTest(unittest.TestCase):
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

    def _pick(self,canvas,paper):
        Q=(canvas.screen_at(paper)).toPoint()
        QtTest.QTest.mouseClick(canvas,QtCore.Qt.LeftButton,pos=Q)

    def test_two_point_oblique_widget_targets_the_base_and_applies_one_undo(self):
        owner=self._hosted_owner()
        graph,base,_=annotation_fixture.model()
        manager=owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        view=graph.results[base.id]

        def fill(panel):
            self.assertEqual(panel.objectName(),'drawingSectionView')
            self.assertTrue(panel.property('anchorUnderCube'))
            axis=next(c for c in panel.findChildren(QtWidgets.QComboBox) if c.findData('oblique')>=0)
            axis.setCurrentIndex(axis.findData('oblique'))
            placement=next(c for c in panel.findChildren(QtWidgets.QComboBox) if c.findData('top')>=0)
            placement.setCurrentIndex(placement.findData('bottom'))
            pick=panel.findChild(QtWidgets.QCheckBox)
            pick.setChecked(True)
            canvas=panel.findChild(DrawingAnnotationCanvas)
            # Direct paper selection resolves in the model's 2D coordinates.
            target_a,target_b=paper_anchor(view,(3.,4.)),paper_anchor(view,(45.,25.))
            canvas.paperPicked.emit(target_a)
            self.assertTrue(pick.isChecked())
            canvas.paperPicked.emit(target_b)
            self.assertFalse(pick.isChecked())
            button=next(w for w in panel.findChildren(QtWidgets.QPushButton) if w.text()=='Preview')
            button.click()
            ok=owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(ok.isEnabled(),[w.text() for w in panel.findChildren(QtWidgets.QLabel)])
            self.assertIs(manager.parametric_graph,graph)
            ok.click()

        self.assertTrue(self._invoke(owner,lambda:open_drawing_child(owner,section=True),fill))
        built=manager.parametric_graph
        step=built.features[-1]
        self.assertEqual(step.parameters['points'],[[3.,4.],[45.,25.]])
        self.assertTrue(built.results[step.id].arrows)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())

    def test_detail_centre_pick_targets_the_paper_coordinates(self):
        owner=self._hosted_owner()
        graph,base,_=annotation_fixture.model()
        manager=owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)

        def fill(panel):
            canvas=panel.findChild(DrawingAnnotationCanvas)
            panel.findChild(QtWidgets.QCheckBox).setChecked(True)
            canvas.paperPicked.emit((-8.,3.))
            button=next(w for w in panel.findChildren(QtWidgets.QPushButton) if w.text()=='Preview')
            button.click()
            ok=owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(ok.isEnabled(),[w.text() for w in panel.findChildren(QtWidgets.QLabel)])
            ok.click()

        self.assertTrue(self._invoke(owner,lambda:open_drawing_child(owner,section=False),fill))
        step=manager.parametric_graph.features[-1]
        self.assertEqual((step.parameters['x'],step.parameters['y']),(-8.,3.))


if __name__ == '__main__':
    unittest.main()
