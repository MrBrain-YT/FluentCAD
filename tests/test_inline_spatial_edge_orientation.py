"""Straight stock edges provide transient 3D sketch axes without placing a point."""
from dataclasses import replace
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.main.spatial_face_orientation import _exact_edge_axis, unique_reference_edge
import test_inline_spatial_face_orientation as fixtures


class EdgeScreenChoiceTest(TestCase):
    def setUp(self):
        self.face = cad.Face.make_rect(40., 24.)
        self.project = lambda point: (point[0], point[1], .7)

    def test_selects_an_interior_edge_and_refuses_corner_ties(self):
        edge = unique_reference_edge(self.face, (0., -10.), self.project)
        self.assertIsNotNone(edge)
        self.assertAlmostEqual(edge.center().Y, -12.)
        self.assertIsNone(unique_reference_edge(self.face, (19.8, 11.8), self.project))
        self.assertIsNone(unique_reference_edge(self.face, (0., 0.), self.project))

    def test_clipped_or_curved_boundaries_are_not_promoted_to_straight_axes(self):
        self.assertIsNone(unique_reference_edge(self.face, (0., -10.), lambda p: (*p[:2], 1.1)))
        round_face = cad.Face(cad.Wire.make_circle(18.))
        self.assertIsNone(unique_reference_edge(round_face, (0., 17.8), self.project))

    def test_logical_tolerance_and_direction_are_independent_of_pixel_scale_and_edge_order(self):
        for ratio in (1., 1.5, 2.):
            with self.subTest(ratio=ratio):
                def project(p):
                    return p[0] * ratio, p[1] * ratio, .5
                edge = unique_reference_edge(self.face, (0., -9. * ratio), project, ratio=ratio)
                reversed_edge = cad.Edge(edge.wrapped.Reversed())
                first, second = _exact_edge_axis(edge), _exact_edge_axis(reversed_edge)
                self.assertEqual(tuple(first.position), tuple(second.position))
                self.assertEqual(tuple(first.direction), tuple(second.direction))


class InlineSpatialEdgeTest(TestCase):
    def setUp(self):
        helper = fixtures.InlineSpatialFaceTest()
        helper.setUpClass()
        self.addCleanup(helper.doCleanups)
        helper.setUp()
        self.helper = helper
        self.session = helper.session
        self.manager = helper.manager
        self.scene = helper.scene

    def choose_edge(self):
        body = self.manager.history_edit_graph.results[self.helper.body.id]
        top = next(face for face in body.faces() if face.normal_at().Z > .99999)
        edge = max(top.edges(), key=lambda candidate: candidate.length)
        mid = edge.center()
        inward = (top.center() - mid).normalized()
        self.helper.point_event(mid + inward * .15)
        camera = tuple(self.scene.camera.position)
        self.session.pick_edge.click()
        self.assertEqual(self.session.reference_picker.mode, 'edge')
        self.session.hover()
        self.assertIsNotNone(self.session.reference_picker.highlight)
        self.assertFalse(self.session.reference_picker.highlight.GetPickable())
        self.session.clear_cursor_preview()
        self.assertIsNone(self.session.reference_picker.highlight)
        self.session.hover()
        self.assertIsNotNone(self.session.reference_picker.highlight)
        self.assertTrue(self.session.click())
        self.assertEqual(self.session.points, [])
        self.assertFalse(self.session.reference_picker.active)
        self.assertEqual(tuple(self.scene.camera.position), camera)
        self.assertNotIn('spatial_work_reference_stock', self.scene.actors)
        self.assertTrue(self.session.start_on_reference.isChecked())
        np.testing.assert_allclose(self.session.manipulator.anchor, tuple(mid), atol=1.e-8)
        return _exact_edge_axis(edge)

    def test_real_pick_aligns_local_x_and_commits_a_viewport_line_in_sketch_xyz(self):
        reference = self.choose_edge()
        direction = np.array(tuple(reference.direction))
        np.testing.assert_allclose(self.session.manipulator.axes[0], direction, atol=1.e-8)
        for widget, value in zip(self.session.coordinates, (4., 1., 2.), strict=True):
            widget.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[4., 1., 2.]])
        sketch_origin, axes = self.session.basis()
        world_start = sketch_origin + np.array([4., 1., 2.]) @ axes
        self.session.axis_lock.setCurrentIndex(self.session.axis_lock.findData(0))
        pattern = world_start + direction * 7. + self.session.manipulator.axes[1] * 2.
        self.helper.point_event(pattern)
        self.assertTrue(self.session.click())
        world_end = sketch_origin + np.array(self.session.points[-1]) @ axes
        np.testing.assert_allclose(world_end, world_start + direction * 7., atol=.07)
        self.assertTrue(self.session.finish())
        self.manager.finish_history_sketch()
        payload, = self.manager.parametric_graph.feature_step(self.helper.sketch.id).parameters['inline_spatial_curves']
        self.assertEqual(set(payload), {'id', 'kind', 'points'})
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.helper.graph.to_data())

    def test_face_and_edge_modes_replace_each_other_and_escape_cancels_only_picker(self):
        self.session.add_point([2., 3., 1.])
        self.session.pick_face.click()
        self.assertTrue(self.session.pick_face.isChecked())
        self.session.pick_edge.click()
        self.assertEqual(self.session.reference_picker.mode, 'edge')
        self.assertFalse(self.session.pick_face.isChecked())
        self.assertTrue(self.session.pick_edge.isChecked())
        self.assertTrue(self.session.cancel_orientation_pick())
        self.assertFalse(self.session.pick_edge.isChecked())
        self.assertTrue(self.session.active)
        self.assertEqual(self.session.points, [[2., 3., 1.]])

    def test_an_edge_of_rebuilt_stock_is_stale_until_explicitly_reselected(self):
        self.choose_edge()
        self.manager.history_edit_graph.edit(self.helper.body.id, parameters={
            **self.helper.body.parameters, 'position': [5., 3., 4.],
        })
        self.session.refresh()
        self.assertIsNone(self.session.manipulator)
        self.assertFalse(self.session.click())
        self.assertEqual(self.session.points, [])
        self.choose_edge()
        self.assertIsNotNone(self.session.manipulator)

    def test_round_caps_do_not_offer_an_axial_seam_as_a_visible_straight_edge(self):
        graph = self.manager.history_edit_graph
        old = self.helper.body
        cylinder = replace(old, parameters={'type': 'cylinder', 'dimensions': [5., 8.]})
        self.manager.history_edit_graph = graph.replacing(cylinder)
        self.session.refresh()
        self.session.pick_edge.click()
        self.assertFalse(self.session.reference_picker.active)
        self.assertFalse(self.session.pick_edge.isChecked())
        self.assertEqual(self.session.points, [])
