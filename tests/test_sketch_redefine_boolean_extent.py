"""Checked moving-stock Boolean retains exactly the two signed axial limits."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.sketch_local_boolean import precise_mass
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_local_boolean import design


def shaped(settings, *, operation='cut'):
    graph, sketch, target, stock, step = design(operation)
    graph.set_parameters({'depth': '8 mm', 'center_shift': '3 mm', 'back': '.15 cm'})
    step = replace(step, parameters={**step.parameters, **settings})
    return graph.replacing(step), sketch, target, stock, step


class RedefineBooleanExtentTest(TestCase):
    def test_all_fixed_direction_modes_keep_their_own_offsets_and_limits(self):
        cases = (
            ({'offset': 1.5, 'distance': 2.}, (1.5, 3.5, 1.5, 'one-sided')),
            ({'offset': 4.5, 'distance': -2.}, (2.5, 4.5, 4.5, 'one-sided')),
            ({'offset': 'center_shift', 'distance': 2., 'second_distance': 'back'}, (1.5, 5., 3., 'two-sided')),
            ({'offset': 'center_shift', 'distance': 2., 'second_distance': 'back',
              'second_extent': 'distance', 'reverse': True}, (1., 4.5, 3., 'two-sided')),
            ({'offset': 'center_shift', 'distance': 2., 'symmetric': True}, (1., 5., 3., 'symmetric')),
            ({'offset': 'center_shift', 'distance': 6., 'symmetric': True,
              'distance_measurement': 'whole'}, (0., 6., 3., 'symmetric')),
        )
        for params, expected in cases:
            with self.subTest(params=params):
                graph, sketch, target, stock, step = shaped(params)
                before = graph.to_data()
                plan = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), before)
                self.assertEqual(plan.graph.feature_step(step.id), step)
                self.assertEqual(plan.graph.body_names[step.id], graph.body_names[stock.id])
                checked, = plan.local_booleans
                span = checked.span
                self.assertEqual((span.lower, span.upper, span.offset, span.mode), expected)
                self.assertLess(checked.result_volume, checked.stock_volume)
                actual, = plan.graph.latest_solid.solids()
                source, = graph.latest_solid.solids()
                self.assertAlmostEqual(precise_mass(actual)[0], precise_mass(source)[0], places=6)

    def test_reverse_clocks_the_same_lengths_to_different_signed_locations(self):
        settings = {'offset': 3., 'distance': 2., 'second_extent': 'distance', 'second_distance': 'back'}
        normal = shaped(settings)
        flipped = shaped({**settings, 'reverse': True})
        reviews = []
        for graph, sketch, target, _, _ in (normal, flipped):
            plan = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)
            reviews.append(plan.local_booleans[0])
        self.assertEqual(reviews[0].span.upper - reviews[0].span.lower,
                         reviews[1].span.upper - reviews[1].span.lower)
        self.assertNotEqual(reviews[0].span.lower, reviews[1].span.lower)
        self.assertNotEqual(reviews[0].span.upper, reviews[1].span.upper)
        # Both intervals have equal lengths and the stock is symmetric about 3.
        self.assertAlmostEqual(reviews[0].result_volume, reviews[1].result_volume, places=6)

    def test_join_with_shifted_symmetric_whole_depth_reopens_and_keeps_parameter(self):
        graph, sketch, target, stock, step = shaped({
            'offset': 'center_shift', 'distance': 'depth', 'symmetric': True, 'distance_measurement': 'whole',
        }, operation='join')
        plan = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True)
        self.assertGreater(plan.local_booleans[0].result_volume, plan.local_booleans[0].stock_volume)
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Symmetric moving join.fcad')
            save_snapshot(filename, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(reopened.feature_step(step.id).parameters['distance'], 'depth')
        self.assertEqual(reopened.body_names[step.id], graph.body_names[stock.id])
        old_volume = precise_mass(reopened.latest_solid.solids()[0])[0]
        reopened.set_parameters({'depth': '10 mm', 'center_shift': '3 mm', 'back': '.15 cm'})
        self.assertGreater(precise_mass(reopened.latest_solid.solids()[0])[0], old_volume)

    def test_review_displays_the_signed_stop_values_before_applying_anything(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, _, _ = shaped({
            'offset': 'center_shift', 'distance': 2., 'second_extent': 'distance',
            'second_distance': 'back', 'reverse': True,
        })
        frozen = graph.to_data()
        previews = []
        panel = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(panel.deleteLater)
        panel.allow_reorient.setChecked(True)
        panel.plane.setCurrentIndex(panel.plane.findData(target.id))
        self.assertTrue(panel.confirm.isEnabled(), panel.review_label.text())
        self.assertIn('Local tool limits: +1 to +4.5 mm; start offset +3 mm.', panel.review_label.text())
        self.assertIs(previews[-1], panel.plan)
        panel.reject()
        self.assertIsNone(previews[-1])
        self.assertEqual(graph.to_data(), frozen)
