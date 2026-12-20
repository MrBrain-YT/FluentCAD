"""Finite CAD tangency for a saved Slider follower and separate support drive."""

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Sphere
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.tangent_drive_dialog import FRAME_COUNT, TangentDriveDialog, offer_tangent_animation, open_tangent_drive
from UI.main.tangent_relationship_dialog import (TangentRelationshipDialog, _POINT_PATH, _REVIEW_PATH,
                                                 open_tangent_relationship)
from UI.model.ActionManager import ActionManager
from UI.model.assembly_animation import AssemblyMotion
from UI.model.component_contact import CONTACT_SETTINGS_KIND
from UI.model.component_graph import REVOLUTE_JOINT_KIND, SLIDER_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.joint_origin import (JOINT_CIRCLE_CENTER, JOINT_FACE_CENTER, live_joint_frame,
                                   prepare_joint_circle_center, prepare_joint_face_center, prepare_joint_offset)
from UI.model.rigid_joint import (drive_revolute_joint, drive_slider_joint, prepare_revolute_joint,
                                  prepare_slider_joint)
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tangent_contact_geometry import assert_no_pair_penetration, solve_contact
from UI.model.tangent_drive import TangentDrive
from UI.model.tangent_relationship import (TANGENT_KIND, active_tangent_relationship, live_tangent_position,
                                           make_tangent_face_reference, prepare_tangent_relationship,
                                           read_tangent_relationship)
from test_planar_patch_surface import _brep


def _top(body, axis=cad.Vector(0, 0, 1)):
    return max(body.faces(), key=lambda face: face.normal_at().dot(axis))


def _face_id(shape, native_face):
    return next(i for i, face in enumerate(shape.faces()) if face.is_same(native_face))


def _center(face):
    return cad.Vector(BRepAdaptor_Surface(face.wrapped).Sphere().Location().Coord())


def _sphere(radius, center):
    return cad.Solid.make_sphere(radius).moved(cad.Pos(*center))


def _plane(z, dx=24., dy=24., *, center=(0., 0.)):
    return cad.Face.make_rect(dx, dy, cad.Plane((center[0], center[1], z)))


def _sphere_side(sphere):
    return next(face for face in sphere.faces() if face.geom_type == cad.GeomType.SPHERE)


def fixture(*, sphere=False, driver='slider', tilt=None, lateral=2., follower_min=-32.):
    hinge = driver == 'revolute'
    if hinge and not sphere:
        raise ValueError('This fixture uses a spherical cam on the hinge.')
    primitives = [
        ('Fixed follower guide', 'box', [2., 2., 2.], [0., 0., 0.]),
        ('Follower shaft', 'box', [2., 2., 2.], [0., 0., 30.]),
        ('Follower head', 'sphere', [3.], [14., 0., 35.]),
        ('Fixed support guide', 'cylinder', [2., 6.], [20., 0., -10.]) if hinge else
        ('Fixed support guide', 'box', [2., 2., 2.], [35., 0., 0.]),
        ('Supporting carrier', 'cylinder', [1., 4.], [20., 0., -5.]) if hinge else
        ('Supporting carrier', 'box', [2., 2., 2.], [35., 0., 11.]),
        ('Support', 'sphere', [4.], [17. if hinge else 14. + lateral, 0., 15.]) if sphere else
        ('Support', 'box', [14., 14., 4.], [14., 0., 13.]),
    ]
    made = []
    for name, primitive, size, offset in primitives:
        made.append(Feature.create(name, 'primitive', {'type': primitive, 'dimensions': size, 'position': offset},
                                   made[-1].id if made else None))
    base = FeatureGraph(made)
    ids = base.body_names[base.latest_solid_id]
    for label, members in (('Follower', ids[1:3]), ('Support carrier', ids[4:6])):
        component = Feature.create(label, 'component_create', new_component_parameters(label))
        made.extend((component, Feature.create('Assign', 'component_assign',
                     {'destination': component.id, 'body_ids': list(members)}, base.latest_solid_id)))
    if tilt:
        made.append(Feature.create('Oblique assembly', 'move',
            {'rotation': list(tilt), 'translation': [4., 7., -4.], 'body_targets': list(ids)}, base.latest_solid_id))
    graph = FeatureGraph(made, previous=base)
    shape = graph.latest_solid
    z = cad.Plane(cad.Rot(*(tilt or (0., 0., 0.)))).z_dir
    origins = []
    for index in (0, 1, 3, 4):
        body = shape.solids()[index]
        if hinge and index >= 3:
            native = [edge for edge in body.edges() if edge.geom_type == cad.GeomType.CIRCLE]
            rim = (max if index == 3 else min)(native, key=lambda edge: edge.arc_center.dot(z))
            selected = next(i for i, edge in enumerate(shape.edges()) if edge.is_same(rim))
            source_id, args = prepare_joint_circle_center(graph, selected)
            kind = JOINT_CIRCLE_CENTER
        else:
            source_id, args = prepare_joint_face_center(graph, _face_id(shape, _top(body, z)))
            kind = JOINT_FACE_CENTER
        origin = Feature.create('Axis', kind, args, source_id)
        graph = graph.inserting(len(graph.features), [origin])
        graph = prepare_joint_offset(graph, origin.id, (0., 0., 0.), body_attached=True)
        origins.append(origin)
    joints = []
    for i in range(1 if driver is None else 2):
        moving, fixed = origins[2*i+1].id, origins[2*i].id
        if hinge and i:
            source, args = prepare_revolute_joint(graph, moving, fixed, angle=0.,
                                                  limits={'minimum': -130., 'maximum': 130.})
            kind = REVOLUTE_JOINT_KIND
        else:
            source, args = prepare_slider_joint(graph, moving, fixed, distance=1.,
                                               limits={'minimum': follower_min, 'maximum': 25.})
            kind = SLIDER_JOINT_KIND
        joint = Feature.create('Follower rail' if i == 0 else 'Support drive', kind, args, source)
        graph = graph.inserting(len(graph.features), [joint])
        if joint.id not in graph.results:
            raise AssertionError(graph.blocked)
        joints.append(joint)
    shape = graph.latest_solid
    pair = (_face_id(shape, _sphere_side(shape.solids()[2])),
            _face_id(shape, _sphere_side(shape.solids()[5]) if sphere else _top(shape.solids()[5], z)))
    return graph, tuple(joints), pair


def relation_step(graph, joint, faces, branch=None):
    references = [make_tangent_face_reference(graph, index) for index in faces]
    identity, parameters = prepare_tangent_relationship(graph, joint.id, *references, branch)
    return Feature.create('Tangent Relationship', TANGENT_KIND, parameters, identity)


def assemble(graph, joint, faces, branch=None):
    step = relation_step(graph, joint, faces, branch)
    ready = graph.inserting(len(graph.features), [step])
    if step.id not in ready.results:
        raise AssertionError(ready.blocked)
    return ready, step


class TangentContactGeometryTest(unittest.TestCase):
    def test_sphere_plane_oblique_axis_exact_contact_and_no_mutation(self):
        follower = _sphere_side(_sphere(3., (5., -4., 12.)))
        support = _plane(2.)
        axis = cad.Vector(.6, 0., .8)
        before = _brep(follower), _brep(support)
        contact = solve_contact(follower, support, axis)
        self.assertAlmostEqual(contact.delta, -8.75)
        self.assertAlmostEqual(contact.point.Z, 2.)
        self.assertAlmostEqual(contact.point.X, -.25)
        self.assertAlmostEqual(contact.normal.Z, 1.)
        self.assertIsNone(contact.line)
        self.assertEqual((_brep(follower), _brep(support)), before)

    def test_round_follower_cannot_touch_infinite_plane_outside_real_plate_or_hole(self):
        sphere = _sphere_side(_sphere(3., (5., -4., 12.)))
        for face in (_plane(2., 2., 2.), _plane(2.).cut(cad.Cylinder(2., 10.).translate((5., -4., 2.))).faces()[0]):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'outside'):
                solve_contact(sphere, face, (0., 0., 1.))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            solve_contact(sphere, _plane(2.), (1., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'unit Slider'):
            solve_contact(sphere, _plane(2.), (0., 0., 2.))
        with self.assertRaisesRegex(ValueError, 'opposite outward normals'):
            solve_contact(-sphere, _plane(2.), (0., 0., 1.))

    def test_sphere_sphere_branches_have_fixed_axial_sign_and_shared_native_normal(self):
        moving = _sphere_side(_sphere(3., (2., 0., 10.)))
        fixed = _sphere_side(_sphere(4., (0., 0., 0.)))
        height = math.sqrt(49. - 4.)
        for branch, sign in (('positive', 1.), ('negative', -1.)):
            solved = solve_contact(moving, fixed, (0., 0., 1.), branch)
            self.assertAlmostEqual(solved.delta, sign * height - 10.)
            self.assertAlmostEqual(solved.point.length, 4.)
            self.assertAlmostEqual(solved.point.Z, sign * 4. * height / 7.)
            self.assertAlmostEqual((_center(moving) + cad.Vector(0, 0, solved.delta)).length, 7.)
        with self.assertRaisesRegex(ValueError, 'fixed positive'):
            solve_contact(moving, fixed, (0., 0., 1.))
        for x in (7., 8.):
            with self.assertRaisesRegex(ValueError, 'singular'):
                solve_contact(_sphere_side(_sphere(3., (x, 0., 10.))), fixed, (0., 0., 1.), 'positive')

    def test_trimmed_spherical_patch_refuses_the_other_hemisphere(self):
        sphere = gp_Sphere(gp_Ax3(gp_Pnt(0., 0., 10.), gp_Dir(0., 0., 1.)), 3.)
        north = cad.Face(BRepBuilderAPI_MakeFace(sphere, 0., math.tau, .2, .5 * math.pi).Face())
        with self.assertRaisesRegex(ValueError, 'outside'):
            solve_contact(north, _plane(0.), (0., 0., 1.))

    def test_cylinder_plane_finds_clipped_segment_on_one_side_and_keeps_native_radius(self):
        orientation = cad.Plane((0., -7., 12.), x_dir=(1., 0., 0.), z_dir=(0., 1., 0.))
        cylinder = cad.Solid.make_cylinder(3., 14., plane=orientation)
        side = next(f for f in cylinder.faces() if f.geom_type == cad.GeomType.CYLINDER)
        plane = _plane(2., 8., 7.)
        with_hole = plane.cut(cad.Cylinder(.8, 8.).translate((0., 0., 2.))).faces()[0]
        self.assertEqual(len(with_hole.inner_wires()), 1)
        result = solve_contact(side, with_hole, (0., 0., 1.))
        self.assertAlmostEqual(result.delta, -7.)
        self.assertIsNotNone(result.line)
        start, stop = result.line
        self.assertAlmostEqual((stop - start).length, 2.7, places=6)
        self.assertAlmostEqual(result.point.Z, 2.)
        self.assertGreater(abs(result.point.Y), .8)
        self.assertAlmostEqual(abs(result.point.X), 0.)
        with self.assertRaisesRegex(ValueError, 'cylinder axis'):
            solve_contact(side, cad.Face.make_rect(25., 25., cad.Plane.XZ), (0., 1., 0.))
        with self.assertRaisesRegex(ValueError, 'does not overlap'):
            solve_contact(side, _plane(2., 3., 3., center=(9., 0.)), (0., 0., 1.))

    def test_parallel_cylinders_need_and_return_the_actual_shared_axial_segment(self):
        fixed = cad.Solid.make_cylinder(4., 12.)
        moving = cad.Solid.make_cylinder(3., 9.).translate((12., 1., 5.))
        side = lambda body: next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER)
        expected = math.sqrt(49. - 1.) - 12.
        result = solve_contact(side(moving), side(fixed), (1., 0., 0.), 'positive')
        self.assertAlmostEqual(result.delta, expected)
        self.assertAlmostEqual(result.line[0].Z, 5.)
        self.assertAlmostEqual(result.line[1].Z, 12.)
        self.assertAlmostEqual(result.normal.Y, 1. / 7.)
        self.assertAlmostEqual(result.point.Z, 8.5)
        assert_no_pair_penetration((moving.moved(cad.Pos(expected, 0., 0.)),), fixed)
        with self.assertRaisesRegex(ValueError, 'shared axial'):
            solve_contact(side(moving.translate((0., 0., 30.))), side(fixed), (1., 0., 0.), 'positive')
        line = cad.Plane((0., 0., 0.), z_dir=(0., 1., 0.))
        incomparable = cad.Solid.make_cylinder(4., 12., plane=line)
        with self.assertRaisesRegex(ValueError, 'parallel axes'):
            solve_contact(side(moving), side(incomparable), (1., 0., 0.), 'positive')
        with self.assertRaisesRegex(ValueError, 'parallel to the cylinder'):
            solve_contact(side(moving), side(fixed), (0., 0., 1.), 'positive')

    def test_sphere_and_cylinder_each_can_be_the_moving_follower(self):
        tube = cad.Solid.make_cylinder(4., 10.)
        tube_side = next(face for face in tube.faces() if face.geom_type == cad.GeomType.CYLINDER)
        head = _sphere_side(_sphere(3., (12., 1., 5.)))
        dist = math.sqrt(48.)
        result = solve_contact(head, tube_side, (1., 0., 0.), 'positive')
        self.assertAlmostEqual(result.delta, dist - 12.)
        self.assertAlmostEqual(result.point.Z, 5.)
        self.assertAlmostEqual(math.hypot(result.point.X, result.point.Y), 4.)
        self.assertIsNone(result.line)
        reverse = solve_contact(tube_side, head, (1., 0., 0.), 'negative')
        self.assertAlmostEqual(reverse.delta, 12. - dist)
        self.assertAlmostEqual(reverse.point.Z, 5.)
        with self.assertRaisesRegex(ValueError, 'outside'):
            solve_contact(_sphere_side(_sphere(3., (12., 1., 20.))), tube_side, (1., 0., 0.), 'positive')

    def test_oblique_slider_against_cylinder_accounts_for_radial_and_axial_travel(self):
        cylinder = cad.Solid.make_cylinder(4., 20.)
        support = next(face for face in cylinder.faces() if face.geom_type == cad.GeomType.CYLINDER)
        head = _sphere_side(_sphere(3., (10., 0., 10.)))
        contact = solve_contact(head, support, (.6, 0., .8), 'positive')
        self.assertAlmostEqual(contact.delta, -5.)
        self.assertAlmostEqual(contact.point.Z, 6.)
        self.assertAlmostEqual(contact.point.X, 4.)

    def test_conical_generator_against_aligned_plane_has_exact_finite_contact(self):
        solid = cad.Solid.make_cone(6., 3., 7.)
        face = next(f for f in solid.faces() if f.geom_type == cad.GeomType.CONE)
        surface = BRepAdaptor_Surface(face.wrapped)
        u = 1.24
        v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
        center = cad.Vector(surface.Value(u, (v0 + v1) / 2.).Coord())
        normal = -face.normal_at(center)
        target = cad.Face.make_rect(25., 25., cad.Plane(center + normal * 2.5, z_dir=normal))
        contact = solve_contact(face, target, normal)
        self.assertAlmostEqual(contact.delta, 2.5)
        self.assertIsNotNone(contact.line)
        self.assertAlmostEqual((contact.line[1] - contact.line[0]).length, math.hypot(3., 7.))
        self.assertLess((contact.point - (center + normal * 2.5)).length, 1.e-6)
        with self.assertRaisesRegex(ValueError, 'straight generator'):
            solve_contact(face, _plane(2.), (0., 0., 1.))

    def test_internal_sphere_in_cavity_pins_normal_and_limits_clearance(self):
        cavity = _sphere(8., (0., 0., 0.))
        stock = cad.Box(20., 20., 20.).cut(cavity)
        self.assertEqual(len(stock.solids()), 1)
        support = _sphere_side(stock)
        slider_head = _sphere(3., (1., 0., 0.))
        follower = _sphere_side(slider_head)
        contact = solve_contact(follower, support, (1., 0., 0.), 'positive', fit='internal')
        self.assertAlmostEqual(contact.delta, 4.)
        self.assertAlmostEqual(contact.point.X, 8.)
        self.assertAlmostEqual(contact.normal.X, -1.)
        assert_no_pair_penetration((slider_head.translate((4., 0., 0.)),), stock)
        with self.assertRaisesRegex(ValueError, 'saved contact fit'):
            solve_contact(follower, support, (1., 0., 0.), 'positive', fit='external')
        with self.assertRaisesRegex(ValueError, 'smaller radius'):
            solve_contact(_sphere_side(_sphere(9., (0., 0., 0.))), support, (1., 0., 0.), 'positive')

    def test_sphere_and_roller_contact_inside_cylindrical_bore(self):
        bore = cad.Solid.make_cylinder(8., 14.)
        block = cad.Box(24., 24., 10.).translate((0., 0., 7.)).cut(bore)
        support = next(face for face in block.faces() if face.geom_type == cad.GeomType.CYLINDER)
        roller = cad.Solid.make_cylinder(3., 12.).translate((1., 0., 1.))
        roller_face = next(face for face in roller.faces() if face.geom_type == cad.GeomType.CYLINDER)
        for moving, native in ((_sphere(3., (1., 0., 7.)), _sphere_side(_sphere(3., (1., 0., 7.)))),
                               (roller, roller_face)):
            with self.subTest(kind=native.geom_type):
                result = solve_contact(native, support, (1., 0., 0.), 'positive', fit='internal')
                self.assertAlmostEqual(result.delta, 4.)
                self.assertAlmostEqual(result.point.X, 8.)
                self.assertAlmostEqual(result.normal.X, -1.)
                assert_no_pair_penetration((moving.moved(cad.Pos(4., 0., 0.)),), block)
                if native.geom_type == cad.GeomType.CYLINDER:
                    self.assertAlmostEqual(result.line[0].Z, 2.)
                    self.assertAlmostEqual(result.line[1].Z, 12.)

    def test_internal_spherical_support_does_not_accept_a_cylindrical_follower(self):
        support = -_sphere_side(_sphere(8., (0., 0., 0.)))
        roller = cad.Solid.make_cylinder(3., 5.)
        moving = next(face for face in roller.faces() if face.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'requires a spherical follower'):
            solve_contact(moving, support, (1., 0., 0.), 'positive', fit='internal')

    def test_a_real_contact_does_not_mask_overlap_by_another_follower_body(self):
        stock = cad.Box(10., 10., 2.).translate((0., 0., -1.))
        tip = _sphere(2., (0., 0., 2.))
        penetrating = cad.Box(2., 2., 2.).translate((4., 0., -.5))
        evidence = _brep(stock), _brep(penetrating)
        assert_no_pair_penetration((tip,), stock)
        with self.assertRaisesRegex(ValueError, 'penetrate'):
            assert_no_pair_penetration((tip, penetrating), stock)
        self.assertEqual((_brep(stock), _brep(penetrating)), evidence)


class TangentRelationshipGraphTest(unittest.TestCase):
    def test_fixed_plane_preserves_exact_unrelated_solids_and_follows_body_local_transform(self):
        for tilt in (None, (13., -27., 18.)):
            with self.subTest(tilt=tilt):
                graph, joints, faces = fixture(driver=None, tilt=tilt)
                ready, step = assemble(graph, joints[0], faces)
                pose = live_tangent_position(ready, step.id)
                self.assertAlmostEqual(pose.travel, -17.)
                self.assertEqual(pose.indices, (1, 2))
                self.assertEqual(pose.support_index, 5)
                self.assertIsNone(pose.driver)
                self.assertEqual(ready.body_names[step.id], graph.body_names[graph.latest_solid_id])
                for i, (before, after) in enumerate(zip(graph.latest_solid.solids(), ready.latest_solid.solids(), strict=True)):
                    self.assertTrue(before.wrapped.IsPartner(after.wrapped))
                    if i not in (1, 2):
                        self.assertTrue(before.is_same(after))
                self.assertEqual(ready.feature_step(joints[0].id).parameters, joints[0].parameters)
                self.assertIsNotNone(live_joint_frame(ready, joints[0].parameters['moving']))
                self.assertEqual(active_tangent_relationship(ready).id, step.id)
                self.assertEqual(feature_dependencies(step), {joints[0].id})
                with self.assertRaisesRegex(ValueError, 'fixed support'):
                    TangentDrive(ready, step.id)

    def test_independent_slider_driver_moves_the_support_and_follower_transactionally(self):
        graph, joints, faces = fixture()
        ready, step = assemble(graph, joints[0], faces)
        pose = live_tangent_position(ready, step.id)
        self.assertEqual(pose.driver, joints[1].id)
        self.assertAlmostEqual(pose.travel, -16.)
        plan = TangentDrive(ready, step.id)
        review = plan.review(6.)
        self.assertAlmostEqual(review.contact.travel, -11.)
        self.assertAlmostEqual(review.contact.contact.point.Z, 21.)
        self.assertEqual(set(review.moved_indices), {1, 2, 4, 5})
        self.assertAlmostEqual(live_tangent_position(ready, step.id).travel, -16.)
        captured = plan.capture(ready, review)
        self.assertEqual(captured.feature_step(joints[0].id).parameters, joints[0].parameters)
        self.assertAlmostEqual(live_tangent_position(captured, step.id).travel, -11.)
        with self.assertRaisesRegex(ValueError, 'supporting joint'):
            drive_slider_joint(ready, joints[0].id, 3.)
        with self.assertRaisesRegex(ValueError, 'saved Slider limits'):
            plan.review(-30.)
        with self.assertRaisesRegex(ValueError, 'changed'):
            plan.capture(captured, review)
        with self.assertRaisesRegex(ValueError, 'limits'):
            plan.review(100.)

    def test_rotating_eccentric_cam_rebuilds_nonlinear_follower_and_refuses_missed_axis(self):
        graph, joints, faces = fixture(sphere=True, driver='revolute')
        ready, step = assemble(graph, joints[0], faces)
        self.assertEqual(read_tangent_relationship(step.parameters).branch, 'positive')
        self.assertEqual(read_tangent_relationship(step.parameters).fit, 'external')
        current = live_tangent_position(ready, step.id)
        self.assertAlmostEqual(current.travel, 15. + math.sqrt(49. - 9.) - 35.)
        moved = drive_revolute_joint(ready, joints[1].id, 90.)
        revised = live_tangent_position(moved, step.id)
        self.assertAlmostEqual(revised.travel, 15. + math.sqrt(49. - 45.) - 35.)
        head = _center(_sphere_side(moved.latest_solid.solids()[2]))
        support = _center(_sphere_side(moved.latest_solid.solids()[5]))
        self.assertAlmostEqual((head - support).length, 7.)
        with self.assertRaisesRegex(ValueError, 'misses the tangent round face'):
            drive_revolute_joint(ready, joints[1].id, 120.)
        self.assertAlmostEqual(live_tangent_position(ready, step.id).travel, current.travel)

    def test_saved_round_face_branch_does_not_switch_at_an_unsafe_driver_position(self):
        graph, joints, faces = fixture(sphere=True, lateral=2.)
        ready, step = assemble(graph, joints[0], faces)
        corrected = ready.replacing(replace(step, parameters={**step.parameters, 'branch': 'negative'}))
        original = live_tangent_position(ready, step.id)
        opposite = live_tangent_position(corrected, step.id)
        self.assertAlmostEqual(original.travel - opposite.travel, 2. * math.sqrt(45.))
        self.assertEqual(read_tangent_relationship(ready.feature_step(step.id).parameters).branch, 'positive')
        self.assertEqual(read_tangent_relationship(corrected.feature_step(step.id).parameters).branch, 'negative')
        moving = [make_tangent_face_reference(graph, face) for face in faces]
        for damage in ({'body_frame': False}, {'version': 2}, {'feature_id': 'other-solid'}):
            with self.subTest(damage=damage), self.assertRaises(ValueError):
                prepare_tangent_relationship(graph, joints[0].id, {**moving[0], **damage}, moving[1])

    def test_invalid_follower_limits_and_missing_reference_fail_closed(self):
        graph, joints, faces = fixture(follower_min=-12.)
        step = relation_step(graph, joints[0], faces)
        blocked = graph.inserting(len(graph.features), [step])
        self.assertNotIn(step.id, blocked.results)
        self.assertRegex(blocked.blocked[step.id], 'Slider limits')
        self.assertIs(blocked.latest_solid, graph.latest_solid)
        corrupted = replace(step, parameters={**step.parameters, 'moving_face': {
            **step.parameters['moving_face'], 'body_id': 'missing'}})
        ready = graph.inserting(len(graph.features), [corrupted])
        self.assertNotIn(corrupted.id, ready.results)
        self.assertIn('reviewed assembly bodies', ready.blocked[corrupted.id])
        graph2, joints2, faces2 = fixture()
        with self.assertRaises(ValueError):
            relation_step(graph2, joints2[0], (faces2[0], faces2[0]))

    def test_suppression_returns_original_follower_and_restores_exact_pose(self):
        graph, joints, faces = fixture()
        ready, step = assemble(graph, joints[0], faces)
        dormant = ready.with_suppression([step.id], True)
        self.assertIsNone(active_tangent_relationship(dormant))
        self.assertIs(dormant.latest_solid, graph.latest_solid)
        reactivated = dormant.with_suppression([step.id], False)
        self.assertAlmostEqual(live_tangent_position(reactivated, step.id).travel, -16.)
        paused = ready.with_suppression([joints[0].id], True)
        self.assertNotIn(step.id, paused.results)
        self.assertIn('active independent Slider', paused.blocked[step.id])

    def test_animation_routes_managed_joints_only_to_verified_drive(self):
        graph, joints, faces = fixture()
        ready, step = assemble(graph, joints[0], faces)
        owner = Mock()
        with patch('UI.main.tangent_drive_dialog.open_tangent_drive', return_value=True) as preview:
            self.assertTrue(offer_tangent_animation(owner, ready, focus_joint=joints[1].id))
            preview.assert_called_once_with(owner, step.id)
            preview.reset_mock()
            self.assertTrue(offer_tangent_animation(owner, ready, focus_joint=joints[0].id))
            preview.assert_called_once_with(owner, step.id)
            preview.reset_mock()
            self.assertIsNone(offer_tangent_animation(owner, ready, focus_joint='unrelated'))
            self.assertIsNone(offer_tangent_animation(owner, graph, focus_joint=joints[0].id))
            preview.assert_not_called()
        blocked = ready.with_suppression([joints[0].id], True)
        owner.shell_language = None
        self.assertFalse(offer_tangent_animation(owner, blocked))
        owner.report_status.assert_called_once()

    def test_conflicting_contact_and_regular_animate_model_are_explicitly_fenced(self):
        graph, joints, faces = fixture()
        ready, step = assemble(graph, joints[0], faces)
        with self.assertRaisesRegex(ValueError, 'Slider Tangency'):
            AssemblyMotion(ready)
        contact = Feature.create('Contacts', CONTACT_SETTINGS_KIND, {'mode': 'all', 'sets': []})
        with self.assertRaisesRegex(ValueError, 'cannot be combined'):
            ready.inserting(len(ready.features), [contact])
        with_contact = graph.inserting(len(graph.features), [contact])
        with self.assertRaisesRegex(ValueError, 'cannot be combined'):
            relation_step(with_contact, joints[0], faces)
        with self.assertRaisesRegex(ValueError, 'Only one active'):
            ready.inserting(len(ready.features), [replace(step, id='other')])

    def test_version_260_tracks_live_and_redo_without_accepting_downgrade(self):
        graph, joints, faces = fixture(sphere=True)
        ready, step = assemble(graph, joints[0], faces)
        driven = TangentDrive(ready, step.id).review(6.).candidate
        with TemporaryDirectory() as directory:
            for location in ('live', 'undo', 'redo'):
                active = driven if location == 'live' else graph
                history = {key: [driven.to_data()] if location == key else [] for key in ('undo', 'redo')}
                path = Path(directory, location + '.fcad')
                bad = Path(directory, location + '-wrong.fcad')
                save_snapshot(path, active.latest_solid, [], [], feature_graph=active, graph_history=history)
                _, _, _, restored, stored = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                self.assertEqual(restored.to_data(), active.to_data())
                self.assertEqual(stored, history)
                if location == 'live':
                    self.assertAlmostEqual(live_tangent_position(restored, step.id).travel,
                                           live_tangent_position(driven, step.id).travel, places=7)
                with ZipFile(path) as a, ZipFile(bad, 'w') as destination:
                    for member in a.namelist():
                        value = a.read(member)
                        if member == 'manifest.json':
                            data = json.loads(value)
                            self.assertEqual(data['version'], 260)
                            data['version'] = 259
                            value = json.dumps(data)
                        destination.writestr(member, value)
                with self.assertRaisesRegex(ValueError, 'Slider Tangency archive version'):
                    load_snapshot(bad)


class TangentViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.plotter = plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        owner.plotter = plotter
        self.manager = manager = owner.action_manager = ActionManager(plotter)
        self.browser = browser = owner.model_browser = ModelBrowser(owner.window)
        owner.report_status = Mock()
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: browser.refresh(manager)

        def release():
            browser.object_command_requested.disconnect()
            manager.timeline_callback = lambda: None
            owner.window.close()
            owner.window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(owner.window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(release)

    def install(self, graph):
        self.manager.install_parametric_graph(graph)
        self.plotter.show(auto_close=False)
        self.assertIs(self.manager.parametric_graph, graph)

    def check_overlay(self):
        for name in (_REVIEW_PATH, _POINT_PATH):
            self.assertIn(name, self.plotter.actors)
            actor = self.plotter.actors[name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())

    def check_cleanup(self):
        self.assertNotIn(_REVIEW_PATH, self.plotter.actors)
        self.assertNotIn(_POINT_PATH, self.plotter.actors)
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(self.manager.operation_scene_click)

    def click_browser_action(self, label):
        context = self.browser._object_menu(self.browser.tangent_group.child(0))
        try:
            next(item for item in context.actions() if item.text() == label).trigger()
        finally:
            context.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(context, QtCore.QEvent.DeferredDelete)

    def test_ctrl_preselected_tangent_faces_preview_then_commit_one_undo_redo(self):
        graph, joints, faces = fixture()
        self.install(graph)
        self.manager.selected_face_ids.update(faces)
        mapper = self.plotter.actors['main_part'].GetMapper()
        original_mesh = mapper.GetInput()


        def run(dialog, *, accept):
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertTrue(dialog.review_button.isEnabled())
            self.assertEqual(dialog.follower.currentData(), joints[0].id)
            dialog.review_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.check_overlay()
            self.assertLess(mapper.GetInput().GetNumberOfCells(), original_mesh.GetNumberOfCells())
            self.assertIn('-16', dialog.message.text())
            self.assertEqual(dialog.driver.text(), 'Support drive')
            if not accept:
                return QtWidgets.QDialog.DialogCode.Rejected
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        with patch.object(TangentRelationshipDialog, 'exec', lambda dialog: run(dialog, accept=False)):
            self.assertFalse(open_tangent_relationship(self.owner, follower_id=joints[0].id))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)
        self.check_cleanup()
        self.assertIs(mapper.GetInput(), original_mesh)
        with patch.object(TangentRelationshipDialog, 'exec', lambda dialog: run(dialog, accept=True)):
            self.assertTrue(open_tangent_relationship(self.owner, follower_id=joints[0].id))
        self.assertEqual(len(self.manager.graph_undo), 1)
        committed = self.manager.parametric_graph
        step = committed.features[-1]
        self.assertEqual(step.kind, TANGENT_KIND)
        self.assertEqual(self.browser.tangent_group.childCount(), 1)
        self.assertIn('Follower rail', self.browser.tangent_group.child(0).toolTip(0))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.browser.tangent_group.childCount(), 0)
        self.assertTrue(self.manager.redo_solid())
        self.assertAlmostEqual(live_tangent_position(self.manager.parametric_graph, step.id).travel, -16.)
        self.check_cleanup()

    def test_scene_picker_cannot_take_support_as_follower_and_cancel_pick_preserves_graph(self):
        graph, joints, faces = fixture(driver=None)
        self.install(graph)

        def run(dialog):
            self.assertFalse(dialog.review_button.isEnabled())
            dialog.pick_buttons['moving_face'].click()
            with patch.object(self.manager, '_get_face_under_mouse', return_value=(faces[1], None)):
                self.manager.operation_scene_click()
            self.assertIsNone(dialog.references['moving_face'])
            self.assertIn('does not match', dialog.message.text())
            with patch.object(self.manager, '_get_face_under_mouse', return_value=(faces[0], None)):
                self.manager.operation_scene_click()
            self.assertIsNotNone(dialog.references['moving_face'])
            self.assertFalse(dialog.picking_geometry)
            dialog.pick_buttons['support_face'].click()
            self.assertTrue(dialog.cancel_geometry_pick())
            self.assertFalse(dialog.cancel_geometry_pick())
            dialog.pick_buttons['support_face'].click()
            with patch.object(self.manager, '_get_face_under_mouse', return_value=(faces[1], None)):
                self.manager.operation_scene_click()
            dialog.review_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.check_overlay()
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(TangentRelationshipDialog, 'exec', run):
            self.assertFalse(open_tangent_relationship(self.owner, follower_id=joints[0].id))
        self.assertIs(self.manager.parametric_graph, graph)
        self.check_cleanup()

    def test_editing_current_solved_face_rebinds_to_input_without_mixing_timeline_states(self):
        graph, joints, faces = fixture(sphere=True)
        ready, step = assemble(graph, joints[0], faces)
        self.install(ready)
        actual_shape = ready.latest_solid
        now = _face_id(actual_shape, _sphere_side(actual_shape.solids()[2]))

        def run(dialog):
            self.assertEqual(dialog.side.currentData(), 'positive')
            dialog.pick_buttons['moving_face'].click()
            self.assertTrue(dialog.use_index(now))
            self.assertEqual(dialog.references['moving_face']['feature_id'], step.input_id)
            dialog.side.setCurrentIndex(dialog.side.findData('negative'))
            dialog.review_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertEqual(dialog.position.recipe.branch, 'negative')
            self.check_overlay()
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        with patch.object(TangentRelationshipDialog, 'exec', run):
            self.click_browser_action('Edit Tangent Relationship')
        graph_after = self.manager.parametric_graph
        self.assertEqual(graph_after.features[-1].id, step.id)
        self.assertEqual(graph_after.feature_step(step.id).parameters['branch'], 'negative')
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.feature_step(step.id).parameters['branch'], 'positive')
        self.check_cleanup()

    def test_drive_preview_captures_driver_and_follower_in_one_undo(self):
        graph, joints, faces = fixture()
        ready, step = assemble(graph, joints[0], faces)
        self.install(ready)

        def run(dialog):
            self.assertTrue(dialog.property('anchorUnderCube'))
            dialog.target.setValue(6.)
            dialog.review_button.click()
            self.assertIsNotNone(dialog.preview, dialog.message.text())
            self.assertAlmostEqual(dialog.preview.contact.travel, -11.)
            self.check_overlay()
            self.assertIs(self.manager.parametric_graph, ready)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        with patch.object(TangentDriveDialog, 'exec', run):
            self.click_browser_action('Drive Tangent Relationship')
        self.assertAlmostEqual(live_tangent_position(self.manager.parametric_graph, step.id).travel, -11.)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(live_tangent_position(self.manager.parametric_graph, step.id).travel, -16.)
        self.check_cleanup()

    def test_range_review_stops_at_first_unreachable_pose_does_not_allow_capture(self):
        graph, joints, faces = fixture(sphere=True, driver='revolute')
        ready, step = assemble(graph, joints[0], faces)
        self.install(ready)

        def run(dialog):
            dialog.target.setValue(120.)
            self.assertTrue(dialog.play())
            for _ in range(FRAME_COUNT):
                if not dialog.busy:
                    break
                dialog._step()
            self.assertFalse(dialog.busy)
            self.assertFalse(dialog.ok.isEnabled())
            self.assertIsNone(dialog.preview)
            self.assertIn('Range blocked at', dialog.message.text())
            self.assertNotIn(_POINT_PATH, self.plotter.actors)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(TangentDriveDialog, 'exec', run):
            self.assertFalse(open_tangent_drive(self.owner, step.id))
        self.assertIs(self.manager.parametric_graph, ready)
        self.assertFalse(self.manager.graph_undo)
        self.check_cleanup()

    def test_assembly_revision_change_invalidates_review_and_restores_picker(self):
        graph, joints, faces = fixture()
        self.install(graph)
        self.manager.selected_face_ids.update(faces)
        self.owner.documents = tabs = Mock()
        tabs.current = object()

        def run(dialog):
            dialog.review_button.click()
            self.assertIsNotNone(dialog.candidate)
            tabs.current = object()
            dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('assembly changed', dialog.message.text())
            self.assertNotIn(_REVIEW_PATH, self.plotter.actors)
            return QtWidgets.QDialog.DialogCode.Rejected

        with patch.object(TangentRelationshipDialog, 'exec', run):
            self.assertFalse(open_tangent_relationship(self.owner, follower_id=joints[0].id))
        self.assertIs(self.manager.parametric_graph, graph)
        self.check_cleanup()
