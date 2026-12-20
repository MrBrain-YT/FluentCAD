"""Reviewed mixed splitting tools and stable selectively retained body cells."""
from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep
from test_sketch_scene_constraints import dispose_viewport_test_widget

from UI.main.split_body_mixed_dialog import MixedSplitBodyDialog
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_mixed import (
    MIXED_BODY_SPLIT, pack_mixed_split, pinned_split_face, prepare_mixed_partition, rebuild_mixed_split,
)
from UI.model.surface_body import SurfaceBody


def world(normal, offset=0., origin=(0, 0, 0)):
    return {'tool': {'kind': 'plane', 'origin': list(origin), 'normal': list(normal)}, 'extend': True, 'offset': offset}


def sheet(name, extend=True, offset=0.):
    return {'tool': {'kind': 'surface', 'feature_id': name}, 'extend': extend, 'offset': offset}


def round_face(solid, kind):
    return next(f for f in solid.faces() if f.geom_type == kind)


def partition(stock, rows, results=None, target=0):
    return prepare_mixed_partition(stock, 'stock', tuple(f'body:{i}' for i, _ in enumerate(stock.solids())),
                                   target, rows, results or {}, lambda x, _: float(x))


def graph_source():
    stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [20., 20., 20.]})
    cutter = Feature.create('Cylinder tool', 'primitive', {'type': 'cylinder', 'dimensions': [4., 2.]}, stock.id)
    datum = Feature.create('Movable height', 'datum_plane', {'origin': [0, 0, 'height']})
    graph = FeatureGraph([stock, cutter, datum], {'height': 0.})
    return graph, cutter, datum


def graph_partition(graph, cutter, datum):
    shape = graph.latest_solid
    idx = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
    names = graph.body_names[cutter.id]
    rows = [{'tool': {'kind': 'plane', 'feature_id': datum.id}, 'extend': True, 'offset': 0.},
            {'tool': pinned_split_face(shape, cutter.id, names, idx), 'extend': True, 'offset': 0.}]
    result = prepare_mixed_partition(shape, cutter.id, names, 0, rows, graph.results, lambda x, _: float(x))
    return result, rows


class MixedSplitAnalyticGeometryTest(unittest.TestCase):
    def test_plane_and_short_cylinder_extension_have_four_exact_pieces(self):
        stock = cad.Box(20., 20., 20.)
        before = _brep(stock)
        side = round_face(cad.Solid.make_cylinder(4., 2., cad.Plane((0, 0, -1))), cad.GeomType.CYLINDER)
        results = {'cyl': SurfaceBody(side, 'fixture')}
        rows = [world((0, 0, 1)), sheet('cyl')]
        result = partition(stock, rows, results)
        self.assertEqual(result.signatures, ('nn', 'np', 'pn', 'pp'))
        amounts = dict((key, body.volume) for key, body in result.cells)
        self.assertAlmostEqual(amounts['nn'], math.pi * 160)
        self.assertAlmostEqual(amounts['pn'], math.pi * 160)
        self.assertAlmostEqual(amounts['np'] + amounts['nn'], 4000.)
        clipped, kept = result.commit(['pp', 'nn'])
        self.assertEqual(kept, ('nn', 'pp'))
        self.assertAlmostEqual(clipped.volume, 4000.)
        self.assertEqual(len(clipped.solids()), 2)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            result.commit(['nn', 'nn'])
        self.assertEqual(_brep(stock), before)
        with self.assertRaisesRegex(ValueError, 'crosses|boundary'):
            partition(stock, [rows[0], sheet('cyl', extend=False)], results)

    def test_extended_sphere_and_plane_inside_outside_volume(self):
        stock = cad.Box(20., 20., 20.)
        patch = round_face(cad.Solid.make_sphere(4., angle1=0., angle2=60., angle3=170.), cad.GeomType.SPHERE)
        values = {'sphere': SurfaceBody(patch, 'fixture')}
        mixed = partition(stock, [world((0, 0, 1)), sheet('sphere')], values)
        amounts = dict((key, body.volume) for key, body in mixed.cells)
        self.assertEqual(mixed.signatures, ('nn', 'np', 'pn', 'pp'))
        self.assertAlmostEqual(amounts['nn'], 2 * math.pi * 4**3 / 3)
        self.assertAlmostEqual(amounts['pn'], 2 * math.pi * 4**3 / 3)
        self.assertAlmostEqual(sum(amounts.values()), stock.volume)

    def test_cylinder_and_sphere_can_share_operation_without_plane_tools(self):
        stock = cad.Box(20., 20., 20.)
        cyl = round_face(cad.Solid.make_cylinder(3., 2.), cad.GeomType.CYLINDER)
        ball = round_face(cad.Solid.make_sphere(4., cad.Plane((4.2, 0., 0.))), cad.GeomType.SPHERE)
        result = partition(stock, [sheet('cylinder'), sheet('sphere')],
                           {'cylinder': SurfaceBody(cyl, 'fixture'), 'sphere': SurfaceBody(ball, 'fixture')})
        self.assertEqual(result.signatures, ('nn', 'np', 'pn', 'pp'))
        p = dict(result.cells)
        # Intersection curves are native, but OCC volume quadrature on the
        # two interacting curved faces has a small integration tolerance.
        self.assertTrue(math.isclose(p['nn'].volume + p['pn'].volume, 4 * math.pi * 4**3 / 3, rel_tol=2.e-7))
        self.assertTrue(math.isclose(p['nn'].volume + p['np'].volume, math.tau * 90, rel_tol=2.e-7))

    def test_conical_extension_uses_one_nappe_and_preserves_coaxial_support(self):
        stock = cad.Box(20., 20., 20.)
        face = round_face(cad.Solid.make_cone(6, 4, 5), cad.GeomType.CONE)
        result = partition(stock, [world((0, 0, 1)), sheet('cone')],
                           {'cone': SurfaceBody(face, 'fixture')})
        inside = dict(result.cells)
        self.assertAlmostEqual(inside['pn'].volume, math.pi * 10 * (6*6 + 6*2 + 2*2) / 3, places=6)
        self.assertEqual([tool.mark()['kind'] for tool in result.tools], ['plane', 'cone'])
        self.assertGreater(abs(result.tools[1].mark()['direction'][2]), .99)

    def test_trimmed_plane_and_round_wall_cover_model_only_when_wide_enough(self):
        stock = cad.Box(20., 20., 20.)
        cyl = round_face(cad.Solid.make_cylinder(3., 28., cad.Plane((0, 0, -14))), cad.GeomType.CYLINDER)
        small = cad.Face.make_rect(2, 2)
        enough = cad.Face.make_rect(28, 28)
        rows = [sheet('plane', extend=False, offset=1.5), sheet('cyl', extend=False)]
        tools = {'plane': SurfaceBody(small, 'fixture'), 'cyl': SurfaceBody(cyl, 'fixture')}
        with self.assertRaisesRegex(ValueError, 'either side|must produce|boundary'):
            partition(stock, rows, tools)
        tools['plane'] = SurfaceBody(enough, 'fixture')
        full = partition(stock, rows, tools)
        self.assertAlmostEqual(sum(b.volume for k, b in full.cells if k.startswith('p')), 400 * 8.5, places=6)
        self.assertAlmostEqual(sum(b.volume for k, b in full.cells if k.endswith('n')), 180 * math.pi, places=6)

    def test_duplicate_dead_or_curved_offset_tool_fails_without_mutating_stock(self):
        body = cad.Box(20., 20., 20.)
        old = _brep(body)
        cyl = round_face(cad.Solid.make_cylinder(3., 2.), cad.GeomType.CYLINDER)
        tools = {'cyl': SurfaceBody(cyl, 'fixture')}
        with self.assertRaisesRegex(ValueError, 'more than once'):
            partition(body, [world((0, 0, 1), 2), world((0, 0, -1), -2)])
        with self.assertRaisesRegex(ValueError, 'interior boundary'):
            partition(body, [world((0, 0, 1), 100), sheet('cyl')], tools)
        with self.assertRaisesRegex(ValueError, 'Only planar'):
            partition(body, [world((0, 0, 1)), sheet('cyl', offset=1)], tools)
        self.assertEqual(_brep(body), old)

    def test_disconnected_duplicate_side_keys_are_not_guessed(self):
        # Small radial corners become isolated outer lobes.
        stock = cad.Box(8., 8., 8.)
        sphere = round_face(cad.Solid.make_sphere(6.), cad.GeomType.SPHERE)
        values = {'sphere': SurfaceBody(sphere, 'fixture')}
        with self.assertRaisesRegex(ValueError, 'Disconnected pieces|interior boundary'):
            partition(stock, [world((0, 0, 1)), sheet('sphere')], values)


class MixedSplitGraphTest(unittest.TestCase):
    def test_selected_pieces_have_stable_keys_and_other_tool_body_survives(self):
        graph, source, plane = graph_source()
        mixed, tools = graph_partition(graph, source, plane)
        original_sibling = graph.latest_solid.solids()[1]
        args = pack_mixed_split(mixed, tools, graph.body_names[source.id], ['nn', 'pp'])
        feature = Feature.create('Reviewed partition', 'split_body', args, source.id)
        built = graph.inserting(len(graph.features), [feature])
        self.assertEqual(feature_dependencies(feature), {source.id, plane.id})
        self.assertEqual(len(built.latest_solid.solids()), 3)
        self.assertTrue(built.latest_solid.solids()[-1].is_same(original_sibling))
        keys = built.body_names[feature.id]
        self.assertEqual(keys[:2], (f'body:{feature.id}:cell:nn', f'body:{feature.id}:cell:pp'))
        self.assertEqual(keys[-1], graph.body_names[source.id][-1])
        built.set_parameters({'height': 2.})
        self.assertEqual(built.body_names[feature.id], keys)
        self.assertAlmostEqual(built.latest_solid.solids()[0].volume, math.pi * 16. * 12., places=6)

    def test_archive_253_and_invalid_side_recipe_are_rejected(self):
        graph, source, plane = graph_source()
        mixed, tools = graph_partition(graph, source, plane)
        names = graph.body_names[source.id]
        args = pack_mixed_split(mixed, tools, names, ['nn', 'pp'])
        bad = deepcopy(args)
        bad[MIXED_BODY_SPLIT]['keep'] = ['nn', 'nn']
        with self.assertRaisesRegex(ValueError, 'side keys'):
            rebuild_mixed_split(graph.latest_solid, source.id, names, bad, graph.results, lambda x, _: x)
        bad = deepcopy(args)
        bad[MIXED_BODY_SPLIT]['marks'][0]['direction'] = [0, 0, -1]
        with self.assertRaisesRegex(ValueError, 'reversed'):
            rebuild_mixed_split(graph.latest_solid, source.id, names, bad, graph.results, lambda x, _: x)
        step = Feature.create('Pieces', 'split_body', args, source.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            good = Path(folder) / 'Split.fcad'
            save_snapshot(good, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(good) as z:
                parts = {name: z.read(name) for name in z.namelist()}
            manifest = json.loads(parts['manifest.json'])
            self.assertEqual(manifest['version'], 253)
            loaded = load_snapshot(good, include_feature_graph=True)[-1]
            self.assertEqual(loaded.body_names[step.id], built.body_names[step.id])
            altered = Path(folder) / 'Altered.fcad'
            manifest['version'] = 252
            with zipfile.ZipFile(altered, 'w') as z:
                for name, value in parts.items():
                    z.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'mixed Split Body'):
                load_snapshot(altered, include_feature_graph=True)

    def test_moving_a_reviewed_tool_outside_fails_atomically(self):
        graph, source, plane = graph_source()
        result, rows = graph_partition(graph, source, plane)
        step = Feature.create('Pieces', 'split_body',
                              pack_mixed_split(result, rows, graph.body_names[source.id], ['nn', 'pp']), source.id)
        built = graph.inserting(len(graph.features), [step])
        before = built.to_data()
        with self.assertRaises(ValueError):
            built.set_parameters({'height': 100})
        self.assertEqual(built.to_data(), before)
        suppressed = built.with_suppression([plane.id], True)
        self.assertIn(step.id, suppressed.blocked)


class MixedSplitViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def _open(self, graph):
        manager = self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = self.owner.open_split_body_mixed()
        self.assertIsInstance(dialog, MixedSplitBodyDialog)
        self.addCleanup(self.close_owned, dialog)
        dialog.target.setCurrentIndex(dialog.target.findData(0))
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertEqual(manager.operation_scene_click.__self__, dialog)
        return dialog

    def _pick(self, dialog):
        dialog.catalog.setCurrentIndex(dialog.catalog.findText('XY'))
        self.assertTrue(dialog.save_tool(False))
        dialog.catalog.setCurrentIndex(dialog.catalog.findData('pick-face'))
        idx, = [i for i, face in enumerate(dialog.source.faces()) if face.geom_type == cad.GeomType.CYLINDER]
        with patch.object(dialog.manager, '_get_face_under_mouse', return_value=(idx, None)):
            dialog.manager._on_click()
        self.assertTrue(dialog.save_tool(False))
        self.assertTrue(dialog.ok.isEnabled(), dialog.note.text())
        self.assertEqual(dialog.piece_list.count(), 4)
        self.assertTrue(all(not actor.GetPickable() for actor in dialog.preview_actors))

    def test_review_cancel_choose_pieces_apply_one_undo_and_edit_timeline(self):
        graph, _, _ = graph_source()
        dialog = self._open(graph)
        self._pick(dialog)
        dialog.reject()
        self.assertIs(self.owner.action_manager.parametric_graph, graph)
        self.assertFalse(self.owner.action_manager.graph_undo)
        dialog = self._open(graph)
        self._pick(dialog)
        for i in (1, 2):
            dialog.piece_list.item(i).setCheckState(QtCore.Qt.Unchecked)
        self.assertEqual(dialog.selection(), ('nn', 'pp'))
        dialog.ok.click()
        manager = self.owner.action_manager
        created = manager.parametric_graph.features[-1]
        self.assertEqual(created.parameters[MIXED_BODY_SPLIT]['keep'], ['nn', 'pp'])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(len(manager.current_part.solids()), 3)
        reopened = self.owner.edit_feature_settings(created)
        self.assertIsInstance(reopened, MixedSplitBodyDialog)
        self.addCleanup(self.close_owned, reopened)
        self.assertEqual(reopened.selection(), ('nn', 'pp'))
        reopened.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
