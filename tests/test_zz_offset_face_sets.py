"""Independent supports, round annuli, expressions, and one-command UI."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
import numpy as np
from PySide6 import QtWidgets
from shiboken6 import isValid

from UI.main.offset_face_sets_dialog import OffsetFaceSetsDialog
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.offset_face_chain import TangentFaceGraph
from UI.model.offset_face_sets import (
    OFFSET_FACE_SETS, load_offset_sets, offset_face_sets, pack_offset_sets, set_members,
)
from UI.model.prismatic_face_offset import offset_prismatic_caps
from UI.model.round_surface_support import support_of
from UI.model.snapshot import load_snapshot, save_snapshot

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget


def index_of(shape, normal):
    unit = cad.Vector(normal).normalized()
    candidates = [i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.PLANE
                  and face.normal_at().dot(unit) > 1. - 1.e-9]
    if len(candidates) != 1:
        raise AssertionError(f'Expected one face for {normal!r}, not {candidates!r}.')
    return candidates[0]


def face_point(shape, normal):
    return shape.faces()[index_of(shape, normal)].center()


def cylinder_walls(shape):
    walls = [(i, f) for i, f in enumerate(shape.faces()) if f.geom_type == cad.GeomType.CYLINDER]
    return sorted(walls, key=lambda row: row[1].radius)


def approx_vector(first, second, tol=1e-7):
    np.testing.assert_allclose(tuple(first), tuple(second), atol=tol, rtol=0.)


def punched_plate(blind=False):
    plate = cad.Solid.make_box(18., 9., 10.).moved(cad.Pos(-9., -4.5, -5.))
    circular = cad.Solid.make_cylinder(1.7, 7. if blind else 20., cad.Plane(origin=(3., 0., 0. if blind else -10.)))
    rectangular = cad.Solid.make_box(2.5, 2., 20.).moved(cad.Pos(-4., -.8, -10.))
    notch = cad.Solid.make_box(4., 3., 20.).moved(cad.Pos((6., 2.5, -10.)))
    return plate.cut(circular, rectangular, notch).solids()[0]


def graph_with_box():
    f = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
    return FeatureGraph([f], {'dx': 1.25, 'dz': 2.}), f


def add_sets(graph, source, rows):
    args = pack_offset_sets(graph.latest_solid, source.id, graph.body_names[source.id], rows)
    feature = Feature.create('Offset Face Sets', 'press_pull', args, source.id)
    return graph.inserting(len(graph.features), [feature]), feature


class IndependentFaceOffsetsGeometryTest(unittest.TestCase):
    def test_six_planar_supports_are_solved_together_not_sequentially(self):
        shape = cad.Box(10., 8., 6.)
        before = _brep(shape)
        axes = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
        distances = (2., .7, -1.2, 1.45, .35, -1.)
        jobs = [((index_of(shape, axis),), value) for axis, value in zip(axes, distances, strict=True)]
        result, touched = offset_face_sets(shape, jobs)
        reversed_result, _ = offset_face_sets(shape, jobs[::-1])
        self.assertEqual(touched, (0,))
        self.assertAlmostEqual(result.volume, 12.7 * 8.25 * 5.35, places=7)
        self.assertAlmostEqual(result.volume, reversed_result.volume, places=8)
        for axis, distance in zip(axes, distances, strict=True):
            direction = cad.Vector(axis)
            self.assertAlmostEqual((face_point(result, axis) - face_point(shape, axis)).dot(direction), distance,
                                   places=7)
            approx_vector(face_point(result, axis), face_point(reversed_result, axis))
        self.assertEqual(before, _brep(shape))

    def test_two_opposite_distances_with_zero_net_volume_are_still_a_real_edit(self):
        plate = cad.Box(10., 8., 6.)
        result, _ = offset_face_sets(plate, [((index_of(plate, (1, 0, 0)),), 2.),
                                             ((index_of(plate, (-1, 0, 0)),), -2.)])
        self.assertAlmostEqual(result.volume, plate.volume)
        approx_vector(result.center(), (2., 0., 0.))

    def test_several_bodies_and_untouched_brep_keep_their_order(self):
        part = cad.Part([cad.Box(10, 8, 6), cad.Box(4, 5, 6).moved(cad.Pos(22, 0, 0)),
                         cad.Box(6, 6, 8).moved(cad.Pos(44, 0, 0))])
        bodies = list(part.solids())
        targets = set_members(TangentFaceGraph(part),
                              [i for i, f in enumerate(part.faces()) if f.normal_at().Z > .9 and f.center().X > 10],
                              False)
        result, touched = offset_face_sets(part, [((targets[0],), +1.25), ((targets[1],), -.75)])
        self.assertEqual(touched, (1, 2))
        self.assertTrue(result.solids()[0].is_same(bodies[0]))
        self.assertEqual([round(s.center().X) for s in result.solids()], [0, 22, 44])
        self.assertAlmostEqual(result.solids()[1].volume, bodies[1].volume + 4 * 5 * 1.25)
        self.assertAlmostEqual(result.solids()[2].volume, bodies[2].volume - 6 * 6 * .75)

    def test_coaxial_cylinder_bore_and_both_caps_use_independent_offsets(self):
        base = cad.Plane(origin=(3., 1., -6.), z_dir=(0., 1., 0.), x_dir=(1., 0., 0.))
        body = cad.Solid.make_cylinder(6., 10., base).cut(cad.Solid.make_cylinder(2., 10., base)).solids()[0]
        prior = _brep(body)
        (bore, _), (wall, _) = cylinder_walls(body)
        top, bottom = (index_of(body, axis) for axis in ((0, 1, 0), (0, -1, 0)))
        result, _ = offset_face_sets(body, [((bore,), -.6), ((wall,), 1.1), ((top,), 2.), ((bottom,), -.4)])
        self.assertAlmostEqual(result.volume, math.pi * (7.1**2 - 2.6**2) * 11.6, places=6)
        self.assertAlmostEqual(face_point(result, (0, 1, 0)).Y, 13., places=7)
        self.assertAlmostEqual(face_point(result, (0, -1, 0)).Y, 1.4, places=7)
        self.assertEqual([len(f.inner_wires()) for f in result.faces() if f.geom_type == cad.GeomType.PLANE], [1, 1])
        for _, wall_face in cylinder_walls(result):
            axis = support_of(wall_face).axis
            self.assertAlmostEqual(abs(axis.Y), 1.)
            self.assertAlmostEqual((support_of(wall_face).center - base.origin).cross(axis).length, 0., places=7)
        self.assertEqual(prior, _brep(body))

    def test_conical_wall_offsets_are_signed_normal_not_radial(self):
        outer = cad.Solid.make_cone(6., 4., 10.)
        inner = cad.Solid.make_cone(3., 2., 10.)
        stock = outer.cut(inner).solids()[0]
        faces = [(i, f) for i, f in enumerate(stock.faces()) if f.geom_type == cad.GeomType.CONE]
        faces.sort(key=lambda t: t[1].area)
        result, _ = offset_face_sets(stock, [((faces[0][0],), -.3), ((faces[1][0],), +.7),
                                             ((index_of(stock, (0, 0, 1)),), 2.)])
        lo = 6 + .7 * math.hypot(1., .2)
        li = 3 + .3 * math.hypot(1., .1)
        hi, hii = lo - 2.4, li - 1.2
        expected = math.pi * 12 * (lo*lo + lo*hi + hi*hi - li*li - li*hii - hii*hii) / 3.
        self.assertAlmostEqual(result.volume, expected, places=6)
        self.assertAlmostEqual(face_point(result, (0, 0, 1)).Z, 12., places=7)

    def test_round_pair_rejects_wall_intersection_crossed_caps_and_bore_collapse(self):
        source = cad.Solid.make_cylinder(6, 10).cut(cad.Solid.make_cylinder(2, 10)).solids()[0]
        inner, outer = [i for i, _ in cylinder_walls(source)]
        top = index_of(source, (0, 0, 1))
        bottom = index_of(source, (0, 0, -1))
        original = _brep(source)
        for jobs, issue in (([((inner,), -3.), ((outer,), -2.)], 'intersect'),
                            ([((top,), -6.), ((bottom,), -5.)], 'collapse'),
                            ([((inner,), 3.), ((outer,), 1.)], 'close')):
            with self.subTest(issue=issue), self.assertRaisesRegex(ValueError, issue):
                offset_face_sets(source, jobs)
        self.assertEqual(original, _brep(source))

    def test_spherical_band_sides_and_cap_are_rebuilt_without_moving_center(self):
        source = cad.Solid.make_sphere(8, cad.Plane((3, -2, 1)), -25., 35., 360.)
        wall = next(i for i, f in enumerate(source.faces()) if f.geom_type == cad.GeomType.SPHERE)
        top = index_of(source, (0, 0, 1))
        result, _ = offset_face_sets(source, [((wall,), .75), ((top,), 1.25)])
        support = support_of(next(f for f in result.faces() if f.geom_type == cad.GeomType.SPHERE))
        approx_vector(support.center, (3, -2, 1))
        self.assertAlmostEqual(support.base_radius, 8.75, places=8)
        self.assertAlmostEqual(face_point(result, (0, 0, -1)).Z, face_point(source, (0, 0, -1)).Z)
        self.assertAlmostEqual(face_point(result, (0, 0, 1)).Z, face_point(source, (0, 0, 1)).Z + 1.25)
        with self.assertRaisesRegex(ValueError, 'pole'):
            offset_face_sets(source, [((wall,), .75), ((top,), 4.5)])

    def test_two_prismatic_caps_keep_nonconvex_outline_and_through_openings(self):
        plate = punched_plate()
        top, bottom = [(index_of(plate, (0, 0, z))) for z in (1, -1)]
        out, _ = offset_face_sets(plate, [((top,), 1.5), ((bottom,), -2.)])
        self.assertAlmostEqual(out.volume, plate.volume * .95, places=6)
        self.assertAlmostEqual(face_point(out, (0, 0, 1)).Z, 6.5)
        self.assertAlmostEqual(face_point(out, (0, 0, -1)).Z, -3.)
        self.assertFalse(out.is_inside((3., 0., 2.)))
        self.assertFalse(out.is_inside((-3., 0., 2.)))
        self.assertFalse(out.is_inside((8., 3.5, 2.)))
        self.assertTrue(out.is_inside((0., 3., 2.)))
        self.assertEqual([len(f.inner_wires()) for f in out.faces() if f.geom_type == cad.GeomType.PLANE
                          and abs(f.normal_at().Z) > .99], [2, 2])

    def test_prismatic_pair_does_not_extrapolate_or_fill_blind_holes(self):
        part = punched_plate(blind=True)
        a, b = [select((f for f in part.faces() if f.geom_type == cad.GeomType.PLANE),
                       key=lambda f: f.center().Z) for select in (max, min)]
        before = _brep(part)
        with self.assertRaisesRegex(ValueError, 'identical'):
            offset_prismatic_caps(part, [(a, 1.), (b, 2.)])
        self.assertEqual(before, _brep(part))

    def test_crossed_planes_and_overlapping_sets_have_no_partial_result(self):
        part = cad.Box(10., 8., 6.)
        a, b = [index_of(part, (0, 0, z)) for z in (1, -1)]
        before = _brep(part)
        with self.assertRaisesRegex(ValueError, 'already'):
            offset_face_sets(part, [((a,), 1.), ((a,), 2.)])
        with self.assertRaises(ValueError):
            offset_face_sets(part, [((a,), -6.), ((b,), -6.)])
        self.assertEqual(before, _brep(part))


class IndependentFaceOffsetsGraphTest(unittest.TestCase):
    def test_expression_and_pinned_member_records_survive_snapshot_and_history(self):
        graph, stock = graph_with_box()
        shape = graph.latest_solid
        right = index_of(shape, (1, 0, 0))
        top = index_of(shape, (0, 0, 1))
        built, op = add_sets(graph, stock, [([right], 'dx + 1 mm', False), ([top], 'dz', True)])
        names = graph.body_names[stock.id]
        self.assertEqual(built.body_names[op.id], names)
        self.assertEqual(built.reviewed_touched[op.id], names)
        self.assertAlmostEqual(built.latest_solid.volume, 12.25 * 8 * 8)
        for row in op.parameters[OFFSET_FACE_SETS]:
            for ref in (*row['seeds'], *row['members']):
                self.assertIs(ref['body_frame'], True)
                self.assertIs(ref['track_survivors'], False)
        with TemporaryDirectory() as folder:
            good = Path(folder) / 'Offsets.fcad'
            save_snapshot(good, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(good) as z:
                parts = {name: z.read(name) for name in z.namelist()}
            manifest = json.loads(parts['manifest.json'])
            self.assertEqual(manifest['version'], 252)
            opened = load_snapshot(good, include_feature_graph=True)[-1]
            opened.set_parameters({'dx': 2.5, 'dz': -2.})
            self.assertAlmostEqual(opened.latest_solid.volume, 13.5 * 8 * 4.)
            self.assertEqual(opened.body_names[op.id], names)
            forged = Path(folder) / 'Forged.fcad'
            manifest['version'] = 251
            with zipfile.ZipFile(forged, 'w') as z:
                for path, data in parts.items():
                    z.writestr(path, json.dumps(manifest) if path == 'manifest.json' else data)
            with self.assertRaisesRegex(ValueError, 'independent face offset'):
                load_snapshot(forged, include_feature_graph=True)

    def test_recipe_rejects_changed_chain_ambiguity_and_unpinned_reference(self):
        graph, stock = graph_with_box()
        shape = graph.latest_solid
        a, b = [index_of(shape, (0, 0, z)) for z in (1, -1)]
        names = graph.body_names[stock.id]
        packed = pack_offset_sets(shape, stock.id, names, [([a], 1., False), ([b], 2., True)])
        wrong = deepcopy(packed)
        wrong[OFFSET_FACE_SETS][0]['members'] = wrong[OFFSET_FACE_SETS][1]['members']
        with self.assertRaisesRegex(ValueError, 'chain changed'):
            load_offset_sets(wrong, shape, stock.id, names)
        wrong = deepcopy(packed)
        wrong[OFFSET_FACE_SETS][0]['seeds'][0]['track_survivors'] = True
        with self.assertRaisesRegex(ValueError, 'pinned body-local'):
            load_offset_sets(wrong, shape, stock.id, names)
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            pack_offset_sets(shape, stock.id, names, [([a], 1., True), ([a], -2., False)])

    def test_capture_is_atomic_when_a_parameter_would_collapse_the_model(self):
        graph, stock = graph_with_box()
        shape = graph.latest_solid
        a, b = [index_of(shape, (0, 0, z)) for z in (1, -1)]
        built, op = add_sets(graph, stock, [([a], 'dz', False), ([b], -1, False)])
        baseline = built.to_data()
        with self.assertRaises(ValueError):
            built.set_parameters({'dx': 1.25, 'dz': -10})
        self.assertEqual(built.to_data(), baseline)
        self.assertEqual(built.latest_solid_id, op.id)


class IndependentFaceOffsetsViewportTest(unittest.TestCase):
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


    def _open(self):
        owner, manager = self.owner, self.owner.action_manager
        a = index_of(manager.current_part, (1, 0, 0))
        manager.selected_face_ids = {a}
        manager.selected_face_id = a
        panel = owner.open_offset_face_sets()
        self.assertIsInstance(panel, OffsetFaceSetsDialog)
        self.addCleanup(self.close_and_dispose, panel)
        self.assertTrue(panel.property('anchorUnderCube'))
        self.assertIs(manager.operation_scene_click.__self__, panel)
        return panel

    def _two_sets(self, panel):
        manager = panel.manager
        cap = index_of(manager.current_part, (0, 0, 1))
        panel.distance.setValue(1.5)
        panel.add_set()
        self.assertTrue(panel.picking)
        with patch.object(manager, '_get_face_under_mouse', return_value=(cap, None)):
            manager._on_click()
        panel.distance.setValue(-.75)
        panel.review()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertEqual(len(panel.groups), 2)
        self.assertIsNotNone(panel.preview_actor)
        self.assertFalse(panel.preview_actor.GetPickable())

    def test_panel_cancel_preview_apply_edit_and_one_undo_for_two_sets(self):
        owner, manager = self.owner, self.owner.action_manager
        baseline = manager.parametric_graph
        original_opacity = manager.plotter.actors['main_part'].GetProperty().GetOpacity()
        panel = self._open()
        self._two_sets(panel)
        self.assertIs(manager.parametric_graph, baseline)
        panel.reject()
        self.assertFalse(manager.graph_undo)
        self.assertTrue(panel._closed)
        self.assertNotIn('offset_face_sets_preview', manager.plotter.actors)
        self.assertEqual(manager.plotter.actors['main_part'].GetProperty().GetOpacity(), original_opacity)
        panel = self._open()
        self._two_sets(panel)
        panel.ok.click()
        graph = manager.parametric_graph
        step = graph.features[-1]
        self.assertEqual(step.kind, 'press_pull')
        self.assertEqual(len(step.parameters[OFFSET_FACE_SETS]), 2)
        self.assertAlmostEqual(graph.latest_solid.volume, 11.5 * 8 * 5.25)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, baseline.latest_solid.volume)
        self.assertTrue(manager.redo_solid())
        opened = owner.edit_feature_settings(manager.parametric_graph.features[-1])
        self.assertIsInstance(opened, OffsetFaceSetsDialog)
        self.addCleanup(self.close_and_dispose, opened)
        self.assertEqual(opened.distance.value(), 1.5)
        opened.select_set(1)
        self.assertEqual(opened.distance.value(), -.75)
        opened.distance.setValue(.65)
        opened.accept()
        self.assertEqual(manager.parametric_graph.features[-1].id, step.id)
        self.assertAlmostEqual(manager.current_part.volume, 11.5 * 8 * 6.65)

    def test_duplicate_set_picks_and_stale_document_cannot_apply(self):
        panel = self._open()
        manager = panel.manager
        face, = panel.groups[0].seeds
        panel.add_set()
        with patch.object(manager, '_get_face_under_mouse', return_value=(face, None)):
            manager._on_click()
        self.assertFalse(panel.groups[1].seeds)
        self.assertIn('another offset set', panel.message.text())
        panel.remove_set()
        panel.review()
        self.assertTrue(panel.ok.isEnabled())
        old = manager.parametric_graph
        old.edit(old.features[0].id, name='Changed since opening')
        panel.accept()
        self.assertNotEqual(panel.result(), QtWidgets.QDialog.Accepted)
        self.assertFalse(manager.graph_undo)
        panel.reject()
