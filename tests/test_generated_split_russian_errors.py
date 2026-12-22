"""Russian split panels retain exact model modes and localize invalid previews."""
from types import SimpleNamespace
import unittest

from PySide6 import QtWidgets
import pyvista as pv

from UI.main.shell_language import ShellLanguage
from UI.main.split_body_dialog import SplitBodyDialog
from UI.main.split_face_dialog import SplitFaceDialog
from UI.model.ActionManager import ActionManager
from test_generated_split_projection import fixture
from test_spline_range_split_body import graph_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


class GeneratedSplitRussianErrorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def manager(self,graph):
        owner=SimpleNamespace(window=QtWidgets.QWidget())
        self.addCleanup(owner.window.deleteLater)
        language=ShellLanguage(owner)
        language.locale='Russian'
        self.addCleanup(self.app.removeEventFilter,language)
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        return manager,language

    def test_split_body_finite_failure_has_russian_explanation_and_valid_extension_recovers(self):
        graph,base,trim,step=graph_fixture()
        manager,language=self.manager(graph)
        original=graph.to_data()
        panel=SplitBodyDialog(manager,translate=language.text)
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.target=0
        panel.pick_mode=None
        panel.plane.setCurrentIndex(panel.plane.findData(step.parameters['surface_tool']))
        panel.extend.setChecked(False)
        panel.update_preview()
        self.assertIsNone(panel.result_shape)
        self.assertEqual(panel.message.text(),'Ограниченная поверхность не разделяет выбранное тело на замкнутые объёмы.')
        panel.extend.setChecked(True)
        panel.update_preview()
        self.assertIsNotNone(panel.result_shape)
        self.assertEqual(panel.feature_parameters(graph.body_names[base.id]),step.parameters)
        panel.reject()
        self.assertEqual(manager.parametric_graph.to_data(),original)

    def test_reverse_vector_error_is_localized_without_changing_reviewed_geometry(self):
        graph,base,index,step=fixture()
        manager,language=self.manager(graph)
        panel=SplitFaceDialog(manager,translate=language.text)
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.face_indices={index}
        panel.selected_tools=list(step.parameters['tools'])
        panel.projection.setCurrentIndex(panel.projection.findData('vector'))
        panel.vector.setCurrentIndex(panel.vector.findData(step.parameters['split_axis']))
        panel.exact_projected.setChecked(True)
        panel.reverse_vector.setChecked(False)
        panel.update_preview()
        self.assertIsNone(panel.result_shape)
        self.assertIn('Выбранный вектор направлен от ограниченной поверхности выдавливания.',panel.message.text())
        panel.reverse_vector.setChecked(True)
        panel.update_preview()
        self.assertIsNotNone(panel.result_shape)
        self.assertEqual(panel.feature_parameters(graph.body_names[base.id]),step.parameters)
        panel.reject()
        self.assertIs(manager.parametric_graph,graph)
