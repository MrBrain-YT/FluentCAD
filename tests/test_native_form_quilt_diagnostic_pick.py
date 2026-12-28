"""X11 pointer and VTK selection remain on the Form support under a seam warning."""
from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets
from vtkmodules.vtkRenderingCore import vtkCellPicker

from UI.main.bezier_z_drag import project, viewport_ray
from UI.main.content import LayoutManager
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.form_bridge_boundary_pick import pick_form_bridge_boundary
from UI.model.form_bridge_quilt import _chart_boundary_edges
from UI.model.feature_graph import FeatureGraph
from test_form_bridge import fixture
from test_form_bridge_quilt_diagnostic_panel import rejected_copy
from test_native_appearance_drag import LocalPointer
import test_planar_elliptic_point_viewport as viewport_fixture


class NativeReleaseProbe(QtCore.QObject):
    def __init__(self, view, probe):
        super().__init__(view)
        self.view, self.probe = view, probe
        self.events = []
        view.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (watched is self.view and event.type() == QtCore.QEvent.MouseButtonRelease
                and event.spontaneous() and event.button() == QtCore.Qt.LeftButton):
            position = event.position().toPoint()
            self.events.append((position, *self.probe(position)))
        return False

    def close(self):
        self.view.removeEventFilter(self)


class NativeFormQuiltDiagnosticPickTest(TestCase):
    click_world = viewport_fixture.NativeEllipticPointViewportTest.click_world

    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Needs an isolated X11 native pointer.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Needs native X11 Qt and VTK.')
        work = Path(self.enterContext(TemporaryDirectory()))
        prefs = QtCore.QSettings(str(work/'prefs.ini'), QtCore.QSettings.IniFormat)
        prefs.setValue('recovery_on_start', False)
        self.window, central = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch.object(QtCore, 'QSettings', return_value=prefs):
            self.owner = LayoutManager(self.window, central)
        self.window.setCentralWidget(central)
        self.window.resize(1150,760)
        self.window.setLocale(QtCore.QLocale('ru_RU'))
        self.owner.shell_language.configure('Russian',True)
        self.plotter, self.manager = self.owner.plotter, self.owner.action_manager
        self.scene = self.owner.surface_body_scene
        self.owner.recovery.timer.stop()
        self.owner.recovery.directory = work/'recovery'
        self.addCleanup(self.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.window.removeEventFilter,self.owner.recovery)
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)
        self.window.show()
        self.window.activateWindow()
        QtTest.QTest.qWait(120)
        self.assertAlmostEqual(self.window.devicePixelRatioF(),float(os.environ['QT_SCALE_FACTOR']))

    def vtk_pick(self, position):
        width,height = self.plotter.ren_win.GetSize()
        x = position.x()*width/self.plotter.width()
        y = height-1-position.y()*height/self.plotter.height()
        picker = vtkCellPicker()
        picker.SetTolerance(.0008)
        picker.Pick(x,y,0,self.plotter.renderer)
        return picker.GetActor()

    def domain_pick(self, position):
        displayed = tuple((item.identity,item.native) for item in self.scene.selection_sources(self.graph))
        return pick_form_bridge_boundary(
            (self.first.id,self.second.id),displayed,'u','start',(position.x(),position.y()),
            project=lambda point:project(self.plotter,point),
            ray_at=lambda xy:viewport_ray(self.plotter,xy))

    def point_at(self, position, z):
        origin, ray = viewport_ray(self.plotter,(position.x(),position.y()))
        return origin+ray*((z-origin[2])/ray[2])

    def make_work(self):
        _,a,b,_ = fixture()
        self.first,self.second = [replace(feature,parameters={
            **feature.parameters,'heights':[0.]*len(feature.parameters['heights'])})
            for feature in (a,b)]
        self.graph = FeatureGraph([self.first,self.second])
        self.manager.install_parametric_graph(self.graph,allow_empty=True,reset_history=True)
        self.scene.sync(self.graph)
        self.plotter.camera_position = [(13.,5.,90.),(13.,5.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 16.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)

    def test_native_click_targets_original_with_and_without_reported_seam_and_after_cancel(self):
        self.make_work()
        marker = FormBridgeQuiltRejectionPreview.name
        baseline = self.graph.to_data()
        support = self.graph.results[self.first.id].face
        source_actor = self.scene.actors[self.first.id]
        source_mesh = source_actor.GetMapper().GetInput()
        seam = _chart_boundary_edges(support)['u+']
        middle = seam.position_at(.5)
        self.assertFalse(source_actor.GetPickable())  # Form uses the native boundary picker.

        def target():
            x,y,_ = project(self.plotter,middle)
            position = QtCore.QPoint(round(x),round(y))
            self.assertLessEqual(abs(position.x()-x),.5)
            world = self.point_at(position,middle.Z)
            hit = self.domain_pick(position)
            self.assertIsNotNone(hit)
            self.assertEqual((hit.source_id,hit.native_side),(self.first.id,'+U'))
            self.assertAlmostEqual(hit.parameter,.5,delta=.006)
            return position, world, hit

        def observe(point):
            return self.vtk_pick(point),self.domain_pick(point),marker in self.plotter.actors

        def click(active):
            position, world, expected = target()
            count = len(probe.events)
            self.click_world(world)
            self.assertEqual(len(probe.events),count+1)
            where, actor, hit, present = probe.events[-1]
            self.assertLessEqual((where-position).manhattanLength(),2)
            # At either scale the native pointer is inside the 5 physical
            # pixel diagnostic stroke, even if Qt rounds the release by 1 px.
            x, _, _ = project(self.plotter,middle)
            self.assertLess(abs(where.x()-x)*self.plotter.devicePixelRatioF(),2.5)
            self.assertIsNotNone(hit)
            self.assertEqual((hit.source_id,hit.native_side),(self.first.id,'+U'))
            self.assertAlmostEqual(hit.parameter,expected.parameter,delta=.012)
            self.assertEqual(present,active)
            return actor, hit

        probe = NativeReleaseProbe(self.plotter,observe)
        self.addCleanup(probe.close)
        click(False)
        failures=[]
        def review():
            pane = self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(pane.objectName(),'formBridgeTool')
                buttons = self.owner.operation_panel.hosted_buttons[2]
                finish = pane.findChild(QtWidgets.QCheckBox,'formBridgeFinishQuilt')
                start = pane.findChild(QtWidgets.QComboBox,'formBridgeStart')
                end = pane.findChild(QtWidgets.QComboBox,'formBridgeEnd')
                arm = pane.findChild(QtWidgets.QPushButton,'formBridgePickStart')
                self.assertTrue(arm.isEnabled())
                plain_actor, plain_hit = click(False)
                finish.setChecked(True)
                self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                overlay = self.plotter.actors[marker]
                self.assertFalse(overlay.GetPickable())
                self.assertFalse(overlay.GetUseBounds())
                self.assertTrue(source_actor.GetVisibility())
                status = pane.findChild(QtWidgets.QLabel,'formBridgeStatus')
                self.assertIn('превышен допуск',status.text())
                marked_actor, marked_hit = click(True)
                self.assertIs(marked_actor,plain_actor)
                self.assertIsNot(marked_actor,overlay)
                self.assertAlmostEqual(marked_hit.parameter,plain_hit.parameter,delta=.012)
                self.assertEqual((start.currentData(),end.currentData()),(self.first.id,self.second.id))
                self.assertIs(source_actor.GetMapper().GetInput(),source_mesh)
                self.assertEqual(self.manager.parametric_graph.to_data(),baseline)

                # Explicit picking clears the warning while armed; the click
                # is handled, revalidates the same source, and shows it again.
                arm.click()
                self.assertTrue(arm.isChecked())
                self.assertNotIn(marker,self.plotter.actors)
                _, armed_world, _ = target()
                self.click_world(armed_world)
                self.assertFalse(arm.isChecked(),status.text())
                self.assertEqual((start.currentData(),end.currentData()),(self.first.id,self.second.id))
                self.assertIn(marker,self.plotter.actors)
                self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
                buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as exc:
                failures.append(exc)
                if pane is not None:
                    pane.reject()

        with patch('UI.main.form_bridge_dialog.sew_form_bridge_quilt',
                   side_effect=lambda *args:rejected_copy('seam',*args)):
            QtCore.QTimer.singleShot(100,review)
            accepted = self.owner.open_form_bridge()
        if failures:
            raise failures[0]
        self.assertFalse(accepted)
        self.assertNotIn(marker,self.plotter.actors)
        self.assertTrue(source_actor.GetVisibility())
        self.assertIs(source_actor.GetMapper().GetInput(),source_mesh)
        click(False)
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline)
        self.assertFalse(self.manager.graph_undo)
