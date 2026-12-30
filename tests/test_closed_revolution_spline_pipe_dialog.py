"""The Russian native Pipe chooser exposes a complete certified closed branch."""
from unittest import TestCase
from PySide6 import QtTest,QtWidgets,QtCore
from UI.main.pipe_dialog import PipeDialog
from UI.main.shell_language import ShellLanguage
from UI.model.sketch_pipe import NATIVE_CLOSED_SPLINE_PIPE_PATH,NATIVE_PERIODIC_TRIM_PIPE_PATH
import test_sketch_scene_constraints as viewport_fixture
from test_closed_revolution_spline_pipe import design


class ClosedRevolutionSplinePipeDialogTest(TestCase):
    def test_russian_chooser_previews_complete_hollow_tube_and_keeps_original_on_cancel(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,source,target,sketch,move,receiving,edge,path=design()
        manager,_=viewport_fixture.SketchSceneConstraintsTest.viewport(self,sketch,graph)
        manager.sketch_editing=False;manager.history_edit_id=None
        owner=type('Host',(),{'window':QtWidgets.QWidget()})();self.addCleanup(owner.window.deleteLater)
        language=ShellLanguage(owner);language.locale='Russian';self.addCleanup(app.removeEventFilter,language)
        panel=PipeDialog(manager,owner.window,translate=language.text)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget,panel);self.addCleanup(panel.reject)
        panel.show();baseline=graph.to_data()
        panel.sketch.setCurrentIndex(panel.sketch.findData(sketch.id))
        index=panel.section_path.findData([path]);self.assertGreater(index,0);panel.section_path.setCurrentIndex(index)
        self.assertIn('Замкнутая ветвь B-сплайна',panel.section_path.currentText());self.assertFalse(panel.expand_tangent.isEnabled())
        panel.size.setValue(.08);panel.percent.setValue(50.);panel.refresh()
        self.assertFalse(panel.ok.isEnabled());self.assertIn('полный замкнутый путь',panel.message.text())
        panel.percent.setValue(100.);panel.hollow.setChecked(True);panel.thickness.setValue(.012);panel.reverse.setChecked(True);panel.refresh()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text());self.assertIn('100%',panel.percent.toolTip());self.assertTrue(panel.feature.parameters[NATIVE_CLOSED_SPLINE_PIPE_PATH]);self.assertNotIn(NATIVE_PERIODIC_TRIM_PIPE_PATH,panel.feature.parameters)
        self.assertEqual(panel.feature.parameters['path'],[path]);self.assertEqual(graph.to_data(),baseline)
        self.assertTrue(panel.candidate.results[panel.feature.id].is_valid)
        self.assertIsNotNone(panel.preview);self.assertFalse(panel.preview.GetPickable())
        panel.reject();self.assertEqual(panel.result(),QtWidgets.QDialog.Rejected)
        self.assertEqual(manager.parametric_graph.to_data(),baseline);self.assertFalse(manager.graph_undo)
