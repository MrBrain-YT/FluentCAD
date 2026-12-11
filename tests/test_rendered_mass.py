"""Center of Mass editor and glyphs on native Qt/VTK views."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import sys
import unittest

import numpy as np
from PySide6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from UI.main.mass_controller import MassController
from UI.main.model_browser import ModelBrowser
from UI.model.mass_analysis import MassBook
from UI.model.multi_view_scene import MultiViewScene
from UI.model.snapshot import load_snapshot, save_snapshot


class RenderedMassTest(unittest.TestCase):
    def setUp(self):
        from test_rendered_measure import RenderedMeasureTest
        RenderedMeasureTest.setUpClass()
        fixture = self.fixture = RenderedMeasureTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.close_active)
        layout = self.layout = fixture.layout
        self.manager = fixture.manager
        self.plotter = fixture.native
        layout.view_controls = SimpleNamespace(viewport_scene=None)
        self.browser = layout.model_browser = ModelBrowser(layout.window)
        self.browser.refresh(self.manager)
        self.controller = layout.mass_analysis = MassController(layout)
        layout.update_tool_state.side_effect = self.controller.refresh
        self.browser.command_requested.connect(layout.run_browser_command)
        self.addCleanup(lambda: self.controller.markers.assign({}))
        self.plotter.show(auto_close=False)

    def commit_by_canvas(self):
        self.assertTrue(self.layout.inspect_solid_analysis('mass'))
        editor = self.layout.active_operation_dialog
        self.assertFalse(editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.fixture.move((0, 0, 1.5))
        self.manager._on_click()
        self.assertEqual(list(editor.indices), [0])
        self.assertTrue(editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        editor.accept()
        return self.controller.book.entries[0]

    def test_scoped_picks_density_preview_and_measure_exact_center(self):
        old = self.manager.project_selection.keys()
        graph = self.manager.parametric_graph
        marked = self.commit_by_canvas()
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertFalse(self.manager.interaction_locked)
        self.assertEqual(self.manager.project_selection.keys(), old)
        self.assertEqual(self.manager.graph_undo, [])
        self.assertIs(self.manager.parametric_graph, graph)
        center, transient = self.controller.markers.points[marked.identity]
        np.testing.assert_allclose(center, self.fixture.center, atol=1e-10)
        self.assertFalse(transient)
        self.assertTrue(self.layout.open_measure())
        measure = self.layout.active_operation_dialog
        self.fixture.move((0., 0., 0.))
        self.manager._on_click()
        self.assertEqual(measure.targets[0].kind, 'vertex')
        np.testing.assert_allclose(measure.targets[0].identity, center, atol=1e-10)
        self.fixture.move((3., 2., 1.5))
        self.manager._on_click()
        self.assertAlmostEqual(measure.measurement.distance_mm, np.linalg.norm((3., 2., 1.5)))
        self.layout.cancel_selection()
        self.assertTrue(self.controller.open(marked.identity))
        editor = self.layout.active_operation_dialog
        self.assertNotIn('Mass:', editor._copy_text)
        editor.density.setChecked(True)
        self.assertFalse(editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        editor.table.cellWidget(0, 1).setValue(2700.)
        self.assertIn('0.0001944 kg', editor._copy_text)
        editor.copy.click()
        self.assertIn('0.0001944 kg', QtWidgets.QApplication.clipboard().text())
        editor.accept()
        self.assertEqual(self.controller.book.find(marked.identity).targets[0].density_kg_m3, 2700.)

    def test_copy_assigned_material_density_produces_mass_without_editing_model(self):
        graph = self.manager.parametric_graph.edit_body_material([0], {'name': 'Alloy', 'density_kg_m3': 2700.})
        self.manager.install_parametric_graph(graph, preserve_camera=True)
        self.assertTrue(self.layout.inspect_solid_analysis('mass'))
        editor = self.layout.active_operation_dialog
        self.assertFalse(editor.material_densities.isEnabled())
        self.fixture.move((0, 0, 1.5))
        self.manager._on_click()
        self.assertTrue(editor.material_densities.isEnabled())
        editor.material_densities.click()
        self.assertTrue(editor.density.isChecked())
        self.assertEqual(editor.table.cellWidget(0, 1).value(), 2700.)
        self.assertIn('0.0001944 kg', editor._copy_text)
        self.assertIs(self.manager.parametric_graph, graph)
        editor.accept()
        self.assertEqual(self.controller.book.entries[0].targets[0].density_kg_m3, 2700.)

    def test_marker_draws_in_every_pane_and_browser_toggle_is_effective(self):
        entry = self.commit_by_canvas()
        scene = self.layout.view_controls.viewport_scene = MultiViewScene(self.plotter)
        self.addCleanup(scene.close)
        scene.set_layout('quad')
        scene.activate('right')
        self.plotter.render()
        marker = self.controller.markers
        self.assertEqual(len(marker._projected), 4)
        image = self.plotter.screenshot()
        for (renderer, identity), (x, y, _) in marker._projected.items():
            self.assertEqual(identity, entry.identity)
            ox, oy = renderer.GetOrigin()
            self.assertGreaterEqual(x, ox)
            self.assertGreaterEqual(y, oy)
            y = image.shape[0] - 1 - int(y)
            x = int(x)
            region = image[y - 3:y + 4, x - 3:x + 4, :3]
            cyan = (region[:, :, 0] < 130) & (region[:, :, 1] > 170) & (region[:, :, 2] > 210)
            self.assertTrue(cyan.any(), (x, y, renderer.GetOrigin(), region))
        row = self.browser._mass_rows[entry.identity]
        row.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertEqual(marker.points, {})
        self.assertIsNone(self.controller.pick())
        row.setCheckState(0, QtCore.Qt.Checked)
        self.assertIn(entry.identity, marker.points)
        self.assertTrue(self.controller.remove(entry.identity))
        self.assertFalse(self.browser._mass_rows)
        self.assertFalse(marker._actors)

    def test_save_reload_and_update_then_stale_without_fallback_guess(self):
        entry = self.commit_by_canvas()
        view = {'mass_analyses': self.controller.snapshot()}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'center.fcad'
            save_snapshot(path, self.manager.current_part, [], [], feature_graph=self.manager.parametric_graph, view=view)
            data = load_snapshot(path, include_view=True)
            self.assertEqual(MassBook.load(data[-1]['mass_analyses']), self.controller.book)
        graph = self.manager.parametric_graph
        first = graph.features[0]
        updated = type(graph).from_data(graph.to_data())
        updated.edit(first.id, parameters={'type': 'box', 'dimensions': [10, 4, 3]})
        self.manager.install_parametric_graph(updated)
        self.browser.refresh(self.manager)
        self.controller.refresh()
        self.assertAlmostEqual(self.controller._results[entry.identity][1].volume_mm3, 120)
        fresh = type(first).create('Other Solid', 'primitive', {'type': 'box', 'dimensions': [10, 4, 3]})
        unrelated = type(graph)([fresh])
        self.manager.install_parametric_graph(unrelated)
        self.browser.refresh(self.manager)
        self.controller.refresh()
        self.assertNotIn(entry.identity, self.controller.markers.points)
        self.assertIn('cannot be resolved', self.browser._mass_rows[entry.identity].toolTip(0))
        self.assertTrue(self.controller.open(entry.identity))
        self.assertIn('Reselect', self.layout.active_operation_dialog.status.text())
        self.layout.cancel_selection()
        self.assertEqual(self.controller.book.entries[0].targets, entry.targets)

    def test_preselection_browser_reselection_and_escape_preserve_model_state(self):
        self.manager.project_selection.select({('body', 0)})
        before = self.manager.project_selection.keys()
        self.assertTrue(self.layout.inspect_solid_analysis('mass'))
        editor = self.layout.active_operation_dialog
        self.assertEqual(list(editor.indices), [0])
        editor.clear_selection()
        self.browser.object_rows['body', 0].setSelected(True)
        self.assertEqual(list(editor.indices), [0])
        self.assertIn('__preview__', self.controller.markers.points)
        self.layout.cancel_selection()
        self.assertIsNone(self.browser.body_target_picker)
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertEqual(self.manager.project_selection.keys(), before)
        self.assertFalse(self.controller.book.entries)
        self.assertFalse(self.controller.markers.points)
