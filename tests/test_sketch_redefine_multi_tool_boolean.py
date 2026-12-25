"""Rebind independent native Boolean profiles from the same sketch together."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.model.extrude_cut_scope import CUT_TARGETS
from UI.model.feature_graph import sketch_profile_witness
from UI.model.sketch_local_boolean import _precise_common, _selected_profiles, precise_mass
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_local_boolean import design


def workpiece(operation='cut', *, separation=6., right_y=0., draft=0.):
    graph, sketch, target, stock, old = design(operation)
    base = graph.before(old.id)
    recipe = {**sketch.parameters,
              'points': {'left': [-separation / 2., 0.], 'right': [separation / 2., right_y]},
              'entities': [{'type': 'circle', 'center': 'left', 'radius': .62},
                           {'type': 'circle', 'center': 'right', 'radius': .91}]}
    sketch = replace(sketch, parameters=recipe)
    base = base.replacing(sketch)
    solved = base.results[sketch.id]
    # Choose the larger profile first; neither kernel profile order nor
    # lexical ordering defines the user's chosen sequence.
    indices = sorted(range(len(solved.profiles)), key=lambda i: solved.profiles[i].area, reverse=True)
    selections = [{'profile_index': i, 'profile_count': len(indices), 'profile_key': solved.profile_keys[i],
                   'profile_witness': sketch_profile_witness(solved, i)} for i in indices]
    settings = {key: value for key, value in old.parameters.items() if not key.startswith('profile_')}
    step = replace(old, parameters={**settings, 'profiles': selections, 'taper': draft})
    return base, sketch, target, stock, step


class MultiToolBooleanTest(TestCase):
    def plan(self, graph, sketch, target):
        return redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)

    def test_two_holes_and_two_joined_pins_keep_region_order_and_saved_recipe(self):
        for op, taper in (('cut', 0.), ('join', 0.), ('cut', 2.), ('join', -2.)):
            with self.subTest(operation=op, taper=taper):
                base, sketch, target, stock, step = workpiece(op, draft=taper)
                graph = base.inserting(len(base.features), [step])
                before = graph.to_data()
                plan = self.plan(graph, sketch, target)
                self.assertEqual(graph.to_data(), before)
                self.assertEqual(plan.graph.body_names[step.id], graph.body_names[stock.id])
                self.assertEqual(plan.graph.feature_step(step.id), step)
                review, = plan.local_booleans
                self.assertEqual(review.profile_keys, tuple(row['profile_key'] for row in step.parameters['profiles']))
                self.assertEqual(len(review.tool_changes), 2)
                direction = -1. if op == 'cut' else 1.
                self.assertGreater(direction * review.tool_changes[0], direction * review.tool_changes[1])
                self.assertGreater(direction * review.tool_changes[1], .1)
                self.assertAlmostEqual(sum(review.tool_changes), review.result_volume - review.stock_volume, places=6)
                original_volume, original_center = precise_mass(graph.latest_solid.solids()[0])
                final = plan.graph.latest_solid.solids()[0]
                final_volume, final_center = precise_mass(final)
                np.testing.assert_allclose(tuple(final_center),
                                           tuple(graph.results[target.id].from_local_coords(original_center)), atol=2.e-7)
                self.assertAlmostEqual(final_volume, original_volume, places=6)
                normal = plan.graph.results[target.id].z_dir
                for center in (-3., 3.):
                    root = plan.graph.results[target.id].from_local_coords((center, 0., 2.5))
                    probe = cad.Solid.make_cylinder(.25, 1., cad.Plane(origin=root, z_dir=normal))
                    self.assertAlmostEqual(_precise_common(final, probe), 0. if op == 'cut' else probe.volume, places=6)
                with TemporaryDirectory() as folder:
                    filename = Path(folder, 'Two moving tool regions.fcad')
                    save_snapshot(filename, final, [], [], feature_graph=plan.graph)
                    reopened = load_snapshot(filename, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), plan.graph.to_data())

    def test_four_nonoverlapping_tools_remove_the_sum_of_their_checked_regions(self):
        base, sketch, target, stock, step = workpiece()
        points = {f'channel_{i}': [x, 0.] for i, x in enumerate((-6., -2., 2., 6.))}
        entities = [{'type': 'circle', 'center': name, 'radius': .4 + i * .12}
                    for i, name in enumerate(points)]
        sketch = replace(sketch, parameters={**sketch.parameters, 'points': points, 'entities': entities})
        base = base.replacing(sketch)
        solved = base.results[sketch.id]
        order = (3, 0, 2, 1)
        profiles = [{'profile_index': i, 'profile_count': 4, 'profile_key': solved.profile_keys[i],
                     'profile_witness': sketch_profile_witness(solved, i)} for i in order]
        step = replace(step, parameters={**step.parameters, 'profiles': profiles})
        graph = base.inserting(len(base.features), [step])
        result = self.plan(graph, sketch, target)
        review, = result.local_booleans
        self.assertEqual(review.profile_keys, tuple(row['profile_key'] for row in profiles))
        self.assertEqual(len(review.tool_changes), 4)
        self.assertTrue(all(change < -.1 for change in review.tool_changes))
        self.assertAlmostEqual(review.stock_volume + sum(review.tool_changes), review.result_volume, places=6)
        self.assertEqual(result.graph.body_names[step.id], base.body_names[stock.id])

    def test_duplicate_unnamed_external_and_excess_profile_selectors_fail_closed(self):
        base, sketch, _, _, step = workpiece()
        args = step.parameters
        one, two = args['profiles']
        solved = base.results[sketch.id]
        cases = (
            {'profiles': [one, one], 'reason': 'distinct'},
            {'profiles': [{**one, 'profile_key': None}, two], 'reason': 'distinct'},
            {'profiles': [{**one, 'sketch_id': sketch.id}, two], 'reason': 'same sketch'},
            {'profiles': [one, two, one, two, one], 'reason': 'up to four'},
            {'profiles': [one, two], 'profile_key': one['profile_key'], 'reason': 'same sketch'},
        )
        for changes in cases:
            with self.subTest(reason=changes['reason']), self.assertRaisesRegex(ValueError, changes['reason']):
                _selected_profiles(solved, {**args, **{key: val for key, val in changes.items() if key != 'reason'}})

    def test_one_tool_missing_stock_or_drafted_tools_overlapping_are_atomic_refusals(self):
        for settings, reason in (({'right_y': 5.}, 'material change'),
                                 ({'separation': 1.65, 'draft': -4.}, 'Boolean tools overlap')):
            with self.subTest(settings=settings):
                base, sketch, target, _, step = workpiece(**settings)
                graph = base.inserting(len(base.features), [step])
                frozen = graph.to_data()
                with self.assertRaisesRegex(ValueError, reason):
                    self.plan(graph, sketch, target)
                self.assertEqual(graph.to_data(), frozen)

    def test_join_refuses_a_selected_tool_fully_contained_in_original_stock(self):
        base, sketch, target, stock, step = workpiece('join', right_y=1.4)
        step = replace(step, parameters={**step.parameters, 'offset': 2., 'distance': 2.})
        graph = base.inserting(len(base.features), [step])
        joined, _ = precise_mass(graph.latest_solid.solids()[0])
        original, _ = precise_mass(graph.results[stock.id].solids()[0])
        self.assertGreater(joined, original)  # Only the off-axis tool added material.
        frozen = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'checked material change'):
            self.plan(graph, sketch, target)
        self.assertEqual(graph.to_data(), frozen)

    def test_actual_multi_profile_extrude_from_canvas_reports_each_tool_and_has_one_undo(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, stock, step = workpiece()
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
        manager.show_browser_sketch(sketch.id)
        picked = [i for i, row in enumerate(manager.profiles) if row.get('sketch_id') == sketch.id]
        cut_scope = step.parameters[CUT_TARGETS]
        feature = manager.extrusion_feature(list(reversed(picked)), 8., 'cut', **{CUT_TARGETS: cut_scope})
        self.assertEqual(len(feature.parameters['profiles']), 2)
        self.assertEqual(feature.parameters['base_id'], stock.id)
        ready = graph.inserting(len(graph.features), [feature])
        manager.install_parametric_graph(ready, reset_history=True)
        before = ready.to_data()

        def run(dialog):
            dialog.allow_reorient.setChecked(True)
            dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
            for index in (1, 2):
                self.assertIn(f'Профиль {index}: изменение объёма -', dialog.review_label.text())
            self.assertEqual(dialog.plan.local_booleans[0].profile_keys,
                             tuple(row['profile_key'] for row in feature.parameters['profiles']))
            self.assertIs(manager.parametric_graph, ready)
            dialog.confirm.click()
            return dialog.result()

        owner.panel_inputs = SimpleNamespace(exec_dialog=run)
        self.assertTrue(owner.redefine_project_sketch_plane(sketch.id), statuses)
        self.assertEqual(manager.parametric_graph.feature_step(sketch.id).input_id, target.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
