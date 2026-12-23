"""Checked translations retain named downstream bodies through a live reprojection."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import describe_body
from UI.model.feature_graph import Feature
from UI.model.sketch_plane_preview import SketchPlanePreview
from UI.model.sketch_redefine_plane import _overlap, redefine_sketch_plane
from UI.model.sketch_reprojected_moves import _verify_placement
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_prism_review import projected_disks


def append_move(graph, parent, name, translation, **args):
    step = Feature.create(name, 'move', {'translation': list(translation), **args}, parent.id)
    return graph.inserting(len(graph.features), [step]), step


def reproject(graph, sketch, target, *, live=True):
    return redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=live)


def assert_body(test, expected, actual):
    test.assertAlmostEqual(expected.volume, actual.volume)
    test.assertLess((expected.center() - actual.center()).length, 2.e-8)
    test.assertAlmostEqual(_overlap(expected, actual, 'volume'), expected.volume, places=7)


class ProjectedMoveHistoryTest(unittest.TestCase):
    def test_two_translations_preserve_selected_slots_parameter_and_archive(self):
        graph, sketch, target, tool = projected_disks({}, hole=True, second=False)
        graph.set_parameters({**graph.parameters, 'shiftX': '4 mm'})
        names = graph.body_names[tool.id]
        graph, first = append_move(graph, tool, 'Move only the ring', ('shiftX', 0., 0.),
                                   body_targets=[names[0]], copy=False)
        graph, last = append_move(graph, first, 'Then move both bodies', (0., -3., 1.))
        original = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'shares or references'):
            reproject(graph, sketch, target, live=False)
        plan = reproject(graph, sketch, target)
        self.assertEqual(graph.to_data(), original)
        self.assertEqual(plan.graph.latest_solid_id, last.id)
        self.assertEqual(tuple(move.identifier for move in plan.retained_moves), (first.id, last.id))
        self.assertEqual(tuple(move.targets for move in plan.retained_moves), ((names[0],), tuple(names)))
        self.assertEqual(tuple(move.translation for move in plan.retained_moves), ((4., 0., 0.), (0., -3., 1.)))
        self.assertEqual(plan.graph.feature_step(first.id), first)
        self.assertEqual(plan.graph.feature_step(last.id), last)
        stock = plan.graph.results[tool.id].solids()
        for index, (clean, shifted) in enumerate(zip(stock, plan.graph.latest_solid.solids(), strict=True)):
            assert_body(self, clean.translate((4. if index == 0 else 0., -3., 1.)), shifted)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Projection with two checked moves.fcad')
            save_snapshot(file, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        reopened.set_parameters({**reopened.parameters, 'shiftX': '6 mm', 'thickness': 7.})
        self.assertEqual(reopened.body_names[last.id], names)
        self.assertAlmostEqual(reopened.latest_solid.volume, math.pi * (16. / math.sqrt(2.) - 1.) * 7.)
        for index, (clean, shifted) in enumerate(zip(reopened.results[tool.id].solids(),
                                                     reopened.latest_solid.solids(), strict=True)):
            assert_body(self, clean.translate((6. if index == 0 else 0., -3., 1.)), shifted)

    def test_legacy_all_body_translation_retains_the_exact_unnamed_slot_order(self):
        graph, sketch, target, tool = projected_disks({}, hole=True)
        self.assertEqual(graph.body_names[tool.id], (None, None))
        graph, last = append_move(graph, tool, 'Move the whole compound', (3., -2., 1.))
        plan = reproject(graph, sketch, target)
        self.assertEqual(plan.graph.body_names[last.id], (None, None))
        self.assertEqual(plan.retained_moves[0].targets, (None, None))
        for stock, actual in zip(plan.graph.results[tool.id].solids(),
                                 plan.graph.results[last.id].solids(), strict=True):
            assert_body(self, stock.translate((3., -2., 1.)), actual)

    def test_copy_and_unpinned_shape_targets_are_not_silently_reinterpreted(self):
        for case in ('copy', 'shape reference'):
            graph, sketch, target, tool = projected_disks({}, second=False)
            options = {
                'copy': {'copy': True},
                'shape reference': {'body_targets': [describe_body(graph.latest_solid.solids()[0])]},
            }[case]
            graph, _ = append_move(graph, tool, 'Unsupported placement', (4., 0., 0.), **options)
            original = graph.to_data()
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, 'shares or references'):
                reproject(graph, sketch, target)
            self.assertEqual(graph.to_data(), original)

    def test_branch_or_unsupported_consumer_at_end_leaves_history_untouched(self):
        for case in ('branch', 'deformer'):
            graph, sketch, target, tool = projected_disks({}, second=False)
            graph, first = append_move(graph, tool, 'Supported first translation', (4., 0., 0.))
            if case == 'branch':
                graph, _ = append_move(graph, tool, 'Second branch', (0., 3., 0.))
            else:
                scale = Feature.create('Scale terminal body unevenly', 'scale', {'factors': [1.2, 1.4, 1.2]}, first.id)
                graph = graph.inserting(len(graph.features), [scale])
            original = graph.to_data()
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, 'only reviews one chain|Nonuniform replay'):
                reproject(graph, sketch, target)
            self.assertEqual(graph.to_data(), original)

    def test_review_rejects_an_equal_volume_displaced_terminal_body(self):
        stock = cad.Solid.make_box(2., 3., 4.)
        shift = (2., 3., -1.)
        translated = stock.translate(shift)
        impostor = translated.translate((0., 0., .1))
        self.assertAlmostEqual(impostor.volume, translated.volume)
        motion = (shift, (0., 0., 0.), (0., 0., 0.))
        _verify_placement((('body:stock',), (stock,), (translated,), motion, (0,)), _overlap)
        with self.assertRaisesRegex(ValueError, 'not the exact placement'):
            _verify_placement((('body:stock',), (stock,), (impostor,), motion, (0,)), _overlap)

    def test_maximum_four_serial_translations_with_exact_final_location(self):
        graph, sketch, target, tool = projected_disks({}, second=False)
        step = tool
        for index in range(4):
            graph, step = append_move(graph, step, f'Slide {index + 1}', (1., .5, -1.))
        plan = reproject(graph, sketch, target)
        self.assertEqual(len(plan.retained_moves), 4)
        assert_body(self, plan.graph.results[tool.id].solids()[0].translate((4., 2., -4.)),
                    plan.graph.latest_solid.solids()[0])
        graph, _ = append_move(graph, step, 'Too far in chain', (1., .5, -1.))
        original = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'up to four'):
            reproject(graph, sketch, target)
        self.assertEqual(graph.to_data(), original)


class ProjectedMovePreviewTest(unittest.TestCase):
    def test_actual_dialog_shows_only_final_chain_geometry_without_committing(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, tool = projected_disks({}, second=False)
        graph, first = append_move(graph, tool, 'Temporary intermediate', (-4., 0., 0.))
        graph, last = append_move(graph, first, 'Final position', (0., 3., 1.))
        original = graph.to_data()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Sphere(), color='gray', reset_camera=True, render=False)
        plotter.show(auto_close=False)
        camera, baseline = plotter.camera_position, tuple(plotter.actors)
        preview = SketchPlanePreview(plotter, graph, sketch.id)
        self.addCleanup(preview.close)
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, preview=preview.show)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        dialog.allow_reorient.setChecked(True)
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Final position: world translation +0, +3, +1 mm, bodies: 1.', dialog.review_label.text())
        mesh = preview.moved_geometry
        final = dialog.plan.graph.results[last.id]
        bounds = final.bounding_box()
        self.assertEqual(mesh.n_lines, len(final.edges()))
        actual = np.asarray(mesh.bounds).reshape(3, 2)
        np.testing.assert_allclose(actual[:, 0], tuple(bounds.min), atol=.02)
        np.testing.assert_allclose(actual[:, 1], tuple(bounds.max), atol=.02)
        self.assertEqual(plotter.camera_position, camera)
        self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in preview.actors))
        self.assertEqual(graph.to_data(), original)
        dialog.reject()
        self.assertIsNone(preview.moved_geometry)
        self.assertEqual(tuple(plotter.actors), baseline)
        self.assertEqual(graph.to_data(), original)

    def test_native_transaction_commits_the_moved_result_with_one_global_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, tool = projected_disks({}, second=False)
        graph, last = append_move(graph, tool, 'Move reviewed body', (2., 3., 1.))
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        owner.action_manager = manager = ActionManager(plotter)
        messages = []
        owner.report_status = messages.append
        manager.install_parametric_graph(graph)
        original = manager.parametric_graph.to_data()
        seen = []

        def run(dialog, accepted):
            def choose():
                dialog.allow_reorient.setChecked(True)
                dialog.allow_reproject.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                eligible = dialog.confirm.isEnabled()
                seen.append((eligible, dialog.review_label.text(), manager.parametric_graph.to_data()))
                button = QtWidgets.QDialogButtonBox.Ok if accepted and eligible else QtWidgets.QDialogButtonBox.Cancel
                QtTest.QTest.mouseClick(dialog.findChild(QtWidgets.QDialogButtonBox).button(button),
                                        QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        self.assertFalse(owner.redefine_project_sketch_plane(sketch.id))
        self.assertFalse(manager.graph_undo)
        self.assertEqual(manager.parametric_graph.to_data(), original)

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        self.assertTrue(owner.redefine_project_sketch_plane(sketch.id), seen)
        self.assertTrue(all(eligible and 'Move reviewed body' in message and data == original
                            for eligible, message, data in seen), seen)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(manager.parametric_graph.latest_solid_id, last.id)
        self.assertEqual(manager.parametric_graph.feature_step(sketch.id).input_id, target.id)
        result = manager.parametric_graph.to_data()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), result)
