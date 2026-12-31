"""Selection-only passage removal, independently of feature history and UI."""
import unittest

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

from UI.model.heal_blind_pockets import _volume
from UI.model.heal_worker import encode
from UI.model.prismatic_face_offset import _solid_boolean
from UI.model.remove_passage import try_remove_passage, verify_passage
from UI.model.smart_delete_faces import prepare_face_delete
from UI.model.solid_topology import has_closed_edges
from UI.model.split_face import split_face


def _drill(radius, start, direction=(0, 0, 1), length=24):
    return cad.Solid.make_cylinder(radius, length, cad.Plane(origin=start, z_dir=direction))


def _block():
    return cad.Solid.make_box(20, 20, 14, cad.Plane(origin=(-10, -10, 0)))


def _walls(body, radius):
    return tuple(f for f in body.faces() if f.geom_type == cad.GeomType.CYLINDER and abs(f.radius - radius) < 1.e-7)


class RemovePassageTest(unittest.TestCase):
    def assertFill(self, body, selected, expected):
        source = encode(body.wrapped)
        result = try_remove_passage(body, selected)
        self.assertIsInstance(result, cad.Solid)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(_volume(result), _volume(expected), delta=1.e-5)
        self.assertTrue(verify_passage(body, selected, result))
        ids = tuple(i for i, face in enumerate(body.faces()) if face in selected)
        edited, = prepare_face_delete(None, body, ids).solids()
        self.assertTrue(edited.is_valid and has_closed_edges(edited))
        self.assertAlmostEqual(_volume(edited), _volume(expected), delta=1.e-5)
        self.assertEqual(len(result.faces()), len(edited.faces()))
        self.assertEqual(source, encode(body.wrapped))
        return result

    def test_blind_counterbore_and_inclined_through_on_one_cap_leave_third_hole(self):
        stock = _block().cut(_drill(.7, (7, -6, -1)))
        body = stock.cut(_drill(1, (-5, 1, 5)), _drill(2, (-5, 1, 11)),
                         _drill(1.2, (1, 1, -1), (.3, 0, 1)))
        selected = (*_walls(body, 1), *_walls(body, 2), *_walls(body, 1.2),
                    *(f for f in body.faces() if f.geom_type == cad.GeomType.PLANE and
                      any(abs(f.center().Z - z) < 1.e-7 for z in (5, 11))))
        self.assertEqual(len(selected), 5)
        result = self.assertFill(body, selected, stock)
        self.assertEqual(len(result.faces()), 7)
        self.assertFalse(result.is_inside((7, -6, 8)))
        self.assertTrue(result.is_inside((-5, 1, 12)))
        self.assertTrue(result.is_inside((4, 1, 9)))

    def test_six_connected_mouths_or_just_one_cross_drill(self):
        stock = _block()
        keep = stock.cut(_drill(2, (0, 0, -1)), _drill(1, (-12, 0, 7), (1, 0, 0)))
        body = keep.cut(_drill(.8, (0, -12, 7), (0, 1, 0)))
        branch = _walls(body, .8)
        self.assertEqual(len(branch), 2)
        result = self.assertFill(body, branch, keep)
        self.assertFalse(result.is_inside((0, 0, 7)))
        self.assertFalse(result.is_inside((8, 0, 7)))
        self.assertTrue(result.is_inside((0, 8, 7)))
        self.assertFalse(verify_passage(body, branch, stock))
        all_walls = tuple(body.faces().filter_by(cad.GeomType.CYLINDER))
        self.assertEqual(len(self.assertFill(body, all_walls, stock).faces()), 6)

    def test_rotated_cross_drill_at_periodic_seam_keeps_unrelated_blind_hole(self):
        pose = cad.Location((21, -4, 12), (21, 30, 42))
        for blank in (cad.Solid.make_cylinder(10, 14), cad.Solid.make_cone(10, 8, 14),
                      cad.Solid.make_sphere(9, cad.Plane(origin=(0, 0, 7)), -90, 90)):
            with self.subTest(stock=blank.faces()[0].geom_type):
                stock = blank.cut(_drill(.8, (0, 12, 10), (0, -1, 0), 8))
                body = stock.cut(_drill(1.3, (-12, 0, 5), (1, 0, 0))).moved(pose)
                selected = _walls(body, 1.3)
                result = self.assertFill(body, selected, stock.moved(pose))
                self.assertEqual(len(_walls(result, .8)), 1)
                self.assertEqual(sum(len(f.inner_wires()) for f in result.faces()), 1)
                self.assertFalse(verify_passage(body, selected, blank.moved(pose)))

    def test_only_one_of_two_drills_across_same_periodic_seam(self):
        blank = cad.Solid.make_cylinder(10, 14)
        stock = blank.cut(_drill(.5, (-12, 0, 11), (1, 0, 0)))
        body = stock.cut(_drill(1.3, (-12, 0, 5), (1, 0, 0)))
        result = self.assertFill(body, _walls(body, 1.3), stock)
        self.assertFalse(result.is_inside((0, 0, 11)))
        self.assertTrue(result.is_inside((0, 0, 5)))

    def test_removing_axial_hole_rejoins_retained_radial_bore_in_round_stock(self):
        stock = cad.Solid.make_cylinder(10, 14).cut(_drill(1, (-12, 0, 7), (1, 0, 0)))
        body = stock.cut(_drill(2, (0, 0, -1)))
        self.assertEqual(len(_walls(body, 1)), 2)
        result = self.assertFill(body, _walls(body, 2), stock)
        self.assertEqual(len(_walls(result, 1)), 1)
        self.assertTrue(result.is_inside((0, 0, 2)))
        self.assertFalse(result.is_inside((0, 0, 7)))

    def test_toroidal_blind_mouth(self):
        stock = cad.Solid.make_torus(10, 3)
        # Keep the original torus parametrization, without global cleanup.
        body, = _solid_boolean(BRepAlgoAPI_Cut, stock, _drill(.9, (0, 10, 0), length=4)).solids()
        selected = tuple(f for f in body.faces() if f.geom_type != cad.GeomType.TORUS)
        result = self.assertFill(body, selected, stock)
        self.assertEqual(len(result.faces().filter_by(cad.GeomType.TORUS)), 1)

    def test_split_cylindrical_support_keeps_distant_seam_and_other_opening(self):
        stock = cad.Solid.make_cylinder(10, 14).cut(_drill(.8, (0, 12, 10), (0, -1, 0), 8))
        for through in (False, True):
            with self.subTest(through=through):
                part = cad.Part([stock.cut(_drill(1, (0, 12, 5), (0, -1, 0), 24 if through else 8))])
                index = part.faces().index(_walls(part, 10)[0])
                tools = [{'kind': 'plane', 'normal': [0., 0., 1.], 'origin': [0., 0., z]} for z in (5., 8.)]
                split, _ = split_face(part, {'kind': 'face', 'index': index}, tools)
                body, = split.solids()
                selected = (*_walls(body, 1), *(f for f in body.faces() if f.geom_type == cad.GeomType.PLANE
                                                and abs(f.center().Z - 5) < 1.e-6))
                result = self.assertFill(body, selected, stock)
                self.assertEqual(len(_walls(result, 10)), 2)
                self.assertEqual(len(_walls(result, .8)), 1)
                # The unsplit stock has equal volume but the wrong subdivision.
                self.assertFalse(verify_passage(body, selected, stock))

    def test_blind_hole_across_two_planar_partitions_leaves_third_seam(self):
        stock = _block().cut(_drill(.7, (6, 0, -1)))
        part = cad.Part([stock.cut(_drill(2, (0, 0, 7)))])
        top = next(i for i, f in enumerate(part.faces()) if f.normal_at().Z > .99 and f.center().Z > 13)
        tools = [{'kind': 'plane', 'normal': [1., 0., 0.], 'origin': [x, 0., 0.]} for x in (-1., 1., 4.)]
        split, _ = split_face(part, {'kind': 'face', 'index': top}, tools)
        body, = split.solids()
        floor, = [f for f in body.faces() if f.geom_type == cad.GeomType.PLANE and f.area < 15]
        result = self.assertFill(body, (*_walls(body, 2), floor), stock)
        self.assertEqual(len([f for f in result.faces() if f.normal_at().Z > .99]), 2)
        self.assertFalse(result.is_inside((6, 0, 5)))

    def test_outer_inner_and_end_face_grooves_leave_the_axial_bore(self):
        stock = cad.Solid.make_cylinder(10, 14).cut(_drill(3, (0, 0, -1)))
        for tool, low, high in (
                (_drill(12, (0, 0, 5), length=2).cut(_drill(8, (0, 0, 0))), 5, 7),
                (_drill(5, (0, 0, 5), length=2), 5, 7),
                (_drill(7, (0, 0, 11)).cut(_drill(5, (0, 0, 0), length=40)), 11, 14)):
            with self.subTest(radius=tool.bounding_box().max.X):
                body = stock.cut(tool)
                selected = tuple(f for f in body.faces() if f.bounding_box().min.Z >= low - 1.e-6
                                 and f.bounding_box().max.Z <= high + 1.e-6 and f.center().Z < 13.99)
                self.assertEqual(len(selected), 3)
                result = self.assertFill(body, selected, stock)
                self.assertEqual(len(result.faces()), 4)
                self.assertFalse(result.is_inside((0, 0, 6)))
                self.assertIsNone(try_remove_passage(body, selected[:-1]))

    def test_turning_groove_keeps_radial_pocket_on_the_same_surface(self):
        stock = cad.Solid.make_cylinder(10, 14).cut(_drill(.8, (0, 12, 10), (0, -1, 0), 8))
        groove = _drill(12, (0, 0, 5), length=2).cut(_drill(8, (0, 0, 0)))
        body = stock.cut(groove)
        selected = tuple(f for f in body.faces() if f.bounding_box().min.Z >= 4.999
                         and f.bounding_box().max.Z <= 7.001)
        result = self.assertFill(body, selected, stock)
        self.assertEqual(len(_walls(result, 10)), 1)
        self.assertTrue(result.is_inside((0, 9, 6)))
        self.assertFalse(result.is_inside((0, 9, 10)))

    def test_single_toroidal_groove_rejoins_outer_wall(self):
        stock = cad.Solid.make_cylinder(10, 14)
        body = stock.cut(cad.Solid.make_torus(10, 1.5, cad.Plane(origin=(0, 0, 6))))
        groove, = body.faces().filter_by(cad.GeomType.TORUS)
        result = self.assertFill(body, (groove,), stock)
        self.assertEqual(len(_walls(result, 10)), 1)

    def test_invalid_partial_and_foreign_selections_are_inert(self):
        stock = _block()
        body = stock.cut(_drill(2, (0, 0, 4)))
        saved = encode(body.wrapped)
        wall, = _walls(body, 2)
        floor, = [f for f in body.faces() if f.area < 15]
        for selected in ((), (wall,), (floor,), (wall, wall), (wall, stock.faces()[0]),
                         (wall, floor, max(body.faces(), key=lambda f: f.area)), tuple(body.faces())):
            with self.subTest(count=len(selected)):
                self.assertIsNone(try_remove_passage(body, selected))
                self.assertFalse(verify_passage(body, selected, stock))
        self.assertEqual(saved, encode(body.wrapped))

    def test_equal_volume_cannot_substitute_the_other_hole(self):
        stock = _block()
        a, b = _drill(1, (-4, 0, -1)), _drill(1, (4, 0, -1))
        body = stock.cut(a, b)
        chosen = tuple(f for f in _walls(body, 1) if f.center().X < 0)
        self.assertFill(body, chosen, stock.cut(b))
        self.assertFalse(verify_passage(body, chosen, stock.cut(a)))
        self.assertFalse(verify_passage(body, chosen, body))

    def test_mixed_boss_and_pocket_rejected_despite_net_material_gain(self):
        stock = _block()
        body = stock.fuse(_drill(1, (5, 0, 13), length=3)).cut(_drill(2, (-4, 0, 6)))
        picks = tuple(f for f in body.faces() if f.area < 150)
        self.assertEqual(len(picks), 4)
        self.assertLess(body.volume, stock.volume)
        self.assertIsNone(try_remove_passage(body, picks))
        self.assertFalse(verify_passage(body, picks, stock))


if __name__ == '__main__':
    unittest.main()
