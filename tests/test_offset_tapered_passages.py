"""Planar cap offsets keep exact straight and tapered through-wall supports."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.offset_face_sets import pack_offset_sets
from UI.model.offset_tapered_passages import (
    TAPERED_PASSAGE_OFFSET, TAPERED_PASSAGE_OFFSET_ARCHIVE,
    TAPERED_PASSAGE_WALL_OFFSET, TAPERED_PASSAGE_WALL_OFFSET_ARCHIVE, offset_caps_with_tapered_passages,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _brep, _frozen
import test_zz_heal_blind_pockets as viewport_fixture


def stock(bottom=0., top=10., *, left=-10., right=10.):
    blank = cad.Solid.make_box(right - left, 18., top - bottom, cad.Plane(origin=(left, -9., bottom)))
    lower = cad.Solid.make_cylinder(1.6, 9., cad.Plane(origin=(0., 0., -4.)))
    taper = cad.Solid.make_cone(1.6, 3.2, 8., cad.Plane(origin=(0., 0., 5.)))
    straight = cad.Solid.make_cylinder(.75, 20., cad.Plane(origin=(6., 1., -4.)))
    return blank.cut(lower, taper, straight)


def end_caps(body):
    return tuple(sorted((f for f in body.faces() if f.geom_type == cad.GeomType.PLANE and abs(f.normal_at().Z) > .9),
                        key=lambda cap: cap.center().Z))


class OffsetTaperedPassageTest(unittest.TestCase):
    def assert_shape(self, actual, expected):
        self.assertTrue(actual.is_valid)
        self.assertEqual(len(actual.faces()), len(expected.faces()))
        common = cad.Compound(BRepAlgoAPI_Common(actual.wrapped, expected.wrapped).Shape())
        self.assertAlmostEqual(common.volume, expected.volume, delta=1.e-8 * expected.volume)
        self.assertAlmostEqual(actual.volume, expected.volume, delta=1.e-8 * expected.volume)

    def test_exact_caps_shift_both_ends_and_preserve_taper_and_adjacent_cylinder(self):
        before = stock()
        raw = _brep(before)
        low, high = end_caps(before)
        result = offset_caps_with_tapered_passages(before, ((low, .6), (high, 1.4)))
        self.assert_shape(result, stock(-.6, 11.4))
        for cap in end_caps(result):
            self.assertEqual(len(cap.inner_wires()), 2)
        cone, = [f for f in result.faces() if f.geom_type == cad.GeomType.CONE]
        radii = [edge.radius for edge in cone.edges() if edge.geom_type == cad.GeomType.CIRCLE]
        self.assertAlmostEqual(min(radii), 1.6)
        self.assertAlmostEqual(max(radii), 1.6 + .2 * (11.4 - 5.))
        self.assertEqual(_brep(before), raw)

    def test_moving_one_cap_does_not_infer_motion_for_the_opposite_or_allow_crossing_transition(self):
        before = stock()
        low, high = end_caps(before)
        result = offset_caps_with_tapered_passages(before, ((high, -.8),))
        self.assert_shape(result, stock(0., 9.2))
        with self.assertRaises(ValueError):
            offset_caps_with_tapered_passages(before, ((high, -6.5),))
        side = next(f for f in before.faces() if f.geom_type == cad.GeomType.PLANE and abs(f.normal_at().X) > .9)
        with self.assertRaises(ValueError):
            offset_caps_with_tapered_passages(before, ((side, .6), (low, .6)))

    def test_offsets_side_and_cap_in_one_review_and_keeps_native_bore_axes(self):
        before = stock()
        side, = [f for f in before.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .99]
        _, top = end_caps(before)
        raw = _brep(before)
        result = offset_caps_with_tapered_passages(before, ((side, -1.5), (top, 1.4)), walls=True)
        self.assert_shape(result, stock(0., 11.4, right=8.5))
        side_only = offset_caps_with_tapered_passages(before, ((side, -2.),), walls=True)
        self.assert_shape(side_only, stock(right=8.))
        with self.assertRaisesRegex(ValueError, 'touch a preserved passage'):
            offset_caps_with_tapered_passages(before, ((side, -3.25),), walls=True)
        with self.assertRaisesRegex(ValueError, 'escape the original side walls'):
            offset_caps_with_tapered_passages(before, ((side, -4.),), walls=True)
        self.assertEqual(_brep(before), raw)

    def test_explicit_wall_profile_replays_and_keeps_body_order(self):
        neighbor = cad.Solid.make_box(2., 2., 2., cad.Plane(origin=(40., 0., 0.)))
        root = _frozen(stock(), neighbor)
        graph = FeatureGraph([root], {'wall_shift': '-1 mm'})
        part = graph.latest_solid
        body = part.solids()[0]
        side, = [f for f in body.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .99]
        _, top = end_caps(body)
        args = pack_offset_sets(part, root.id, graph.body_names[root.id],
                                [([part.faces().index(side)], 'wall_shift', False), ([part.faces().index(top)], 1., False)],
                                tapered_walls=True)
        step = Feature.create('Move selected stock walls and cap', 'press_pull', args, root.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertTrue(built.latest_solid.solids()[-1].is_same(part.solids()[-1]))
        self.assert_shape(built.latest_solid.solids()[0], stock(0., 11., right=9.))
        with TemporaryDirectory() as loc:
            file = Path(loc, 'walls.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], TAPERED_PASSAGE_WALL_OFFSET_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.set_parameters({'wall_shift': '-2 mm'})
            self.assert_shape(loaded.latest_solid.solids()[0], stock(0., 11., right=8.))
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'tapered passage wall offset archive'):
                load_snapshot(file)

    def test_exact_archive_retains_reviewed_end_faces_and_expression(self):
        root = _frozen(stock())
        graph = FeatureGraph([root], {'reach': '1 mm'})
        part = graph.latest_solid
        low, high = end_caps(part)
        params = pack_offset_sets(part, root.id, graph.body_names[root.id],
                                  [([part.faces().index(high)], 'reach', False)], tapered_passages=True)
        step = Feature.create('Offset stock cap', 'press_pull', params, root.id)
        built = graph.inserting(len(graph.features), [step])
        self.assert_shape(built.latest_solid.solids()[0], stock(0., 11.))
        with TemporaryDirectory() as loc:
            file = Path(loc, 'tapered-caps.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], TAPERED_PASSAGE_OFFSET_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            loaded.set_parameters({'reach': '1.5 mm'})
            self.assert_shape(loaded.latest_solid.solids()[0], stock(0., 11.5))
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'tapered passage cap offset archive'):
                load_snapshot(file)


class OffsetTaperedPassageViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_offset_wall_preview_opts_in_without_moving_any_passage(self):
        root = _frozen(stock())
        graph = FeatureGraph([root])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        side, = [f for f in part.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .99]
        index = part.faces().index(side)
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        panel = owner.open_offset_face_sets()
        self.addCleanup(self.close_owned, panel)
        panel.tapered_passages.setChecked(True)
        panel.distance.setValue(-1.5)
        panel.review()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertAlmostEqual(panel.result_shape.bounding_box().max.X, 8.5)
        self.assertIs(manager.parametric_graph, graph)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[TAPERED_PASSAGE_WALL_OFFSET])
        editor = owner.open_offset_face_sets(editing=step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.tapered_passages.isChecked())
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_offset_sets_can_preview_and_edit_selected_cap_with_native_holes(self):
        root = _frozen(stock())
        graph = FeatureGraph([root])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        index = part.faces().index(end_caps(part)[1])
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        panel = owner.open_offset_face_sets()
        self.addCleanup(self.close_owned, panel)
        panel.advanced.setChecked(True)
        panel.tapered_passages.setChecked(True)
        self.assertFalse(panel.advanced.isChecked())
        panel.distance.setValue(1.)
        panel.review()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertAlmostEqual(end_caps(panel.result_shape)[1].center().Z, 11.)
        self.assertIs(manager.parametric_graph, graph)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[TAPERED_PASSAGE_OFFSET])
        editor = owner.open_offset_face_sets(editing=step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.tapered_passages.isChecked())
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
