"""Both drafted sides remain distinct when a linked polygon changes plane."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.reprojected_polygon_draft import OpposedPolygonDraft, PolygonDraft, drafted_reference
from UI.model.sketch_plane_reprojection import review_resized_extrusion
from UI.model.sketch_redefine_plane import _overlap, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_operations import build_extrusion
from test_sketch_redefine_polygon_draft import projected_blocks, rectangle_volume


def opposed_graph(options, *, angle='6 deg', second='-4 deg', opposite='3.5 mm', tilt=45.):
    graph, sketch, target, step = projected_blocks(angle=angle, tilt=tilt)
    graph.set_parameters({**graph.parameters, 'otherDraft': second, 'oppositeDepth': opposite})
    graph.edit(step.id, parameters={**step.parameters, **options})
    return graph, sketch, target, graph.feature_step(step.id)


def opposite_volume(width, length, d1, d2, a1, a2):
    return rectangle_volume(width, length, d1, a1) + rectangle_volume(width, length, d2, a2)


class OpposedDraftGeometryTest(unittest.TestCase):
    def test_exact_independent_references_for_asymmetric_and_coplanar_wall_pairs(self):
        plane = cad.Plane(origin=(7., -4., 13.), x_dir=(1., 0., 0.), z_dir=(0., 1., 1.))
        profile = cad.Face.make_rect(8., 5., plane)
        for angles in ((6., -4.), (0., 8.), (-8., 8.)):
            for reverse in (False, True):
                with self.subTest(angles=angles, reverse=reverse):
                    a, b = angles
                    sign = -1. if reverse else 1.
                    draft = OpposedPolygonDraft(PolygonDraft(1.3, sign * 5., a), PolygonDraft(1.3, -sign * 4., b))
                    native = build_extrusion(profile, tuple(plane.z_dir), 5., offset=1.3, taper=a,
                                             second_taper=b, second_distance=4., second_extent='distance',
                                             reverse=reverse).solids()[0]
                    exact = drafted_reference(profile, plane, draft)
                    self.assertAlmostEqual(exact.volume, opposite_volume(8., 5., 5., 4., a, b), places=8)
                    self.assertAlmostEqual(_overlap(exact, native, 'volume'), exact.volume, places=8)
                    self.assertEqual(len(native.faces()), len(exact.faces()))
                    vertices = [plane.to_local_coords(v.center()).Z for v in exact.vertices()]
                    self.assertAlmostEqual(min(vertices), draft.span[0], places=9)
                    self.assertAlmostEqual(max(vertices), draft.span[1], places=9)

    def test_same_total_span_and_volume_do_not_accept_swapped_angles(self):
        profile = cad.Face.make_rect(8., 5.)
        primary = PolygonDraft(0., 5., 7.)
        opposite = PolygonDraft(0., -5., -4.)
        accepted = drafted_reference(profile, cad.Plane.XY, OpposedPolygonDraft(primary, opposite))
        swapped = drafted_reference(profile, cad.Plane.XY, OpposedPolygonDraft(
            PolygonDraft(0., 5., -4.), PolygonDraft(0., -5., 7.)))
        self.assertAlmostEqual(accepted.volume, swapped.volume, places=8)
        feature = Feature.create('Original signed draft', 'extrude', {
            'distance': 5., 'second_distance': 5., 'second_extent': 'distance', 'taper': 7., 'second_taper': -4.,
        })
        result = review_resized_extrusion(feature, (accepted,), (accepted,), [('profile-1', profile, profile)],
                                          cad.Plane.XY, cad.Plane.XY, _overlap)
        self.assertEqual(result.draft_angles, (7., -4.))
        with self.assertRaisesRegex(ValueError, 'separate exact extrusion bodies'):
            review_resized_extrusion(feature, (accepted,), (swapped,), [('profile-1', profile, profile)],
                                     cad.Plane.XY, cad.Plane.XY, _overlap)

    def test_opposed_recipe_requires_a_shared_start_and_preserves_legacy_restrictions(self):
        for other in (PolygonDraft(.1, -3., 8.), PolygonDraft(0., 3., 8.)):
            with self.assertRaisesRegex(ValueError, 'opposite directions'):
                OpposedPolygonDraft(PolygonDraft(0., 3., 8.), other)
        for bad in ({'second_extent': 'all', 'second_distance': 3.},
                    {'second_distance': 3., 'reverse': True},
                    {'second_extent': 'distance', 'second_distance': -3.},
                    {'symmetric': True, 'second_taper': -3.},
                    {'second_distance': 3., 'distance_measurement': 'whole'}):
            feature = Feature.create('Unsupported draft', 'extrude', {'distance': 5., 'taper': 7., **bad})
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'fixed-distance'):
                PolygonDraft.from_feature(feature, {})


class OpposedDraftHistoryTest(unittest.TestCase):
    def test_two_native_angles_lengths_and_reversed_order_survive_reproject_and_roundtrip(self):
        graph, sketch, target, step = opposed_graph({
            'second_extent': 'distance', 'second_distance': 'oppositeDepth', 'second_taper': 'otherDraft',
            'reverse': True,
        })
        before = graph.to_data()
        result = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(result.graph.feature_step(step.id), step)
        self.assertEqual(result.graph.body_names[step.id], graph.body_names[step.id])
        review, = result.resized_extrusions
        self.assertEqual(review.draft_angles, (6., -4.))
        self.assertAlmostEqual(review.new_volume,
                               sum(opposite_volume(w, l / math.sqrt(2.), 5., 3.5, 6., -4.)
                                   for w, l in ((8., 4.), (6., 6.))))
        for item in review.bodies:
            self.assertAlmostEqual(item.span[0], -3.5, places=8)
            self.assertAlmostEqual(item.span[1], 5., places=8)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Two verified tapered sides.fcad')
            save_snapshot(file, result.graph.latest_solid, [], [], feature_graph=result.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
            reopened.set_parameters({**reopened.parameters, 'otherDraft': '3 deg', 'oppositeDepth': '4.3 mm'})
            self.assertEqual(reopened.body_names[step.id], graph.body_names[step.id])
            self.assertAlmostEqual(reopened.results[step.id].volume,
                                   sum(opposite_volume(w, l / math.sqrt(2.), 5., 4.3, 6., 3.)
                                       for w, l in ((8., 4.), (6., 6.))))

    def test_symmetric_whole_and_legacy_opposite_keep_measured_total_and_taper(self):
        cases = (({'symmetric': True, 'distance_measurement': 'whole'}, 2.5, 2.5),
                 ({'second_distance': 'oppositeDepth'}, 5., 3.5))
        for options, primary, opposite in cases:
            graph, sketch, target, step = opposed_graph(options, angle='5 deg')
            result = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
            row, = result.resized_extrusions
            self.assertEqual(row.draft_angles, (5., 5.))
            self.assertEqual(result.graph.feature_step(step.id), step)
            self.assertAlmostEqual(row.new_volume, sum(opposite_volume(w, l / math.sqrt(2.), primary, opposite, 5., 5.)
                                                       for w, l in ((8., 4.), (6., 6.))))
            for part in row.bodies:
                self.assertAlmostEqual(part.span[0], 1.5 - opposite, places=8)
                self.assertAlmostEqual(part.span[1], 1.5 + primary, places=8)

    def test_secondary_only_draft_shows_both_angles_and_remains_uncommitted_in_preview(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, step = opposed_graph({
            'second_extent': 'distance', 'second_distance': 'oppositeDepth', 'second_taper': 'otherDraft',
        }, angle='0 deg', second='8 deg')
        before = graph.to_data()
        previews = []
        panel = SketchRedefinePlaneDialog(graph, sketch.id, preview=previews.append)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.reject)
        panel.allow_reorient.setChecked(True)
        panel.plane.setCurrentIndex(panel.plane.findData(target.id))
        self.assertFalse(panel.confirm.isEnabled())
        panel.allow_reproject.setChecked(True)
        self.assertTrue(panel.confirm.isEnabled(), panel.review_label.text())
        self.assertIn('first side 0°, opposite side 8°', panel.review_label.text())
        self.assertIs(previews[-1], panel.plan)
        self.assertEqual(panel.plan.graph.body_names[step.id], graph.body_names[step.id])
        self.assertEqual(graph.to_data(), before)
        panel.preview_enabled.setChecked(False)
        self.assertIsNone(previews[-1])

    def test_collapse_of_only_one_opposed_cap_in_reprojection_is_atomic(self):
        graph, sketch, target, _ = opposed_graph({
            'second_extent': 'distance', 'second_distance': 'oppositeDepth', 'second_taper': 'otherDraft',
        }, angle='0 deg', second='23 deg', opposite='4 mm', tilt=67.)
        before = graph.to_data()
        with self.assertRaises((ValueError, RuntimeError)):
            redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
