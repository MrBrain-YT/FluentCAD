"""Delete on actual FluentCAD fillets, chamfers, full rounds and junctions."""
from copy import deepcopy
from math import isclose, pi, tau
from pathlib import Path
import unittest

import build123d as cad
from build123d import GeomType
from OCP.BRepFeat import BRepFeat_SplitShape

from UI.model.chamfer_operations import ChamferSpec, chamfer_groups, chamfer_reference_faces
from UI.model.delete_face_heal import heal_executor
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.full_round_fillet import full_round_references, preview_full_round, preview_full_round_sets
from UI.model.geometry_references import make_reference
from UI.model.heal_worker import decode, encode, request, solve
from UI.model.legacy_conversion import encode_body
from UI.model.remove_edge_treatment import prepare_treatment_removal, try_remove_treatment, verify_treatment
from UI.model.smart_delete_faces import prepare_face_delete
from UI.model.split_face_review import same_patch_locus
from UI.model.surface_operations import fillet_edge_groups
from UI.model.trihedral_corner import setback_edge_groups


def _frozen(shape):
    root = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part(shape.solids()))})
    return FeatureGraph([root])


def _worker(stock, selected):
    return decode(solve(request(stock, selected)))


def _plate():
    box = cad.Box(24, 12, 16)
    blank = cad.fillet(box.edges().filter_by(cad.Axis.Z), 3)
    return cad.fillet(blank.edges().group_by(cad.Axis.Z)[-1], 1.2).solid()


def _strip_roles(shape, up=True):
    faces = tuple(shape.faces())
    sign = 1 if up else -1
    cap, = [i for i, f in enumerate(faces) if f.geom_type == GeomType.PLANE and f.normal_at().Z * sign > .999]
    return (cap, *(i for i, f in enumerate(faces) if f.geom_type == GeomType.PLANE and abs(f.normal_at().Y) > .999))


def _indices(shape, kind):
    return tuple(i for i, f in enumerate(shape.faces()) if f.geom_type == kind)


class TreatmentTest(unittest.TestCase):
    def checked(self, body, *picks):
        state = encode(body.wrapped)
        result = try_remove_treatment(body, picks)
        self.assertIsInstance(result, cad.Solid)
        self.assertTrue(result.is_valid and result.is_manifold)
        self.assertTrue(verify_treatment(body, picks, result))
        self.assertEqual(encode(body.wrapped), state)
        return result

    def assertSameSolid(self, shape, stock):
        self.assertEqual(len(shape.solids()), 1)
        self.assertTrue(shape.is_valid)
        self.assertAlmostEqual(shape.volume, stock.volume, delta=1.e-5)
        self.assertEqual(len(shape.faces()), len(stock.faces()))
        for face in stock.faces():
            self.assertTrue(any(same_patch_locus(face, other) for other in shape.faces()))

    def test_distance_angle_and_unequal_bevels_restore_only_one_edge(self):
        stock = cad.Box(24, 12, 16) - cad.Cylinder(2, 20).translate((4, 0, 0))
        options = chamfer_reference_faces(stock, circular=True)
        straight = next(i for i in options if stock.edges()[i].center().X > 11.99
                        and stock.edges()[i].center().Y > 5.99)
        rim = next(i for i in options if stock.edges()[i].geom_type == GeomType.CIRCLE
                   and stock.edges()[i].center().Z > 0)
        for mode in ('angle', 'two'):
            with self.subTest(mode=mode), heal_executor(_worker):
                outer = ChamferSpec(((straight, options[straight][0]),), mode, 1.5, 2.7, angle=26.)
                lip = ChamferSpec(((rim, options[rim][0]),), mode, .7, 1.3, angle=35., circular=True)
                shape = chamfer_groups(stock, (outer, lip))
                bevel, = [i for i, f in enumerate(shape.faces()) if f.geom_type == GeomType.PLANE
                          and max(map(abs, f.normal_at())) < .999]
                restored = prepare_face_delete(None, shape, (bevel,))
                self.assertSameSolid(restored, chamfer_groups(stock, (lip,)))
                sharp = prepare_face_delete(None, shape, _indices(shape, GeomType.CONE))
                self.assertSameSolid(sharp, chamfer_groups(stock, (outer,)))
                self.assertFalse(sharp.is_inside((4, 0, 0)))

    def test_variable_radius_stations_on_a_straight_edge_and_an_arc(self):
        stock = cad.Box(24, 12, 16) - cad.Cylinder(2, 20).translate((4, 0, 0))
        sector = cad.Solid.make_cylinder(8, 10, angle=140)
        for source, curved in ((stock, False), (sector, True)):
            with self.subTest(curved=curved), heal_executor(_worker):
                edge = next(i for i, e in enumerate(source.edges()) if (
                    e.geom_type == GeomType.CIRCLE and e.center().Z > 9 if curved
                    else e.center().X > 11.99 and e.center().Y > 5.99))
                law = ((edge,), .7, .9, ((42., 1.35),), False, True, curved)
                model = fillet_edge_groups(source, [law])
                self.assertLess(model.volume, source.volume)
                sharp = prepare_face_delete(None, model, _indices(model, GeomType.BSPLINE))
                self.assertSameSolid(sharp, source)

    def test_strip_on_oblique_ends_replays_after_rotation_and_preserves_a_second_body(self):
        outline = cad.Face(cad.Wire.make_polygon([(0,-4,10), (10,-4,10), (7,-4,0), (1,-4,0)]))
        stock = cad.Solid.extrude(outline, (0,8,0))
        rounded, _ = preview_full_round(stock, _strip_roles(stock))
        other = cad.Solid.make_box(4, 6, 8).translate((45, 0, 0))
        graph = _frozen(cad.Part([rounded.solid().rotate(cad.Axis.Y, 27), other]))
        source = graph.latest_solid
        indices = _indices(source, GeomType.CYLINDER)
        with heal_executor(lambda *_: self.fail('No extrapolation of parallel supports')):
            result = prepare_face_delete(graph, source, indices)
            reloaded = FeatureGraph.from_data(result.to_data())
        self.assertEqual(result.features[:-1], graph.features)
        self.assertEqual(result.features[-1].kind, 'delete_face_heal')
        self.assertTrue(result.latest_solid.solids()[1].is_same(source.solids()[1]))
        for state in (result, reloaded):
            self.assertFalse(state.blocked)
            first, second = state.latest_solid.solids()
            self.assertSameSolid(first, stock.rotate(cad.Axis.Y, 27))
            self.assertSameSolid(second, other)

    def test_two_full_rounds_can_be_removed_separately_or_together(self):
        stock = cad.Box(24, 12, 16)
        roles = [_strip_roles(stock, up) for up in (True, False)]
        model, _ = preview_full_round_sets(stock, roles)
        body = model.solid()
        bottom, top = body.faces().filter_by(GeomType.CYLINDER).sort_by(cad.Axis.Z)
        sharp = self.checked(body, top)
        self.assertSameSolid(sharp, preview_full_round(stock, roles[1])[0])
        self.assertFalse(verify_treatment(body, (bottom,), sharp))
        self.assertSameSolid(self.checked(body, bottom, top), stock)

    def test_complete_annular_round_restores_flat_lip_without_filling_tube(self):
        stock = cad.Cylinder(7, 14) - cad.Cylinder(3, 18)
        walls = _indices(stock, GeomType.CYLINDER)
        roles = [(i, *walls) for i in _indices(stock, GeomType.PLANE)]
        model, _ = preview_full_round_sets(stock, roles)
        body = model.solid()
        lower, upper = body.faces().filter_by(GeomType.TORUS).sort_by(cad.Axis.Z)
        result = self.checked(body, upper)
        self.assertAlmostEqual(result.volume - body.volume, tau * 5 * 4 * (2 - pi / 2))
        retained, = result.faces().filter_by(GeomType.TORUS)
        self.assertTrue(same_patch_locus(lower, retained))
        self.assertFalse(result.is_inside((0, 0, 0)))
        self.assertTrue(result.is_inside((6.95, 0, 6.95)))
        self.assertFalse(result.is_inside((6.95, 0, -6.95)))
        self.assertSameSolid(self.checked(body, lower, upper), stock)

    def test_tapered_full_round_uses_the_original_cap_instead_of_extending_to_a_peak(self):
        profile = cad.Face(cad.Wire.make_polygon([(-8,-12,0), (9,-12,0), (5,0,0), (-5,0,0)]))
        stock = cad.Solid.extrude(profile, (0,0,14))
        drill = cad.Solid.make_cylinder(.5, 18, cad.Plane(origin=(-2,-10,-2)))
        base = _frozen(stock.cut(drill))
        shape, root = base.latest_solid, base.latest_solid_id
        cap, = (i for i, f in enumerate(shape.faces()) if f.normal_at().Y > .999)
        sides = [i for i, f in enumerate(shape.faces()) if f.normal_at().Y > .1 and abs(f.normal_at().X) > .6]
        refs = full_round_references((cap, *sides), lambda i: make_reference(
            root, shape, 'face', i, base.body_names[root], body_frame=True))
        step = Feature.create('Tapered round', 'fillet', {
            'full_round': refs, 'full_round_cap': True, 'extended_full_round': True, 'tapered_full_round': True,
        }, root)
        graph = base.inserting(1, [step])
        part = graph.latest_solid
        bore, pick = sorted(_indices(part, GeomType.CYLINDER), key=lambda i: part.faces()[i].radius)
        self.assertIsNone(prepare_treatment_removal(graph, part, (bore,)))
        self.assertIsNone(prepare_treatment_removal(graph, part, (pick, bore)))
        self.assertIsNone(try_remove_treatment(part.solid(), (part.faces()[pick],)))
        restored = prepare_face_delete(graph, part, (pick,))
        self.assertFalse(graph.features[-1].suppressed)
        for state in (restored, FeatureGraph.from_data(restored.to_data())):
            self.assertTrue(state.features[-1].suppressed)
            self.assertEqual(state.features[-1].parameters, step.parameters)
            self.assertSameSolid(state.latest_solid, shape)
            self.assertFalse(state.latest_solid.is_inside((-2,-10,5)))

    def test_strip_keeps_a_coplanar_division_on_the_opposite_face(self):
        stock = cad.Box(24, 12, 16)
        shape, _ = preview_full_round(stock, _strip_roles(stock))
        body = shape.solid()
        bottom = next(f for f in body.faces() if f.geom_type == GeomType.PLANE and f.normal_at().Z < -.99)
        splitter = BRepFeat_SplitShape(body.wrapped)
        splitter.Add(cad.Wire.make_circle(2, cad.Plane(bottom)).wrapped, bottom.wrapped)
        splitter.Build()
        divided = cad.Compound(splitter.Shape()).solid()
        island, = [f for f in divided.faces() if len(f.edges()) == 1]
        result = self.checked(divided, *divided.faces().filter_by(GeomType.CYLINDER))
        self.assertAlmostEqual(result.volume, stock.volume)
        self.assertEqual(len(result.faces()), 7)
        self.assertTrue(any(same_patch_locus(island, f) for f in result.faces()))

    def test_socket_corner_replays_and_keeps_other_bodies_and_top_island(self):
        from UI.model.snapshot import load_snapshot

        project = Path(__file__).resolve().parents[1] / 'example' / 'FluentCAD-Euro-Socket-Demo.fcad'
        graph = load_snapshot(project, include_feature_graph=True)[-1]
        source = graph.latest_solid
        base = source.solids()[0]
        corner = max(base.faces().filter_by(GeomType.TORUS), key=lambda f: sum(f.center()))
        island, = [f for f in base.faces() if f.geom_type == GeomType.PLANE and len(f.edges()) == 1]
        with heal_executor(lambda *_: self.fail('Should repair one bounded corner locally')):
            result = prepare_face_delete(graph, source, (source.faces().index(corner),))
            replay = FeatureGraph.from_data(result.to_data())
        self.assertTrue(all(a.is_same(b) for a, b in zip(source.solids()[1:],
                                                         result.latest_solid.solids()[1:], strict=True)))
        for state in (result, replay):
            body = state.latest_solid.solids()[0]
            self.assertTrue(verify_treatment(base, (corner,), body))
            self.assertTrue(any(same_patch_locus(island, f) for f in body.faces()))
            self.assertEqual(len(body.faces().filter_by(GeomType.TORUS)), 7)

    def test_external_and_pocket_junctions_edit_only_the_chosen_sections(self):
        outside = _plate()
        cavity = outside.rotate(cad.Axis.X, 180).translate((0, 0, 8))
        inside = (cad.Box(36, 24, 16) - cavity).solid()
        for body, sign in ((outside, 1), (inside, -1)):
            with self.subTest(sign=sign):
                corner = max(body.faces().filter_by(GeomType.TORUS), key=lambda f: f.center().X + f.center().Y)
                arm = max(body.faces().filter_by(GeomType.CYLINDER), key=lambda f: f.center().X)
                post = max((f for f in body.faces().filter_by(GeomType.CYLINDER) if isclose(f.radius, 3)),
                           key=lambda f: f.center().X + f.center().Y)
                single = self.checked(body, corner)
                self.assertEqual(len(single.faces().filter_by(GeomType.TORUS)), 3)
                self.assertTrue(any(same_patch_locus(arm, f) for f in single.faces()))
                both = self.checked(body, corner, arm)
                self.assertAlmostEqual(both.volume - single.volume, sign * 6 * 1.2**2 * (1 - pi / 4))
                self.assertFalse(verify_treatment(body, (corner,), both))
                result = self.checked(body, post)
                height = 14.8 if sign > 0 else 6.8
                self.assertAlmostEqual(result.volume - body.volume, sign * height * 3**2 * (1 - pi / 4))
                self.assertTrue(any(same_patch_locus(corner, f) for f in result.faces()))
                self.assertEqual(result.is_inside((11.97, 5.97, 4)), sign > 0)
                self.assertEqual(result.is_inside((-11.97, 5.97, 4)), sign < 0)

    def test_six_sided_corner_keeps_the_blend_and_other_two_arms(self):
        stock = cad.Box(24, 12, 16)
        indices = tuple(i for i, e in enumerate(stock.edges()) if any(
            (v.center() - cad.Vector(12, 6, 8)).length < 1.e-7 for v in e.vertices()))
        spec = ChamferSpec(tuple((i, None) for i in indices), 'equal', 1.)
        for bevel in (False, True):
            with self.subTest(bevel=bevel):
                model = (chamfer_groups(stock, (spec,), corner='blend') if bevel else
                         setback_edge_groups(stock, [(indices, 1., None)]))
                body = model.solid()
                arm = max((f for f in body.faces() if f.geom_type == GeomType.CYLINDER or
                           f.geom_type == GeomType.PLANE and max(map(abs, f.normal_at())) < .999),
                          key=lambda f: f.area)
                result = self.checked(body, arm)
                self.assertAlmostEqual(result.volume - body.volume, (24 - 2.5) * (.5 if bevel else 1 - pi / 4),
                                       delta=1.e-5)
                junction, = result.faces().filter_by(GeomType.BSPLINE)
                self.assertEqual(len(junction.edges()), 6)
                self.assertTrue(result.is_inside((0, 5.99, 7.99)))
                self.assertFalse(result.is_inside((11.99, 5.99, 0)))

    def test_foreign_mixed_and_equal_volume_wrong_edits_are_rejected(self):
        shape = _plate() - cad.Cylinder(1, 24).translate((3, 0, 0))
        body = shape.solid()
        corner = max(body.faces().filter_by(GeomType.TORUS), key=lambda f: f.center().X + f.center().Y)
        support = body.faces().filter_by(GeomType.PLANE)[0]
        for picks in ((), (corner, corner), (deepcopy(corner),), (corner, support)):
            self.assertIsNone(try_remove_treatment(body, picks))
            self.assertFalse(verify_treatment(body, picks, body))
        result = self.checked(body, corner)
        other = (_plate() - cad.Cylinder(1, 24).translate((-3, 0, 0))).solid()
        same_corner = max(other.faces().filter_by(GeomType.TORUS), key=lambda f: f.center().X + f.center().Y)
        shifted = self.checked(other, same_corner)
        self.assertEqual(len(result.faces()), len(shifted.faces()))
        self.assertAlmostEqual(result.volume, shifted.volume)
        self.assertFalse(verify_treatment(body, (corner,), shifted))


if __name__ == '__main__':
    unittest.main()
