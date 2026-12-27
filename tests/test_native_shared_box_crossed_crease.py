"""Viewport double-click selects the crossing cage loop and previews the correct crease."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.form_shared_box_dialog import open_shared_form_box
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_plane import form_pick_sites
from UI.model.form_shared_box import (
    SHARED_CROSSED_CREASES, SHARED_LOCAL_CREASE, shared_box_chart, shared_crease_records, shared_face_chart,
)
from test_planar_elliptic_point_viewport import viewport_position
from test_shared_box_crossed_creases import design
from test_shared_box_local_crease import design as local_design


class NativeSharedBoxCrossedCreaseTest(TestCase):
    def test_crossed_crease_click_keeps_selected_native_loop_and_one_undo(self):
        self.exercise()

    def exercise(self, *, local=False):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Needs the isolated X11 desktop.')
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName()!='xcb':
            self.skipTest('Needs native Qt/VTK X11.')
        temporary=Path(self.enterContext(TemporaryDirectory()))
        prefs=QtCore.QSettings(str(temporary/'prefs.ini'),QtCore.QSettings.IniFormat)
        prefs.setValue('recovery_on_start',False)
        window,central=QtWidgets.QMainWindow(),QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings',return_value=prefs):
            owner=LayoutManager(window,central)
        owner.shell_language.configure('Russian',True)
        owner.recovery.timer.stop()
        window.setCentralWidget(central)
        window.resize(1150,760)
        window.show()
        window.activateWindow()
        self.addCleanup(owner.plotter.close)
        self.addCleanup(window.close)
        self.addCleanup(owner.recovery.timer.stop)
        self.assertAlmostEqual(window.devicePixelRatioF(),float(os.environ['QT_SCALE_FACTOR']))

        if local:
            base,expected=local_design()
            marker,kind,selection=SHARED_LOCAL_CREASE,'u_edge',(2,1)
        else:
            _,_,base,expected=design()
            marker,kind,selection=SHARED_CROSSED_CREASES,'v_edge',(1,2)
        feature=Feature.create('Проверяемая общая форма','form_box',base)
        graph=FeatureGraph([feature])
        manager=owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        plotter=owner.plotter
        chart=shared_box_chart(base)
        site=dict(form_pick_sites(shared_face_chart(chart,5),kind))[selection]
        errors=[]

        def drive():
            pane=owner.panel_inputs.active_dialog
            try:
                mode=pane.findChild(QtWidgets.QComboBox,'sharedFormSelection')
                mode.setCurrentIndex(mode.findData(kind))
                action=pane.findChild(QtWidgets.QPushButton,'sharedFormLocalCrease' if local else 'sharedFormCrease')
                self.assertFalse(action.isEnabled())
                plotter.camera_position=[(14.,11.,90.),(14.,11.,0.),(0.,1.,0.)]
                plotter.camera.parallel_projection=True
                plotter.camera.parallel_scale=21.
                plotter.reset_camera_clipping_range()
                plotter.render()
                QtTest.QTest.qWait(100)
                position=viewport_position(plotter,site)
                self.assertIsNotNone(position)
                desktop=plotter.mapToGlobal(QtCore.QPoint(*position))
                self.assertIs(app.widgetAt(desktop),plotter)
                QtTest.QTest.mouseDClick(plotter,QtCore.Qt.LeftButton,pos=QtCore.QPoint(*position))
                QtTest.QTest.qWait(90)
                self.assertEqual(mode.currentData(),'u_loop' if local else 'v_loop')
                self.assertTrue(action.isEnabled(),action.toolTip())
                pane.findChild(QtWidgets.QDoubleSpinBox,'sharedFormCreaseStrength').setValue(21. if local else -11.)
                if local:
                    carrier=pane.findChild(QtWidgets.QComboBox,'sharedFormLocalCreaseCarrier')
                    index=next(i for i in range(carrier.count()) if carrier.itemData(i)==(0,4))
                    carrier.setCurrentIndex(index)
                action.click()
                if not local:
                    combo=pane.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
                    record=shared_crease_records(expected)[0]
                    self.assertEqual(combo.currentData(),(record['axis'],record['at']))
                target=plotter.actors['shared-form-box-crease-removal-target']
                self.assertFalse(target.GetPickable())
                self.assertEqual(target.GetMapper().GetInput().GetNumberOfLines(),2 if local else 4)
                self.assertIs(manager.parametric_graph,graph)
                host,_,buttons=owner.operation_panel.hosted_buttons
                self.assertIs(host,pane)
                buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            except Exception as exc:
                errors.append(exc)
                if pane is not None:
                    pane.reject()

        QtCore.QTimer.singleShot(110,drive)
        result=open_shared_form_box(owner,edit_id=feature.id)
        if errors:
            raise errors[0]
        self.assertTrue(result)
        edited=manager.parametric_graph.feature_step(feature.id)
        self.assertEqual(edited.parameters[marker],expected[marker])
        self.assertNotIn('shared-form-box-crease-removal-target',plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
