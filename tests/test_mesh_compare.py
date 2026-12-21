"""Compare complete triangles with witnessed lower bounds and safe upper bounds."""
import csv
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.mesh_compare_dialog import run_mesh_comparison
from UI.main.mesh_ribbon import MeshCommands
from UI.model.component_rigid_motion import RootRigidMotion
from UI.model.document_mesh_compare import TriangleSurface, compare_mesh_surfaces
from UI.model.mesh_compare_csv import save_mesh_comparison_csv
from UI.model.mesh_component_document import MeshComponentFrames, attach_mesh_import
from test_component_placement import fixture
from test_mesh_component_document import move_rigid
from test_mesh_volume_selection import open_triangle
import test_mesh_volume_selection as volume_fixture


def flat_square(height=0., *, swapped=False, center=(0., 0.), name='Square'):
    x, y = center
    return open_triangle(((x, y, height), (x + 4., y, height), (x + 4., y + 4., height), (x, y + 4., height)),
                         ((0, 1, 3), (1, 2, 3)) if swapped else ((0, 1, 2), (0, 2, 3)), name=name)


class TriangleSurfaceTest(unittest.TestCase):
    def test_distance_is_to_triangle_not_centroid_or_its_aabb(self):
        points = np.asarray([[(0., 0., 0.), (100., 0., 0.), (0., 100., 0.)],
                             [(1., 1., 1.), (1., 1.2, 1.), (1.2, 1., 1.)]])
        tree = TriangleSurface(points, 1.e-10)
        value, primitive, hit = tree.nearest(np.array((1., 1., .01)))
        self.assertAlmostEqual(value, .01, places=12)
        self.assertEqual(primitive, 0)
        np.testing.assert_allclose(hit, (1., 1., 0.))
        value, primitive, hit = tree.nearest(np.array((99., 99., 0.)))
        self.assertAlmostEqual(value, 49. * np.sqrt(2.))
        self.assertEqual(primitive, 0)
        np.testing.assert_allclose(hit, (50., 50., 0.))

    def test_bvh_visits_correct_leaf_even_with_large_triangles_and_far_centroids(self):
        stack = [[(i, 1., 1.), (i + .1, 1., 1.), (i, 1.1, 1.)] for i in range(-20, 20)]
        stack.append(((-400., 0., 0.), (400., 0., 0.), (0., 400., 0.)))
        tree = TriangleSurface(np.asarray(stack), 1.e-10)
        distance, face, near = tree.nearest(np.asarray((1., 1., .1)))
        self.assertEqual(face, 40)
        self.assertAlmostEqual(distance, .1)
        np.testing.assert_allclose(near, (1., 1., 0.))


class MeshComparisonTest(unittest.TestCase):
    def test_identical_meshes_reversed_winding_and_exact_zero_bounds(self):
        a = flat_square()
        b = open_triangle(a.geometry.points, ((2, 1, 0), (3, 2, 0)), name='Reverse')
        snapshot = a.geometry.pack(), b.geometry.pack()
        result = compare_mesh_surfaces(a, b, 1.e-6, budget=0)
        self.assertEqual(result.status, 'within')
        self.assertEqual(result.bounds, (0., 0.))
        self.assertEqual(result.forward.face_samples, (0., 0.))
        self.assertEqual(result.forward.samples, 0)
        self.assertEqual((a.geometry.pack(), b.geometry.pack()), snapshot)

    def test_parallel_surfaces_yield_a_known_witness_and_tolerance_decision(self):
        a = flat_square(.1, center=(1.e6, -1.e6))
        b = flat_square(.6, center=(1.e6, -1.e6))
        for tolerance, verdict in ((.49, 'outside'), (.51, 'within')):
            result = compare_mesh_surfaces(a, b, tolerance)
            self.assertEqual(result.status, verdict)
            lo, hi = result.bounds
            self.assertLessEqual(lo, .5)
            self.assertGreaterEqual(hi, .5)
            self.assertLess(hi - lo, 1.e-6)
            self.assertAlmostEqual(result.forward.witness.measured_mm, .5)
            self.assertAlmostEqual(result.forward.witness.target_position[2], .6)

    def test_crossed_triangulations_use_refinement_and_budget_never_fakes_pass(self):
        a, b = flat_square(), flat_square(swapped=True)
        bounded = compare_mesh_surfaces(a, b, .35, budget=0)
        self.assertEqual(bounded.status, 'unresolved')
        self.assertEqual(bounded.bounds[0], 0.)
        answer = compare_mesh_surfaces(a, b, .35, budget=200)
        self.assertEqual(answer.status, 'within')
        self.assertLessEqual(answer.bounds[1], .35)
        self.assertGreater(answer.forward.subdivisions, 0)
        self.assertGreater(answer.reverse.subdivisions, 0)

    def test_mesh_subset_comparison_is_asymmetric_and_reports_the_omitted_tip(self):
        small = open_triangle(((0., 0., 0.), (2., 0., 0.), (0., 2., 0.)))
        larger = open_triangle(((0., 0., 0.), (2., 0., 0.), (0., 2., 0.), (-3., 0., 0.)),
                               ((0, 1, 2), (3, 0, 2)))
        result = compare_mesh_surfaces(small, larger, 2.8)
        self.assertEqual(result.status, 'outside')
        self.assertEqual(result.forward.upper_mm, 0.)
        self.assertAlmostEqual(result.reverse.lower_mm, 3., places=9)
        self.assertEqual(result.reverse.witness.source_face, 1)
        np.testing.assert_allclose(result.reverse.witness.source_position, (-3., 0., 0.))

    def test_invalid_or_cancelled_comparison_has_no_measurement(self):
        a = flat_square()
        line = open_triangle(((0., 0., 0.), (4., 0., 0.), (1., 0., 0.)))
        with self.assertRaisesRegex(ValueError, 'degenerate'):
            compare_mesh_surfaces(a, line, 1.)
        with self.assertRaisesRegex(ValueError, 'different'):
            compare_mesh_surfaces(a, a, 1.)
        b = flat_square(1.)
        self.assertIsNone(compare_mesh_surfaces(a, b, 1., cancelled=lambda: True))
        with self.assertRaisesRegex(ValueError, 'finite'):
            compare_mesh_surfaces(a, b, float('inf'))

    def test_csv_uses_auditable_units_labels_and_atomic_target_recheck(self):
        left = flat_square(name='=2+2')
        right = flat_square(.25, name='Safe')
        proof = compare_mesh_surfaces(left, right, .26)
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'review.csv'
            save_mesh_comparison_csv(target, proof, left, right)
            with target.open(encoding='utf-8-sig', newline='') as file:
                rows = list(csv.reader(file))
            self.assertEqual(rows[0], ['comparison status', 'within'])
            self.assertEqual(rows[3][1], "'=2+2")
            self.assertAlmostEqual(float(rows[3][3]), .25)
            self.assertIn('maximum sampled distance mm', rows[6])
            preserved = target.read_bytes()
            def stale():
                raise ValueError('destination changed')
            with self.assertRaisesRegex(ValueError, 'destination changed'):
                save_mesh_comparison_csv(target, proof, left, right, before_replace=stale)
            self.assertEqual(target.read_bytes(), preserved)


class MeshComparisonViewportTest(unittest.TestCase):
    def setUp(self):
        volume_fixture.MeshVolumeViewportTest.setUpClass()
        volume_fixture.MeshVolumeViewportTest.setUp(self)
        self.publish = volume_fixture.MeshVolumeViewportTest.publish.__get__(self)
        self.commands = MeshCommands(self.owner)
        self.commands.run_mesh_task = lambda _, __, calculate: calculate(lambda: False)

    def test_interactive_heat_map_matches_current_component_placement_and_cleanup(self):
        graph, component, _ = fixture()
        owner = graph.results[component.id].occurrence.identity
        moved, _ = move_rigid(graph, owner, RootRigidMotion((13., 4., 8.), (0, 0, 90.)))
        self.manager.install_parametric_graph(moved)
        self.browser.refresh(self.manager)
        a = attach_mesh_import(flat_square(0., name='Owned scan'), owner, MeshComponentFrames(moved))
        b = flat_square(8.25, center=(9., 4.), name='World reference')
        hidden = replace(flat_square(300.), visible=False)
        self.publish(a, b, hidden)
        before = self.scene.meshes
        captured = []
        output = TemporaryDirectory()
        self.addCleanup(output.cleanup)
        path = Path(output.name) / 'compare.csv'

        def drive(dialog):
            captured.append(dialog.objectName())
            if dialog.objectName() == 'meshCompareOptions':
                self.assertEqual(dialog.left.count(), 2)
                dialog.tolerance.setValue(.30)
                return QtWidgets.QDialog.Accepted
            self.assertEqual(dialog.report.status, 'within')
            self.assertAlmostEqual(dialog.report.forward.witness.measured_mm, .25)
            actors = [actor for name, actor in self.plotter.actors.items() if name.startswith('mesh-comparison-')]
            self.assertEqual(len(actors), 3)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in actors))
            overlay, = [actor for name, actor in self.plotter.actors.items()
                        if name.startswith('mesh-comparison-') and name.endswith('-heat')]
            np.testing.assert_allclose(overlay.GetMatrix().MultiplyPoint((1., 2., 0., 1.)), (11., 5., 8., 1.))
            dialog.scope.setCurrentIndex(1)
            overlay, = [actor for name, actor in self.plotter.actors.items()
                        if name.startswith('mesh-comparison-') and name.endswith('-heat')]
            np.testing.assert_allclose(overlay.GetMatrix().MultiplyPoint((1., 2., 0., 1.)), (1., 2., 0., 1.))
            dialog.export()
            return QtWidgets.QDialog.Rejected

        self.owner.exec_viewport_tool = drive
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), '')):
            self.assertTrue(run_mesh_comparison(self.commands), self.owner.report_status.call_args)
        self.assertEqual(captured, ['meshCompareOptions', 'meshCompareReport'])
        self.assertTrue(path.exists())
        self.assertFalse(any(name.startswith('mesh-comparison-') for name in self.plotter.actors))
        self.assertIs(self.scene.meshes, before)
