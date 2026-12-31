"""Delete physical thread faces on native solids, including after history replay."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from build123d import GeomType as G

from UI.model.delete_face_heal import heal_executor
from UI.model.face_edit_feature import resolve_face_targets
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_worker import encode
from UI.model.removal_selection import feature_face_group, removal_choices
from UI.model.remove_modeled_thread import thread_targets, try_remove_thread, verify_thread_removal
from UI.model.smart_delete_faces import prepare_face_delete
from UI.model.solid_details import thread_face
from UI.model.solid_operations import import_step_body
from UI.model.split_face_review import same_patch_locus
from UI.model.surface_operations import hole_at_face_center
from UI.model.taper_pipe_threads import NPT_THREADS
from UI.model.thread_face_sets import complete_thread_cylinder


def _index(part, kind):
    return next(i for i, face in enumerate(part.faces()) if face.geom_type == kind)


def _top(part):
    return next(i for i, face in enumerate(part.faces()) if face.geom_type == G.PLANE and face.normal_at().Z > .99)


def _ref(graph, index):
    source = graph.latest_solid_id
    return make_reference(source, graph.latest_solid, 'face', index, graph.body_names[source], body_frame=True)


def _shaft(**options):
    blank = cad.Solid.make_cylinder(4., 6.)
    wall, = blank.faces().filter_by(G.CYLINDER)
    threaded, = thread_face(blank, wall, 1.5, .4, **options).solids()
    return blank, threaded


class RemoveModeledThreadTest(unittest.TestCase):
    def remove(self, before, *picks):
        source = encode(before.wrapped)
        after = try_remove_thread(before, picks)
        self.assertIsInstance(after, cad.Solid)
        self.assertTrue(after.is_valid and after.is_manifold)
        self.assertGreater(after.volume, before.volume)
        self.assertTrue(verify_thread_removal(before, picks, after))
        self.assertFalse(verify_thread_removal(before, picks, before))
        self.assertEqual(encode(before.wrapped), source)
        return after

    def test_fraction_of_one_turn_and_split_rails(self):
        blank, short = _shaft(offset=1., length=.72, left=True)
        self.assertAlmostEqual(self.remove(short, short.faces().filter_by(G.BSPLINE)[0]).volume,
                               blank.volume, places=6)
        _, body = _shaft()
        with cad.SkipClean():
            upper, lower = body.split(cad.Plane((0., 0., 2.7)), keep=cad.Keep.BOTH)
            split, = upper.fuse(lower).solids()
        faces = split.faces()
        splines = {i for i, face in enumerate(faces) if face.geom_type == G.BSPLINE}
        self.assertGreaterEqual(len(splines), 6)
        group = thread_targets(None, split, (min(splines),))
        self.assertTrue(splines.issubset(group))
        self.assertEqual(group, thread_targets(None, split, (max(splines),)))
        after = self.remove(split, *(faces[i] for i in group))
        wall, = after.faces().filter_by(G.CYLINDER)
        self.assertTrue(complete_thread_cylinder(wall))
        self.assertAlmostEqual(after.volume, blank.volume, places=6)

    def test_oblique_tool_stop_including_a_detached_flank(self):
        stop = cad.Plane((0., 0., 3.8), z_dir=(.24, 0., 1.))
        blank, body = _shaft(offset=.5, length=4., end_plane=stop)
        pieces = body.faces().filter_by(G.BSPLINE)
        self.assertGreater(len(pieces), 3)
        small = min(pieces, key=lambda face: face.area)
        group = thread_targets(None, body, (body.faces().index(small),))
        self.assertTrue(set(pieces).issubset(body.faces()[i] for i in group))
        after = self.remove(body, small)
        self.assertAlmostEqual(after.volume, blank.volume, places=6)
        self.assertEqual(len(after.faces()), 3)

    def test_longitudinal_split_keeps_the_straight_divisions_on_both_caps(self):
        blank, body = _shaft()
        plane = cad.Plane((1., 0., 0.), z_dir=(1., 0., 0.))
        with cad.SkipClean():
            halves = body.split(plane, keep=cad.Keep.BOTH)
            split, = halves[0].fuse(halves[1]).solids()
        group = thread_targets(None, split, (_index(split, G.BSPLINE),))
        self.assertGreater(len(group), 12)
        after = self.remove(split, *(split.faces()[i] for i in group))
        self.assertAlmostEqual(after.volume, blank.volume, places=6)
        caps = after.faces().filter_by(G.PLANE)
        self.assertEqual(len(caps), 4)
        for face in caps:
            seam, = face.edges().filter_by(G.LINE)
            self.assertAlmostEqual(seam.center().X, 1., places=6)
            self.assertAlmostEqual(seam.length, 2. * math.sqrt(15.), places=6)

    def test_short_unclipped_sweep_with_radial_stops(self):
        blank = cad.Solid.make_cylinder(4., 6.)
        path = cad.Helix(1.5, .45, 4., center=(0., 0., 1.25))
        points = [(4.075, 0., .7), (3.6, 0., 1.115), (3.6, 0., 1.385), (4.075, 0., 1.8)]
        tool = cad.sweep(cad.Face(cad.Wire.make_polygon(points)), path=path, is_frenet=True)
        before, = blank.cut(tool.rotate(cad.Axis.Z, 28.)).solids()
        group = thread_targets(None, before, (_index(before, G.BSPLINE),))
        after = self.remove(before, *(before.faces()[i] for i in group))
        self.assertAlmostEqual(after.volume, blank.volume, places=6)
        self.assertEqual(len(after.faces()), 3)

    def test_mitered_shaft_retains_elliptical_end_and_axial_hole(self):
        blank, body = _shaft()
        plane = cad.Plane((0., 0., 4.8), z_dir=(.2, .1, 1.))
        drill = cad.Solid.make_cylinder(.8, 8.)

        def finish(stock):
            return stock.split(plane, keep=cad.Keep.BOTTOM).cut(drill).solids()[0]

        before, expected = finish(body), finish(blank)
        after = self.remove(before, before.faces().filter_by(G.BSPLINE)[0])
        self.assertAlmostEqual(after.volume, expected.volume, places=6)
        self.assertTrue(after.edges().filter_by(G.ELLIPSE))
        self.assertFalse(after.is_inside((0., 0., 2.)))
        self.assertTrue(after.is_inside((-3., 0., 5.)))
        self.assertFalse(after.is_inside((3., 0., 5.)))

    def test_through_and_blind_cross_drill_preserve_only_the_original_openings(self):
        blank, body = _shaft()
        plane = cad.Plane((-6., 0., 2.8), z_dir=(1., 0., 0.))
        for depth in (12., 3.):
            with self.subTest(depth=depth):
                drill = cad.Solid.make_cylinder(.65, depth, plane)
                before, = body.cut(drill).solids()
                pick = before.faces().filter_by(G.BSPLINE)[0]
                group = thread_targets(None, before, (before.faces().index(pick),))
                bore = next(i for i, f in enumerate(before.faces()) if f.geom_type == G.CYLINDER and f.radius < 1.)
                self.assertNotIn(bore, group)
                self.assertFalse(thread_targets(None, before, (bore,)))
                after = self.remove(before, *(before.faces()[i] for i in group))
                self.assertAlmostEqual(after.volume, blank.cut(drill).volume, places=6)
                self.assertFalse(after.is_inside((-3.8, 0., 2.8)))
                self.assertEqual(after.is_inside((3.8, 0., 2.8)), depth == 3.)
                self.assertFalse(verify_thread_removal(before, (pick,), blank))

    def test_imported_skew_blind_drill_retains_its_original_floor(self):
        blank, body = _shaft()
        # If extended beyond the floor, the tool would break through
        # the upper cap before reaching the far side of the shaft.
        plane = cad.Plane((-6., 1.3, 0.), z_dir=(1., 0., 1.))

        def finish(stock, depth):
            drilled, = stock.cut(cad.Solid.make_cylinder(.62, depth, plane)).solids()
            return drilled.rotate(cad.Axis.Y, 33.).translate((3., 7., -4.))

        with TemporaryDirectory() as folder:
            path = Path(folder) / 'skew.step'
            cad.export_step(finish(body, 4.8), path)
            before, = import_step_body(str(path)).solids()
        faces = before.faces()
        hole = next(f for f in faces.filter_by(G.CYLINDER) if f.radius < 1.)
        flank = _index(before, G.BSPLINE)
        group, = removal_choices(None, before, (flank,))
        self.assertNotIn(faces.index(hole), group)
        self.assertFalse(thread_targets(None, before, (faces.index(hole),)))
        after = self.remove(before, *(faces[i] for i in group))
        expected = finish(blank, 4.8)
        self.assertAlmostEqual(after.volume, expected.volume, places=6)
        for face in expected.faces():
            self.assertTrue(any(same_patch_locus(face, f) for f in after.faces()))
        for wrong_depth in (4.7, 4.9, 14.):
            self.assertFalse(verify_thread_removal(before, (faces[flank],), finish(blank, wrong_depth)))

    def test_annular_relief_separates_two_sections_of_the_same_sweep(self):
        blank, body = _shaft()
        tool = cad.Solid.make_cylinder(5., 1.).cut(cad.Solid.make_cylinder(3., 1.)).translate((0., 0., 2.8))
        before, = body.cut(tool).solids()
        flanks = before.faces().filter_by(G.BSPLINE)
        low = next(f for f in flanks if f.bounding_box().max.Z < 3.)
        high = next(f for f in flanks if f.bounding_box().min.Z > 3.)
        group = thread_targets(None, before, (before.faces().index(low),))
        self.assertNotIn(before.faces().index(high), group)
        one = self.remove(before, low)
        self.assertTrue(any(same_patch_locus(high, f) for f in one.faces().filter_by(G.BSPLINE)))
        self.assertFalse(one.is_inside((3.5, 0., 3.3)))
        both = self.remove(before, low, high)
        self.assertAlmostEqual(both.volume, blank.cut(tool).volume, places=6)
        self.assertFalse(verify_thread_removal(before, (low,), both))

    def test_variable_depth_loft_is_not_a_thread_even_with_an_interruption(self):
        blank = cad.Solid.make_cylinder(4., 6.)
        # A curved slot has three spline faces and planar stops like a
        # partial thread. Its root approaches the surface as it turns.
        sections = []
        for i in range(8):
            t = i / 7.
            z, root = .5 + 3. * t, 3.55 + .25 * t
            section = cad.Wire.make_polygon([(4.25, -.85, z), (root, -.32, z),
                                             (root, .32, z), (4.25, .85, z)])
            sections.append(section.rotate(cad.Axis.Z, 30. + 80. * t))
        slot, = blank.cut(cad.Solid.make_loft(sections)).solids()
        flat, = slot.cut(cad.Solid.make_box(2., 12., 9.).translate((3.7, -6., -2.))).solids()
        for body in (slot, flat):
            self.assertTrue(body.is_valid)
            self.assertGreaterEqual(len(body.faces().filter_by(G.BSPLINE)), 3)
            original = encode(body.wrapped)
            index = _index(body, G.BSPLINE)
            self.assertEqual(thread_targets(None, body, (index,)), ())
            self.assertIsNone(try_remove_thread(body, (body.faces()[index],)))
            self.assertFalse(verify_thread_removal(body, (body.faces()[index],), blank))
            self.assertEqual(encode(body.wrapped), original)

    def test_interrupted_thread_restores_one_continuous_flat_without_generic_filler(self):
        blank, threaded = _shaft()
        tool = cad.Solid.make_box(2., 12., 9.).translate((3.7, -6., -2.))
        flat, = threaded.cut(tool).solids()
        expected, = blank.cut(tool).solids()
        original = encode(flat.wrapped)
        faces = flat.faces()
        picks = [i for i, face in enumerate(faces) if face.geom_type == G.BSPLINE]
        self.assertGreaterEqual(len(picks), 3)
        lands = [i for i, f in enumerate(faces) if f.geom_type == G.PLANE and f.normal_at().X > .99]
        self.assertGreater(len(lands), 1)
        group = tuple(i for i, f in enumerate(faces) if f.geom_type != G.PLANE)
        with heal_executor(lambda *_: self.fail('unexpected generic extrapolation')):
            for index in picks:
                self.assertEqual(list(removal_choices(None, flat, (index,))), [group])
            self.assertFalse(thread_targets(None, flat, (lands[0],)))
            after, = prepare_face_delete(None, flat, group).solids()
        self.assertTrue(after.is_valid and after.is_manifold)
        self.assertAlmostEqual(after.volume, expected.volume, places=6)
        self.assertEqual(len(after.faces()), len(expected.faces()))
        for face in expected.faces():
            self.assertTrue(any(same_patch_locus(face, f) for f in after.faces()))
        side, = (f for f in after.faces().filter_by(G.PLANE) if f.normal_at().X > .99)
        self.assertAlmostEqual(side.area, 12. * math.sqrt(4. ** 2 - 3.7 ** 2), places=6)
        self.assertTrue(verify_thread_removal(flat, (faces[picks[0]],), after))
        self.assertFalse(verify_thread_removal(flat, (faces[picks[0]],), blank))
        self.assertEqual(encode(flat.wrapped), original)

    def test_external_thread_replays_on_rebuilt_graph_preserving_later_drilling(self):
        shaft = Feature.create('Shaft', 'primitive', {'type': 'cylinder', 'dimensions': [4., 6.]})
        graph = FeatureGraph([shaft])
        cylinder = _ref(graph, _index(graph.latest_solid, G.CYLINDER))
        thread = Feature.create('Thread', 'thread', {
            'faces': [{'kind': 'face', 'reference': cylinder}], 'pitch': 1.5, 'depth': .4, 'modeled': True,
        }, shaft.id)
        graph = graph.inserting(1, [thread])
        drill = Feature.create('Pilot', 'hole', {
            'face': _ref(graph, _top(graph.latest_solid)), 'diameter': 2., 'depth': 2.,
        }, thread.id)
        graph = graph.inserting(2, [drill])
        saved = graph.to_data()
        part = graph.latest_solid
        indices = feature_face_group(graph, part, (_index(part, G.BSPLINE),))
        self.assertGreater(len(indices), 3)
        edited = prepare_face_delete(graph, part, indices)
        self.assertEqual(graph.to_data(), saved)
        self.assertEqual(edited.features[:-1], graph.features)
        self.assertEqual(edited.features[-1].kind, 'delete_face_heal')
        for current in (edited, FeatureGraph.from_data(edited.to_data())):
            part = current.results[drill.id]
            refs = current.features[-1].parameters['target_faces']
            picks = resolve_face_targets(refs, part, drill.id, current.body_names[drill.id], pinned=True)
            body, = part.solids()
            pilot = next(f for f in body.faces() if f.geom_type == G.CYLINDER and f.radius < 2.)
            after, = current.latest_solid.solids()
            self.assertTrue(verify_thread_removal(body, tuple(part.faces()[i] for i in picks), after))
            self.assertAlmostEqual(after.volume, math.pi * (4. ** 2 * 6. - 2.), places=6)
            self.assertTrue(any(same_patch_locus(pilot, f) for f in after.faces()))
            self.assertFalse(after.faces().filter_by(G.BSPLINE))

    def test_partial_left_hand_shaft_from_crest_global_selection_and_bad_picks(self):
        blank = cad.Solid.make_cylinder(4., 6.)
        wall, = blank.faces().filter_by(G.CYLINDER)
        body, = thread_face(blank, wall, 1.5, .4, .5, 3.8, left=True).solids()
        body = body.rotate(cad.Axis.Y, 37.).translate((14., 3., -2.))
        neighbor = cad.Solid.make_box(2., 2., 2.)
        part = cad.Part([neighbor, body])
        crest = _index(part, G.CYLINDER)
        flank = _index(part, G.BSPLINE)
        group = thread_targets(None, part, (crest,))
        self.assertIn(flank, group)
        self.assertEqual(group, thread_targets(None, part, (flank,)))
        self.assertTrue(all(i >= len(neighbor.faces()) for i in group))
        for bad in ((), (-1,), (True,), (len(part.faces()),), (crest, crest), (crest, 0)):
            self.assertEqual(thread_targets(None, part, bad), ())
        cap = max(body.faces().filter_by(G.PLANE), key=lambda f: f.area)
        self.assertIsNone(try_remove_thread(body, (cap,)))
        self.assertIsNone(try_remove_thread(body, (part.faces()[flank], cap)))
        self.assertIsNone(try_remove_thread(body, (wall,)))
        pick = part.faces()[crest]
        after = self.remove(body, pick)
        self.assertAlmostEqual(after.volume, blank.volume, places=6)
        side, = after.faces().filter_by(G.CYLINDER)
        self.assertTrue(complete_thread_cylinder(side))
        self.assertFalse(verify_thread_removal(body, (pick,), blank))
        self.assertIsNone(try_remove_thread(after, (side,)))

    def test_two_through_threads_on_one_body_can_be_selected_independently(self):
        body = cad.Solid.make_box(30., 18., 6.).translate((-15., -9., 0.))
        for x in (-7., 7.):
            body, = body.cut(cad.Solid.make_cylinder(3., 6.).translate((x, 0., 0.))).solids()
        smooth = body
        for x in (-7., 7.):
            face = next(f for f in body.faces() if f.geom_type == G.CYLINDER and f.axis_of_rotation.position.X == x)
            body, = thread_face(body, face, 1.5, .4, left=True).solids()
        flanks = body.faces().filter_by(G.BSPLINE)
        left = next(f for f in flanks if f.center().X < 0.)
        right = next(f for f in flanks if f.center().X > 0.)
        one = self.remove(body, left)
        self.assertTrue(any(same_patch_locus(right, f) for f in one.faces()))
        self.assertTrue(all(f.center().X > 0. for f in one.faces().filter_by(G.BSPLINE)))
        self.assertFalse(one.is_inside((-7., 0., 3.)))
        both = self.remove(body, left, right)
        self.assertAlmostEqual(both.volume, smooth.volume, places=6)
        self.assertEqual(len(both.faces()), len(smooth.faces()))
        self.assertFalse(verify_thread_removal(body, (left,), both))

    def test_imported_shaft_retains_sealed_cavity_and_rejects_a_shifted_one(self):
        blank = cad.Solid.make_cylinder(4., 6.)
        wall, = blank.faces().filter_by(G.CYLINDER)
        cut = thread_face(blank, wall, 1.5, .4, .5, 3.8, left=True)
        cavity = cad.Solid.make_box(1., 1., 1.).translate((-.5, -.5, 2.5))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'thread.step'
            cad.export_step(cut.cut(cavity), path)
            body, = import_step_body(str(path)).solids()
        flank = body.faces().filter_by(G.BSPLINE)[0]
        after = self.remove(body, flank)
        self.assertEqual(len(after.shells()), 2)
        self.assertFalse(after.is_inside((0., 0., 3.)))
        self.assertAlmostEqual(after.volume, blank.volume - cavity.volume, places=6)
        wrong, = blank.cut(cavity.translate((1.5, 0., 0.))).solids()
        self.assertAlmostEqual(wrong.volume, after.volume, places=6)
        self.assertFalse(verify_thread_removal(body, (flank,), wrong))

    def test_metric_blind_hole_keeps_its_bore_and_floor(self):
        stock = cad.Box(20., 18., 8.)
        args = (stock, _top(stock), 0., 5.)
        before, = hole_at_face_center(*args, designation='M6x1', modeled=True).solids()
        expected = hole_at_face_center(*args, designation='M6x1', modeled=False)
        after = self.remove(before, before.faces().filter_by(G.BSPLINE)[0])
        self.assertAlmostEqual(after.volume, expected.volume, places=6)
        group = feature_face_group(None, before, (_index(before, G.BSPLINE),))
        result = prepare_face_delete(None, before, group)
        self.assertAlmostEqual(result.volume, after.volume, places=6)
        self.assertFalse(after.is_inside((0., 0., 0.)))
        self.assertTrue(after.is_inside((0., 0., -1.1)))
        wall, = after.faces().filter_by(G.CYLINDER)
        self.assertTrue(complete_thread_cylinder(wall))
        self.assertAlmostEqual(wall.radius, 2.5)

    def test_tapered_tap_restores_minor_cone_between_countersink_and_pilot(self):
        stock = cad.Box(30., 30., 12.)
        thread = NPT_THREADS['1/8']
        length = 4. * thread.pitch
        args = (stock, _top(stock), 0., 9.)
        options = dict(kind='countersink', head_diameter=12., head_angle=90.,
                       taper_tap={'standard': 'npt', 'size': '1/8'}, taper_length=length)
        before, = hole_at_face_center(*args, **options, modeled_taper=True).solids()
        expected = hole_at_face_center(*args, **options)
        group = feature_face_group(None, before, (_index(before, G.BSPLINE),))
        after = self.remove(before, *(before.faces()[i] for i in group))
        self.assertAlmostEqual(prepare_face_delete(None, before, group).volume, expected.volume, places=5)
        self.assertAlmostEqual(after.volume, expected.volume, places=5)
        self.assertEqual(len(after.faces().filter_by(G.CONE)), 2)
        self.assertFalse(after.faces().filter_by(G.BSPLINE))
        for z, radius in ((.5, 5.5), (3., thread.minor_radius(3.)), (6., thread.minor_radius(length))):
            self.assertFalse(after.is_inside((radius - .001, 0., 6. - z)))
            self.assertTrue(after.is_inside((radius + .001, 0., 6. - z)))
