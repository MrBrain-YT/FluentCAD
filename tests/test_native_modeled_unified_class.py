"""Actual class selector in the Russian native thread editor changes one real node."""
from types import SimpleNamespace
import os
from unittest import TestCase

import pyvista as pv
from PySide6 import QtCore,QtTest,QtWidgets
from UI.main.shell_language import ShellLanguage
from UI.main.solid_detail_dialog import SolidDetailDialog
from UI.model.ActionManager import ActionManager
from UI.model.modeled_unified_class import MODELED_UNIFIED_CLASS,NBS_PITCH_MIDPOINT
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_modeled_unified_class as fixture


class NativeModeledClassTest(TestCase):
    def test_edit_class_only_translates_preview_and_one_undo_redo(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST')!='isolated':
            self.skipTest('Needs isolated native X11 Qt.')
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertEqual(app.platformName(),'xcb')
        graph,cylinder,index,feature=fixture.design()
        graph=graph.inserting(1,[feature])
        baseline=graph.to_data();volume=graph.latest_solid.volume
        plotter=pv.Plotter(off_screen=True,window_size=(720,540))
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        window=QtWidgets.QMainWindow();window.resize(1000,760)
        self.addCleanup(dispose_viewport_test_widget,window)
        language=ShellLanguage(SimpleNamespace(window=window));language.locale='Russian'
        self.addCleanup(app.removeEventFilter,language)
        window.show()
        dialog=SolidDetailDialog(manager,'thread',window,editing=graph.feature_step(feature.id))
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.controls[MODELED_UNIFIED_CLASS].isChecked())
        self.assertEqual(dialog.unified_external_tolerance.currentData(),'2A')
        language.translate_hole_thread_panel(dialog)
        dialog.show();QtTest.QTest.qWait(100)
        self.assertAlmostEqual(dialog.devicePixelRatioF(),float(os.environ['QT_SCALE_FACTOR']))
        self.assertIn('Исторический средний диаметр модели',dialog.external_class_summary.text())
        self.assertIn('5.4496',dialog.external_class_summary.text())
        field=dialog.unified_external_tolerance
        field.setFocus()
        QtTest.QTest.keyClick(field,QtCore.Qt.Key_Down)
        self.assertEqual(field.currentData(),'3A')
        timer=getattr(dialog,'_preview_timer',None)
        if timer is not None:timer.stop()
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertGreater(dialog.result_shape.volume,volume+1.)
        self.assertIn('5.4889',dialog.external_class_summary.text())
        self.assertIn('не аттестация калибром',dialog.external_class_summary.text())
        self.assertEqual(dialog.parameters()[MODELED_UNIFIED_CLASS],NBS_PITCH_MIDPOINT)
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
        dialog.accept()
        manager.install_parametric_graph(dialog.candidate)
        applied=manager.parametric_graph.to_data()
        self.assertEqual(len(manager.graph_undo),1)
        self.assertEqual(manager.parametric_graph.features[-1].id,feature.id)
        self.assertEqual(manager.parametric_graph.features[-1].parameters['tolerance'],'3A')
        self.assertTrue(manager.undo_solid());self.assertEqual(manager.parametric_graph.to_data(),baseline)
        self.assertTrue(manager.redo_solid());self.assertEqual(manager.parametric_graph.to_data(),applied)
