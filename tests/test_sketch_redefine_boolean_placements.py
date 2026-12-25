"""A verified moving stock and tool can feed one explicit world placement chain."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.sketch_local_boolean import precise_mass
from UI.model.sketch_plane_preview import _terminal_placement_geometry, _wire_preview
from UI.model.sketch_redefine_plane import can_review_redefine_placements, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_local_boolean import design


def with_placements(operation='cut'):
    graph, sketch, target, stock, boolean = design(operation)
    graph.set_parameters({'depth': '8 mm', 'slide': 24.})
    move = Feature.create('Position the machined part', 'move', {
        'translation': ['slide', -7., 2.], 'rotation': [0., 0., 90.], 'pivot': [2., 1., 0.],
        'body_targets': list(graph.body_names[boolean.id]),
    }, boolean.id)
    scale = Feature.create('Fit the assembly jig', 'scale', {'factor': 1.3, 'center': [-4., 1., 2.]}, move.id)
    ready = graph.inserting(len(graph.features), [move, scale])
    return ready, sketch, target, stock, boolean, move, scale


class BooleanPlacementRedefineTest(TestCase):
    def plan(self, graph, sketch, target, **kwargs):
        return redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, **kwargs)

    def test_exact_cut_and_join_retain_world_recipe_and_final_position_without_exposing_stock(self):
        for op in ('cut', 'join'):
            with self.subTest(operation=op):
                graph, sketch, target, stock, boolean, move, scale = with_placements(op)
                baseline = graph.to_data()
                self.assertTrue(can_review_redefine_placements(graph, sketch.id))
                with self.assertRaisesRegex(ValueError, 'Enable downstream placement review'):
                    self.plan(graph, sketch, target)
                self.assertEqual(graph.to_data(), baseline)
                plan = self.plan(graph, sketch, target, allow_placements=True)
                self.assertEqual(graph.to_data(), baseline)
                self.assertEqual(plan.graph.latest_solid_id, scale.id)
                self.assertEqual([row.identifier for row in plan.retained_moves], [move.id, scale.id])
                self.assertEqual([row.identifier for row in plan.local_booleans], [boolean.id])
                for step in (stock, boolean, move, scale):
                    self.assertEqual(plan.graph.feature_step(step.id), step)
                    self.assertEqual(plan.graph.body_names[step.id], graph.body_names[stock.id])
                cut_volume, cut_center = precise_mass(graph.results[boolean.id].solids()[0])
                new_local = np.asarray(tuple(graph.results[target.id].from_local_coords(cut_center)))
                pivot, travel = np.array([2., 1., 0.]), np.array([24., -7., 2.])
                rel = new_local - pivot
                placed = pivot + np.array([-rel[1], rel[0], rel[2]]) + travel
                jig = np.array([-4., 1., 2.])
                expected = jig + 1.3 * (placed - jig)
                final = plan.graph.latest_solid
                volume, center = precise_mass(final.solids()[0])
                np.testing.assert_allclose(tuple(center), expected, atol=2.e-7)
                self.assertAlmostEqual(volume, cut_volume * 1.3**3, places=5)
                wire = _terminal_placement_geometry(plan)
                self.assertEqual(wire.n_cells, _wire_preview(tuple(final.edges())).n_cells)
                np.testing.assert_allclose(wire.bounds, _wire_preview(tuple(final.edges())).bounds)
                self.assertGreater(wire.bounds.x_min, plan.graph.results[stock.id].bounding_box().max.X)
                with TemporaryDirectory() as root:
                    path = Path(root, 'Placed machining.fcad')
                    save_snapshot(path, final, [], [], feature_graph=plan.graph)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), plan.graph.to_data())
                self.assertEqual(reopened.feature_step(move.id).parameters['translation'][0], 'slide')
                reopened.set_parameters({'depth': '8 mm', 'slide': 28.})
                _, shifted = precise_mass(reopened.latest_solid.solids()[0])
                np.testing.assert_allclose(tuple(shifted), expected + [5.2, 0., 0.], atol=2.e-7)

    def test_forks_copy_and_later_unrelated_recipe_are_refused_with_opt_in(self):
        graph, sketch, target, stock, boolean, move, scale = with_placements()
        pending = [
            graph.inserting(len(graph.features), [Feature.create(
                'Second consumer', 'move', {'translation': [40., 0., 0.]}, boolean.id)]),
            graph.before(scale.id).replacing(replace(move, parameters={**move.parameters, 'copy': True})),
            graph.inserting(len(graph.features), [Feature.create(
                'Earlier stock reuse', 'move', {'translation': [40., 0., 0.]}, stock.id)]),
            graph.before(move.id).inserting(len(graph.before(move.id).features), [Feature.create(
                'Foreign whole-body datum', 'datum_plane', {'origin': [40., 0., 0.]}, boolean.id)]),
        ]
        for unsafe in pending:
            with self.subTest(last=unsafe.features[-1].name):
                frozen = unsafe.to_data()
                self.assertFalse(can_review_redefine_placements(unsafe, sketch.id))
                with self.assertRaises(ValueError):
                    self.plan(unsafe, sketch, target, allow_placements=True)
                self.assertEqual(unsafe.to_data(), frozen)

    def test_bad_material_review_never_reaches_downstream_placement_proof(self):
        graph, sketch, target, _, _, _, _ = with_placements()
        before = graph.to_data()
        with patch('UI.model.sketch_local_boolean.review_local_boolean', side_effect=ValueError('bad cut')), \
                patch('UI.model.sketch_reprojected_moves.review_placement') as compute:
            with self.assertRaisesRegex(ValueError, 'bad cut'):
                self.plan(graph, sketch, target, allow_placements=True)
            compute.assert_not_called()
        self.assertEqual(graph.to_data(), before)

    def test_native_review_uses_final_wire_and_confirms_as_one_undo(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, stock, boolean, move, scale = with_placements()
        frozen = graph.to_data()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        statuses = []
        owner.report_status = statuses.append
        manager = owner.action_manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        snapshots = []

        def run(dialog):
            self.assertIsInstance(dialog, SketchRedefinePlaneDialog)
            dialog.allow_reorient.setChecked(True)
            dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertIn('Включите проверку последующих размещений', dialog.review_label.text())
            self.assertFalse(dialog.allow_placements.isHidden())
            dialog.allow_placements.setChecked(True)
            text = dialog.review_label.text()
            self.assertTrue(dialog.confirm.isEnabled(), text)
            self.assertIn('заготовка и инструмент остаются связанными', text)
            self.assertIn('Итоговое размещение: ' + scale.name, text)
            self.assertIn(move.name, text)
            self.assertEqual(dialog.plan.local_booleans[0].identifier, boolean.id)
            self.assertEqual(dialog.plan.graph.body_names[scale.id], graph.body_names[stock.id])
            snapshots.append(dialog.plan.graph.to_data())
            self.assertIs(manager.parametric_graph, graph)
            self.assertEqual(graph.to_data(), frozen)
            dialog.confirm.click()
            return dialog.result()

        owner.panel_inputs = SimpleNamespace(exec_dialog=run)
        self.assertTrue(owner.redefine_project_sketch_plane(sketch.id), statuses)
        self.assertEqual(manager.parametric_graph.to_data(), snapshots[0])
        self.assertEqual(manager.parametric_graph.latest_solid_id, scale.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), frozen)
        self.assertFalse(manager.undo_solid())
