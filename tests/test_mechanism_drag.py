"""Inverse motion from a material point, checked against native feature replay."""
from math import cos, radians, sin
from types import SimpleNamespace
import unittest

import numpy as np
from OCP.gp import gp_Pnt

from test_multiaxis_drag import _examples
from test_zz_serial_joints import native_chain
from test_zz_slider_contact_drive import fixture as contact_slider
from test_zz_tangent_relationship import fixture as tangent_pair, assemble
from UI.model.drag_projection import ProjectedDrag
from UI.model.mechanism_drag import prepare_mechanism_drag
from UI.model.tangent_relationship import live_tangent_position


def project(point):
    x, y, z = point
    return np.array([x - .35 * y, .5 * y + .8 * z]) * (5000. / (500. + .1 * z))


def world(location, anchor):
    return gp_Pnt(*anchor).Transformed(location.wrapped.Transformation()).Coord()


class DragProjectionTest(unittest.TestCase):
    def assert_reachable(self, plan, point, requested):
        start = project(point)
        target = project(world(plan.coordinates(requested)[plan.target], point))
        drag = ProjectedDrag(plan, point, start, project)
        for t in (.25, .75, 1.):
            solved = drag.solve(start + t * (target - start))
        actual = project(world(plan.coordinates(solved)[plan.target], point))
        np.testing.assert_allclose(actual, target, atol=.01)
        self.assertEqual(drag.solve(start), plan.initial)
        return solved

    def test_tilted_chain_projects_the_same_grab_point_as_native_link_replay(self):
        for linked in (False, True):
            with self.subTest(linked=linked):
                _, graph, joints, _, _ = native_chain(tilted=True, add_link=linked)
                names = graph.body_names[graph.latest_solid_id]
                for joint in joints:
                    index = names.index(next(iter(joint.parameters['members'])))
                    plan = prepare_mechanism_drag(graph, index)
                    a = np.array(tuple(graph.latest_solid.solids()[index].vertices()[0].center()))
                    values = tuple(q + .5 for q in plan.initial)
                    np.testing.assert_allclose(plan.point(values, a),
                                               world(plan.coordinates(values)[plan.target], a), atol=1.e-7)
                    self.assert_reachable(plan, a, values)

    def test_bounded_and_continuous_hinges_on_both_sides_of_the_seam(self):
        def point(values, _anchor):
            angle = radians(values[0])
            return 100 * np.array([cos(angle), sin(angle)])
        for periodic, high, expected in ((True, 180., -170.), (False, 178., 178.)):
            plan = SimpleNamespace(angular=(True,), periodic=(periodic,),
                                   bounds=((-180., high),), initial=(170.,), point=point)
            start = point(plan.initial, None)
            drag = ProjectedDrag(plan, start, start, lambda x: x)
            self.assertAlmostEqual(drag.solve(point((190.,), None))[0], expected, places=3)
            self.assertAlmostEqual(drag.solve(point((175.,), None))[0], 175., places=3)

    def test_four_multi_axis_joint_types_reach_the_pointer_and_capture(self):
        for graph, feature, initial, _final, _axes in _examples():
            with self.subTest(joint=feature.kind):
                plan = prepare_mechanism_drag(graph, 1)
                point = tuple(graph.latest_solid.solids()[1].vertices()[0].center())
                solved = self.assert_reachable(plan, point, tuple(i + 1. for i in initial))
                self.assertIsNot(plan.capture(solved), graph)

    def test_live_slider_stops_on_contact_before_its_numeric_limit(self):
        graph, joint, _ = contact_slider(tilt=(11., 24., -13.))
        index = graph.body_names[graph.latest_solid_id].index(next(iter(joint.parameters['members'])))
        plan = prepare_mechanism_drag(graph, index)
        movement, = plan.coordinates((65.,))
        self.assertAlmostEqual(movement.position.length, 14. - 1.e-6)
        result = plan.capture((65.,))
        self.assertAlmostEqual(result.feature_step(joint.id).parameters['drive_distance'], 16. - 1.e-6)

    def test_tangent_follower_and_driver_use_the_same_two_body_transforms(self):
        graph, joints, faces = tangent_pair()
        graph, relation = assemble(graph, joints[0], faces)
        for body in (1, 4):
            plan = prepare_mechanism_drag(graph, body)
            solved = self.assert_reachable(plan, (10., 0., 20.), (6.,))
            for move in plan.coordinates(solved):
                self.assertAlmostEqual(move.position.Z, 5., places=3)
            updated = plan.capture(solved)
            self.assertAlmostEqual(live_tangent_position(updated, relation.id).travel, -11., places=3)

    def test_eccentric_cam_rotates_and_its_follower_stays_on_the_slider(self):
        graph, joints, faces = tangent_pair(sphere=True, driver='revolute')
        graph, relation = assemble(graph, joints[0], faces)
        plan = prepare_mechanism_drag(graph, 4)
        solved = self.assert_reachable(plan, (23., 0., 15.), (20.,))
        _, follower = plan.coordinates(solved)
        revised = plan.capture(solved)
        self.assertAlmostEqual(live_tangent_position(revised, relation.id).travel
                               - live_tangent_position(graph, relation.id).travel, follower.position.Z)
