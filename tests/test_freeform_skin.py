"""Delete on trimmed free-form faces must keep the original supporting curves."""
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from build123d import GeomType as G

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.delete_face_heal import heal_executor
from UI.model.feature_graph import FeatureGraph
from UI.model.freeform_skin import SKINS, try_remove_skin, verify_skin
from UI.model.heal_blind_pockets import _volume
from UI.model.heal_worker import encode
from UI.model.removal_selection import removal_choices
from UI.model.smart_delete_faces import prepare_face_delete
from UI.model.solid_operations import import_step_body
from UI.model.solid_topology import has_closed_edges
from UI.model.split_face_review import same_patch_locus, same_seam_locus
from test_face_delete_models import _frozen


def _stock(*, bezier=False, twist=0., height=2., rational=False):
    poles = [[(5*i, 4*j, 8. + twist*i*j + height*(0 < i < 4 and 0 < j < 4))
              for i in range(5)] for j in range(5)]
    if bezier:
        weights = [[1. + .05*i*j for i in range(5)] for j in range(5)] if rational else None
        top = cad.Face.make_bezier_surface(poles, weights)
    else:
        top = cad.Face.make_surface_from_array_of_points(poles, tol=1.e-7, min_deg=3)
    bottom = cad.Solid.make_box(20, 16, 8).faces().sort_by(cad.Axis.Z)[0]
    sides = []
    for edge in top.edges():
        a, b = edge.start_point(), edge.end_point()
        sides.append(cad.Face(cad.Wire.make_polygon([a, b, (b.X, b.Y, 0.), (a.X, a.Y, 0.)])))
    return cad.Solid(cad.Shell([bottom, *sides, top]))


def _surface(shape):
    patch, = [f for f in shape.faces() if f.geom_type in SKINS]
    return patch


class FreeformSkinTest(unittest.TestCase):
    def remove(self, shape, choose=_surface, expected_count=1):
        graph = _frozen(shape)
        stock = graph.latest_solid
        original = encode(stock.wrapped)
        chosen = choose(stock)
        pick = stock.faces().index(chosen)
        targets = next(removal_choices(graph, stock, (pick,)))
        self.assertIn(pick, targets)
        self.assertEqual(len(targets), expected_count)
        with heal_executor(lambda *_: self.fail('unexpected extrapolation')):
            result = prepare_face_delete(graph, stock, targets)
            replay = FeatureGraph.from_data(result.to_data())
        self.assertEqual(encode(stock.wrapped), original)
        for state in (result, replay):
            self.assertFalse(state.blocked)
            self.assertTrue(state.latest_solid.is_valid and has_closed_edges(state.latest_solid))
            self.assertAlmostEqual(state.latest_solid.volume, result.latest_solid.volume, places=6)
            self.assertEqual(len(state.latest_solid.solids()), len(stock.solids()))
            if chosen.geom_type in SKINS and chosen.inner_wires():
                self.assertTrue(verify_skin(stock.solids()[0], (chosen,), state.latest_solid))
        return result.latest_solid

    def test_flat_rim_recovers_original_height_after_rigid_motion_and_step(self):
        for bezier in (False, True):
            with self.subTest(bezier=bezier), TemporaryDirectory() as folder:
                body = _stock(bezier=bezier).rotate(cad.Axis.Y, 35.).translate((-7., 12., 3.))
                if not bezier:
                    path = Path(folder) / 'skin.step'
                    cad.export_step(body, path)
                    body = import_step_body(str(path))
                flat = self.remove(body)
                self.assertEqual(len(flat.faces().filter_by(G.PLANE)), 6)
                self.assertAlmostEqual(flat.volume, 20 * 16 * 8, places=5)

    def test_warped_rim_preserves_all_four_boundary_curves_and_neighbors(self):
        for bezier, height in ((True, 3.), (False, -1.5)):
            with self.subTest(bezier=bezier):
                body = _stock(bezier=bezier, height=height, twist=.15)
                result = self.remove(body)
                self.assertTrue(same_seam_locus(_surface(body).edges(), _surface(result).edges()))
                self.assertGreater((body.volume - result.volume) * height, 0.)
                self.assertAlmostEqual(result.volume / (20 * 16), 8.6, places=3)
                for side in body.faces().filter_by(G.PLANE):
                    self.assertTrue(any(same_patch_locus(side, f) for f in result.faces()))
                self.assertIsNone(try_remove_skin(result.solids()[0], (_surface(result),)))

    def test_rational_patch_uses_original_boundary_weights(self):
        body = _stock(bezier=True, twist=.19, rational=True)
        result = self.remove(body)
        self.assertLess(result.volume, body.volume)
        self.assertTrue(same_seam_locus(_surface(body).edges(), _surface(result).edges()))
        self.assertFalse(verify_skin(body, (_surface(body),), body))

    def test_recover_surface_preserving_through_and_blind_drilling(self):
        for bezier in (False, True):
            with self.subTest(bezier=bezier):
                body = _stock(bezier=bezier, height=-1. if bezier else 2.)
                part, = body.cut(cad.Solid.make_cylinder(1.7, 20).translate((8, 8, 2)),
                                 cad.Solid.make_cylinder(1., 20).translate((15, 6, -3))).solids()
                flat = self.remove(part)
                self.assertAlmostEqual(flat.volume, 2560 - math.pi * (1.7**2 * 6 + 8), places=5)
                self.assertFalse(flat.is_inside((8, 8, 2.1)))
                self.assertTrue(flat.is_inside((8, 8, 1.9)))
                self.assertFalse(flat.is_inside((15, 6, 1.)))

    def test_single_wall_or_floor_restores_only_that_spline_opening(self):
        for bezier in (False, True):
            with self.subTest(bezier=bezier):
                stock = _stock(bezier=bezier, twist=.15)
                fixed = cad.Solid.make_cylinder(1., 15).translate((15, 6, -1))
                blank, = stock.cut(fixed).solids()
                before, = blank.cut(cad.Solid.make_cylinder(1.7, 20).translate((8, 8, 2))).solids()

                def pick(part):
                    if bezier:
                        return next(f for f in part.faces() if f.geom_type == G.PLANE and abs(f.center().Z - 2.) < 1.e-6)
                    return next(f for f in part.faces() if f.geom_type == G.CYLINDER and f.radius > 1.)

                result = self.remove(before, pick, 2)
                self.assertAlmostEqual(result.volume, blank.volume, places=5)
                self.assertTrue(result.is_inside((8, 8, 7.)))
                self.assertFalse(result.is_inside((15, 6, 1.)))
                self.assertEqual(len(_surface(result).inner_wires()), 1)

    def test_warped_bezier_keeps_the_through_hole(self):
        stock = _stock(bezier=True, twist=.15)
        body, = stock.cut(cad.Solid.make_cylinder(2., 20).translate((8., 8., -1.))).solids()
        native = encode(body.wrapped)
        panel = _surface(body)
        result = try_remove_skin(body, (panel,))
        self.assertIsNotNone(result)
        self.assertTrue(verify_skin(body, (panel,), result))
        filled = try_remove_skin(stock, (_surface(stock),))
        self.assertFalse(verify_skin(body, (panel,), filled))
        self.assertEqual(encode(body.wrapped), native)
        # The reconstructed bilinear surface is z = 8 + .0075*x*y. Its
        # average over a circular drill is the height at the drill axis.
        self.assertAlmostEqual(_volume(result), 320 * 8.6 - 4 * math.pi * 8.48, places=5)
        self.assertFalse(result.is_inside((8., 8., 1.)))
        self.assertTrue(result.is_inside((10.01, 8., 8.)))
        self.assertEqual(len(_surface(result).inner_wires()), 1)

    def test_warped_panel_keeps_blind_and_through_drills_on_replay(self):
        for bezier, height in ((True, 2.), (False, -1.)):
            with self.subTest(bezier=bezier):
                stock = _stock(bezier=bezier, twist=.15, height=height)
                drills = (cad.Solid.make_cylinder(1.7, 20).translate((8, 8, 2)),
                          cad.Solid.make_cylinder(1., 20).translate((15, 6, -3)))
                body, = stock.cut(*drills).solids()
                result = self.remove(body)
                # Drilling after recovery must remove the same material.
                blank = try_remove_skin(stock, (_surface(stock),))
                expected, = blank.cut(*drills).solids()
                self.assertAlmostEqual(_volume(result), _volume(expected), places=5)
                self.assertGreater((body.volume - result.volume) * height, 0.)
                self.assertEqual(len(_surface(result).inner_wires()), 2)
                self.assertEqual(sorted(f.radius for f in result.faces().filter_by(G.CYLINDER)), [1., 1.7])
                self.assertTrue(same_seam_locus(_surface(body).outer_wire().edges(),
                                                _surface(result).outer_wire().edges()))
                for face in body.faces().filter_by(G.PLANE):
                    self.assertTrue(any(same_patch_locus(face, f) for f in result.faces()))
                self.assertFalse(result.is_inside((8., 8., 2.01)))
                self.assertTrue(result.is_inside((8., 8., 1.99)))
                self.assertFalse(result.is_inside((15., 6., .01)))
                self.assertIsNone(try_remove_skin(result.solids()[0], (_surface(result),)))

    def test_rotated_rational_panel_keeps_opposite_drill_ends_after_step(self):
        stock = _stock(bezier=True, twist=.15, rational=True)
        down = cad.Plane(origin=(8., 8., 14.), z_dir=(0., 0., -1.))
        body, = stock.cut(cad.Solid.make_cylinder(1.7, 12., down),
                          cad.Solid.make_cylinder(1., 20.).translate((15., 6., -1.))).solids()
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'drilled.step'
            cad.export_step(body.moved(cad.Location((-7., 12., 3.), (15., 35., -5.))), path)
            imported = import_step_body(str(path))
        result = self.remove(imported)
        far = imported.edges().filter_by(G.CIRCLE)
        self.assertEqual(len(far), 2)
        self.assertTrue(same_seam_locus(far, result.edges().filter_by(G.CIRCLE)))
        self.assertTrue(same_seam_locus(_surface(imported).outer_wire().edges(),
                                        _surface(result).outer_wire().edges()))

    def test_inclined_drill_keeps_elliptic_exit_in_either_direction(self):
        from test_freeform_transition import _step

        for twist, direction in ((0., 1), (.15, 1), (.15, -1)):
            with self.subTest(twist=twist, direction=direction):
                stock = _stock(bezier=True, twist=twist, height=direction * 2.)
                anchor = cad.Vector(8, 8, 4)
                axis = cad.Vector(.30, .17, 1) * direction
                drill = cad.Solid.make_cylinder(1.7, 30, cad.Plane(anchor - axis * 12, z_dir=axis))
                body, = stock.cut(drill).solids()
                before = _step(body) if direction < 0 else body
                floor = before.faces().sort_by(cad.Axis.Z)[0]
                result = self.remove(before)
                self.assertFalse(result.is_inside(anchor))
                self.assertTrue(result.is_inside(anchor + cad.Vector(0, 2, 0)))
                self.assertTrue(any(same_patch_locus(floor, f) for f in result.faces()))
                wall, = result.faces().filter_by(G.CYLINDER)
                self.assertAlmostEqual(wall.radius, 1.7, places=6)
                self.assertTrue(wall.edges().filter_by(G.ELLIPSE))
                if twist == 0.:
                    self.assertAlmostEqual(_volume(result), 2560 - 8 * math.pi * 1.7**2 * axis.length, places=5)

    def test_warped_drills_reject_incomplete_or_shared_walls_without_mutation(self):
        stock = _stock(bezier=True, twist=.15)
        fixed = cad.Solid.make_cylinder(1., 20).translate((15., 6., -1.))
        for x, depth in ((8., 8.36), (8., 9.), (13., 2.)):
            with self.subTest(x=x, depth=depth):
                # A shallow floor crosses or ends above the recovered skin.
                # The last drill intersects the otherwise independent bore.
                body, = stock.cut(fixed, cad.Solid.make_cylinder(1.7, 20).translate((x, 6., depth))).solids()
                native = encode(body.wrapped)
                self.assertIsNone(try_remove_skin(body, (_surface(body),)))
                self.assertEqual(encode(body.wrapped), native)
