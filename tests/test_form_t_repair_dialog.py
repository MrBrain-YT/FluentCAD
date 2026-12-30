"""Offscreen integration through the real T-mesh dialog and its editor history."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6 import QtWidgets
from vtkmodules.vtkRenderingCore import vtkActor

from UI.main.form_t_mesh_dialog import open_t_mesh
from UI.main.form_t_mesh_editor_input import TMeshInput
from UI.main.shell_language import ShellLanguage
from UI.model.form_plane import form_chart
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH as MESH, create_t_mesh
from UI.model.freeform_surface_thicken import FREEFORM_THICKEN_KIND
from test_form_plane_t_mesh import base
from test_form_t_repair import graph_for, small_mesh
import test_form_t_editor_dialog as hosted


class TMeshRepairDialogTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def invoke(self, args, scenario, *, units='mm', accepted=False):
        graph, step = graph_for(args)
        before = graph.to_data()
        plotter = SimpleNamespace(actors={}, render=Mock())

        def add_mesh(mesh, name, **kwargs):
            self.assertGreater(mesh.n_points, 0)
            actor = vtkActor()
            plotter.actors[name] = actor
            return actor

        def remove_actor(actor, **kwargs):
            key = next(k for k, item in plotter.actors.items() if item is actor)
            del plotter.actors[key]

        plotter.add_mesh, plotter.remove_actor = add_mesh, remove_actor
        manager = SimpleNamespace(parametric_graph=graph, plotter=plotter, active_component_occurrence=None,
                                  document_units=units, refresh_camera_clipping=Mock(), install_parametric_graph=Mock())
        owner = SimpleNamespace(action_manager=manager, window=None, surface_body_scene=None, report_status=Mock(),
                                _direct_model_allowed=lambda: True, _model_edit_baseline=lambda *_: lambda: True)
        language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, language)
        owner.shell_language = language
        language.locale = 'Russian'

        def run(_, dialog):
            self.dialog, self.manager = dialog, manager
            self.pointer = dialog.findChild(TMeshInput)
            self.panel = self.pointer.panel
            self.assertEqual(self.panel.tabs.tabText(2), 'Проверка')
            self.detail = dialog.findChild(QtWidgets.QLabel, 'tMeshDiagnostics')
            self.width = dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshThickness')
            self.body = dialog.findChild(QtWidgets.QPushButton, 'finishTMeshBody')
            self.repair = dialog.findChild(QtWidgets.QPushButton, 'repairTMesh')
            self.check = dialog.findChild(QtWidgets.QPushButton, 'diagnoseTMesh')
            scenario()
            self.assertEqual(graph.to_data(), before)
            manager.install_parametric_graph.assert_not_called()
            return dialog.result()

        with patch('UI.main.form_t_mesh_dialog.run_viewport_tool', side_effect=run):
            self.assertEqual(open_t_mesh(owner, edit_id=step.id), accepted, owner.report_status.call_args)
        self.assertFalse(plotter.actors)
        if not accepted:
            manager.install_parametric_graph.assert_not_called()
            return
        installed = manager.install_parametric_graph.call_args.args[0]
        manager.install_parametric_graph.assert_called_once_with(installed, allow_empty=True, preserve_camera=True)
        return installed

    def test_numeric_rejection_repair_preview_undo_redo_and_cancel(self):
        args = small_mesh()
        key, = form_chart(args).t_mesh.junctions

        def scenario():
            panel = self.panel
            panel.select((key,))
            original = panel.preview.sites[key]
            panel.vectors[0].setValue(80.)
            panel.move.click()
            self.assertFalse(panel.keep.isHidden())
            self.assertEqual(panel.preview.sites[key], original)
            panel.tabs.setCurrentIndex(2)
            self.check.click()
            self.assertIn(str(key), self.detail.text())
            self.assertIn('0,85', self.detail.text())
            self.width.setValue(.2)
            self.body.click()
            self.assertNotEqual(self.dialog.result(), QtWidgets.QDialog.Accepted)
            self.repair.click()
            self.assertTrue(panel.keep.isHidden(), self.detail.text())
            self.assertIn('%', self.detail.text())
            fixed = panel.preview.sites[key]
            self.assertNotEqual(fixed, original)
            self.assertLess(panel.preview.chart.projection_bound, .85)
            panel.undo.click()
            self.assertEqual(panel.preview.sites[key], original)
            panel.redo.click()
            self.assertEqual(panel.preview.sites[key], fixed)
            self.dialog.reject()

        self.invoke(args, scenario)

    def test_released_drag_repair_and_atomic_symmetric_body_in_document_units(self):
        args = small_mesh('v')
        key, = form_chart(args).t_mesh.junctions

        def scenario():
            self.panel.select((key,))
            self.pointer.on_drag([0., 0., 160.], True)
            self.assertFalse(self.panel.keep.isHidden())
            self.repair.click()
            self.assertTrue(self.panel.keep.isHidden(), self.detail.text())
            self.panel.tabs.setCurrentIndex(2)
            self.width.setValue(.02)
            self.dialog.findChild(QtWidgets.QCheckBox, 'tMeshSymmetric').setChecked(True)
            self.check.click()
            self.assertIn('Предел', self.detail.text())
            self.repair.click()
            self.assertIn('%', self.detail.text())
            self.check.click()
            self.assertIn('зависимости проверены', self.detail.text())
            self.body.click()
            self.assertEqual(self.dialog.result(), QtWidgets.QDialog.Accepted, self.detail.text())

        result = self.invoke(args, scenario, units='cm', accepted=True)
        _, mesh, surface, wall = result.features
        self.assertTrue(mesh.parameters[MESH]['offsets_xyz'])
        self.assertEqual((surface.input_id, surface.kind), (mesh.id, FORM_PLANE_OUTPUT_KIND))
        self.assertEqual((wall.input_id, wall.kind), (surface.id, FREEFORM_THICKEN_KIND))
        self.assertEqual(wall.parameters, {'base_id': None, 'thickness': .2, 'symmetric': True})
        self.assertTrue(result.latest_solid.is_valid)
        self.assertGreater(result.latest_solid.volume, 0.)

    def test_rejected_face_transform_uses_every_selected_anchor(self):
        def scenario():
            panel = self.panel
            panel.kind.setCurrentIndex(panel.kind.findData('face'))
            face = next(ring for ring in panel.items if len(ring) > 4)
            panel.select(face)
            original = panel.preview.sites.copy()
            panel.angle.setValue(170.)
            panel.factor.setValue(2.)
            panel.vectors[2].setValue(.2)
            panel.move.click()
            self.assertFalse(panel.keep.isHidden())
            self.repair.click()
            self.assertTrue(panel.keep.isHidden(), self.detail.text())
            self.assertEqual(panel.selection, (face,))
            for key, point in original.items():
                self.assertEqual(panel.preview.sites[key] != point, key in face)
            self.dialog.reject()

        self.invoke(small_mesh(), scenario)

    def test_touching_insert_preview_then_linked_surface(self):
        args = create_t_mesh(base(), [{'axis': 'u', 'at': .22, 'from': 0., 'to': 1/6}])

        def scenario():
            panel = self.panel
            panel.axis.setCurrentIndex(panel.axis.findData('u'))
            panel.station.setValue(22.)
            panel.start.setCurrentIndex(panel.start.findData(1/6))
            panel.stop.setCurrentIndex(panel.stop.findData(2/6))
            self.assertTrue(panel.insert.isEnabled())
            panel.insert.click()
            self.assertFalse(panel.keep.isHidden())
            self.repair.click()
            self.assertTrue(panel.keep.isHidden(), self.detail.text())
            self.assertEqual(panel.segments, [{'axis': 'u', 'at': .22, 'from': 0., 'to': 2/6}])
            buttons = self.dialog.findChild(QtWidgets.QDialogButtonBox)
            role = QtWidgets.QDialogButtonBox.ButtonRole.ActionRole
            next(b for b in buttons.buttons() if buttons.buttonRole(b) == role).click()

        result = self.invoke(args, scenario, accepted=True)
        self.assertEqual(result.features[-1].kind, FORM_PLANE_OUTPUT_KIND)
        self.assertIsNone(result.latest_solid)

    def test_changed_context_blocks_check_repair_and_body(self):
        def scenario():
            self.width.setValue(.1)
            self.manager.document_units = 'cm'
            for button in (self.check, self.repair, self.body):
                button.click()
                self.assertEqual(self.detail.text(), self.panel.tr('The model changed while editing the surface.'))
            self.dialog.reject()

        self.invoke(small_mesh(), scenario)


class HostedTMeshRepairTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    setUp = hosted.EditorDialogTest.setUp
    setup_graph = hosted.EditorDialogTest.setup_graph
    choice = hosted.EditorDialogTest.choice
    invoke = hosted.EditorDialogTest.invoke

    def test_edit_finish_and_wall_are_one_real_undo(self):
        graph, _, step = self.setup_graph(small_mesh())
        key, = form_chart(step.parameters).t_mesh.junctions
        before = graph.to_data()

        def scenario(dialog, buttons):
            self.choice(dialog.findChild(QtWidgets.QComboBox, 'tMeshAnchor'), key)
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshZDelta').setValue(.15)
            dialog.findChild(QtWidgets.QPushButton, 'moveTMeshAnchor').click()
            dialog.findChild(QtWidgets.QTabWidget, 'tMeshTabs').setCurrentIndex(2)
            dialog.findChild(QtWidgets.QDoubleSpinBox, 'tMeshThickness').setValue(.3)
            create = dialog.findChild(QtWidgets.QPushButton, 'finishTMeshBody')
            self.assertTrue(create.isVisible())
            self.assertTrue(create.isEnabled())
            create.click()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted,
                             dialog.findChild(QtWidgets.QLabel, 'tMeshDiagnostics').text())

        self.invoke(step, scenario, regular=False, accepted=True)
        applied = self.manager.parametric_graph
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.current_part.is_valid)
        self.assertEqual(applied.features[-1].kind, FREEFORM_THICKEN_KIND)
        self.assertEqual(applied.feature_step(step.id).parameters[MESH]['offsets_xyz'][0]['delta'][-1], .15)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertIsNone(self.manager.current_part)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), applied.to_data())
        self.assertTrue(self.manager.current_part.is_valid)
