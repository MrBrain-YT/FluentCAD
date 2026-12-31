"""Delete a physical thread after later operations have broken its carrier."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from build123d import GeomType as G

from UI.model.delete_face_heal import heal_executor
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.heal_worker import encode
from UI.model.legacy_conversion import encode_body
from UI.model.removal_selection import removal_choices
from UI.model.remove_modeled_thread import (
    interrupted_helix, thread_targets, try_remove_thread, verify_thread_removal,
)
from UI.model.smart_delete_faces import prepare_face_delete
from UI.model.solid_details import thread_face
from UI.model.solid_operations import import_step_body
from UI.model.split_face_review import same_patch_locus


def _clip(body, distance, normal=(1., 0., 0.)):
    plane = cad.Plane((distance, 0., 0.), z_dir=normal)
    return body.split(plane, keep=cad.Keep.BOTTOM)


def _threaded(body, **options):
    wall, = body.faces().filter_by(G.CYLINDER)
    threaded, = thread_face(body, wall, 1.5, .4, **options).solids()
    return threaded


class DamagedThreadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blank = cad.Solid.make_cylinder(4., 6.)
        cls.threaded = _threaded(cls.blank)

    def setUp(self):
        self.enterContext(heal_executor(lambda *_: self.fail('unexpected generic extrapolation')))

    def delete(self, before, expected, *, from_crest=False):
        source = encode(before.wrapped)
        faces = before.faces()
        pick = min(faces.filter_by(G.CYLINDER if from_crest else G.BSPLINE), key=lambda f: f.area)
        group, = removal_choices(None, before, (faces.index(pick),))
        self.assertTrue(set(faces.filter_by(G.BSPLINE)) <= {faces[i] for i in group})
        after, = prepare_face_delete(None, before, group).solids()
        self.assertTrue(after.is_valid and after.is_manifold)
        self.assertAlmostEqual(after.volume, expected.volume, delta=1.e-5)
        self.assertEqual(len(after.faces()), len(expected.faces()))
        self.assertFalse(after.faces().filter_by(G.BSPLINE))
        self.assertTrue(verify_thread_removal(before, (pick,), after))
        self.assertEqual(encode(before.wrapped), source)
        return after

    def test_cut_beyond_axis_restores_every_isolated_turn_from_a_crest(self):
        before = _clip(self.threaded, -2.7)
        self.assertGreater(len(before.faces().filter_by(G.BSPLINE)), 10)
        after = self.delete(before, _clip(self.blank, -2.7), from_crest=True)
        self.assertFalse(after.is_inside((0., 0., 3.)))
        self.assertTrue(after.is_inside((-3.98, 0., 3.)))
        self.assertAlmostEqual(after.bounding_box().max.X, -2.7, places=6)
        mirrored = after.rotate(cad.Axis.Z, 180.)
        pick = before.faces().filter_by(G.BSPLINE)[0]
        self.assertFalse(verify_thread_removal(before, (pick,), mirrored))

    def test_two_flats_leave_two_disconnected_cylindrical_patches(self):
        def finish(body):
            return _clip(_clip(body, 2.8).rotate(cad.Axis.Z, 180.), 2.5)

        after = self.delete(finish(self.threaded), finish(self.blank))
        walls = after.faces().filter_by(G.CYLINDER)
        self.assertEqual(len(walls), 2)
        for wall in walls:
            self.assertAlmostEqual(wall.radius, 4.)
        for sign in (-1., 1.):
            self.assertTrue(after.is_inside((0., sign * 3.98, 2.)))
            self.assertFalse(after.is_inside((sign * 3., 0., 2.)))

    def test_stopped_flat_retains_both_shoulders(self):
        tool = cad.Solid.make_box(6., 12., 3.8).translate((2.7, -6., 1.2))
        before, = self.threaded.cut(tool).solids()
        after = self.delete(before, self.blank.cut(tool))
        for z, stock in ((1.19, True), (1.21, False), (4.99, False), (5.01, True)):
            self.assertEqual(after.is_inside((3.9, 0., z)), stock)

    def test_cross_drill_opens_into_a_shallow_flat(self):
        drill = cad.Solid.make_cylinder(.5, 12., cad.Plane((-6., 0., 3.2), z_dir=(1., 0., 0.)))

        def finish(body):
            return _clip(body, 3.7).cut(drill).solids()[0]

        after = self.delete(finish(self.threaded), finish(self.blank))
        for x in (-3.9, 0., 3.69):
            self.assertFalse(after.is_inside((x, 0., 3.2)))
            self.assertTrue(after.is_inside((x, 0., 3.72)))
        self.assertFalse(after.is_inside((3.71, 0., 3.72)))

    def test_skew_drill_breaking_out_across_the_edge_of_a_flat(self):
        drill = cad.Solid.make_cylinder(.62, 14., cad.Plane((-6., 1.3, .9), z_dir=(1., 0., .35)))

        def finish(body):
            return _clip(body, 3.7).cut(drill).solids()[0]

        before, expected = finish(self.threaded), finish(self.blank)
        after = self.delete(before, expected)
        self.assertTrue(any(not e.is_closed for e in after.edges().filter_by(G.ELLIPSE)))
        for face in expected.faces():
            self.assertTrue(any(same_patch_locus(face, f) for f in after.faces()))
        self.assertFalse(after.is_inside((3.69, 1.3, 4.29)))
        self.assertTrue(after.is_inside((3.69, 1.3, 5.)))
        self.assertFalse(after.is_inside((3.71, 1.3, 5.)))

    def test_internal_thread_preserves_each_drilled_branch_and_its_elliptical_mouth(self):
        plate = cad.Solid.make_box(18., 18., 6.).translate((-9., -9., 0.))
        smooth, = plate.cut(self.blank).solids()
        threaded = _threaded(smooth)
        plane = cad.Plane((-12., 1., 1.5), z_dir=(1., 0., .125))
        for depth, mouths in ((12., 1), (24., 2)):
            with self.subTest(depth=depth):
                drill = cad.Solid.make_cylinder(.5, depth, plane)
                before, = threaded.cut(drill).solids()
                expected, = smooth.cut(drill).solids()
                if mouths == 2:
                    # The two imported cylinder patches share an axis and
                    # can appear on either side of the thread in face order.
                    with TemporaryDirectory() as folder:
                        path = Path(folder) / 'cross.step'
                        cad.export_step(before.rotate(cad.Axis.Y, 33.).translate((3., 7., -4.)), path)
                        before, = import_step_body(str(path)).solids()
                    after = self.delete(before, expected.rotate(cad.Axis.Y, 33.).translate((3., 7., -4.)))
                    after = after.translate((-3., -7., 4.)).rotate(cad.Axis.Y, -33.)
                else:
                    after = self.delete(before, expected)
                self.assertEqual(len(after.edges().filter_by(G.ELLIPSE)), mouths)
                for face in expected.faces():
                    self.assertTrue(any(same_patch_locus(face, f) for f in after.faces()))
                self.assertFalse(after.is_inside((-6., 1., 2.25)))
                self.assertTrue(after.is_inside((-6., 1.51, 2.25)))
                self.assertEqual(after.is_inside((6., 1., 3.75)), depth == 12.)
                self.assertFalse(after.is_inside((0., 0., 3.)))

    def test_skew_drill_on_one_thread_keeps_the_other_turns_and_neighbor_body(self):
        relief = cad.Solid.make_cylinder(5., 1.).cut(cad.Solid.make_cylinder(3., 1.)).translate((0., 0., 2.8))
        shaft, = self.threaded.cut(relief).solids()
        neighbor = self.threaded.translate((15., 0., 0.))
        plane = cad.Plane((-6., 1.1, 1.02), z_dir=(1., 0., .08))
        for depth in (14., 2.45):
            with self.subTest(depth=depth):
                before, = shaft.cut(cad.Solid.make_cylinder(.5, depth, plane)).solids()
                part = cad.Part([neighbor, before])
                source = encode(part.wrapped)
                flanks = before.faces().filter_by(G.BSPLINE)
                low = next(f for f in flanks if f.bounding_box().max.Z < 3.)
                high = [f for f in flanks if f.bounding_box().min.Z > 3.]
                self.assertTrue(high)
                pick = (part.faces().index(low),)
                if depth == 14.:
                    group, = removal_choices(None, part, pick)
                    self.assertTrue(set(high).isdisjoint(part.faces()[i] for i in group))
                    kept, after = prepare_face_delete(None, part, group).solids()
                    self.assertTrue(kept.is_same(neighbor))
                    self.assertTrue(verify_thread_removal(before, (low,), after))
                    self.assertFalse(after.is_inside((3.8, 1.1, 1.804)))
                    for flank in high:
                        self.assertTrue(any(same_patch_locus(flank, f) for f in after.faces()))
                else:
                    # The bottom is cut by the groove. Its arc cannot prove
                    # a complete stop, nor is there a second drill mouth.
                    self.assertTrue(interrupted_helix(before.faces(), (low,)))
                    self.assertFalse(thread_targets(None, part, pick))
                    self.assertIsNone(try_remove_thread(before, (low,)))
                    for group in removal_choices(None, part, pick):
                        with self.assertRaises(ValueError):
                            prepare_face_delete(None, part, group)
                self.assertEqual(encode(part.wrapped), source)

    def test_keyway_deeper_than_the_root_preserves_its_floor(self):
        tool = cad.Solid.make_box(6., 2., 4.).translate((2.4, -1., 1.))
        before, = self.threaded.cut(tool).solids()
        floor, = (f for f in before.faces().filter_by(G.PLANE) if f.normal_at().X > .99)
        after = self.delete(before, self.blank.cut(tool))
        self.assertTrue(any(same_patch_locus(floor, f) for f in after.faces()))
        self.assertFalse(after.is_inside((3.7, .99, 2.)))
        self.assertTrue(after.is_inside((3.7, 1.01, 2.)))
        self.assertTrue(after.is_inside((-3.9, 0., 2.)))

    def test_longitudinal_cylindrical_cut_needs_an_arc_at_each_end(self):
        tool = cad.Solid.make_cylinder(1.15, 10.).translate((4., 0., -2.))
        before, = self.threaded.cut(tool).solids()
        expected, = self.blank.cut(tool).solids()
        after = self.delete(before, expected)
        for face in expected.faces():
            self.assertTrue(any(same_patch_locus(face, f) for f in after.faces()))
        for z in (.01, 3., 5.99):
            self.assertTrue(after.is_inside((2.84, 0., z)))
            self.assertFalse(after.is_inside((2.86, 0., z)))

        stopped, = self.threaded.cut(tool.translate((0., 0., -3.25))).solids()
        faces = stopped.faces()
        pick = faces.filter_by(G.BSPLINE)[0]
        self.assertTrue(interrupted_helix(faces, (pick,)))
        self.assertFalse(thread_targets(None, stopped, (faces.index(pick),)))
        self.assertIsNone(try_remove_thread(stopped, (pick,)))
        self.assertFalse(verify_thread_removal(stopped, (pick,), after))

    def test_opened_through_and_blind_bores_retain_radius_and_floor(self):
        for bottom in (0., -2.):
            with self.subTest(bottom=bottom):
                stock = cad.Solid.make_box(20., 18., 6. - bottom).translate((-10., -9., bottom))
                smooth, = stock.cut(self.blank).solids()
                before = _clip(_threaded(smooth), 2.)
                after = self.delete(before, _clip(smooth, 2.))
                wall, = after.faces().filter_by(G.CYLINDER)
                self.assertAlmostEqual(wall.radius, 4.)
                self.assertTrue(after.is_inside((-4.01, 0., 3.)))
                self.assertFalse(after.is_inside((-3.99, 0., 3.)))
                self.assertFalse(after.is_inside((1.99, 0., .01)))
                self.assertEqual(after.is_inside((1.99, 0., -.01)), bottom < 0.)

    def test_step_partial_left_hand_thread_with_oblique_flat_replays_with_pilot(self):
        drill = cad.Solid.make_cylinder(.7, 10.)

        def finish(body):
            cut, = _clip(body, 2.9, (1., .1, .05)).cut(drill).solids()
            return cut.rotate(cad.Axis.Y, 33.).translate((3., 7., -4.))

        expected = finish(self.blank)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'flat.step'
            cad.export_step(finish(_threaded(self.blank, offset=.5, length=3.8, left=True)), path)
            imported = import_step_body(str(path))
        graph = FeatureGraph([Feature.create('Stock', 'frozen_body', {'brep': encode_body(imported)})])
        before = graph.latest_solid
        faces = before.faces()
        seed = min(faces.filter_by(G.BSPLINE), key=lambda f: f.area)
        group, = removal_choices(graph, before, (faces.index(seed),))
        edited = prepare_face_delete(graph, before, group)
        self.assertEqual(edited.features[-1].kind, 'delete_face_heal')
        for candidate in (edited, FeatureGraph.from_data(edited.to_data())):
            after, = candidate.latest_solid.solids()
            self.assertTrue(after.is_valid and after.is_manifold)
            self.assertAlmostEqual(after.volume, expected.volume, delta=1.e-5)
            self.assertTrue(after.edges().filter_by(G.ELLIPSE))
            self.assertFalse(after.faces().filter_by(G.BSPLINE))
            self.assertEqual(sorted(round(f.radius, 6) for f in after.faces().filter_by(G.CYLINDER)), [.7, 4.])

    def test_a_missing_stop_in_the_groove_must_not_erase_intact_turns(self):
        # The second shoulder is entirely inside the groove, so extending
        # the surviving flat up to the cap would consume several crests.
        tool = cad.Solid.make_box(6., 12., .8).translate((3.7, -6., .7))
        before, = self.threaded.cut(tool).solids()
        source = encode(before.wrapped)
        faces = before.faces()
        pick = faces.filter_by(G.BSPLINE)[0]
        self.assertTrue(interrupted_helix(faces, (pick,)))
        self.assertFalse(thread_targets(None, before, (faces.index(pick),)))
        self.assertIsNone(try_remove_thread(before, (pick,)))
        self.assertFalse(verify_thread_removal(before, (pick,), _clip(self.blank, 3.7)))
        for targets in removal_choices(None, before, (faces.index(pick),)):
            with self.assertRaises(ValueError):
                prepare_face_delete(None, before, targets)
        self.assertEqual(encode(before.wrapped), source)
