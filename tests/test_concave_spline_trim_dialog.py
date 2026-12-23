"""Concave saved sketch regions route through Browser, native review and archive."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import ConcaveSplineTrimDialog, MultipleConcaveSplineTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from UI.model.trim_polynomial_spline_concave import CONCAVE_SPLINE_TRIM_ARCHIVE, CONCAVE_SPLINE_TRIM_KIND
from test_concave_polynomial_spline_trim import SHAPE
from test_polygonal_spline_range import boxed_surface
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_dialog import profile_reference
from test_trim_polynomial_spline_polygon import integrated_area


def profile_feature(name, values, plane):
    points = {f'p{index}': list(point) for index, point in enumerate(values)}
    path = list(points)
    return Feature.create(name, 'planar_sketch', {
        'points': points, 'entities': [{'type': 'line', 'points': path + path[:1]}],
    }, plane.id)


def fixture():
    stock = _frozen(cad.Solid.extrude(boxed_surface(True), (0., 0., -3.)))
    plane = Feature.create('Sketch plane', 'datum_plane', {'origin': [0., 0., 8.]})
    base = FeatureGraph([stock, plane], {'shoulder': '4.6 mm'})
    caps = base.latest_solid.faces()
    index = max((i for i, cap in enumerate(caps) if cap.geom_type == cad.GeomType.BSPLINE),
                key=lambda i: caps[i].center().Z)
    source = Feature.create('Native face', EXTRACT_SOLID_FACE_KIND,
                            {'face': solid_face_extraction_reference(base, index)}, stock.id)
    points = tuple(('shoulder' if x == 4.6 else x, y) for x, y in SHAPE)
    outline = profile_feature('L-shaped trim', points, plane)
    notch = profile_feature('Pocket inside the notch', ((5.1, 4.2), (6.2, 4.2), (6.2, 5.5), (5.1, 5.5)), plane)
    return base.inserting(len(base.features), [source, outline, notch]), source, outline, notch


class ConcaveSplineTrimGraphTest(unittest.TestCase):
    def test_two_named_profiles_save_and_conflicting_rebuild_rolls_back(self):
        graph, source, outline, notch = fixture()
        cut = Feature.create('Concave Trim', CONCAVE_SPLINE_TRIM_KIND, {
            'profiles': [profile_reference(graph, outline), profile_reference(graph, notch)],
            'operation': 'remove',
        }, source.id)
        committed = graph.inserting(len(graph.features), [cut])
        self.assertEqual(feature_dependencies(cut), {source.id, outline.id, notch.id})
        self.assertIs(committed.results[source.id], graph.results[source.id])
        face = committed.results[cut.id].face
        self.assertEqual(len(face.inner_wires()), 2)
        area = integrated_area(face)
        committed.set_parameters({'shoulder': '4.85 mm'})
        self.assertLess(integrated_area(committed.results[cut.id].face), area)
        frozen = committed.to_data()
        with self.assertRaisesRegex(ValueError, 'certified clearance'):
            committed.set_parameters({'shoulder': '5.2 mm'})
        self.assertEqual(committed.to_data(), frozen)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'native-concave.fcad'
            save_snapshot(path, committed.latest_solid, [], [], feature_graph=committed)
            self.assertEqual(archive_version(path), CONCAVE_SPLINE_TRIM_ARCHIVE)
            *_, loaded = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(loaded.features[-1], cut)
        self.assertAlmostEqual(integrated_area(loaded.results[cut.id].face),
                               integrated_area(committed.results[cut.id].face), places=6)
        self.assertIn(cut.id, loaded.with_suppression([notch.id], True).blocked)
        with self.assertRaisesRegex(ValueError, 'at least one closed, concave'):
            loaded.replacing(replace(cut, parameters={**cut.parameters, 'profiles': cut.parameters['profiles'][1:]}))


class ConcaveSplineTrimViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_multi_picker_routes_concave_then_single_timeline_edit(self):
        graph, source, outline, notch = fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(470, 370))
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

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        self.addCleanup(setattr, manager, 'timeline_callback', lambda: None)
        manager.install_parametric_graph(graph, reset_history=True)
        refresh()
        for sketch in (notch, outline):
            manager.show_browser_sketch(sketch.id)
            at = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == sketch.id)
            manager.select_scene_target(('profile', at), extend=True)
        plotter.show(auto_close=False)
        menu = browser._object_menu(browser.item_for_object_key(('surface_body', source.id)))
        self.addCleanup(menu.deleteLater)
        command = next(item for item in menu.actions() if item.text() == 'Trim Spline Surface with Sketch…')
        preview = 'planar-trim-result-preview'

        def interact(dialog, *, accept=False, keep=False):
            self.assertIsInstance(dialog, MultipleConcaveSplineTrimDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertEqual(dialog.profile.item(0).text(), outline.name)
            self.assertEqual(dialog.profile.item(1).text(), notch.name)
            if keep:
                dialog.profile.item(1).setCheckState(QtCore.Qt.Unchecked)
                dialog.operation.setCurrentIndex(dialog.operation.findData('keep'))
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertFalse(plotter.actors[preview].GetPickable())
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = interact
        command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        owner.exec_viewport_tool = lambda dialog: interact(dialog, accept=True)
        command.trigger()
        built = manager.parametric_graph
        feature = built.features[-1]
        self.assertEqual(feature.kind, CONCAVE_SPLINE_TRIM_KIND)
        self.assertEqual(len(built.results[feature.id].face.inner_wires()), 2)
        manager.clear_scene_selection()
        owner.exec_viewport_tool = lambda dialog: interact(dialog, accept=True, keep=True)
        self.assertTrue(owner.edit_feature_settings(feature))
        edited = manager.parametric_graph
        self.assertEqual(edited.features[-1].id, feature.id)
        self.assertEqual(len(edited.results[feature.id].face.inner_wires()), 0)
        self.assertGreaterEqual(len(edited.results[feature.id].face.edges()), 6)
        owner.exec_viewport_tool = lambda dialog: self.assertIsInstance(dialog, ConcaveSplineTrimDialog)
        self.assertFalse(owner.edit_feature_settings(edited.features[-1]))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.results[feature.id].face.inner_wires()), 2)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, manager.parametric_graph.results)
        self.assertNotIn(preview, plotter.actors)
