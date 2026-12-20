"""Exact simultaneous supports, scoped healing, and transactional viewport flow."""

from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

from UI.main.face_edit_dialog import FaceEditDialog
from UI.model.coordinated_face_replacement import (
    COORDINATED_REPLACEMENT, HEAL_THROUGH_OPENINGS, heal_round_opening, replace_coordinated_stock,
)
from UI.model.face_edit_feature import rebuild_face_edit
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.heal_prismatic_openings import heal_prismatic_openings
from UI.model.move_prismatic_openings import MOVE_THROUGH_OPENINGS, move_prismatic_openings
from UI.model.offset_round_stock import _prove_round_stock
from UI.model.snapshot import load_snapshot, save_snapshot

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget

PLANE, CYLINDER, CONE, SPHERE = (cad.GeomType.PLANE, cad.GeomType.CYLINDER,
                                 cad.GeomType.CONE, cad.GeomType.SPHERE)


def frame(z=0.):
    return cad.Plane(origin=(0., 0., z))


def native_face(body, kind):
    choices = [face for face in body.faces() if face.geom_type == kind]
    if len(choices) != 1:
        raise AssertionError(f'Expected one face of type {kind}; found {len(choices)}')
    return choices[0]


def round_tube():
    return cad.Solid.make_cylinder(6., 10.).cut(cad.Solid.make_cylinder(2., 10.)).solids()[0]


def plate(floor=False):
    a = cad.Solid.make_box(20., 15., 6.)
    rectangular = cad.Solid.make_box(3., 4., 6., cad.Plane((2., 3., 0.)))
    circle = cad.Solid.make_cylinder(2., 6., cad.Plane((13., 9., 2. if floor else 0.)))
    return a.cut(rectangular, circle).solids()[0]


def rectangle_walls(body):
    return [f for f in body.faces() if f.geom_type == PLANE and abs(f.normal_at().Z) < .1
            and 1.99 <= f.center().X <= 5.01 and 2.99 <= f.center().Y <= 7.01]


def cap(body, axis):
    return next(f for f in body.faces() if f.geom_type == PLANE and f.normal_at().dot(cad.Vector(axis)) > .99999)


def reference(graph, source, face):
    shape = graph.results[source.id]
    i = next(i for i, current in enumerate(shape.faces()) if face.is_same(current))
    ref = make_reference(source.id, shape, 'face', i, graph.body_names[source.id], body_frame=True)
    ref['track_survivors'] = False
    return ref


def record(graph, source, target, tool, extend=False):
    return {'target_faces': [reference(graph, source, target)], 'replacement': tool,
            'extend_replacement': extend}


def cap_planes():
    return [Feature.create(name, 'datum_plane', {'origin': [0., 0., z]})
            for name, z in (('Upper', 12.), ('Lower', -1.))]


def volume_band(lo, hi, size):
    return math.pi * size * (lo*lo + lo*hi + hi*hi)/3.


class CoordinatedReplacementGeometryTest(unittest.TestCase):
    def test_outer_and_inner_tapers_and_caps_use_one_final_interval(self):
        stock = round_tube()
        original = _brep(stock)
        outer, _, bore, _, ends, _ = _prove_round_stock(stock)
        wall = native_face(cad.Solid.make_cone(6.5, 9.5, 10.), CONE)
        smaller = native_face(cad.Solid.make_cone(2.2, 1.7, 10.), CONE)
        jobs = [(outer, wall, True), (bore, smaller, True), (ends[0], frame(-1), False),
                (ends[1], frame(12), False)]
        above = volume_band(6.2, 10.1, 13)
        below = volume_band(2.25, 1.6, 13)
        for group in (jobs, list(reversed(jobs)), jobs[2:] + jobs[:2]):
            with self.subTest(order=[f.geom_type for f, _, _ in group]):
                result = replace_coordinated_stock(stock, group)
                _, out, _, inside, caps, _ = _prove_round_stock(result)
                self.assertEqual((out.kind, inside.kind), (CONE, CONE))
                self.assertEqual([len(f.inner_wires()) for f in caps], [1, 1])
                self.assertAlmostEqual(result.volume, above-below, places=6)
                self.assertAlmostEqual(min(f.center().Z for f in caps), -1., places=7)
                self.assertAlmostEqual(max(f.center().Z for f in caps), 12., places=7)
        self.assertEqual(_brep(stock), original)

    def test_new_outer_and_bore_are_valid_even_when_single_edit_would_cross(self):
        stock = round_tube()
        outer, _, inner, _, _, _ = _prove_round_stock(stock)
        new_outer = native_face(cad.Solid.make_cylinder(1.7, 10.), CYLINDER)
        new_bore = native_face(cad.Solid.make_cylinder(1., 10.), CYLINDER)
        with self.assertRaisesRegex(ValueError, 'walls intersect'):
            replace_coordinated_stock(stock, [(outer, new_outer, False)])
        changed = replace_coordinated_stock(stock, [(outer, new_outer, False), (inner, new_bore, False)])
        self.assertAlmostEqual(changed.volume, math.pi*(1.7**2-1.)*10., places=7)

    def test_round_tool_trim_is_checked_at_new_ends(self):
        stock = round_tube()
        outer, _, _, _, ends, _ = _prove_round_stock(stock)
        tool = native_face(cad.Solid.make_cone(7., 8., 10.), CONE)
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_coordinated_stock(stock, [(outer, tool, False), (ends[1], frame(11.), True)])
        self.assertTrue(replace_coordinated_stock(stock, [(outer, tool, True), (ends[1], frame(11.), True)]).is_valid)

    def test_cap_trim_uses_final_rims_and_not_source_geometry(self):
        stock = round_tube()
        outer, _, _, _, ends, _ = _prove_round_stock(stock)
        tool = native_face(cad.Solid.make_cylinder(7., 10.), CYLINDER)
        small = cad.Face(cad.Wire.make_circle(6.2, frame(12.)))
        wide = cad.Face(cad.Wire.make_circle(7.5, frame(12.)))
        with self.assertRaisesRegex(ValueError, 'does not cover the final cap'):
            replace_coordinated_stock(stock, [(outer, tool, True), (ends[1], small, False)])
        bounded = replace_coordinated_stock(stock, [(outer, tool, True), (ends[1], wide, False)])
        extended = replace_coordinated_stock(stock, [(outer, tool, True), (ends[1], small, True)])
        self.assertAlmostEqual(bounded.volume, (49.-4.)*12.*math.pi, places=7)
        self.assertAlmostEqual(bounded.volume, extended.volume, places=7)

    def test_paired_caps_on_uniform_prism_keep_both_unrelated_holes(self):
        stock = plate()
        top, bottom = (cap(stock, (0, 0, z)) for z in (1, -1))
        changed = replace_coordinated_stock(stock, [(top, frame(9.), False), (bottom, frame(1.), False)])
        self.assertTrue(changed.is_valid)
        self.assertEqual([len(cap(changed, (0, 0, z)).inner_wires()) for z in (1., -1.)], [2, 2])
        self.assertAlmostEqual(changed.volume, (20.*15.-12.-4.*math.pi)*8., places=7)
        self.assertAlmostEqual(cap(changed, (0, 0, -1)).center().Z, 1.)
        self.assertAlmostEqual(cap(changed, (0, 0, 1)).center().Z, 9.)

    def test_spherical_band_replaces_radius_and_caps_without_changing_center(self):
        stock = cad.Solid.make_sphere(6., frame(), -30., 30., 360.)
        outer, _, _, _, ends, _ = _prove_round_stock(stock)
        tool = native_face(cad.Solid.make_sphere(8.), SPHERE)
        changed = replace_coordinated_stock(stock, [(outer, tool, False), (ends[0], frame(-4.), False),
                                                   (ends[1], frame(2.), False)])
        _, support, _, _, caps, _ = _prove_round_stock(changed)
        self.assertLess(support.center.length, 1.e-7)
        self.assertAlmostEqual(support.base_radius, 8.)
        self.assertEqual([round(c.center().Z) for c in caps], [-4, 2])
        self.assertAlmostEqual(changed.volume, math.pi*6.*(64.-(16.-8.+4.)/3.), places=7)

    def test_refuses_crossed_caps_and_tilted_or_eccentric_tools(self):
        stock = round_tube()
        outer, _, _, _, ends, _ = _prove_round_stock(stock)
        for jobs, issue in (
            ([(ends[0], frame(11.), False)], 'cross'),
            ([(ends[1], cad.Plane((0, 0, 11), z_dir=(.2, 0, 1)), False)], 'parallel'),
            ([(outer, native_face(cad.Solid.make_cylinder(7., 10., cad.Plane((1, 0, 0))), CYLINDER), True)], 'same axis'),
            ([(outer, frame(2), False)], 'analytic replacement'),
        ):
            with self.subTest(issue=issue), self.assertRaisesRegex(ValueError, issue):
                replace_coordinated_stock(stock, jobs)

    def test_split_or_unrelated_geometry_is_not_rebuilt_by_approximation(self):
        stock = plate(floor=True)
        top, bottom = (cap(stock, (0, 0, z)) for z in (1, -1))
        before = _brep(stock)
        with self.assertRaises(ValueError):
            replace_coordinated_stock(stock, [(top, frame(9.), False), (bottom, frame(1.), False)])
        self.assertEqual(_brep(stock), before)


    def test_multiple_independent_cylindrical_bores_and_cap_move_atomically(self):
        stock = plate()
        extra = cad.Solid.make_cylinder(1., 6., cad.Plane((5., 11., 0.)))
        stock = stock.cut(extra).solids()[0]
        before = _brep(stock)
        size_by_x = {5.: 1.4, 13.: 2.8}
        jobs = []
        for face in stock.faces():
            if face.geom_type != CYLINDER:
                continue
            rim = next(e for e in face.edges() if e.geom_type == cad.GeomType.CIRCLE)
            x, y, _ = rim.arc_center
            changing = cad.Solid.make_cylinder(size_by_x[round(x)], 6., cad.Plane((x, y, 0.)))
            jobs.append((face, native_face(changing, CYLINDER), True))
        jobs.extend([(cap(stock, (0, 0, 1)), frame(9.), False), (cap(stock, (0, 0, -1)), frame(-2.), False)])
        for ordered in (jobs, list(reversed(jobs))):
            result = replace_coordinated_stock(stock, ordered)
            self.assertEqual(len(result.faces()), len(stock.faces()))
            self.assertEqual(sorted(round(f.radius, 4) for f in result.faces() if f.geom_type == CYLINDER), [1.4, 2.8])
            self.assertAlmostEqual(result.volume, (300.-12.-math.pi*(1.4**2+2.8**2))*11., places=6)
            self.assertEqual(len(rectangle_walls(result)), 4)
        self.assertEqual(_brep(stock), before)

    def test_coordinated_bores_reject_contact_with_untouched_opening_or_perimeter(self):
        stock = plate()
        wall = native_face(stock, CYLINDER)
        for radius in (8.3, 10.):
            tool = cad.Solid.make_cylinder(radius, 6., cad.Plane((13., 9., 0.)))
            with self.subTest(radius=radius), self.assertRaisesRegex(ValueError, 'unselected opening or the outside'):
                replace_coordinated_stock(stock, [(wall, native_face(tool, CYLINDER), True)])

    def test_coordinated_bores_reject_final_intersection_and_unextended_tool(self):
        first = cad.Plane((5., 7., 0.))
        second = cad.Plane((11., 7., 0.))
        stock = cad.Solid.make_box(20., 15., 6.).cut(cad.Solid.make_cylinder(1., 6., first),
                                                    cad.Solid.make_cylinder(1., 6., second)).solids()[0]
        walls = sorted((f for f in stock.faces() if f.geom_type == CYLINDER),
                       key=lambda f: next(e.arc_center.X for e in f.edges() if e.geom_type == cad.GeomType.CIRCLE))
        tools = tuple(native_face(cad.Solid.make_cylinder(r, 6., axis), CYLINDER)
                      for r, axis in zip((3., 3.2), (first, second), strict=True))
        with self.assertRaisesRegex(ValueError, 'bores would intersect'):
            replace_coordinated_stock(stock, [(f, t, True) for f, t in zip(walls, tools)])
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_coordinated_stock(stock, [(walls[0], tools[0], False), (cap(stock, (0, 0, -1)), frame(-2.), False)])


class ThroughOpeningGeometryTest(unittest.TestCase):
    def test_selected_rectangular_opening_does_not_close_next_circular_one(self):
        stock = plate()
        before = _brep(stock)
        walls = rectangle_walls(stock)
        self.assertEqual(len(walls), 4)
        healed = heal_prismatic_openings(stock, walls)
        self.assertAlmostEqual(healed.volume-stock.volume, 72., places=7)
        self.assertAlmostEqual(native_face(healed, CYLINDER).radius, 2.)
        for direction in (1, -1):
            self.assertEqual(len(cap(healed, (0, 0, direction)).inner_wires()), 1)
        self.assertEqual(_brep(stock), before)

    def test_select_one_circular_wall_or_both_complete_openings(self):
        stock = plate()
        circle = native_face(stock, CYLINDER)
        result = heal_prismatic_openings(stock, [circle])
        self.assertAlmostEqual(result.volume, 20.*15.*6.-72.)
        self.assertEqual(len(rectangle_walls(result)), 4)
        solid = heal_prismatic_openings(stock, [*rectangle_walls(stock), circle])
        self.assertAlmostEqual(solid.volume, 1800.)
        self.assertEqual(len(solid.faces()), 6)

    def test_partial_outer_and_blind_walls_are_rejected(self):
        stock = plate()
        with self.assertRaisesRegex(ValueError, 'every wall'):
            heal_prismatic_openings(stock, rectangle_walls(stock)[:3])
        with self.assertRaisesRegex(ValueError, 'every wall'):
            heal_prismatic_openings(stock, [cap(stock, (1, 0, 0))])
        blind = plate(floor=True)
        with self.assertRaises(ValueError):
            heal_prismatic_openings(blind, [native_face(blind, CYLINDER)])

    def test_tapered_coaxial_bore_is_filled_without_changing_outer_wall(self):
        stock = cad.Solid.make_cone(6., 5., 10.).cut(cad.Solid.make_cone(2., 3., 10.)).solids()[0]
        outer, spec, inner, _, _, _ = _prove_round_stock(stock)
        filled = heal_round_opening(stock, [inner])
        _, healed, _, bore, _, _ = _prove_round_stock(filled)
        self.assertIsNone(bore)
        self.assertAlmostEqual(filled.volume, volume_band(6., 5., 10.), places=7)
        self.assertAlmostEqual(healed.radius(healed.start), spec.radius(spec.start))
        self.assertAlmostEqual(healed.radius(healed.end), spec.radius(spec.end))
        with self.assertRaisesRegex(ValueError, 'internal through-bore'):
            heal_round_opening(stock, [outer])


class ThroughOpeningMotionTest(unittest.TestCase):
    def test_move_rotated_rectangular_opening_preserves_the_other_circle_and_volume(self):
        stock = plate()
        before = _brep(stock)
        result = move_prismatic_openings(stock, rectangle_walls(stock), (1., 1., 0.), (0., 0., 30.), (3.5, 5., 0.))
        self.assertAlmostEqual(result.volume, stock.volume, places=7)
        for side in (-1, 1):
            after = cap(result, (0, 0, side))
            self.assertEqual(len(after.inner_wires()), 2)
            center = next(cad.Face(w).center(cad.CenterOf.MASS) for w in after.inner_wires() if len(w.edges()) == 4)
            self.assertLess((center - cad.Vector(4.5, 6., 6. if side > 0 else 0.)).length, 1.e-7)
            w = next(w for w in after.inner_wires() if len(w.edges()) == 4)
            self.assertTrue(any(abs(edge.tangent_at(.5).dot(cad.Vector(1, 0, 0))) > .8 for edge in w.edges()))
            self.assertEqual(sorted(round(edge.length, 6) for edge in w.edges()), [3., 3., 4., 4.])
        circle = native_face(result, CYLINDER)
        self.assertAlmostEqual(circle.radius, 2.)
        rim = next(edge for edge in circle.edges() if edge.geom_type == cad.GeomType.CIRCLE)
        self.assertAlmostEqual(rim.arc_center.X, 13.)
        self.assertAlmostEqual(rim.arc_center.Y, 9.)
        self.assertEqual(_brep(stock), before)

    def test_multiple_openings_translate_in_an_oriented_plane_without_weakening_selection(self):
        stock = plate().rotate(cad.Axis.X, 90)
        walls = [f for f in stock.faces() if f.geom_type == CYLINDER]
        expected = move_prismatic_openings(stock, walls, (1., 0., 1.), (0., 0., 0.), (0., 0., 0.))
        wall = native_face(expected, CYLINDER)
        rim = next(edge for edge in wall.edges() if edge.geom_type == cad.GeomType.CIRCLE)
        self.assertAlmostEqual(rim.arc_center.X, 14.)
        self.assertAlmostEqual(rim.arc_center.Z, 10.)
        self.assertAlmostEqual(expected.volume, stock.volume)
        with self.assertRaisesRegex(ValueError, 'cap plane'):
            move_prismatic_openings(stock, walls, (0., 1., 0.), (0., 0., 0.), (0., 0., 0.))

    def test_motion_rejects_leaving_intersection_nested_and_partial_picks(self):
        stock = plate()
        walls = rectangle_walls(stock)
        for drift, turn, picked, pattern in (
            ((-2.1, 0., 0.), (0., 0., 0.), walls, 'outside boundary'),
            ((8., 4., 0.), (0., 0., 0.), walls, 'touch or intersect'),
            ((.2, 0., 0.), (10., 0., 0.), walls, 'cap plane'),
            ((1., 0., 0.), (0., 0., 0.), walls[:3], 'all the side walls'),
            ((0., 0., 0.), (0., 0., 0.), walls, 'unchanged'),
        ):
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, pattern):
                move_prismatic_openings(stock, picked, drift, turn, (0., 0., 0.))

    def test_entirely_nested_hole_still_cannot_move_into_another_opening(self):
        stock = cad.Solid.make_box(25., 20., 6.).cut(
            cad.Solid.make_cylinder(1., 6., cad.Plane((3., 6., 0.))),
            cad.Solid.make_cylinder(3., 6., cad.Plane((14., 6., 0.)))).solids()[0]
        small = next(f for f in stock.faces() if f.geom_type == CYLINDER and f.radius < 2.)
        with self.assertRaisesRegex(ValueError, 'overlap or enclose'):
            move_prismatic_openings(stock, [small], (11., 0., 0.), (0., 0., 0.), (0., 0., 0.))


class CoordinatedFaceHistoryTest(unittest.TestCase):
    def setUp(self):
        tool = cad.Solid.make_cone(7., 8., 10.)
        self.source = _frozen(round_tube(), tool, cad.Solid.make_box(2, 2, 2, cad.Plane((25., 0., 0.))))
        self.upper, self.lower = cap_planes()
        self.graph = FeatureGraph([self.source, self.upper, self.lower])
        self.stock, self.tool, self.other = self.graph.latest_solid.solids()
        self.outer, _, self.inner, _, self.caps, _ = _prove_round_stock(self.stock)

    def _coordinated(self):
        g, stock = self.graph, self.source
        cone = {'kind': 'face', 'reference': reference(g, stock, native_face(self.tool, CONE))}
        return {COORDINATED_REPLACEMENT: True, 'replacement_sets': [
            record(g, stock, self.outer, cone, True),
            record(g, stock, self.caps[1], {'kind': 'plane', 'feature_id': self.upper.id}),
            record(g, stock, self.caps[0], {'kind': 'plane', 'feature_id': self.lower.id}),
        ]}

    def _heal(self):
        return {'target_faces': [reference(self.graph, self.source, self.inner)], HEAL_THROUGH_OPENINGS: True}

    def _add(self, kind, args):
        f = Feature.create('Reviewed change', kind, args, self.source.id)
        return self.graph.inserting(3, [f]), f

    def test_replay_preserves_order_identity_and_associative_tools(self):
        g, f = self._add('replace_face', self._coordinated())
        result = g.results[f.id]
        replacement, tool, other = result.solids()
        self.assertTrue(tool.is_same(self.tool))
        self.assertTrue(other.is_same(self.other))
        self.assertEqual(g.body_names[f.id], self.graph.body_names[self.source.id])
        self.assertEqual(feature_dependencies(f), {self.source.id, self.upper.id, self.lower.id})
        self.assertAlmostEqual(replacement.volume, volume_band(6.9, 8.2, 13.)-52.*math.pi, places=6)
        updated = g.replacing(replace(self.upper, parameters={'origin':[0., 0., 11.]}))
        self.assertNotEqual(updated.results[f.id].volume, result.volume)
        blocked = g.replacing(replace(self.upper, suppressed=True))
        self.assertIn(f.id, blocked.blocked)
        self.assertEqual(blocked.latest_solid_id, self.source.id)

    def test_unpinned_duplicate_self_tool_and_invalid_flag_fail_closed(self):
        for mutation, error in (
            (lambda p: p['replacement_sets'][0]['target_faces'][0].update(track_survivors=True), 'pinned body-local'),
            (lambda p: p['replacement_sets'][0]['replacement']['reference'].update(track_survivors=True), 'pinned body-local replacement'),
            (lambda p: p['replacement_sets'].append(deepcopy(p['replacement_sets'][0])), 'two replacement sets'),
            (lambda p: p['replacement_sets'][0]['replacement'].update(reference=reference(self.graph, self.source, self.inner)), 'different solid'),
            (lambda p: p.update(coordinated_replacement='true'), 'coordinated replacement sets'),
        ):
            args = self._coordinated()
            mutation(args)
            with self.subTest(error=error), self.assertRaisesRegex(RebuildError, error):
                self._add('replace_face', args)
            self.assertEqual(self.graph.latest_solid_id, self.source.id)

    def test_two_body_healing_has_one_transaction_and_no_partial_result(self):
        source = _frozen(round_tube(), plate().moved(cad.Pos(25, 0, 0)), cad.Solid.make_box(2, 2, 2, cad.Plane((60, 0, 0))))
        graph = FeatureGraph([source])
        original = graph.latest_solid
        first, second, untouched = original.solids()
        bore = _prove_round_stock(first)[2]
        circle = native_face(second, CYLINDER)
        args = {'target_faces': [reference(graph, source, f) for f in (bore, circle)], HEAL_THROUGH_OPENINGS: True}
        result, indices = rebuild_face_edit('delete_face_heal', args, original, source.id, graph.body_names[source.id], {})
        self.assertEqual(indices, (0, 1))
        self.assertTrue(result.solids()[2].is_same(untouched))
        self.assertAlmostEqual(result.volume-original.volume, 64.*math.pi, places=6)
        before = _brep(original)
        args['target_faces'][1] = reference(graph, source, cap(second, (1, 0, 0)))
        with self.assertRaises(ValueError):
            rebuild_face_edit('delete_face_heal', args, original, source.id, graph.body_names[source.id], {})
        self.assertEqual(_brep(original), before)

    def test_moving_a_reviewed_hole_replays_formulas_and_preserves_history_on_bad_value(self):
        stock = _frozen(plate())
        graph = FeatureGraph([stock], {'dx': 1.})
        circle = native_face(graph.latest_solid, CYLINDER)
        params = {'target_faces': [reference(graph, stock, circle)], MOVE_THROUGH_OPENINGS: True,
                  'translation': ['dx', 0., 0.], 'rotation': [0., 0., 0.], 'pivot': [0., 0., 0.]}
        op = Feature.create('Opening motion', 'move_planar_faces', params, stock.id)
        built = graph.inserting(1, [op])
        self.assertIn(op.id, built.results)
        self.assertEqual(built.body_names[op.id], graph.body_names[stock.id])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'move.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 257)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            restored.set_parameters({'dx': 2.})
            wall = native_face(restored.latest_solid, CYLINDER)
            rim = next(edge for edge in wall.edges() if edge.geom_type == cad.GeomType.CIRCLE)
            self.assertAlmostEqual(rim.arc_center.X, 15.)
            current = restored.to_data()
            with self.assertRaises(RebuildError):
                restored.set_parameters({'dx': 20.})
            self.assertEqual(restored.to_data(), current)


    def test_archive_version_gates_current_and_redo_mode(self):
        cases = [('replace_face', self._coordinated()), ('delete_face_heal', self._heal())]
        for kind, args in cases:
            g, f = self._add(kind, args)
            self.assertIn(f.id, g.results, g.blocked)
            for history_only in (False, True):
                with self.subTest(kind=kind, history_only=history_only), TemporaryDirectory() as directory:
                    path = Path(directory) / 'review.fcad'
                    current = self.graph if history_only else g
                    extras = {'graph_history': {'undo': [], 'redo': [g.to_data()]}} if history_only else {}
                    save_snapshot(path, current.latest_solid, [], [], feature_graph=current, **extras)
                    with ZipFile(path) as archive:
                        members = {name: archive.read(name) for name in archive.namelist()}
                    manifest = json.loads(members['manifest.json'])
                    self.assertEqual(manifest['version'], 257)
                    if history_only:
                        *_, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                        actual = FeatureGraph.from_data(history['redo'][0])
                    else:
                        actual = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertAlmostEqual(actual.latest_solid.volume, g.latest_solid.volume)
                    self.assertEqual(actual.body_names[f.id], g.body_names[f.id])
                    manifest['version'] = 256
                    members['manifest.json'] = json.dumps(manifest)
                    with ZipFile(path, 'w') as archive:
                        for name, data in members.items():
                            archive.writestr(name, data)
                    with self.assertRaisesRegex(ValueError, 'coordinated face edit archive'):
                        load_snapshot(path, include_feature_graph=True, include_graph_history=True)


class CoordinatedFaceViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_and_dispose(self, panel):
        if isValid(panel) and self.owner.active_operation_dialog is panel:
            panel.reject()
        dispose_viewport_test_widget(panel)

    def _install(self, body, *extra):
        f = _frozen(body)
        manager = self.owner.action_manager
        manager.install_parametric_graph(FeatureGraph([f, *extra]))
        manager.graph_undo.clear()
        manager.graph_redo.clear()
        return manager

    def _open(self, kind, face):
        owner, manager = self.owner, self.owner.action_manager
        i = next(i for i, item in enumerate(manager.current_part.faces()) if item.is_same(face))
        manager.selected_face_ids = {i}
        manager.selected_face_id = i
        panel = owner.open_face_edit(kind)
        self.assertIsInstance(panel, FaceEditDialog)
        self.addCleanup(self.close_and_dispose, panel)
        self.assertTrue(panel.property('anchorUnderCube'))
        self.assertIs(manager.operation_scene_click.__self__, panel)
        return panel

    def test_close_opening_preview_cancel_undo_redo_and_saved_mode(self):
        manager = self._install(plate())
        stock = manager.current_part
        circle = native_face(stock, CYLINDER)
        p = self._open('delete_face_heal', circle)
        p.heal_openings.setChecked(True)
        self.assertTrue(p.ok.isEnabled(), p.message.text())
        self.assertFalse(p.preview_actor.GetPickable())
        self.assertFalse(p.input_actor.GetVisibility())
        self.assertAlmostEqual(p.result_shape.volume, 1728.)
        self.assertIs(manager.current_part, stock)
        p.reject()
        self.assertFalse(manager.graph_undo)
        self.assertNotIn('face_edit_preview', manager.plotter.actors)
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        p = self._open('delete_face_heal', circle)
        p.heal_partitions.setChecked(True)
        p.heal_openings.setChecked(True)
        self.assertFalse(p.heal_partitions.isChecked())
        p.ok.click()
        graph = manager.parametric_graph
        step = graph.features[-1]
        self.assertTrue(step.parameters[HEAL_THROUGH_OPENINGS])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, stock.volume)
        self.assertTrue(manager.redo_solid())
        reopened = self.owner.edit_feature_settings(manager.parametric_graph.features[-1])
        self.assertIsInstance(reopened, FaceEditDialog)
        self.addCleanup(self.close_and_dispose, reopened)
        self.assertTrue(reopened.heal_openings.isChecked())
        self.assertTrue(reopened.ok.isEnabled(), reopened.message.text())
        reopened.reject()

    def test_picker_pair_review_and_edit_keep_the_input_state(self):
        high, low = cap_planes()
        manager = self._install(round_tube(), high, low)
        stock = manager.current_part
        top = cap(stock, (0, 0, 1))
        p = self._open('replace_face', top)
        p.coordinated.setChecked(True)
        p.replacement.setCurrentIndex(p.replacement.findData({'kind': 'plane', 'feature_id': high.id}))
        self.assertTrue(p.ok.isEnabled(), p.message.text())
        p.add_set()
        bottom = cap(stock, (0, 0, -1))
        i = next(i for i, f in enumerate(stock.faces()) if f.is_same(bottom))
        with patch.object(manager, '_get_face_under_mouse', return_value=(i, None)):
            manager._on_click()
        p.replacement.setCurrentIndex(p.replacement.findData({'kind': 'plane', 'feature_id': low.id}))
        self.assertTrue(p.ok.isEnabled(), p.message.text())
        self.assertAlmostEqual(p.result_shape.volume, (36.-4.)*13.*math.pi, places=6)
        self.assertIs(manager.current_part, stock)
        p.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[COORDINATED_REPLACEMENT])
        self.assertEqual(len(manager.graph_undo), 1)
        opened = self.owner.edit_feature_settings(step)
        self.assertIsInstance(opened, FaceEditDialog)
        self.addCleanup(self.close_and_dispose, opened)
        self.assertTrue(opened.coordinated.isChecked())
        self.assertEqual(len(opened.face_sets), 2)
        self.assertAlmostEqual(opened.source.volume, stock.volume)
        opened.select_set(1)
        self.assertEqual(opened.replacement.currentData()['feature_id'], low.id)
        opened.reject()

    def test_missing_pinned_opening_requires_a_fresh_pick_when_reopened(self):
        manager = self._install(round_tube())
        bore = _prove_round_stock(manager.current_part)[2]
        panel = self._open('delete_face_heal', bore)
        panel.heal_openings.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        panel.ok.click()
        graph = manager.parametric_graph
        step = graph.features[-1]
        args = deepcopy(step.parameters)
        args['target_faces'][0]['body_id'] = 'Missing earlier body'
        reopened = self.owner.open_face_edit('delete_face_heal', editing=replace(step, parameters=args))
        self.assertIsInstance(reopened, FaceEditDialog)
        self.addCleanup(self.close_and_dispose, reopened)
        self.assertFalse(reopened.seeds)
        self.assertTrue(reopened.review_required)
        self.assertFalse(reopened.ok.isEnabled())
        bore = _prove_round_stock(reopened.source)[2]
        idx = next(i for i, face in enumerate(reopened.source.faces()) if face.is_same(bore))
        with patch.object(manager, '_get_face_under_mouse', return_value=(idx, None)):
            manager._on_click()
        self.assertTrue(reopened.ok.isEnabled(), reopened.message.text())
        self.assertEqual(reopened.parameters()['target_faces'], step.parameters['target_faces'])
        reopened.reject()
        self.assertIs(manager.parametric_graph, graph)


    def test_ctrl_pick_sees_original_input_and_previews_without_coincident_surfaces(self):
        manager = self._install(plate())
        stock = manager.current_part
        circle = native_face(stock, CYLINDER)
        panel = self._open('delete_face_heal', circle)
        panel.heal_openings.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        actor = panel.input_actor
        self.assertFalse(actor.GetVisibility())
        index = next(i for i, face in enumerate(stock.faces()) if face.is_same(circle))

        def pick(input_actor):
            self.assertIs(input_actor, actor)
            self.assertTrue(input_actor.GetVisibility())
            return index, None

        with (patch.object(manager, 'control_modifier_active', return_value=True),
              patch.object(manager, '_get_face_under_mouse', side_effect=pick)):
            panel.scene_click()
        self.assertFalse(panel.seeds)
        self.assertFalse(panel.ok.isEnabled())
        self.assertTrue(actor.GetVisibility())
        panel.reject()


    def test_move_faces_allows_circular_wall_in_opening_mode_and_can_undo(self):
        manager = self._install(plate())
        stock = manager.current_part
        circle = native_face(stock, CYLINDER)
        panel = self._open('move_planar_faces', circle)
        panel.move_openings.setChecked(True)
        panel.motion['translation'][0].setValue(2.)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIs(manager.current_part, stock)
        panel.accept()
        self.assertTrue(manager.parametric_graph.features[-1].parameters[MOVE_THROUGH_OPENINGS])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        wall = native_face(manager.current_part, CYLINDER)
        rim = next(edge for edge in wall.edges() if edge.geom_type == cad.GeomType.CIRCLE)
        self.assertAlmostEqual(rim.arc_center.X, 13.)

    def test_stale_in_place_graph_edit_cannot_apply(self):
        manager = self._install(round_tube())
        bore = _prove_round_stock(manager.current_part)[2]
        p = self._open('delete_face_heal', bore)
        p.heal_openings.setChecked(True)
        self.assertTrue(p.ok.isEnabled(), p.message.text())
        graph = manager.parametric_graph
        graph.edit(graph.features[0].id, name='Changed after preview')
        p.ok.click()
        self.assertNotEqual(p.result(), QtWidgets.QDialog.Accepted)
        self.assertFalse(manager.graph_undo)
        self.assertIn('model changed', p.message.text())
        p.reject()


if __name__ == '__main__':
    unittest.main()
