"""History-free Delete on native and exchanged trihedral fillets."""
from math import pi, radians, tan
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

from UI.model.heal_worker import encode
from UI.model.remove_spline_blend import spline_targets, try_remove_spline, verify_spline_removal
from UI.model.solid_topology import has_closed_edges
from UI.model.trihedral_corner import corner_treatment


def _corner_edges(stock):
    return [i for i, edge in enumerate(stock.edges()) if any(v.center().length < 1.e-7 for v in edge.vertices())]


def _blend(radii=(1., 2., 3.), *, opposite=False):
    stock = cad.Solid.make_box(20, 18, 16)
    builder = BRepFilletAPI_MakeFillet(stock.wrapped)
    for i in _corner_edges(stock):
        edge = stock.edges()[i]
        axis = max(range(3), key=lambda k: abs(tuple(edge.tangent_at(.5))[k]))
        builder.Add(float(radii[2 - axis]), edge.wrapped)
    if opposite:
        far = cad.Vector(20, 18, 16)
        edges = [e for e in stock.edges() if any((v.center() - far).length < 1.e-7 for v in e.vertices())]
        for edge, radius in zip(edges, (1.5, 2.4, 1.8), strict=True):
            builder.Add(radius, edge.wrapped)
    builder.Build()
    result, = cad.Compound(builder.Shape()).solids()
    return result


def _patches(body):
    joint, = body.faces().filter_by(cad.GeomType.BSPLINE)
    arms = [f for f in body.faces().filter_by(cad.GeomType.CYLINDER) if set(f.edges()).intersection(joint.edges())]
    return joint, *sorted(arms, key=lambda f: f.radius)


class RemoveSplineBlendTest(unittest.TestCase):
    def restored(self, body, selected, targets, volume):
        original = encode(body.wrapped)
        picked = spline_targets(body, selected)
        self.assertCountEqual(picked, targets)
        result = try_remove_spline(body, picked)
        self.assertIsInstance(result, cad.Solid)
        self.assertTrue(result.is_valid and has_closed_edges(result))
        self.assertAlmostEqual(result.volume, volume, places=6)
        self.assertTrue(verify_spline_removal(body, tuple(reversed(picked)), result))
        self.assertEqual(encode(body.wrapped), original)
        return result

    def test_curved_seam_only_couples_one_arm_to_the_corner(self):
        stock = _blend()
        joint, small, medium, large = _patches(stock)
        for seed in (joint, large):
            with self.subTest(seed=seed.radius):
                self.assertIsNone(try_remove_spline(stock, (seed,)))
                # The two unselected quarter rounds stop at the old sections.
                volume = 5760 - (13 + 15 * 4) * (1 - pi / 4)
                result = self.restored(stock, (seed,), (joint, large), volume)
                self.assertFalse(result.faces().filter_by(cad.GeomType.BSPLINE))
                kept = sorted(result.faces().filter_by(cad.GeomType.CYLINDER), key=lambda f: f.radius)
                self.assertEqual(len(kept), 2)
                for actual, old in zip(kept, (small, medium), strict=True):
                    self.assertAlmostEqual(actual.area, old.area)
                    self.assertLess((actual.center() - old.center()).length, 1.e-7)
                self.assertFalse(verify_spline_removal(stock, (seed,), result))

    def test_one_or_both_transverse_arms_keep_the_native_spline(self):
        stock = _blend()
        joint, small, medium, _ = _patches(stock)
        for selected, size in (((small,), 13), ((medium,), 60), ((medium, small), 73)):
            with self.subTest(size=size):
                result = self.restored(stock, selected, selected, stock.volume + size * (1 - pi / 4))
                retained, = result.faces().filter_by(cad.GeomType.BSPLINE)
                self.assertAlmostEqual(joint.area, retained.area)
                self.assertLess((joint.center() - retained.center()).length, 1.e-7)

    def test_complete_repair_retains_a_bore_and_a_remote_notch_after_rigid_motion(self):
        body = _blend((3, 1, 2))
        bore = cad.Solid.make_cylinder(1, 20, cad.Plane((8, 10, -1)))
        notch = cad.Solid.make_box(6, 6, 5, cad.Plane((16, 15, 14)))
        motion = cad.Location((45, -27, 8), (31, 72, -20))
        stock = body.cut(bore, notch).solids()[0].moved(motion)
        picked = _patches(stock)
        wall, = [f for f in stock.faces().filter_by(cad.GeomType.CYLINDER) if f not in picked]
        self.assertEqual(spline_targets(stock, (picked[0], wall)), ())
        self.assertIsNone(try_remove_spline(stock, (picked[0], wall)))
        result = self.restored(stock, picked, picked, 5760 - 16 * pi - 24)
        frame = cad.Plane(motion)
        self.assertFalse(result.is_inside(frame.from_local_coords((8, 10, 5))))
        self.assertFalse(result.is_inside(frame.from_local_coords((19, 17, 15))))
        self.assertTrue(result.is_inside(frame.from_local_coords((.05, .05, .05))))
        self.assertFalse(verify_spline_removal(stock, picked, result.moved(cad.Location((1, 0, 0)))))

    def test_sloping_end_is_recovered_at_the_actual_intersection(self):
        knife = cad.Solid.make_box(80, 80, 40, cad.Plane((-25, -25, 0)))
        knife = knife.rotate(cad.Axis.X, 5).translate((0, 0, 13))
        stock, = _blend().cut(knife).solids()
        picked = _patches(stock)
        self.assertTrue(picked[1].edges().filter_by(cad.GeomType.ELLIPSE))
        self.restored(stock, picked, picked, 20 * 18 * (13 + 9 * tan(radians(5))))

    def test_slanted_sides_and_internal_pocket_corner_keep_a_second_bore(self):
        from test_face_delete_models import _frozen
        from UI.model.feature_graph import FeatureGraph
        from UI.model.removal_selection import removal_choices
        from UI.model.smart_delete_faces import prepare_face_delete

        drill = cad.Solid.make_cylinder(1, 25, cad.Plane(origin=(27, 24, -8)))
        plate = cad.Solid.make_box(45, 40, 20, cad.Plane(origin=(-10, -10, -6))).cut(drill)
        for offset in (-3, 0, 3):
            base = cad.Wire.make_polygon([(0, 0), (20, 0), (20, 18), (offset, 18)])
            tool = cad.Solid.extrude(cad.Face(base), (0, 0, 16))
            maker = BRepFilletAPI_MakeFillet(tool.wrapped)
            for i, index in enumerate(_corner_edges(tool)):
                maker.Add(float(i + 1), tool.edges()[index].wrapped)
            maker.Build()
            blend, = cad.Compound(maker.Shape()).solids()
            for inside in (True, False):
                with self.subTest(offset=offset, inside=inside):
                    body = plate.cut(blend).solids()[0] if inside else blend
                    expected = plate.cut(tool) if inside else tool
                    group = _patches(body)
                    result = self.restored(body, group, group, expected.volume)
                    if inside:
                        self.assertFalse(result.is_inside((27, 24, 0)))
                        self.assertFalse(result.is_inside((10, 10, 4)))
                    graph = _frozen(body)
                    part = graph.latest_solid
                    joint, = [i for i, f in enumerate(part.faces()) if f.geom_type == cad.GeomType.BSPLINE]
                    picks = next(removal_choices(graph, part, (joint,)))
                    self.assertEqual(len(picks), 2)
                    edit = prepare_face_delete(graph, part, picks)
                    for state in (edit, FeatureGraph.from_data(edit.to_data())):
                        self.assertFalse(state.blocked)
                        edited = state.latest_solid
                        self.assertTrue(edited.is_valid and has_closed_edges(edited))
                        self.assertFalse(edited.faces().filter_by(cad.GeomType.BSPLINE))
                        self.assertLess(min(body.volume, expected.volume), edited.volume)
                        self.assertGreater(max(body.volume, expected.volume), edited.volume)

    def test_second_spline_corner_does_not_join_the_selection(self):
        stock = _blend(opposite=True)
        near, far = sorted(stock.faces().filter_by(cad.GeomType.BSPLINE), key=lambda f: f.center().length)
        self.assertEqual(spline_targets(stock, (near, far)), ())
        arms = [f for f in stock.faces().filter_by(cad.GeomType.CYLINDER) if set(f.edges()).intersection(far.edges())]
        result = self.restored(stock, (far, *arms), (far, *arms), _blend().volume)
        remaining, = result.faces().filter_by(cad.GeomType.BSPLINE)
        self.assertLess((remaining.center() - near.center()).length, 1.e-7)
        self.assertAlmostEqual(remaining.area, near.area)

    def test_step_round_trip_and_multi_pick(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'blend.step'
            cad.export_step(_blend(), path)
            stock, = cad.import_step(path).solids()
        joint, small, medium, large = _patches(stock)
        self.restored(stock, (small, joint), (joint, small, large), 5760 - 60 * (1 - pi / 4))
        self.restored(stock, (medium,), (medium,), stock.volume + 60 * (1 - pi / 4))

    def test_setback_corner_leaves_all_three_cylinders(self):
        blank = cad.Solid.make_box(20, 18, 16)
        radii = [1., 1.5, 1.25]
        pairs = list(zip(_corner_edges(blank), radii, strict=True))
        stock, = corner_treatment(blank, pairs, setback=3.75).solids()
        joint, *arms = _patches(stock)
        missing = sum((blank.edges()[i].length - 3.75) * r**2 for i, r in pairs)
        result = self.restored(stock, (joint,), (joint,), 5760 - missing * (1 - pi / 4))
        self.assertEqual(len(result.faces().filter_by(cad.GeomType.CYLINDER)), len(arms))

    def test_reject_foreign_duplicate_or_non_blend_selection(self):
        stock = _blend()
        joint, small, _, _ = _patches(stock)
        plane = stock.faces().filter_by(cad.GeomType.PLANE)[0]
        foreign = _patches(_blend())[0]
        for picks in ((), (foreign,), (joint, joint), (small, plane), (joint, foreign)):
            self.assertEqual(spline_targets(stock, picks), ())
            self.assertIsNone(try_remove_spline(stock, picks))
        self.assertFalse(verify_spline_removal(stock, (small,), stock))
        ordinary = _blend((1., 1., 1.))
        self.assertEqual(spline_targets(ordinary, (ordinary.faces().filter_by(cad.GeomType.CYLINDER)[0],)), ())


if __name__ == '__main__':
    unittest.main()
