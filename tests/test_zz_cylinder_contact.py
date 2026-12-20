"""Strict swept contact for certified cylinders, not their rendered mesh or AABB."""

from dataclasses import replace
from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json

import build123d as cad

from test_component_contact import assembly, with_policy
from UI.model.component_contact import (
    AXIAL_CYLINDER_SOLVER, BOX_GROUP_SOLVER, Participant, PrimitiveGroup, eligible_for_contact,
    solve_contact_motion,
)
from UI.model.component_placement import PLACEMENT_KIND, prepare_placement
from UI.model.cylinder_translation_contact import ContactCylinder, certified_cylinder
from UI.model.feature_graph import Feature
from UI.model.oriented_box_contact import oriented_box
from UI.model.snapshot import load_snapshot, save_snapshot


def participant(name, solid):
    return Participant(name, name, name, PrimitiveGroup((solid,)))


def cylinder(baseline, *, center=(0., 0., 0.), axis=(0., 0., 1.), radius=2., half=2.):
    return participant(baseline, ContactCylinder(center, axis, radius, half))


class CylinderContactTest(TestCase):
    def test_native_full_round_solid_only_and_arbitrary_rigid_pose(self):
        rotation = cad.Rot(23., -31., 17.)
        position = cad.Pos(7., -4., 13.) * rotation
        body = cad.Solid.make_cylinder(2., 8.).moved(position)
        exact = certified_cylinder(body)
        self.assertIsNotNone(exact)
        self.assertAlmostEqual(exact.radius, 2.)
        self.assertAlmostEqual(exact.half_height, 4.)
        frame = cad.Plane(position)
        self.assertLess((cad.Vector(exact.axis) - frame.z_dir).length, 1.e-10)
        self.assertLess((cad.Vector(exact.center) - (frame.origin + frame.z_dir * 4.)).length, 1.e-10)
        bore = cad.Solid.make_cylinder(1., 8.).moved(position)
        self.assertIsNone(certified_cylinder(body.cut(bore)))
        self.assertIsNone(certified_cylinder(cad.Solid.make_cylinder(2., 8., angle=180.)))
        self.assertIsNone(certified_cylinder(cad.Solid.make_cone(2., 3., 8.)))

    def test_parallel_cylinders_axial_radial_reverse_and_initial_tangency(self):
        mover = cylinder('mover')
        fixed = cylinder('far', center=(12., 3., 0.), axis=(0., 0., -1.))
        move = solve_contact_motion(mover, (fixed,), (30., 0., 0.))
        self.assertEqual(move.blocker, 'far')
        expected = 12. - sqrt(7.) - 1.e-6
        self.assertAlmostEqual(move.displacement[0], expected)
        reverse = solve_contact_motion(fixed, (mover,), (-30., 0., 0.))
        self.assertAlmostEqual(reverse.displacement[0], -expected)
        axial = cylinder('axial', center=(0., 0., 20.), half=3.)
        self.assertAlmostEqual(solve_contact_motion(mover, (axial,), (0., 0., 30.)).displacement[2], 15. - 1.e-6)
        touching = cylinder('touch', center=(0., 0., 4.))
        self.assertEqual(solve_contact_motion(mover, (touching,), (0., 0., 30.)).displacement, (0., 0., 0.))
        self.assertEqual(solve_contact_motion(mover, (touching,), (0., 0., -30.)).displacement, (0., 0., -30.))
        grazing = cylinder('grazing', center=(10., 4., 0.))
        self.assertEqual(solve_contact_motion(mover, (grazing,), (15., 0., 0.)).displacement, (15., 0., 0.))

    def test_radial_and_axial_overlap_intervals_must_meet_in_time(self):
        mover = cylinder('mover', radius=1., half=1.)
        missed = cylinder('missed', center=(8., 0., 1.), radius=1., half=1.)
        hit = cylinder('hit', center=(8., 0., 8.), radius=1., half=1.)
        self.assertEqual(solve_contact_motion(mover, (missed,), (16., 0., 16.)).displacement, (16., 0., 16.))
        motion = solve_contact_motion(mover, (hit,), (16., 0., 16.))
        self.assertEqual(motion.blocker, 'hit')
        self.assertAlmostEqual(motion.displacement[0], 6. - 1.e-6 / sqrt(2.))
        kissing = cylinder('single instant', center=(8., 0., 4.), radius=1., half=1.)
        self.assertEqual(solve_contact_motion(mover, (kissing,), (16., 0., 16.)).displacement, (16., 0., 16.))
        with self.assertRaisesRegex(ValueError, 'already overlap'):
            solve_contact_motion(mover, (cylinder('overlap', center=(1., 0., 1.)),), (16., 0., 16.))

    def test_box_rounded_corner_caps_and_incompatible_axes(self):
        body = cad.Solid.make_box(4., 4., 4.).moved(cad.Pos(8., -2., -2.))
        box = participant('box', oriented_box(body))
        mover = cylinder('mover', center=(0., 3., 0.), radius=2., half=1.)
        expected = 8. - sqrt(3.) - 1.e-6
        self.assertAlmostEqual(solve_contact_motion(mover, (box,), (20., 0., 0.)).displacement[0], expected)
        self.assertAlmostEqual(solve_contact_motion(box, (mover,), (-20., 0., 0.)).displacement[0], -expected)
        moving_above = cylinder('above', center=(0., 3., 3.), radius=2., half=1.)
        self.assertEqual(solve_contact_motion(moving_above, (box,), (20., 0., 0.)).displacement, (20., 0., 0.))
        for bad in ((0., 2. ** -.5, 2. ** -.5), (1.e-9, 0., 1.)):
            tilted = cylinder('tilted', axis=bad)
            with self.assertRaisesRegex(ValueError, 'requires parallel'):
                solve_contact_motion(tilted, (box,), (20., 0., 0.))
            with self.assertRaisesRegex(ValueError, 'requires parallel'):
                solve_contact_motion(tilted, (mover,), (20., 0., 0.))

    def test_saved_policy_enrolls_cylinder_and_replays_ordinary_component_move(self):
        graph, (first, second, _third) = assembly()
        original = graph.features[0]
        changed = replace(original, parameters={'type': 'cylinder', 'dimensions': [3., 10.],
                                                'position': [0., 0., 0.]})
        graph = graph.replacing(changed)
        self.assertNotIn(first.id, eligible_for_contact(graph))
        self.assertIn(first.id, eligible_for_contact(graph, include_cylinders=True))
        before, _ = with_policy(graph, 'sets', (first.id, second.id), solver=BOX_GROUP_SOLVER)
        with self.assertRaisesRegex(ValueError, 'no longer'):
            prepare_placement(before, first.id, (60., 0., 0.))
        graph, _ = with_policy(graph, 'sets', (first.id, second.id), solver=AXIAL_CYLINDER_SOLVER)
        source, arguments = prepare_placement(graph, first.id, (60., 0., 0.))
        move = graph.inserting(len(graph.features), [Feature.create(
            'Translate', PLACEMENT_KIND, arguments, source)])
        self.assertAlmostEqual(arguments['translation'][0], 12. - 1.e-6)
        self.assertEqual(arguments['translation'][1:], [0., 0.])
        with TemporaryDirectory() as loc:
            path = Path(loc, 'cylinder-stop.fcad')
            save_snapshot(path, move.latest_solid, [], [], feature_graph=move)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 242)
            *_, restored = load_snapshot(path, include_feature_graph=True)
        self.assertEqual(restored.features[-1].parameters, arguments)
        shifted = restored.replacing(replace(restored.features[1],
                                             parameters={**restored.features[1].parameters, 'position': [22., 0., 0.]}))
        self.assertIn('altered this contact stop', shifted.blocked[restored.features[-1].id])
