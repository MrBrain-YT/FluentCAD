"""Keep previous native holes through Browser trim, Timeline and save/reopen."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import PolynomialSplineTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.trim_polynomial_spline_polygon import (
    PRESERVE_SPLINE_TRIM_HOLES, PRESERVE_SPLINE_TRIM_HOLES_ARCHIVE, TRIM_POLYNOMIAL_POLYGON_KIND,
)
from test_polygonal_spline_offset_holes import model as holed_model
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_dialog import profile_reference, trim
from test_trim_polynomial_spline_polygon import integrated_area


def model():
    graph, source = holed_model()
    plane = Feature.create('Tool plane', 'datum_plane', {'origin': [0., 0., 8.]})
    sketch = Feature.create('Clear of original holes', 'planar_sketch', {
        'points': {'a': [3.7, 2.], 'b': [4.4, 2.], 'c': [4.4, 2.6], 'd': [3.7, 2.6]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
    }, plane.id)
    return graph.inserting(len(graph.features), [plane, sketch]), source, sketch


class PreserveSplineTrimGraphTest(unittest.TestCase):
    def test_archive_records_requested_preservation_instead_of_inferring_during_rebuild(self):
        graph, source, sketch = model()
        regular = trim(graph, source, sketch)
        with self.assertRaisesRegex(ValueError, 'without holes'):
            graph.inserting(len(graph.features), [regular])
        marked = replace(regular, parameters={**regular.parameters, PRESERVE_SPLINE_TRIM_HOLES: True})
        built = graph.inserting(len(graph.features), [marked])
        self.assertEqual(feature_dependencies(marked), {source.id, sketch.id})
        previous = _brep(built.results[source.id].face)
        trim_face = built.results[marked.id].face
        self.assertTrue(trim_face.is_valid)
        self.assertEqual(len(trim_face.inner_wires()), 3)
        self.assertEqual(_brep(graph.results[source.id].face), previous)

        with TemporaryDirectory() as directory:
            file = Path(directory) / 'preserve-exact-holes.fcad'
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), PRESERVE_SPLINE_TRIM_HOLES_ARCHIVE)
            *_, restored = load_snapshot(file, include_feature_graph=True)
        self.assertEqual(restored.features[-1], marked)
        restored_face = restored.results[marked.id].face
        self.assertEqual(len(restored_face.inner_wires()), 3)
        self.assertAlmostEqual(integrated_area(restored_face), integrated_area(trim_face), places=6)
        with self.assertRaisesRegex(ValueError, 'Choose one profile'):
            built.replacing(replace(marked, parameters={**marked.parameters, PRESERVE_SPLINE_TRIM_HOLES: 'true'}))


class PreserveSplineTrimBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_sets_preserve_flag_and_failed_keep_does_not_delete_holes(self):
        graph, source, sketch = model()
        plotter = pv.Plotter(off_screen=True, window_size=(470, 370))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        browser.command_requested.connect(owner.run_browser_command)
        self.addCleanup(browser.command_requested.disconnect)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        self.addCleanup(setattr, manager, 'timeline_callback', lambda: None)
        self.assertIsNot(manager.install_parametric_graph(graph, reset_history=True), False)
        refresh()
        manager.show_browser_sketch(sketch.id)
        at = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == sketch.id)
        manager.select_scene_target(('profile', at))
        plotter.show(auto_close=False)
        menu = browser._object_menu(browser.item_for_object_key(('surface_body', source.id)))
        self.addCleanup(menu.deleteLater)
        item = next(item for item in menu.actions() if item.text() == 'Trim Spline Surface, Keep Existing Holes…')
        self.assertNotIn('Trim Spline Surface with Sketch…', [action.text() for action in menu.actions()])
        preview = 'planar-trim-result-preview'

        def review(dialog, *, commit):
            self.assertIsInstance(dialog, PolynomialSplineTrimDialog)
            self.assertIn('existing holes stay unchanged', dialog.note)
            self.assertIsNotNone(dialog.candidate)
            self.assertIn(preview, plotter.actors)
            dialog.operation.setCurrentIndex(dialog.operation.findData('keep'))
            self.assertIsNone(dialog.candidate)
            self.assertIn('must retain every original', dialog.message.text())
            self.assertNotIn(preview, plotter.actors)
            dialog.accept()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            dialog.operation.setCurrentIndex(dialog.operation.findData('remove'))
            self.assertIsNotNone(dialog.candidate)
            dialog.accept() if commit else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = lambda dialog: review(dialog, commit=False)
        item.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        owner.exec_viewport_tool = lambda dialog: review(dialog, commit=True)
        item.trigger()
        built = manager.parametric_graph
        step = built.features[-1]
        self.assertEqual(step.kind, TRIM_POLYNOMIAL_POLYGON_KIND)
        self.assertEqual(step.parameters['profiles'], [profile_reference(built, sketch)])
        self.assertTrue(step.parameters[PRESERVE_SPLINE_TRIM_HOLES])
        self.assertEqual(len(built.results[step.id].face.inner_wires()), 3)
        self.assertEqual(len(built.results[source.id].face.inner_wires()), 2)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 3)
        self.assertNotIn(preview, plotter.actors)
