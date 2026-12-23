"""A native conic on an already trimmed source routes to the preserving workflow."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import pyvista as pv
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Ellipse
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import ConicSplineTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND, PRESERVE_CONIC_TRIM_ARCHIVE
from UI.model.trim_polynomial_spline_polygon import PRESERVE_SPLINE_TRIM_HOLES
from test_polygonal_spline_offset_holes import model
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area


def fixture():
    graph, source = model()
    graph.set_parameters({'radius': '0.35 mm'})
    plane = Feature.create('Cutout sketch plane', 'datum_plane', {'origin': [0., 0., 8.]})
    hole = Feature.create('Third round hole', 'planar_sketch', {
        'points': {'center': [3.7, 2.1]},
        'entities': [{'type': 'circle', 'center': 'center', 'radius': 'radius'}],
    }, plane.id)
    return graph.inserting(len(graph.features), [plane, hole]), source, hole


class PreservingConicSplineWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_conic_browser_create_edit_failure_undo_and_archive_retain_original_two_holes(self):
        graph, source, hole = fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(480, 380))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        owner.surface_body_scene = SurfaceBodyScene(plotter)
        browser.command_requested.connect(owner.run_browser_command)
        self.addCleanup(browser.command_requested.disconnect)

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        self.addCleanup(setattr, manager, 'timeline_callback', lambda: None)
        manager.install_parametric_graph(graph, reset_history=True)
        refresh()
        manager.show_browser_sketch(hole.id)
        selected = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == hole.id)
        manager.select_scene_target(('profile', selected))
        plotter.show(auto_close=False)
        before = _brep(graph.results[source.id].face)
        menu = browser._object_menu(browser.item_for_object_key(('surface_body', source.id)))
        self.addCleanup(menu.deleteLater)
        action = next(item for item in menu.actions() if item.text() == 'Trim Spline Surface, Keep Existing Holes…')
        preview = 'planar-trim-result-preview'

        def inspect(dialog, *, accept=False):
            self.assertIsInstance(dialog, ConicSplineTrimDialog)
            self.assertIn('existing holes stay unchanged', dialog.note)
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertIn(preview, plotter.actors)
            dialog.operation.setCurrentIndex(dialog.operation.findData('keep'))
            self.assertIsNone(dialog.candidate)
            self.assertIn('must retain every original spline hole', dialog.message.text())
            self.assertNotIn(preview, plotter.actors)
            dialog.operation.setCurrentIndex(dialog.operation.findData('remove'))
            self.assertIsNotNone(dialog.candidate)
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = inspect
        action.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        owner.exec_viewport_tool = lambda dialog: inspect(dialog, accept=True)
        action.trigger()
        committed = manager.parametric_graph
        op = committed.features[-1]
        self.assertEqual(op.kind, CONIC_SPLINE_TRIM_KIND)
        self.assertEqual(op.parameters['profiles'], [profile_reference(committed, hole)])
        self.assertIs(op.parameters[PRESERVE_SPLINE_TRIM_HOLES], True)
        self.assertEqual(feature_dependencies(op), {source.id, hole.id})
        result = committed.results[op.id].face
        self.assertEqual(len(result.inner_wires()), 3)
        self.assertEqual(_brep(committed.results[source.id].face), before)
        types = {BRepAdaptor_Curve2d(wire.edges()[0].wrapped, result.wrapped).GetType()
                 for wire in result.inner_wires() if len(wire.edges()) == 1}
        self.assertEqual(types, {GeomAbs_Circle, GeomAbs_Ellipse})

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'existing-holes-conic-trim.fcad'
            save_snapshot(path, committed.latest_solid, [], [], feature_graph=committed)
            self.assertEqual(archive_version(path), PRESERVE_CONIC_TRIM_ARCHIVE)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.features[-1], op)
        baseline = integrated_area(restored.results[op.id].face)
        self.assertAlmostEqual(integrated_area(committed.results[op.id].face), baseline, places=7)
        previous = restored.to_data()
        with self.assertRaisesRegex(ValueError, 'entire projected conic'):
            restored.set_parameters({'radius': '0.8 mm'})
        self.assertEqual(restored.to_data(), previous)
        self.assertIn(op.id, restored.with_suppression([hole.id], True).blocked)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(op.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(integrated_area(manager.parametric_graph.results[op.id].face), baseline, places=7)
