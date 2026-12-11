"""Validate exact volume crossing and the actual Select by Boundary command."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.select_boundary import match_solid_bounds, select_boundary_command
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.volume_boundary import SolidEnvelope, VolumeBoundaryBounds


class BoundarySelectionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_corner_overlap_of_bounds_is_not_a_real_solid_hit(self):
        body = cad.Sphere(3)
        corner = cad.Pos(2.9, 2.9, 2.9) * cad.Box(.1, .1, .1)
        bodies = [(0, body, body.bounding_box()), (1, corner, corner.bounding_box())]
        self.assertEqual(list(match_solid_bounds(bodies, (2.7, 2.7, 2.7), (3.1, 3.1, 3.1), crossing=True)), [1])
        self.assertEqual(list(match_solid_bounds(bodies[:1], (3, -1, -1), (5, 1, 1), crossing=True)), [0])
        self.assertEqual(list(match_solid_bounds(bodies[:1], (3, -1, -1), (5, 1, 1), crossing=False)), [])
        self.assertEqual(list(match_solid_bounds(bodies[:1], (-1, -1, -1), (1, 1, 1), crossing=True)), [0])

    def test_project_command_applies_an_inch_volume_to_visible_bodies_only(self):
        part = cad.Compound([cad.Box(25.4, 5, 6), cad.Pos(51, 0, 0) * cad.Box(10, 10, 10)])
        manager = ActionManager(None)
        manager.current_part = part
        manager.document_units = 'in'
        owner = SimpleNamespace(action_manager=manager, model_browser=SimpleNamespace(hidden_bodies={1}),
                               window=None, panel_inputs=SimpleNamespace(),
                               report_status=Mock(), select_project_objects=Mock())

        def choose(dialog):
            dialog.lower[0].setValue(2.)
            dialog.accept()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            self.assertEqual(owner.select_project_objects.call_count, 0)
            dialog.lower[0].setValue(-1.)
            dialog.upper[0].setValue(3.)
            dialog.accept()
            return dialog.result()
        owner.panel_inputs.exec_dialog = choose
        select_boundary_command(owner)
        owner.select_project_objects.assert_called_once_with([('body', 0)])


    def test_warm_dialogs_reuse_exact_bounds_keep_hidden_live_and_guard_stale_accept(self):
        manager = ActionManager(None)
        manager.current_part = cad.Compound([cad.Box(4, 5, 6), cad.Pos(12, 0, 0) * cad.Sphere(3)])
        browser = SimpleNamespace(hidden_bodies={1})
        owner = SimpleNamespace(action_manager=manager, model_browser=browser, window=None,
                               panel_inputs=SimpleNamespace(), report_status=Mock(), select_project_objects=Mock())
        phase = 'cancel'

        def choose(dialog):
            if phase == 'cancel':
                return QtWidgets.QDialog.Rejected
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            if phase == 'hide_after_accept':
                browser.hidden_bodies = {0}
            if phase == 'invalidate_after_accept':
                manager._clear_cad_pick_caches()
            return dialog.result()

        owner.panel_inputs.exec_dialog = choose
        with patch.object(SolidEnvelope, 'conservative', wraps=SolidEnvelope.conservative) as build:
            for _ in range(3):
                select_boundary_command(owner)
            build.assert_called_once()  # Do not build a hidden solid's bounds.
            owner.select_project_objects.assert_not_called()

            phase = 'accept'
            browser.hidden_bodies.clear()
            select_boundary_command(owner)
            self.assertEqual(build.call_count, 2)
            owner.select_project_objects.assert_called_once_with([('body', 0), ('body', 1)])
            owner.select_project_objects.reset_mock()

            phase = 'hide_after_accept'
            select_boundary_command(owner)
            self.assertEqual(build.call_count, 2)
            owner.select_project_objects.assert_not_called()
            self.assertIn('visible solids changed', owner.report_status.call_args.args[0])

            phase = 'invalidate_after_accept'
            select_boundary_command(owner)
            owner.select_project_objects.assert_not_called()
            self.assertIn('visible solids changed', owner.report_status.call_args.args[0])

    def test_bounds_are_rebuilt_after_transform_and_fcad_reopen(self):
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [4, 5, 6]})
        graph = FeatureGraph([box])
        manager.install_parametric_graph(graph)
        browser = SimpleNamespace(hidden_bodies=set())
        owner = SimpleNamespace(action_manager=manager, model_browser=browser, window=None,
                               panel_inputs=SimpleNamespace(), report_status=Mock(), select_project_objects=Mock())
        x_ranges = []

        def choose(dialog):
            x_ranges.append((dialog.lower[0].value(), dialog.upper[0].value()))
            dialog.accept()
            return dialog.result()

        owner.panel_inputs.exec_dialog = choose
        with patch.object(SolidEnvelope, 'conservative', wraps=SolidEnvelope.conservative) as build:
            for _ in range(2):
                select_boundary_command(owner)
            self.assertEqual(x_ranges[0], x_ranges[1])
            self.assertLessEqual(x_ranges[0][0], -2.)
            self.assertGreaterEqual(x_ranges[0][1], 2.)
            self.assertAlmostEqual(x_ranges[0][0], -2., places=5)
            self.assertAlmostEqual(x_ranges[0][1], 2., places=5)
            build.assert_called_once()
            moved = graph.inserting(1, [Feature.create('Translate', 'move', {'translation': [30, 0, 0]},
                                                       box.id)])
            manager.install_parametric_graph(moved)
            select_boundary_command(owner)
            self.assertAlmostEqual(x_ranges[-1][0], 28., places=5)
            self.assertAlmostEqual(x_ranges[-1][1], 32., places=5)
            self.assertEqual(build.call_count, 2)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'moved.fcad'
                save_snapshot(path, manager.current_part, [], [], feature_graph=moved)
                _, _, _, graph = load_snapshot(path, include_feature_graph=True)
                manager.install_parametric_graph(graph, reset_history=True)
                select_boundary_command(owner)
                self.assertAlmostEqual(x_ranges[-1][0], 28., places=5)
                self.assertAlmostEqual(x_ranges[-1][1], 32., places=5)
                self.assertEqual(build.call_count, 3)


    def test_rotated_trimmed_analytic_bounds_match_exact_queries_and_contact(self):
        models = [
            cad.Rot(23, -61, 43) * cad.Torus(8, 3, minor_start_angle=26, minor_end_angle=79, major_angle=141),
            cad.Pos(30, 8, -5) * cad.Rot(45, 6, -31) * cad.Cylinder(4, 11, arc_size=113),
            cad.Pos(-26, 3, 11) * cad.Rot(-21, 29, 57) * cad.Cone(5, 2, 8, arc_size=150),
            cad.Pos(-2, 40, 13) * cad.Rot(52, 31, 8) * cad.Sphere(5, arc_size1=-10, arc_size2=58, arc_size3=171),
            cad.Pos(15, -24, 0) * cad.Rot(32, 13, -55) * cad.Box(6, 11, 4),
        ]
        part = cad.Compound(models)
        lookup = VolumeBoundaryBounds()
        records = lookup.visible(part, set())
        exact = [(index, body, SolidEnvelope.of(body)) for index, body, _ in records]
        self.assertFalse(lookup._exact)  # No hidden exact or tessellated setup.
        queries = [((-150, -150, -150), (150, 150, 150)), ((155, 155, 155), (165, 165, 165))]
        for (index, _, bounds), (_, _, broad) in zip(exact, records):
            self.assertTrue(all(a <= b for a, b in zip(broad.min, bounds.min)), (index, bounds, broad))
            self.assertTrue(all(a >= b for a, b in zip(broad.max, bounds.max)), (index, bounds, broad))
            # Tight containment, a cut/touch just outside the extreme X face,
            # and a known in-volume point; preserve native OCC hit semantics.
            queries.extend([
                (bounds.min, bounds.max),
                ((bounds.max[0], bounds.min[1] - 1, bounds.min[2] - 1),
                 (bounds.max[0] + 1, bounds.max[1] + 1, bounds.max[2] + 1)),
                (tuple((a + b) / 2 - 0.1 for a, b in zip(bounds.min, bounds.max)),
                 tuple((a + b) / 2 + 0.1 for a, b in zip(bounds.min, bounds.max))),
            ])
        for q, (low, high) in enumerate(queries):
            for crossing in (False, True):
                with self.subTest(q=q, crossing=crossing):
                    a = list(match_solid_bounds(exact, low, high, crossing=crossing))
                    b = list(match_solid_bounds(records, low, high, crossing=crossing,
                                                exact_bounds=lambda i: lookup.exact(i, lookup.revision)))
                    self.assertEqual(a, b)
            if q < 2:
                self.assertFalse(lookup._exact)  # Proven contained/disjoint, no AddOptimal.
        cached = dict(lookup._exact)
        for low, high in queries:
            list(match_solid_bounds(records, low, high, crossing=True,
                                    exact_bounds=lambda i: lookup.exact(i, lookup.revision)))
        self.assertEqual(lookup._exact, cached)

    def test_spline_falls_back_and_outward_prefill_in_meters_encloses_every_visible_solid(self):
        spline = cad.Solid.make_loft([cad.Circle(2).wire(), cad.Pos(1, 2, 5) * cad.Ellipse(3, 2).wire()])
        self.assertIsNone(SolidEnvelope.conservative(spline))
        manager = ActionManager(None)
        manager.document_units = 'm'
        manager.current_part = cad.Compound([spline, cad.Pos(22.000032, 5.000023, 0) * cad.Sphere(3.00002)])
        browser = SimpleNamespace(hidden_bodies=set())
        expected = [SolidEnvelope.of(body) for body in manager.current_part.solids()]
        owner = SimpleNamespace(action_manager=manager, model_browser=browser, window=None,
                               panel_inputs=SimpleNamespace(), report_status=Mock(), select_project_objects=Mock())

        def choose(dialog):
            self.assertTrue(any('conservative box' in label.text() for label in dialog.findChildren(QtWidgets.QLabel)))
            for axis in range(3):
                self.assertLessEqual(dialog.lower[axis].value() * 1000, min(b.min[axis] for b in expected))
                self.assertGreaterEqual(dialog.upper[axis].value() * 1000, max(b.max[axis] for b in expected))
            dialog.crossing.setChecked(False)
            dialog.accept()
            return dialog.result()

        owner.panel_inputs.exec_dialog = choose
        with patch.object(SolidEnvelope, 'of', wraps=SolidEnvelope.of) as build:
            select_boundary_command(owner)
            select_boundary_command(owner)
            build.assert_called_once()
            self.assertEqual(owner.select_project_objects.call_args.args[0], [('body', 0), ('body', 1)])
