"""Replacement planes extend native tapered passages without reorienting them."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.offset_tapered_passages import (
    TAPERED_PASSAGE_REPLACEMENT, TAPERED_PASSAGE_REPLACEMENT_ARCHIVE, TAPERED_PASSAGE_WALL_REPLACEMENT,
    TAPERED_PASSAGE_WALL_REPLACEMENT_ARCHIVE, replace_caps_with_tapered_passages,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_offset_tapered_passages import stock, end_caps
from test_round_face_modifications import _frozen
import test_zz_heal_blind_pockets as viewport_fixture


class ReplaceTaperedCapTest(unittest.TestCase):
    def assert_shape(self, actual, expected):
        common = cad.Compound(BRepAlgoAPI_Common(actual.wrapped, expected.wrapped).Shape())
        self.assertAlmostEqual(common.volume, expected.volume, delta=1.e-8 * expected.volume)
        self.assertAlmostEqual(actual.volume, expected.volume, delta=1.e-8 * expected.volume)

    def test_two_replacement_planes_preserve_passages_and_reject_incomplete_finite_tool(self):
        before = stock()
        low, high = end_caps(before)
        result = replace_caps_with_tapered_passages(before, (
            (low, cad.Plane(origin=(0., 0., -.6)), False),
            (high, cad.Plane(origin=(0., 0., 11.4)), False)))
        self.assert_shape(result, stock(-.6, 11.4))
        too_small = cad.Face.make_rect(4., 4., cad.Plane(origin=(0., 0., 11.)))
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_caps_with_tapered_passages(before, ((high, too_small, False),))
        extended = replace_caps_with_tapered_passages(before, ((high, too_small, True),))
        self.assert_shape(extended, stock(0., 11.))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            replace_caps_with_tapered_passages(before, ((high, cad.Plane(origin=(0., 0., 11.), z_dir=(.2, 0., 1.)), True),))

    def test_exterior_wall_and_end_cap_replacements_use_the_final_added_stock(self):
        before = stock()
        side, = [f for f in before.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .99]
        _, high = end_caps(before)
        wall_plane = cad.Plane(origin=(8.5, 0., 0.), z_dir=(1., 0., 0.))
        cap_plane = cad.Plane(origin=(0., 0., 11.4))
        result = replace_caps_with_tapered_passages(before, ((side, wall_plane, False), (high, cap_plane, False)), walls=True)
        self.assert_shape(result, stock(0., 11.4, right=8.5))
        tiny = cad.Face.make_rect(2., 2., wall_plane)
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_caps_with_tapered_passages(before, ((side, tiny, False),), walls=True)
        self.assert_shape(replace_caps_with_tapered_passages(before, ((side, tiny, True),), walls=True), stock(right=8.5))

    def test_rotated_side_preserves_exact_taper_and_clips_only_to_final_wall(self):
        before = stock()
        side, = [f for f in before.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .99]
        _, top = end_caps(before)
        tool = cad.Plane(origin=(9., 0., 0.), z_dir=(1., .2, 0.))
        target_cap = cad.Plane(origin=(0., 0., 11.4))
        ring = cad.Wire.make_polygon(((-10., -9., 0.), (10.8, -9., 0.),
                                      (7.2, 9., 0.), (-10., 9., 0.)), close=True)
        blank = cad.Solid.extrude(cad.Face(ring), (0., 0., 11.4))
        old_blank = cad.Solid.make_box(20., 18., 11.4, cad.Plane(origin=(-10., -9., 0.)))
        void = old_blank.cut(stock(0., 11.4))
        outer_witness = blank.cut(*void.solids())
        result = replace_caps_with_tapered_passages(before, ((side, tool, False), (top, target_cap, False)), walls=True)
        self.assert_shape(result, outer_witness)
        new, = [f for f in result.faces() if f.geom_type == cad.GeomType.PLANE
                and f.normal_at().dot(tool.z_dir) > 1. - 1.e-9]
        self.assertLess(abs((new.center() - tool.origin).dot(tool.z_dir)), 1.e-7)
        with self.assertRaisesRegex(ValueError, 'parallel to the extrusion'):
            replace_caps_with_tapered_passages(before,
                     ((side, cad.Plane(origin=(9., 0., 0.), z_dir=(1., .2, .1)), False),), walls=True)

    def test_wall_mode_has_its_own_archive_and_replays_final_datum_plane(self):
        root = _frozen(stock())
        datum = Feature.create('Stock wall plane', 'datum_plane', {'origin': ['reach', 0., 0.],
                               'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]})
        graph = FeatureGraph([root, datum], {'reach': '9 mm'})
        part = graph.latest_solid
        side, = [f for f in part.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .99]
        index = part.faces().index(side)
        ref = make_reference(root.id, part, 'face', index, graph.body_names[root.id], body_frame=True)
        args = {'replacement_sets': [{'target_faces': [{**ref, 'track_survivors': False}],
                    'replacement': {'kind': 'plane', 'feature_id': datum.id}, 'extend_replacement': False}],
                TAPERED_PASSAGE_WALL_REPLACEMENT: True}
        step = Feature.create('Replace exterior wall', 'replace_face', args, root.id)
        built = graph.inserting(len(graph.features), [step])
        self.assert_shape(built.latest_solid.solids()[0], stock(right=9.))
        with TemporaryDirectory() as loc:
            file = Path(loc, 'replace-wall.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], TAPERED_PASSAGE_WALL_REPLACEMENT_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            loaded.set_parameters({'reach': '8 mm'})
            self.assert_shape(loaded.latest_solid.solids()[0], stock(right=8.))
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'Replace Face wall archive'):
                load_snapshot(file)

    def test_one_pinned_replacement_replays_parametric_datum_and_archive(self):
        root = _frozen(stock())
        datum = Feature.create('Replacement elevation', 'datum_plane', {'origin': [0., 0., 'height']})
        graph = FeatureGraph([root, datum], {'height': '11 mm'})
        part = graph.latest_solid
        cap = part.faces().index(end_caps(part)[1])
        ref = make_reference(root.id, part, 'face', cap, graph.body_names[root.id], body_frame=True)
        args = {'replacement_sets': [{'target_faces': [{**ref, 'track_survivors': False}],
                    'replacement': {'kind': 'plane', 'feature_id': datum.id}, 'extend_replacement': False}],
                TAPERED_PASSAGE_REPLACEMENT: True}
        step = Feature.create('Replace tapered passage cap', 'replace_face', args, root.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'replace-shoulder.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], TAPERED_PASSAGE_REPLACEMENT_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            loaded.set_parameters({'height': '11.6 mm'})
            self.assert_shape(loaded.latest_solid.solids()[0], stock(0., 11.6))
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'tapered passage Replace Face archive'):
                load_snapshot(file)


class ReplaceTaperedCapViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_replace_wall_auto_selects_wall_recipe_and_keeps_original_until_apply(self):
        root = _frozen(stock())
        datum = Feature.create('New side limit', 'datum_plane',
                               {'origin': [8.5, 0., 0.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]})
        graph = FeatureGraph([root, datum])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        side, = [f for f in part.faces() if f.geom_type == cad.GeomType.PLANE and f.normal_at().X > .99]
        index = part.faces().index(side)
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        panel = owner.open_face_edit('replace_face')
        self.addCleanup(self.close_owned, panel)
        panel.tapered_cap_replace.setChecked(True)
        option = panel.replacement.findData({'kind': 'plane', 'feature_id': datum.id})
        self.assertGreaterEqual(option, 0)
        panel.replacement.setCurrentIndex(option)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertAlmostEqual(panel.result_shape.bounding_box().max.X, 8.5)
        self.assertIs(manager.parametric_graph, graph)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[TAPERED_PASSAGE_WALL_REPLACEMENT])
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.tapered_cap_replace.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_actual_replace_cap_prefers_new_plane_only_in_reviewed_mode(self):
        root = _frozen(stock())
        datum = Feature.create('New stock limit', 'datum_plane', {'origin': [0., 0., 11.]})
        graph = FeatureGraph([root, datum])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        index = part.faces().index(end_caps(part)[1])
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        panel = owner.open_face_edit('replace_face')
        self.addCleanup(self.close_owned, panel)
        self.assertTrue(panel.property('anchorUnderCube'))
        panel.tapered_cap_replace.setChecked(True)
        option = panel.replacement.findData({'kind': 'plane', 'feature_id': datum.id})
        self.assertGreaterEqual(option, 0)
        panel.replacement.setCurrentIndex(option)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertAlmostEqual(end_caps(panel.result_shape)[1].center().Z, 11.)
        self.assertIs(manager.parametric_graph, graph)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[TAPERED_PASSAGE_REPLACEMENT])
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.tapered_cap_replace.isChecked())
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
