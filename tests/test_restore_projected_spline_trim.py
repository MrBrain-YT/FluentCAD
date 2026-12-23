"""Recover the exact finite parent of new conic and polygon Keep operations."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.main.trim_surface_dialog import RestoreOuterTrimDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.restore_projected_spline_trim import (
    RESTORE_PROJECTED_SPLINE, RESTORE_PROJECTED_SPLINE_ARCHIVE, can_restore_projected_parent,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import RESTORE_OUTER_TRIM_KIND
from UI.model.trim_polynomial_spline_conic import CONIC_SPLINE_TRIM_KIND
from UI.model.trim_polynomial_spline_polygon import PRESERVE_SPLINE_TRIM_HOLES
from test_polygonal_spline_offset_holes import model as holed_model
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_trim_polynomial_spline_conic_dialog import fixture as conic_model
from test_trim_polynomial_spline_dialog import model as polygon_model, profile_reference, trim
from test_trim_polynomial_spline_polygon import integrated_area


def restore(source, trimmed):
    return Feature.create('Restore named finite spline parent', RESTORE_OUTER_TRIM_KIND, {
        RESTORE_PROJECTED_SPLINE: True, 'ancestor_surface_id': source.id,
    }, trimmed.id)


def conic_keep():
    graph, source, sketch = conic_model()
    trimstep = Feature.create('Keep disk', CONIC_SPLINE_TRIM_KIND, {
        'profiles': [profile_reference(graph, sketch)], 'operation': 'keep',
    }, source.id)
    return graph.inserting(len(graph.features), [trimstep]), source, trimstep


def holed_keep():
    graph, source = holed_model()
    plane = Feature.create('Keep region plane', 'datum_plane', {'origin': [0., 0., 9.]})
    sketch = Feature.create('Keep ellipse around both holes', 'planar_sketch', {
        'points': {'c': [4.1, 3.65]},
        'entities': [{'type': 'ellipse', 'center': 'c', 'radius_x': 2.55, 'radius_y': 1.7,
                      'rotation': 36.86989764584402, 'is_closed': True}],
    }, plane.id)
    graph = graph.inserting(len(graph.features), [plane, sketch])
    trimstep = Feature.create('Keep holed ellipse', CONIC_SPLINE_TRIM_KIND, {
        'profiles': [profile_reference(graph, sketch)], 'operation': 'keep', PRESERVE_SPLINE_TRIM_HOLES: True,
    }, source.id)
    return graph.inserting(len(graph.features), [trimstep]), source, trimstep


class RestoreProjectedSplineModelTest(unittest.TestCase):
    def test_rebuild_after_sketch_change_uses_same_finite_brep_and_archive(self):
        graph, source, trimmed = conic_keep()
        selected = restore(source, trimmed)
        after = graph.inserting(len(graph.features), [selected])
        self.assertEqual(feature_dependencies(selected), {source.id, trimmed.id})
        retained = integrated_area(after.results[trimmed.id].face)
        prior = integrated_area(graph.results[source.id].face)
        restored = after.results[selected.id].face
        self.assertEqual(restored.geom_type, cad.GeomType.BSPLINE)
        self.assertFalse(restored.is_same(graph.results[source.id].face))
        self.assertAlmostEqual(integrated_area(restored), prior, places=7)
        self.assertGreater(prior, retained)

        after.set_parameters({'r': '0.85 mm'})
        self.assertGreater(integrated_area(after.results[trimmed.id].face), retained)
        self.assertAlmostEqual(integrated_area(after.results[selected.id].face), prior, places=7)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'restore-finite-parent.fcad'
            save_snapshot(path, after.latest_solid, [], [], feature_graph=after)
            self.assertEqual(archive_version(path), RESTORE_PROJECTED_SPLINE_ARCHIVE)
            *_, reopened = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(reopened.features[-1], selected)
        self.assertAlmostEqual(integrated_area(reopened.results[selected.id].face), prior, places=7)
        self.assertIn(selected.id, reopened.with_suppression([trimmed.id], True).blocked)

    def test_preserved_holes_are_not_erased_and_noop_unrelated_or_remove_does_not_qualify(self):
        graph, source, kept = holed_keep()
        copy = restore(source, kept)
        built = graph.inserting(len(graph.features), [copy])
        before = built.results[source.id].face
        actual = built.results[copy.id].face
        self.assertEqual(len(actual.inner_wires()), 2)
        self.assertEqual(len(before.edges()), len(actual.edges()))
        self.assertGreater(integrated_area(actual), integrated_area(built.results[kept.id].face))
        for wire in before.inner_wires():
            matching = [item for item in actual.inner_wires() if (wire.center()-item.center()).length < 1.e-8]
            self.assertEqual(len(matching), 1)
            self.assertAlmostEqual(matching[0].length, wire.length, places=8)
        with self.assertRaisesRegex(ValueError, 'Choose a projected spline Keep result'):
            graph.inserting(len(graph.features), [restore(source, source)])
        wrong = replace(copy, parameters={**copy.parameters, 'ancestor_surface_id': graph.features[0].id})
        with self.assertRaisesRegex(ValueError, 'saved immediate finite trim source'):
            graph.inserting(len(graph.features), [wrong])

        # Use one graph's persistent IDs rather than equivalent fixture geometry.
        base, source, _plane, sketch = polygon_model()
        remove = trim(base, source, sketch, 'remove')
        graph = base.inserting(len(base.features), [remove])
        self.assertFalse(can_restore_projected_parent(remove, graph))
        with self.assertRaisesRegex(ValueError, 'Choose a projected spline Keep result'):
            graph.inserting(len(graph.features), [restore(source, remove)])

    def test_polygon_keep_also_restores_named_ancestor_instead_of_full_unbounded_chart(self):
        graph, source, _plane, sketch = polygon_model()
        keep = trim(graph, source, sketch, 'keep')
        selected = restore(source, keep)
        after = graph.inserting(len(graph.features), [keep, selected])
        self.assertAlmostEqual(integrated_area(after.results[selected.id].face),
                               integrated_area(after.results[source.id].face), places=7)


class RestoreProjectedSplineBrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_conic_keep_restores_exact_finite_boundary_preview_cancel_and_undo(self):
        graph, source, trimmed = conic_keep()
        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        browser = owner.model_browser = ModelBrowser(owner.window)
        scene = owner.surface_body_scene = SurfaceBodyScene(plotter)
        browser.command_requested.connect(owner.run_browser_command)
        self.addCleanup(lambda: browser.command_requested.disconnect(owner.run_browser_command))

        def refresh():
            owner.sync_surface_bodies()
            browser.refresh(manager)

        manager.timeline_callback = refresh
        self.addCleanup(setattr, manager, 'timeline_callback', lambda: None)
        manager.install_parametric_graph(graph, reset_history=True)
        refresh()
        plotter.show(auto_close=False)
        menu = browser._object_menu(browser.item_for_object_key(('surface_body', trimmed.id)))
        self.addCleanup(menu.deleteLater)
        command = next(item for item in menu.actions() if item.text() == 'Restore Outer Trim as Copy…')
        original_actors = dict(scene.actors)
        preview = 'restore-outer-trim-preview'

        def interact(dialog, *, accept=False):
            self.assertIsInstance(dialog, RestoreOuterTrimDialog)
            self.assertFalse(plotter.actors[preview].GetPickable())
            labels = [label.text() for label in dialog.findChildren(QtWidgets.QLabel)]
            self.assertIn(source.name, labels)
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = interact
        command.trigger()
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(preview, plotter.actors)
        owner.exec_viewport_tool = lambda dialog: interact(dialog, accept=True)
        command.trigger()
        after = manager.parametric_graph
        selected = after.features[-1]
        self.assertEqual(selected.parameters, {RESTORE_PROJECTED_SPLINE: True, 'ancestor_surface_id': source.id})
        self.assertEqual(selected.input_id, trimmed.id)
        for identity, actor in original_actors.items():
            self.assertIs(scene.actors[identity], actor)
        self.assertIn(selected.id, scene.actors)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(selected.id, scene.actors)
        self.assertTrue(manager.redo_solid())
        self.assertIn(selected.id, scene.actors)
        self.assertNotIn(preview, plotter.actors)
