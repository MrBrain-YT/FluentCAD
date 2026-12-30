"""Exact tangent extension of a shared Form Box volume boundary."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

import numpy as np
from scipy.interpolate import BSpline

from UI.model.form_shared_box import (
    SHARED_EXTENDED_CAGE,SHARED_EXTENDED_ARCHIVE,shared_box_chart,shared_box_volume,
    shared_box_arguments,build_shared_form_box,transform_shared_box_cage,
)
from UI.model.shared_box_topology import extend_shared_box_face
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.form_box import FORM_BOX_KIND
from UI.model.snapshot import load_snapshot,save_snapshot
from test_sheet_base_flange import archive_version


def evaluate(chart,uvw,derivative=None):
    basis=[BSpline(k,np.eye(len(k)-4),3)(t,nu=int(axis==derivative))
           for axis,(k,t) in enumerate(zip(chart.knots,uvw,strict=True))]
    value=np.einsum('k,j,i,kjid->d',basis[2],basis[1],basis[0],chart.points)*np.asarray(chart.size)
    return value+np.asarray(chart.origin) if derivative is None else value


class SharedExtensionGeometryTest(unittest.TestCase):
    def test_exact_prior_volume_map_all_faces_and_positive_added_volume(self):
        for side in range(6):
            with self.subTest(side=side):
                args=shared_box_arguments(size=(20.,25.,30.))
                args=transform_shared_box_cage(args,5,0,0,'vertex',translation=(.1,.1,.2),
                                               rotation_axis='z',degrees=0.,factor=1.)
                old=shared_box_chart(args)
                original=deepcopy(args)
                result=extend_shared_box_face(args,side,2.)
                new=shared_box_chart(result)
                axis=side//2
                ratio=old.size[axis]/new.size[axis]
                self.assertTrue(result[SHARED_EXTENDED_CAGE])
                self.assertEqual(new.spans[axis],old.spans[axis]+3)
                for u in (0.,.17,.41,.72,1.):
                    for v in (0.,.3,.7,1.):
                        uvw=[u,v,.4]
                        target=uvw.copy()
                        target[axis]=uvw[axis]*ratio+(0. if side%2 else 1.-ratio)
                        np.testing.assert_allclose(evaluate(old,uvw),evaluate(new,target),atol=1.e-9,rtol=0.)
                        for d in range(3):
                            np.testing.assert_allclose(evaluate(old,uvw,d),
                                evaluate(new,target,d)*(ratio if d==axis else 1.),atol=1.e-8,rtol=0.)
                self.assertGreater(shared_box_volume(new),shared_box_volume(old))
                self.assertTrue(build_shared_form_box(result).is_valid)
                self.assertEqual(args,original)

    def test_flat_extension_exact_dimensions_archive_and_explicit_budget(self):
        args=shared_box_arguments(size=(20.,25.,30.))
        expanded=extend_shared_box_face(args,1,4.)
        solid=build_shared_form_box(expanded)
        self.assertAlmostEqual(solid.bounding_box().size.X,24.,places=6)
        self.assertAlmostEqual(solid.volume,18000.,places=5)
        step=Feature.create('Extended form',FORM_BOX_KIND,expanded)
        graph=FeatureGraph([step])
        with tempfile.TemporaryDirectory() as loc:
            path=Path(loc,'extension.fcad')
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(path),SHARED_EXTENDED_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(),graph.to_data())
        again=extend_shared_box_face(expanded,0,2.)
        self.assertEqual(again['spans'][0],8)
        self.assertAlmostEqual(build_shared_form_box(again).volume,19500.,places=5)
        with self.assertRaisesRegex(ValueError,'span and size'):
            extend_shared_box_face(again,1,2.)


class SharedExtensionDialogTest(unittest.TestCase):
    def test_numeric_tangent_extension_roundtrip_in_editor(self):
        from PySide6 import QtCore,QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.form_shared_box_dialog import open_shared_form_box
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
        def drive(_,dialog):
            z=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormSizeZ')
            span=dialog.findChild(QtWidgets.QSpinBox,'sharedFormSpansZ')
            distance=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormExtensionDistance')
            extend=dialog.findChild(QtWidgets.QPushButton,'sharedFormExtend')
            buttons=dialog.findChild(QtWidgets.QDialogButtonBox)
            self.assertEqual(z.value(),20.)
            distance.setValue(3.)
            extend.click()
            self.assertEqual(z.value(),23.)
            self.assertEqual(span.value(),5)
            self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()
        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=drive):
            self.assertTrue(open_shared_form_box(owner))
        from test_shared_form_atomic_finish import assert_finished_form
        step=assert_finished_form(self,manager.parametric_graph)
        self.assertTrue(step.parameters[SHARED_EXTENDED_CAGE])
        self.assertAlmostEqual(manager.current_part.volume,30.*25.*23.,places=5)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)


class SharedExtensionGestureTest(unittest.TestCase):
    def test_alt_and_shift_are_separate_drags_and_modifier_release_restores(self):
        from types import SimpleNamespace
        from PySide6 import QtCore,QtGui,QtWidgets
        from UI.main.bezier_control_pick import BezierControlPick

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        widget=QtWidgets.QWidget()
        widget.resize(300,200)
        self.addCleanup(widget.deleteLater)
        pose=('fixed',)
        shift=(SimpleNamespace(pose=pose),'move')
        alt=(SimpleNamespace(pose=pose),'extend')
        begin_shift=Mock(return_value=shift)
        begin_alt=Mock(return_value=alt)
        move=Mock()
        cancel=Mock()
        chooser=BezierControlPick(widget,None,Mock(),begin_shift,move,cancel,
                 alternate_drag_modifier=QtCore.Qt.AltModifier,alternate_begin_drag=begin_alt)
        self.addCleanup(chooser.close)
        event=QtCore.QEvent.Type
        left=QtCore.Qt.LeftButton
        def mouse(kind,modifier,button=left,buttons=left,x=100):
            point=QtCore.QPointF(x,100)
            return QtGui.QMouseEvent(kind,point,point,button,buttons,modifier)
        with patch('UI.main.bezier_control_pick.camera_pose',return_value=pose):
            self.assertTrue(chooser.eventFilter(widget,mouse(event.MouseButtonPress,QtCore.Qt.AltModifier)))
            begin_alt.assert_called_once();begin_shift.assert_not_called()
            self.assertTrue(chooser.eventFilter(widget,mouse(event.MouseMove,QtCore.Qt.AltModifier,
                                                               button=QtCore.Qt.NoButton,x=120)))
            self.assertIs(move.call_args.args[0],alt)
            self.assertTrue(chooser.eventFilter(widget,mouse(event.MouseButtonRelease,QtCore.Qt.AltModifier,
                                                               buttons=QtCore.Qt.NoButton,x=130)))
            cancel.assert_not_called()
            self.assertIsNone(chooser.drag)
            self.assertTrue(chooser.eventFilter(widget,mouse(event.MouseButtonPress,QtCore.Qt.ShiftModifier)))
            self.assertIs(chooser.drag,shift)
            begin_shift.assert_called_once()
            chooser.eventFilter(widget,QtGui.QKeyEvent(event.KeyRelease,QtCore.Qt.Key_Shift,QtCore.Qt.NoModifier))
            cancel.assert_called_once_with(shift)
            self.assertIsNone(chooser.drag)


class NativeSharedExtensionGestureTest(unittest.TestCase):
    def test_alt_drag_in_actual_form_panel_adds_only_a_tangent_extension(self):
        import os
        from PySide6 import QtCore, QtGui, QtTest, QtWidgets
        from UI.main.bezier_z_drag import project
        from UI.main.content import LayoutManager
        from UI.main.form_shared_box_dialog import open_shared_form_box
        from UI.model.form_plane import form_pick_sites
        from UI.model.form_shared_box import shared_face_chart

        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName() != 'xcb':
            self.skipTest('Native Qt/VTK X11 display required.')
        with tempfile.TemporaryDirectory() as loc:
            prefs = QtCore.QSettings(str(Path(loc) / 'settings.ini'), QtCore.QSettings.IniFormat)
            window = QtWidgets.QMainWindow()
            central = QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings', return_value=prefs):
                owner = LayoutManager(window, central)
            window.setCentralWidget(central)
            window.resize(1150, 760)
            window.show()
            window.activateWindow()
            viewport = owner.plotter
            manager = owner.action_manager
            self.addCleanup(viewport.close)
            self.addCleanup(window.close)
            self.addCleanup(owner.recovery.timer.stop)
            baseline = manager.parametric_graph
            args = shared_box_arguments()
            chart = shared_box_chart(args)
            anchor = (2,1)
            face = shared_face_chart(chart, 5)
            errors = []

            def drive():
                pane = owner.panel_inputs.active_dialog
                try:
                    mode = pane.findChild(QtWidgets.QComboBox,'sharedFormSelection')
                    length = pane.findChild(QtWidgets.QDoubleSpinBox,'sharedFormSizeZ')
                    spans = pane.findChild(QtWidgets.QSpinBox,'sharedFormSpansZ')
                    viewport.camera_position = [(41., -30., 77.), (18., 12.5, 0.), (0., 1., 0.)]
                    viewport.camera.parallel_projection = True
                    viewport.camera.parallel_scale = 21.
                    viewport.reset_camera_clipping_range()
                    viewport.render()
                    QtTest.QTest.qWait(120)
                    left, none = QtCore.Qt.LeftButton, QtCore.Qt.NoButton
                    alt = QtCore.Qt.AltModifier

                    def positions(kind, distance):
                        world = dict(form_pick_sites(face,kind))[anchor]
                        at = project(viewport,world)
                        to = project(viewport,np.asarray(world)+(0.,0.,distance))
                        point = QtCore.QPoint(round(at[0]),round(at[1]))
                        target = QtCore.QPointF(point.x()+to[0]-at[0],point.y()+to[1]-at[1])
                        return point, target

                    def event(kind, target, button, buttons):
                        global_pt = viewport.mapToGlobal(target.toPoint())
                        native = QtGui.QMouseEvent(kind,target,QtCore.QPointF(global_pt),button,buttons,alt)
                        QtCore.QCoreApplication.sendEvent(viewport,native)

                    def begin(kind, distance):
                        start, target = positions(kind,distance)
                        QtTest.QTest.mousePress(viewport,left,alt,pos=start)
                        event(QtCore.QEvent.MouseMove,target,none,left)
                        return target

                    def release(target):
                        event(QtCore.QEvent.MouseButtonRelease,target,left,none)

                    self.assertEqual(mode.currentData(),'vertex')
                    release(begin('vertex',.8))
                    self.assertEqual((length.value(),spans.value()),(20.,2))
                    mode.setCurrentIndex(mode.findData('face'))
                    release(begin('face',-.5))
                    self.assertEqual((length.value(),spans.value()),(20.,2))
                    target = begin('face',1.25)
                    self.assertAlmostEqual(length.value(),21.25,places=5)
                    self.assertEqual(spans.value(),5)
                    self.assertIs(manager.parametric_graph,baseline)
                    QtTest.QTest.keyClick(viewport,QtCore.Qt.Key_Escape)
                    release(target)
                    self.assertEqual((length.value(),spans.value()),(20.,2))
                    target = begin('face',1.25)
                    QtCore.QCoreApplication.sendEvent(viewport,QtGui.QKeyEvent(
                        QtCore.QEvent.KeyRelease,QtCore.Qt.Key_Alt,QtCore.Qt.NoModifier))
                    release(target)
                    self.assertEqual((length.value(),spans.value()),(20.,2))
                    release(begin('face',1.25))
                    self.assertAlmostEqual(length.value(),21.25,places=5)
                    self.assertFalse(manager.graph_undo)
                    _, _, buttons = owner.operation_panel.hosted_buttons
                    buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                except Exception as exc:
                    errors.append(exc)
                    if pane is not None:
                        pane.reject()

            QtCore.QTimer.singleShot(100,drive)
            try:
                accepted = open_shared_form_box(owner)
                if errors:
                    raise errors[0]
                self.assertTrue(accepted)
                committed = manager.parametric_graph
                from test_shared_form_atomic_finish import assert_finished_form
                step = assert_finished_form(self, committed)
                self.assertTrue(step.parameters[SHARED_EXTENDED_CAGE])
                self.assertEqual(tuple(step.parameters['spans']),(2,2,5))
                self.assertAlmostEqual(committed.latest_solid.bounding_box().max.Z,21.25,places=5)
                self.assertAlmostEqual(committed.latest_solid.volume,30.*25.*21.25,places=4)
                after = shared_box_chart(step.parameters)
                ratio = chart.size[2]/after.size[2]
                for u,v,w in ((.1,.2,.3),(.37,.53,.74),(.5,.8,1.)):
                    np.testing.assert_allclose(evaluate(chart,(u,v,w)),evaluate(after,(u,v,w*ratio)),atol=2.e-8)
                out = Path(loc,'Native extension.fcad')
                save_snapshot(out,committed.latest_solid,[],[],feature_graph=committed)
                from UI.model.form_box_solid_output import FORM_BOX_SOLID_ARCHIVE
                self.assertEqual(archive_version(out),FORM_BOX_SOLID_ARCHIVE)
                self.assertEqual(load_snapshot(out,include_feature_graph=True)[-1].to_data(),committed.to_data())
                self.assertEqual(len(manager.graph_undo),1)
                self.assertTrue(manager.undo_solid())
                self.assertIsNone(manager.current_part)
            finally:
                window.removeEventFilter(owner.recovery)
