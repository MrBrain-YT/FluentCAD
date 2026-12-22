"""Different corner relief setbacks in actual sheet geometry and the developed blank."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

import ezdxf

from UI.model.feature_graph import Feature
from UI.model.sheet_corner_relief import (
    ASYMMETRIC_RELIEF_ARCHIVE,CORNER_RELIEF_CORNERS,CORNER_Y_SETBACK,
    SHEET_CORNER_RELIEF_KIND,corner_relief_parameters,
)
from UI.model.sheet_flat_pattern import (
    SHEET_FLAT_PATTERN_KIND,export_flat_pattern_dxf,flat_pattern_input,flat_pattern_parameters,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat


def make_corner(base,corner,mode,x,y):
    return Feature.create('Asymmetric relief',SHEET_CORNER_RELIEF_KIND,
        corner_relief_parameters(corner,'negative',3.,12.,x,
                                 relief_profile=mode,length_y=7.,setback_y=y,
                                 bend_settings={'radius_y':2.,'angle_x':70.,
                                                'angle_y':45.,'direction_y':'positive'}),base.id)


class AsymmetricCornerTest(unittest.TestCase):
    def test_native_volume_guides_contours_and_dxf_all_reflections(self):
        for corner in CORNER_RELIEF_CORNERS:
            for mode in (None,'triangle'):
                with self.subTest(corner=corner,mode=mode), tempfile.TemporaryDirectory() as loc:
                    graph,base=flat('reverse',rotated=True,circles=True)
                    feature=make_corner(base,corner,mode,4.,2.)
                    feature=replace(feature,parameters={**feature.parameters,'base_cutouts':True})
                    folded=graph.inserting(len(graph.features),[feature])
                    blank=flat_pattern_input(folded,feature.id).develop(.5)
                    cut=8. if mode is None else 4.
                    expected_stock=800.-cut-math.pi*(1.5**2+2.5**2)
                    ex=12.+4.*math.radians(70.)
                    ey=7.+3.*math.radians(45.)
                    expected=expected_stock+18.*ex+36.*ey
                    self.assertTrue(folded.latest_solid.is_valid)
                    self.assertEqual(len(folded.latest_solid.solids()),1)
                    self.assertAlmostEqual(folded.latest_solid.volume,2.*expected,places=5)
                    self.assertAlmostEqual(blank.area,expected,places=6)
                    self.assertAlmostEqual(blank.length,40.+ex)
                    self.assertAlmostEqual(blank.width,20.+ey)
                    self.assertAlmostEqual(math.dist(*blank.bend_guides[0].center),18.)
                    self.assertAlmostEqual(math.dist(*blank.bend_guides[1].center),36.)
                    self.assertEqual([g.direction for g in blank.bend_guides],['negative','positive'])
                    polygon_area=sum(a*d-b*c for (a,b),(c,d) in zip(
                        blank.outline,(*blank.outline[1:],blank.outline[0]),strict=True))/2.
                    self.assertAlmostEqual(polygon_area,blank.area+math.pi*(1.5**2+2.5**2),places=6)
                    path=Path(loc,'corner.dxf')
                    export_flat_pattern_dxf(blank,path,centerline=True)
                    contours=list(ezdxf.readfile(path).modelspace().query('LWPOLYLINE[layer=="CUT_OUTLINE"]'))
                    self.assertEqual(len(contours),1)
                    self.assertTrue(contours[0].closed)
                    for actual,wanted in zip(contours[0].get_points('xy'),blank.outline,strict=True):
                        self.assertAlmostEqual(actual[0],wanted[0])
                        self.assertAlmostEqual(actual[1],wanted[1])

    def test_x_setback_can_exceed_stock_y_when_independent_and_rebuilds_saved_flat_pattern(self):
        graph,base=flat()
        graph.set_parameters({**graph.parameters,'rx':23.,'ry':2.})
        feature=make_corner(base,'x-max/y-max',None,'rx','ry')
        folded=graph.inserting(len(graph.features),[feature])
        flat_step=Feature.create('Blank',SHEET_FLAT_PATTERN_KIND,flat_pattern_parameters(.5,True,True),feature.id)
        folded=folded.inserting(len(folded.features),[flat_step])
        developed=folded.results[flat_step.id]
        self.assertAlmostEqual(math.dist(*developed.bend_guides[0].center),18.)
        self.assertAlmostEqual(math.dist(*developed.bend_guides[1].center),17.)
        folded.set_parameters({**folded.parameters,'rx':12.,'ry':6.})
        result=folded.results[flat_step.id]
        self.assertAlmostEqual(math.dist(*result.bend_guides[0].center),14.)
        self.assertAlmostEqual(math.dist(*result.bend_guides[1].center),28.)
        with tempfile.TemporaryDirectory() as loc:
            path=Path(loc,'asymmetric.fcad')
            save_snapshot(path,folded.latest_solid,[],[],feature_graph=folded)
            self.assertEqual(archive_version(path),ASYMMETRIC_RELIEF_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),folded.to_data())
            self.assertEqual(loaded.results[flat_step.id],result)

    def test_invalid_bounds_and_cutout_collision_are_fail_closed(self):
        graph,base=flat(circles=True)
        original=graph.to_data()
        for x,y in ((40.,2.),(2.,20.),(2.,0.),(2.,-1.)):
            feature=make_corner(base,'x-min/y-min',None,x,y)
            feature=replace(feature,parameters={**feature.parameters,'base_cutouts':True})
            with self.subTest(x=x,y=y), self.assertRaisesRegex(ValueError,'setback'):
                graph.inserting(len(graph.features),[feature])
        collision=make_corner(base,'x-min/y-min',None,12.,10.)
        collision=replace(collision,parameters={**collision.parameters,'base_cutouts':True})
        with self.assertRaisesRegex(ValueError,'intersects or touches'):
            graph.inserting(len(graph.features),[collision])
        self.assertEqual(graph.to_data(),original)
        with self.assertRaisesRegex(ValueError,'rectangular or triangular'):
            corner_relief_parameters('x-max/y-max','negative',3.,12.,2.,
                                     relief_profile='round',setback_y=3.)


class AsymmetricCornerDialogTest(unittest.TestCase):
    def test_independent_inputs_preview_cancel_commit_and_restore_shared_mode(self):
        from PySide6 import QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.sheet_corner_relief_dialog import open_sheet_corner_relief
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        manager.document_units='cm'
        graph,base=flat()
        manager.install_parametric_graph(graph,reset_history=True)
        def drive(_,dialog,accept,editing=False):
            switch=dialog.findChild(QtWidgets.QCheckBox,'sheetCornerReliefDifferentSetbacks')
            shape=dialog.findChild(QtWidgets.QComboBox,'sheetCornerReliefProfile')
            a=dialog.findChild(QtWidgets.QLineEdit,'sheetCornerReliefSetback')
            b=dialog.findChild(QtWidgets.QLineEdit,'sheetCornerReliefSetback_Y')
            buttons=dialog.findChild(QtWidgets.QDialogButtonBox)
            preview=next(button for button in buttons.buttons()
                         if buttons.buttonRole(button)==QtWidgets.QDialogButtonBox.ActionRole)
            if editing:
                self.assertTrue(switch.isChecked())
                self.assertEqual(float(a.text()),.4)
                self.assertEqual(float(b.text()),.2)
                switch.setChecked(False)
                self.assertFalse(b.isEnabled())
            else:
                self.assertFalse(switch.isChecked())
                self.assertFalse(b.isEnabled())
                switch.setChecked(True)
                self.assertTrue(b.isEnabled())
                a.setText('.4');b.setText('.2')
                shape.setCurrentIndex(shape.findData('round'))
                self.assertFalse(switch.isEnabled())
                self.assertFalse(b.isEnabled())
                shape.setCurrentIndex(shape.findData('triangle'))
                self.assertTrue(switch.isEnabled())
                self.assertTrue(b.isEnabled())
                self.assertEqual(b.text(),'.2')
            preview.click()
            self.assertIn('sheet-corner-relief-preview',plotter.actors)
            self.assertFalse(plotter.actors['main_part'].GetVisibility())
            buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()
        for accept in (False,True):
            with patch('UI.main.sheet_corner_relief_dialog.run_viewport_tool',
                       side_effect=lambda o,d:drive(o,d,accept)) as run_tool:
                self.assertEqual(open_sheet_corner_relief(owner),accept)
            self.assertNotIn('sheet-corner-relief-preview',plotter.actors)
            self.assertTrue(plotter.actors['main_part'].GetVisibility())
            if not accept:self.assertIs(manager.parametric_graph,graph)
            dispose_viewport_test_widget(run_tool.call_args.args[1])
        step=manager.parametric_graph.features[-1]
        self.assertAlmostEqual(float(step.parameters['setback']),4.)
        self.assertAlmostEqual(float(step.parameters[CORNER_Y_SETBACK]),2.)
        self.assertEqual(len(manager.graph_undo),1)
        with patch('UI.main.sheet_corner_relief_dialog.run_viewport_tool',
                   side_effect=lambda o,d:drive(o,d,True,True)) as run_tool:
            self.assertTrue(open_sheet_corner_relief(owner,edit_id=step.id))
        dispose_viewport_test_widget(run_tool.call_args.args[1])
        self.assertEqual(manager.parametric_graph.features[-1].id,step.id)
        self.assertNotIn(CORNER_Y_SETBACK,manager.parametric_graph.features[-1].parameters)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1],step)
