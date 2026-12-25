"""Checked moving-stock Boolean with an independent exact draft tool."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import numpy as np
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature, sketch_profile_witness
from UI.model.reprojected_polygon_draft import PolygonDraft, drafted_reference
from UI.model.sketch_local_boolean import _precise_common, precise_mass
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_local_boolean import design


def tapered(operation='cut', *, polygon=False, settings=None):
    original, sketch, target, stock, step = design(operation)
    graph = original.before(step.id)
    if polygon:
        geometry = {**sketch.parameters,
                    'points': {'p': [-1.25, -.8], 'q': [1.25, -.8], 'r': [1.25, .8], 's': [-1.25, .8]},
                    'entities': [{'type': 'line', 'points': ['p', 'q', 'r', 's', 'p']}]}
        sketch = replace(sketch, parameters=geometry)
        graph = graph.replacing(sketch)
    graph.set_parameters({'depth': '8 mm', 'draftA': '3 deg', 'draftB': '-4 deg', 'startAt': '3 mm'})
    model = graph.results[sketch.id]
    parameters = {**step.parameters, 'taper': 'draftA', **(settings or {}),
                  'profile_key': model.profile_keys[0], 'profile_witness': sketch_profile_witness(model, 0)}
    step = replace(step, parameters=parameters)
    return graph.inserting(len(graph.features), [step]), sketch, target, stock, step


class TaperedMovingBooleanTest(TestCase):
    def plan(self, graph, sketch, target):
        return redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)

    def test_round_cut_and_polygon_join_have_checked_caps_and_preserve_material_delta(self):
        for operation, polygon, options, angles, axial in (
            ('cut', False, {}, (3.,), (0., 8.)),
            ('join', True, {'offset': .5, 'taper': 'draftB'}, (-4.,), (.5, 8.5)),
            ('cut', True, {'offset': 'startAt', 'distance': 4., 'second_extent': 'distance', 'second_distance': 3.,
                           'second_taper': 'draftB', 'reverse': True}, (3., -4.), (-1., 6.)),
        ):
            with self.subTest(operation=operation, polygon=polygon, options=options):
                graph, sketch, target, stock, step = tapered(operation, polygon=polygon, settings=options)
                baseline = graph.to_data()
                plan = self.plan(graph, sketch, target)
                self.assertEqual(graph.to_data(), baseline)
                self.assertEqual(plan.graph.feature_step(step.id), step)
                self.assertEqual(plan.graph.body_names[step.id], graph.body_names[stock.id])
                review, = plan.local_booleans
                self.assertEqual(review.draft_angles, angles)
                self.assertEqual((review.span.lower, review.span.upper), axial)
                direction = -1. if operation == 'cut' else 1.
                self.assertGreater(direction * (review.result_volume - review.stock_volume), .1)
                before_volume, before_center = precise_mass(graph.latest_solid.solids()[0])
                after_volume, after_center = precise_mass(plan.graph.latest_solid.solids()[0])
                self.assertAlmostEqual(before_volume, after_volume, places=6)
                np.testing.assert_allclose(tuple(after_center),
                                           tuple(graph.results[target.id].from_local_coords(before_center)), atol=2.e-7)
                origin = plan.graph.results[sketch.id]
                draft = PolygonDraft.from_feature(step, plan.graph.values_for(step.id, typed=True), moving_stock=True)
                tool = drafted_reference(origin.profiles[0], origin.plane, draft)
                checked = plan.graph.latest_solid.solids()[0]
                self.assertAlmostEqual(_precise_common(tool, checked),
                                       0. if operation == 'cut' else precise_mass(tool)[0], places=6)
                self.assertTrue(any(f.geom_type == cad.GeomType.CONE for f in tool.faces()) if not polygon else
                                all(f.geom_type == cad.GeomType.PLANE for f in tool.faces()))

    def test_review_exposes_both_fixed_caps_and_signed_angles_without_publishing(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, _, step = tapered('join', polygon=True, settings={
            'offset': 'startAt', 'distance': 5., 'second_extent': 'distance', 'second_distance': 4.,
            'taper': 'draftB', 'second_taper': 'draftA',
        })
        before = graph.to_data()
        previews = []
        panel = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(panel.deleteLater)
        panel.allow_reorient.setChecked(True)
        panel.plane.setCurrentIndex(panel.plane.findData(target.id))
        self.assertTrue(panel.confirm.isEnabled(), panel.review_label.text())
        self.assertIn('Local tool limits: -1 to +8 mm; start offset +3 mm.', panel.review_label.text())
        self.assertIn('Tool taper: first side -4°, opposite side +3°.', panel.review_label.text())
        self.assertEqual(previews[-1].graph.feature_step(step.id).parameters['second_taper'], 'draftA')
        panel.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), before)

    def test_saved_taper_formula_remains_live_while_old_graph_and_stock_are_unchanged(self):
        graph, sketch, target, stock, step = tapered('join', settings={'taper': 'draftB'})
        plan = self.plan(graph, sketch, target)
        source = graph.to_data()
        with TemporaryDirectory() as root:
            path = Path(root, 'Tapered join after redefinition.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), plan.graph.to_data())
        self.assertEqual(reopened.feature_step(step.id).parameters['taper'], 'draftB')
        old_volume, _ = precise_mass(reopened.latest_solid.solids()[0])
        stock_volume, _ = precise_mass(reopened.results[stock.id].solids()[0])
        reopened.set_parameters({'depth': '8 mm', 'draftA': '3 deg', 'draftB': '-6 deg', 'startAt': '3 mm'})
        self.assertGreater(precise_mass(reopened.latest_solid.solids()[0])[0], old_volume)
        self.assertAlmostEqual(precise_mass(reopened.results[stock.id].solids()[0])[0], stock_volume, places=7)
        self.assertEqual(graph.to_data(), source)

    def test_rejects_non_normal_taper_and_wrong_independent_tool_without_touching_source(self):
        graph, sketch, target, _, _ = tapered('cut', settings={'along_sketch_normal': False})
        frozen = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'saved sketch-normal direction'):
            self.plan(graph, sketch, target)
        self.assertEqual(graph.to_data(), frozen)
        graph, sketch, target, _, _ = tapered()
        frozen = graph.to_data()

        def incorrect(profile, plane, recipe):
            proven = drafted_reference(profile, plane, recipe)
            return proven.translate(plane.y_dir * .8)

        with patch('UI.model.sketch_local_boolean.drafted_reference', side_effect=incorrect):
            with self.assertRaisesRegex(ValueError, 'checked material change|stock and tool regions'):
                self.plan(graph, sketch, target)
        self.assertEqual(graph.to_data(), frozen)

    def test_signed_and_whole_symmetric_drafts_keep_their_own_cap_positions(self):
        for settings, span, expected in (
            ({'offset': 7., 'distance': -7.}, (0., 7.), (3.,)),
            ({'offset': 'startAt', 'distance': 8., 'symmetric': True,
              'distance_measurement': 'whole'}, (-1., 7.), (3., 3.)),
            ({'offset': 'startAt', 'distance': 4., 'taper': 0., 'second_extent': 'distance',
              'second_distance': 4., 'second_taper': 'draftB'}, (-1., 7.), (0., -4.)),
        ):
            with self.subTest(settings=settings):
                graph, sketch, target, _, _ = tapered('cut', settings=settings)
                review, = self.plan(graph, sketch, target).local_booleans
                self.assertEqual((review.span.lower, review.span.upper), span)
                self.assertEqual(review.draft_angles, expected)
                self.assertGreater(review.stock_volume, review.result_volume)

    def test_taper_plus_world_placement_is_confirmed_and_undone_in_one_step(self):
        import pyvista as pv
        from types import SimpleNamespace
        from UI.main.content import LayoutManager
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, _, cut = tapered('cut')
        move = Feature.create('Position the drafted body', 'move', {'translation': [35., 0., 0.]}, cut.id)
        graph = graph.inserting(len(graph.features), [move])
        original = graph.to_data()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        manager = owner.action_manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        statuses = []
        owner.report_status = statuses.append

        def run(dialog):
            dialog.allow_reorient.setChecked(True)
            dialog.allow_placements.setChecked(True)
            dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
            self.assertIn('Уклон инструмента: +3°.', dialog.review_label.text())
            self.assertIn('Итоговое размещение: ' + move.name, dialog.review_label.text())
            self.assertIs(manager.parametric_graph, graph)
            dialog.confirm.click()
            return dialog.result()

        owner.panel_inputs = SimpleNamespace(exec_dialog=run)
        self.assertTrue(owner.redefine_project_sketch_plane(sketch.id), statuses)
        self.assertEqual(len(statuses), 1)
        self.assertEqual(manager.parametric_graph.latest_solid_id, move.id)
        self.assertEqual(manager.parametric_graph.feature_step(cut.id).parameters['taper'], 'draftA')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertFalse(manager.undo_solid())
