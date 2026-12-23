"""Saved circular cutters route to the native spline conic operation."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import pyvista as pv
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.GeomAbs import GeomAbs_Ellipse
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import ConicSplineTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_ARCHIVE, CONIC_SPLINE_TRIM_KIND
from test_polygonal_spline_range_dialog import model as native_model
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area


def fixture():
    graph, source = native_model()
    graph.set_parameters({'r': '0.65 mm'})
    plane = Feature.create('Circle plane', 'datum_plane', {'origin': [0., 0., 9.]})
    sketch = Feature.create('Round cutout', 'planar_sketch', {
        'points': {'center': [4.2, 3.7]},
        'entities': [{'type': 'circle', 'center': 'center', 'radius': 'r'}],
    }, plane.id)
    graph = graph.inserting(len(graph.features), [plane, sketch])
    return graph, source, sketch


class SplineConicGraphTest(unittest.TestCase):
    def test_archived_shape_is_native_with_live_sketch_dimension(self):
        graph, source, sketch = fixture()
        reference = profile_reference(graph, sketch)
        cut = Feature.create('Projected Round Trim', CONIC_SPLINE_TRIM_KIND, {
            'profiles': [reference], 'operation': 'remove',
        }, source.id)
        built = graph.inserting(len(graph.features), [cut])
        self.assertEqual(feature_dependencies(cut), {source.id, sketch.id})
        self.assertIs(built.results[source.id], graph.results[source.id])
        before = integrated_area(built.results[cut.id].face)
        built.set_parameters({'r': '0.9 mm'})
        smaller = integrated_area(built.results[cut.id].face)
        self.assertLess(smaller, before)
        baseline = built.to_data()
        with self.assertRaisesRegex(ValueError, 'entire projected conic'):
            built.set_parameters({'r': '2.5 mm'})
        self.assertEqual(built.to_data(), baseline)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'trim-with-round-hole.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(path), CONIC_SPLINE_TRIM_ARCHIVE)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.features[-1], cut)
        face = restored.results[cut.id].face
        edge = face.inner_wires()[0].edges()[0]
        self.assertEqual(BRepAdaptor_Curve2d(edge.wrapped, face.wrapped).GetType(), GeomAbs_Ellipse)
        self.assertAlmostEqual(integrated_area(face), smaller, places=7)
        self.assertIn(cut.id, restored.with_suppression([sketch.id], True).blocked)
        stale = replace(cut, parameters={**cut.parameters, 'profiles': [{**reference, 'profile_key': 'missing'}]})
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            restored.replacing(stale)


class SplineConicViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_generic_spline_trim_opens_conic_dialog_and_keeps_stable_edit_kind(self):
        graph, source, sketch = fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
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
        manager.show_browser_sketch(sketch.id)
        at = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == sketch.id)
        manager.select_scene_target(('profile', at))
        plotter.show(auto_close=False)
        menu = browser._object_menu(browser.item_for_object_key(('surface_body', source.id)))
        self.addCleanup(menu.deleteLater)
        command = next(item for item in menu.actions() if item.text() == 'Trim Spline Surface with Sketch…')
        preview = 'planar-trim-result-preview'

        def review(dialog, *, keep=False, commit=False):
            self.assertIsInstance(dialog, ConicSplineTrimDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            dialog.operation.setCurrentIndex(dialog.operation.findData('keep' if keep else 'remove'))
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertFalse(plotter.actors[preview].GetPickable())
            dialog.accept() if commit else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = review
        command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        owner.exec_viewport_tool = lambda dialog: review(dialog, commit=True)
        command.trigger()
        built = manager.parametric_graph
        step = built.features[-1]
        self.assertEqual(step.kind, CONIC_SPLINE_TRIM_KIND)
        self.assertEqual(step.parameters['profiles'], [profile_reference(built, sketch)])
        self.assertEqual(len(built.results[step.id].face.inner_wires()), 1)
        manager.clear_scene_selection()
        operator_menu = browser._object_menu(browser.item_for_object_key(('surface_body', step.id)))
        self.addCleanup(operator_menu.deleteLater)
        edit = next(item for item in operator_menu.actions() if item.text() == 'Edit Spline Conic Trim…')
        owner.exec_viewport_tool = lambda dialog: review(dialog, keep=True, commit=True)
        edit.trigger()
        result = manager.parametric_graph
        self.assertEqual(result.features[-1].kind, CONIC_SPLINE_TRIM_KIND)
        self.assertEqual(result.features[-1].id, step.id)
        self.assertEqual(len(result.results[step.id].face.edges()), 1)
        self.assertEqual(len(result.results[step.id].face.inner_wires()), 0)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()), 1)
        self.assertNotIn(preview, plotter.actors)
