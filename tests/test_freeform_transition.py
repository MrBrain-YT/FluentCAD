"""History-free deletion of native and STEP spline strips."""
from math import acos, pi
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
from build123d import GeomType
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepFeat import BRepFeat_SplitShape
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Pnt2d
from OCP.TColgp import TColgp_Array1OfPnt2d

from UI.model.freeform_transition import transition_targets, try_remove_transition, verify_transition
from UI.model.heal_worker import encode
from UI.model.solid_topology import has_closed_edges


def _step(shape):
    with TemporaryDirectory() as folder:
        path = Path(folder) / 'transition.step'
        cad.export_step(shape, path)
        body, = cad.import_step(path).solids()
        return body


def _variable(stock, edge):
    maker = BRepFilletAPI_MakeFillet(stock.wrapped)
    if edge.is_closed:
        stations = TColgp_Array1OfPnt2d(1, 5)
        for i, radius in enumerate((1., 1.4, 1.1, .7, 1.)):
            stations.SetValue(i + 1, gp_Pnt2d(i / 4, radius))
        maker.Add(stations, edge.wrapped)
    else:
        maker.Add(.7, 1.35, edge.wrapped)
    maker.Build()
    result, = cad.Compound(maker.Shape()).solids()
    return result


def _profile(curve, points):
    return cad.Wire([curve, *[cad.Edge.make_line(p, q) for p, q in zip(points, points[1:])]])


def _lofted_corner():
    # This is not a rolling-ball fillet. Its asymmetric section varies in
    # both dimensions, and the two rails reach their extrema independently.
    sections = []
    for z, x, y in ((-1., 1.5, 2.), (4., 2., 3.5), (10., 3.75, 2.4), (17., 2.8, 1.25)):
        curve = cad.Edge.make_bezier((0, y, z), (0, .1 * y, z), (.68 * x, 0, z), (x, 0, z))
        points = [(x, 0, z), (x, -1, z), (-1, -1, z), (-1, y, z), (0, y, z)]
        sections.append(_profile(curve, points))
    stock = cad.Solid.make_box(20, 18, 16)
    blended, = stock.cut(cad.Solid.make_loft(sections)).solids()
    return stock, blended


def _drill(y, z, radius, *, seam=(0, 0, 1)):
    return cad.Solid.make_cylinder(radius, 24, cad.Plane((-1, y, z), x_dir=seam, z_dir=(1, 0, 0)))


def _partition(body, *, closed=False, face=None):
    if face is None:
        face, = body.faces().filter_by(GeomType.BSPLINE)
    plane = (gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)) if closed
             else gp_Pln(gp_Pnt(0, 0, 6), gp_Dir(0, 0, 1)))
    section = BRepAlgoAPI_Section(face.wrapped, plane, False)
    section.ComputePCurveOn1(True)
    section.Approximation(True)
    section.Build()
    edge, = [e for e in cad.Compound(section.Shape()).edges() if not closed or e.center().X < 0]
    split = BRepFeat_SplitShape(body.wrapped)
    split.Add(edge.wrapped, face.wrapped)
    split.Build()
    result, = cad.Compound(split.Shape()).solids()
    return result


class FreeformTransitionTest(unittest.TestCase):
    def restored(self, body, expected, picked=None, targets=None):
        if picked is None:
            picked, = body.faces().filter_by(GeomType.BSPLINE)
        before = encode(body.wrapped)
        group = transition_targets(body, (picked,))
        self.assertCountEqual(group, targets or (picked,))
        result = try_remove_transition(body, group)
        self.assertIsInstance(result, cad.Solid)
        self.assertTrue(result.is_valid and has_closed_edges(result))
        self.assertEqual(len(result.shells()), 1)
        self.assertAlmostEqual(result.volume, expected.volume, places=6)
        self.assertCountEqual([f.geom_type for f in expected.faces()], [f.geom_type for f in result.faces()])
        self.assertEqual(len(result.edges()), len(expected.edges()))
        self.assertTrue(verify_transition(body, tuple(reversed(group)), result))
        self.assertEqual(encode(body.wrapped), before)
        return result

    def test_lofted_step_survives_motion_with_notch_drill_and_other_spline(self):
        stock, blended = _lofted_corner()
        drill = cad.Solid.make_cylinder(1, 20, cad.Plane((8, 10, -1)))
        notch = cad.Solid.make_box(6, 6, 5, cad.Plane((-2, 9, 13)))
        pose = cad.Location((7, -22, 35), (30, 12, -56))

        def finish(shape):
            part, = shape.cut(drill, notch).solids()
            far, = [e for e in part.edges() if (e.center() - cad.Vector(20, 18, 8)).length < 1.e-7]
            return _variable(part, far)

        body = _step(finish(blended)).moved(pose)
        far, near = sorted(body.faces().filter_by(GeomType.BSPLINE), key=lambda f: f.area)
        result = self.restored(body, finish(stock).moved(pose), near)
        retained, = result.faces().filter_by(GeomType.BSPLINE)
        self.assertTrue(far.is_same(retained))
        self.assertEqual(encode(far.wrapped), encode(retained.wrapped))
        frame = cad.Plane(pose)
        self.assertFalse(result.is_inside(frame.from_local_coords((8, 10, 5))))
        self.assertFalse(result.is_inside(frame.from_local_coords((2, 11, 15))))
        self.assertTrue(result.is_inside(frame.from_local_coords((.1, .1, 5))))
        self.assertFalse(verify_transition(body, (near,), result.moved(cad.Location((1, 0, 0)))))

    def test_split_strip_requires_the_reviewed_pair_even_after_step(self):
        stock, blended = _lofted_corner()
        split = _partition(blended)
        for body in (split, _step(split)):
            patches = tuple(body.faces().filter_by(GeomType.BSPLINE))
            self.assertEqual(len(patches), 2)
            for seed in patches:
                self.assertIsNone(try_remove_transition(body, (seed,)))
                result = self.restored(body, stock, seed, patches)
                self.assertFalse(verify_transition(body, (seed,), result))

    def test_intersecting_bores_keep_their_true_mouths_bottom_and_exit(self):
        stock, blended = _lofted_corner()
        # A clipped rail with the seam on the plane, an opening wholly on
        # the spline, and a blind hole entering from the opposite support.
        tools = (_drill(3.2, 4, 1.5), _drill(1.2, 9, .65),
                 cad.Solid.make_cylinder(1.5, 8, cad.Plane((3, -1, 13), z_dir=(0, 1, 0))))
        raw, = blended.cut(*tools).solids()
        expected, = stock.cut(*tools).solids()
        pose = cad.Location((7, -22, 35), (30, 12, -56))
        frame = cad.Plane(pose)
        for shape in (raw, _step(raw)):
            body = shape.moved(pose)
            saved = [f for f in body.faces().filter_by(GeomType.PLANE)
                     if abs(frame.to_local_coords(f.center()).X - 20) < 1.e-7 or abs(f.area - pi * 1.5**2) < 1.e-7]
            self.assertEqual(len(saved), 2)
            result = self.restored(body, expected.moved(pose))
            self.assertAlmostEqual(result.volume, 5760 - pi * (20 * (1.5**2 + .65**2) + 7 * 1.5**2), places=8)
            for old in saved:
                retained, = [f for f in result.faces() if f.is_same(old)]
                self.assertEqual(encode(retained.wrapped), encode(old.wrapped))
            for center, radius in (((0, 3.2, 4), 1.5), ((0, 1.2, 9), .65), ((3, 0, 13), 1.5)):
                rim, = [e for e in result.edges().filter_by(GeomType.CIRCLE)
                        if (e.arc_center - frame.from_local_coords(center)).length < 1.e-7]
                self.assertTrue(rim.is_closed)
                self.assertAlmostEqual(rim.radius, radius, places=9)
            for point in ((.05, 3.2, 4), (.05, 1.2, 9), (3, .05, 13), (3, 6.99, 13)):
                self.assertFalse(result.is_inside(frame.from_local_coords(point)))
            for point in ((.05, .05, 9), (3, 7.01, 13)):
                self.assertTrue(result.is_inside(frame.from_local_coords(point)))

    def test_variable_fillet_keeps_the_unrelated_hole_pattern_on_both_ends(self):
        stock = cad.Solid.make_box(20, 18, 16)
        edge, = [e for e in stock.edges() if (e.center() - cad.Vector(0, 0, 8)).length < 1.e-7]
        pattern = [cad.Solid.make_cylinder(.5, 19, cad.Plane((x, y, -1)))
                   for x in (4, 8, 12, 16) for y in (5, 10, 15)]
        tools = [_drill(.95, 7, .6), *pattern]
        raw, = _variable(stock, edge).cut(*tools).solids()
        expected, = stock.cut(*tools).solids()
        body = _step(raw)
        result = self.restored(body, expected)
        walls = [f for f in body.faces().filter_by(GeomType.CYLINDER) if abs(f.radius - .5) < 1.e-7]
        self.assertEqual(len(walls), len(pattern))
        self.assertTrue(set(walls) <= set(result.faces()))
        loops = {w for f in body.faces() if len(f.wires()) > 2 for w in f.inner_wires()}
        self.assertEqual(len(loops), 2 * len(pattern))
        self.assertTrue(loops <= set(result.wires()))

    def test_interrupted_strip_only_groups_the_patches_on_the_picked_side_of_a_slot(self):
        stock, blended = _lofted_corner()
        drill = _drill(3., 6., 1.5, seam=(0, -1, 0))
        slot = cad.Solid.make_box(7, 7, 1, cad.Plane((-1, -1, 11)))
        with cad.SkipClean():
            raw, = _partition(blended).cut(drill, slot).solids()
        body = _step(raw)
        expected, = stock.cut(drill, slot).solids()
        low, middle, high = sorted(body.faces().filter_by(GeomType.BSPLINE), key=lambda f: f.center().Z)
        before = encode(body.wrapped)
        self.assertEqual(transition_targets(body, (high,)), (high,))
        self.assertEqual(transition_targets(body, (low, high)), ())
        for picked in (low, middle):
            group = transition_targets(body, (picked,))
            self.assertCountEqual(group, (low, middle))
            self.assertIsNone(try_remove_transition(body, (picked,)))
            result = try_remove_transition(body, group)
            self.assertTrue(verify_transition(body, tuple(reversed(group)), result))
            self.assertFalse(verify_transition(body, (picked,), result))
            retained, = result.faces().filter_by(GeomType.BSPLINE)
            self.assertTrue(retained.is_same(high))
            self.assertEqual(encode(retained.wrapped), encode(high.wrapped))
            self.assertFalse(result.is_inside((.05, 3, 6)))
            self.assertFalse(result.is_inside((.05, .05, 11.5)))
            self.assertFalse(result.is_inside((.05, .05, 14)))
            self.assertTrue(result.is_inside((.05, .05, 8)))
            self.restored(result, expected)
        self.assertEqual(encode(body.wrapped), before)

    def test_groove_across_the_sharp_edge_preserves_minor_and_major_arcs(self):
        stock, blended = _lofted_corner()
        radius = 1.5
        for offset in (-.5, .5):
            tool = _drill(offset, 7, radius)
            raw, = blended.cut(tool).solids()
            expected, = stock.cut(tool).solids()
            angle = 2 * acos(-offset / radius)
            for body in (raw, _step(raw)):
                result = self.restored(body, expected)
                opening, = [e for e in result.edges().filter_by(GeomType.CIRCLE) if e.arc_center.X < 1.]
                self.assertAlmostEqual(opening.length, angle * radius, places=8)
                self.assertAlmostEqual(opening.radius, radius, places=9)
                self.assertLess((opening.arc_center - cad.Vector(0, offset, 7)).length, 1.e-7)
                self.assertFalse(result.is_inside((.05, .05, 7)))
                self.assertTrue(result.is_inside((.05, .05, 5)))

    def test_rectangular_groove_keeps_its_depth_and_separate_support_pieces(self):
        stock, blended = _lofted_corner()
        for depth in (7, 20):
            tool = cad.Solid.make_box(depth + 1, 2.5, 2, cad.Plane((-1, -1, 6)))
            raw, = blended.cut(tool).solids()
            expected, = stock.cut(tool).solids()
            body = _step(raw)
            result = self.restored(body, expected)
            self.assertAlmostEqual(result.volume, 5760 - 3 * depth, places=8)
            self.assertFalse(result.is_inside((.05, .05, 7)))
            self.assertTrue(result.is_inside((.05, 1.51, 7)))
            self.assertEqual(result.is_inside((7.01, .05, 7)), depth == 7)
            self.assertEqual(len([f for f in result.faces() if abs(f.center().Y) < 1.e-7]), 1 if depth == 7 else 2)

    def test_inclined_bore_with_surviving_arc_restores_the_original_ellipse(self):
        from test_face_delete_models import _frozen
        from UI.model.delete_face_heal import heal_executor
        from UI.model.feature_graph import FeatureGraph
        from UI.model.removal_selection import removal_choices
        from UI.model.smart_delete_faces import prepare_face_delete

        stock, blended = _lofted_corner()
        for seam in ((0, 0, 1), (0, -1, 0)):
            axis = cad.Vector(1, .1, .2)
            drill = cad.Solid.make_cylinder(1.5, 24, cad.Plane((-1, 3, 7), x_dir=seam, z_dir=axis))
            raw, = blended.cut(drill).solids()
            for body in (raw, _step(raw)):
                graph = _frozen(body)
                source = graph.latest_solid
                saved = encode(source.wrapped)
                patch, = source.faces().filter_by(GeomType.BSPLINE)
                chosen = next(removal_choices(graph, source, (source.faces().index(patch),)))
                with heal_executor(lambda *_: self.fail('unexpected generic repair')):
                    candidate = prepare_face_delete(graph, source, chosen)
                    replay = FeatureGraph.from_data(candidate.to_data())
                for state in (candidate, replay):
                    self.assertFalse(state.blocked)
                    solid, = state.latest_solid.solids()
                    self.assertTrue(solid.is_valid and has_closed_edges(solid))
                    self.assertAlmostEqual(solid.volume, stock.volume - 20 * axis.length * pi * 1.5**2,
                                           delta=1.e-4)
                    rim, = [e for e in solid.edges().filter_by(GeomType.ELLIPSE) if e.center().X < 1.e-6]
                    self.assertTrue(rim.is_closed)
                    for point in (rim.position_at(i / 16) for i in range(16)):
                        self.assertAlmostEqual(point.X, 0., places=7)
                        distance = (point - cad.Vector(-1, 3, 7)).cross(axis.normalized()).length
                        self.assertAlmostEqual(distance, 1.5, places=7)
                self.assertEqual(encode(source.wrapped), saved)

    def test_refuse_ambiguous_oblique_mouth_and_same_volume_displaced_bore(self):
        stock, blended = _lofted_corner()
        # No surviving arc on either support determines the new mouth.
        skew = cad.Solid.make_cylinder(.25, 24, cad.Plane((-1, 1, 7), z_dir=(1, .1, .2)))
        unsafe, = blended.cut(skew).solids()
        patch, = unsafe.faces().filter_by(GeomType.BSPLINE)
        before = encode(unsafe.wrapped)
        self.assertEqual(transition_targets(unsafe, (patch,)), ())
        self.assertIsNone(try_remove_transition(unsafe, (patch,)))
        self.assertEqual(encode(unsafe.wrapped), before)
        body, = blended.cut(_drill(3, 7, 1.5)).solids()
        patch, = body.faces().filter_by(GeomType.BSPLINE)
        displaced, = stock.cut(_drill(3.1, 7, 1.5)).solids()
        result = try_remove_transition(body, (patch,))
        self.assertAlmostEqual(result.volume, displaced.volume, places=8)
        self.assertFalse(verify_transition(body, (patch,), displaced))

    def test_nonplanar_terminal_face_keeps_the_original_circular_cut(self):
        stock, blended = _lofted_corner()
        tool = cad.Solid.make_cylinder(22, 40, cad.Plane(origin=(-8, -5, 34), z_dir=(0, 1, 0)))
        body, = blended.cut(tool).solids()
        expected, = stock.cut(tool).solids()
        result = self.restored(_step(body), expected)
        wall, = result.faces().filter_by(GeomType.CYLINDER)
        self.assertAlmostEqual(wall.radius, 22.)

    def test_concave_strip_changes_inner_and_outer_wires_in_opposite_directions(self):
        stock, blended = _lofted_corner()
        plate = cad.Solid.make_box(60, 60, 16, cad.Plane((-10, -10, -6)))
        body, = plate.cut(blended).solids()
        expected, = plate.cut(stock).solids()
        result = self.restored(_step(body), expected)
        self.assertLess(result.volume, body.volume)
        self.assertFalse(result.is_inside((.05, .05, 2)))
        self.assertTrue(result.is_inside((.05, .05, -2)))

    def test_variable_arc_uses_the_correct_branch_on_cone_and_major_sector(self):
        for stock in (cad.Solid.make_cone(10, 7, 10, angle=120), cad.Solid.make_cylinder(8, 10, angle=290)):
            with self.subTest(volume=stock.volume):
                rim, = [e for e in stock.edges() if e.geom_type == GeomType.CIRCLE and e.center().Z > 9]
                result = self.restored(_step(_variable(stock, rim)), stock)
                restored, = [e for e in result.edges() if e.geom_type == GeomType.CIRCLE and e.center().Z > 9]
                self.assertAlmostEqual(rim.length, restored.length)

    def test_closed_variable_and_elliptical_rims_keep_the_wall_seam(self):
        cylinder = cad.Solid.make_cylinder(8, 10)
        ellipse = cad.Solid.extrude(cad.Face(cad.Wire.make_ellipse(14, 8)), (0, 0, 10))
        pose = cad.Location((7, -22, 35), (30, 12, -56))
        for stock in (cylinder, ellipse):
            with self.subTest(volume=stock.volume):
                rim, = [e for e in stock.edges() if e.center().Z > 9]
                blend = _variable(stock, rim) if stock is cylinder else stock.fillet(1., [rim])
                self.restored(_step(blend).moved(pose), stock.moved(pose))
                split = _step(_partition(blend.solids()[0], closed=True))
                patches = tuple(split.faces().filter_by(GeomType.BSPLINE))
                self.assertEqual(len(patches), 2)
                self.restored(split, stock, patches[1], patches)

    def test_two_bores_interrupt_a_periodic_variable_rim(self):
        stock = cad.Solid.make_cylinder(8, 10)
        edge, = [e for e in stock.edges() if e.center().Z > 9]
        drills = [cad.Solid.make_cylinder(r, 15, cad.Plane((x, y, -2)))
                  for x, y, r in ((-6.75, 0, .7), (0, 6.7, .75))]
        raw, = _variable(stock, edge).cut(*drills).solids()
        expected, = stock.cut(*drills).solids()
        body = _step(raw)
        result = self.restored(body, expected)
        cap, = [f for f in result.faces().filter_by(GeomType.PLANE) if f.center().Z > 9]
        self.assertEqual(len(cap.inner_wires()), 2)
        self.assertAlmostEqual(result.volume, 10 * pi * (8**2 - .7**2 - .75**2), places=8)
        self.assertTrue(result.is_inside((-7.9, 0, 9.99)))
        self.assertFalse(result.is_inside((-7.2, 0, 9.99)))
        self.assertFalse(result.is_inside((0, 7.3, 9.99)))

    def test_wavy_wall_keeps_its_exact_original_spline_curve(self):
        curve = cad.Edge.make_spline([(2, 0), (4, 5), (-1, 15), (3, 21)])
        profile = _profile(curve, [(3, 21), (20, 21), (20, 0), (2, 0)])
        stock = cad.Solid.extrude(cad.Face(profile), (0, 0, 10))
        rim, = [e for e in stock.edges() if e.geom_type == GeomType.BSPLINE and e.center().Z > 9]
        body = _step(_variable(stock, rim))
        wall, = body.faces().filter_by(GeomType.EXTRUSION)
        self.assertEqual(transition_targets(body, (wall,)), ())
        result = self.restored(body, stock)
        new, = [e for e in result.edges() if e.geom_type == GeomType.BSPLINE and e.center().Z > 9]
        self.assertAlmostEqual(new.length, rim.length)
        for k in range(11):
            self.assertLess(new.distance_to(cad.Vertex(*rim.position_at(k / 10))), 1.e-7)

    def test_variable_blend_between_two_spline_walls_recovers_their_shared_isoline(self):
        sections = []
        for z, d in ((0, 0.), (3, .8), (6, -.3), (10, 0.)):
            left = cad.Edge.make_spline([(2 + d, 0, z), (4 + d, 5, z), (-1 + d, 15, z), (3, 21, z)])
            right = cad.Edge.make_spline([(20, 0, z), (12, 1 + d, z), (6, -.5, z), (2 + d, 0, z)])
            top = cad.Edge.make_line((3, 21, z), (20, 21, z))
            side = cad.Edge.make_line((20, 21, z), (20, 0, z))
            sections.append(cad.Wire([left, top, side, right]))
        stock = cad.Solid.make_loft(sections)
        edge, = [e for e in stock.edges() if 3 < e.center().Z < 7 and e.center().X < 5 and e.center().Y < 2]
        body = _step(_variable(stock, edge))
        splines = body.faces().filter_by(GeomType.BSPLINE)
        self.assertEqual(len(splines), 5)
        patch = min(splines, key=lambda f: f.area)
        for wall in splines:
            if wall != patch:
                self.assertEqual(transition_targets(body, (wall,)), ())
        result = self.restored(body, stock, patch)
        for k in range(11):
            point = cad.Vertex(*edge.position_at(k / 10))
            self.assertLess(min(e.distance_to(point) for e in result.edges()), 1.e-7)

    def test_interpolated_section_and_rejection_of_an_overshooting_profile(self):
        for points, safe in (([(0, 4), (.5, 2), (4, 0)], True), ([(0, 4), (.5, 2), (1, 1), (4, 0)], False)):
            outline = _profile(cad.Edge.make_spline(points), [(4, 0), (20, 0), (20, 18), (0, 18), (0, 4)])
            body = _step(cad.Solid.extrude(cad.Face(outline), (0, 0, 16)))
            patch, = body.faces().filter_by(GeomType.EXTRUSION)
            if safe:
                self.restored(body, cad.Solid.make_box(20, 18, 16), patch)
            else:
                self.assertLess(body.bounding_box().min.Y, -.1)
                self.assertIsNone(try_remove_transition(body, (patch,)))

    def test_reject_foreign_duplicate_or_mixed_faces(self):
        stock, body = _lofted_corner()
        face, = body.faces().filter_by(GeomType.BSPLINE)
        plane = body.faces().filter_by(GeomType.PLANE)[0]
        foreign, = _step(body).faces().filter_by(GeomType.BSPLINE)
        for picks in ((), (foreign,), (face, face), (plane,), (face, plane), (face, foreign)):
            self.assertEqual(transition_targets(body, picks), ())
            self.assertIsNone(try_remove_transition(body, picks))
            self.assertFalse(verify_transition(body, picks, stock))
        self.assertFalse(verify_transition(body, (face,), body))

    def test_returning_tab_in_the_corner_blocks_the_repair(self):
        # A tab grows back from the side into the missing corner. Simply
        # re-trimming the supports would pass ordinary solid validity but
        # put the tip of this tab inside the stock.
        _, blended = _lofted_corner()

        def block(x, y, length, width):
            return cad.Solid.make_box(length, width, 1, cad.Plane((x, y, 6)))

        tab, = blended.fuse(block(-1.5, .1, 1.9, .3), block(-1.5, .1, 1, 7), block(-1.5, 6, 2., 1)).solids()
        bored, = tab.cut(_drill(1.2, 3, .7)).solids()
        grooved, = tab.cut(cad.Solid.make_box(8, 2.5, 1, cad.Plane((-1, -1, 3)))).solids()
        for body in (tab, bored, grooved):
            patch, = body.faces().filter_by(GeomType.BSPLINE)
            self.assertTrue(body.is_valid)
            before = encode(body.wrapped)
            self.assertEqual(transition_targets(body, (patch,)), (patch,))
            self.assertIsNone(try_remove_transition(body, (patch,)))
            self.assertFalse(verify_transition(body, (patch,), body))
            self.assertEqual(encode(body.wrapped), before)


if __name__ == '__main__':
    unittest.main()
