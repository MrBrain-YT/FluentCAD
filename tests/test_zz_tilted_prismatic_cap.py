"""Inclined cap replacement preserves native pierced extrusion walls."""

import math
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tilted_prismatic_cap import (
    TILTED_CAP_REPLACEMENT, TILTED_CAP_REPLACEMENT_VERSION, replace_tilted_prismatic_cap,
)


def stock_with_hole():
    plate = cad.Solid.make_box(20., 16., 8., cad.Plane(origin=(-10., -8., 0.)))
    cutter = cad.Solid.make_cylinder(2., 12., cad.Plane(origin=(3., 1., -2.)))
    return plate.cut(cutter)


def upper_cap(stock):
    return max((f for f in stock.faces() if f.geom_type == cad.GeomType.PLANE), key=lambda f:f.center().Z)


class TiltedPrismaticReplacementTest(unittest.TestCase):
    def test_tilt_extends_one_side_and_shortens_the_other_without_filling_hole(self):
        stock = stock_with_hole()
        before = _brep(stock)
        target = cad.Plane(origin=(0., 0., 8.), z_dir=(-.2, 0., 1.))
        result = replace_tilted_prismatic_cap(stock, upper_cap(stock), target)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.faces()), len(stock.faces()))
        self.assertAlmostEqual(result.bounding_box().max.Z, 10., places=6)
        self.assertAlmostEqual(result.volume, 20.*16.*8. - math.pi*4.*8.6, places=6)
        cylinder, = [f for f in result.faces() if f.geom_type == cad.GeomType.CYLINDER]
        self.assertAlmostEqual(cylinder.radius, 2.)
        cap, = [f for f in result.faces() if f.geom_type == cad.GeomType.PLANE
                and f.normal_at().dot(target.z_dir) > 1.-1.e-9]
        self.assertEqual(len(cap.inner_wires()), 1)
        self.assertAlmostEqual(abs((cap.center()-target.origin).dot(target.z_dir)), 0.)
        self.assertEqual(_brep(stock), before)

    def test_tilted_target_needs_complete_finite_coverage_unless_extended(self):
        body = stock_with_hole()
        plane = cad.Plane(origin=(0., 0., 8.), z_dir=(-.2, 0., 1.))
        small = cad.Face.make_rect(6., 6., plane)
        with self.assertRaisesRegex(ValueError, 'does not cover'):
            replace_tilted_prismatic_cap(body, upper_cap(body), small)
        full = cad.Face.make_rect(30., 30., plane)
        actual = replace_tilted_prismatic_cap(body, upper_cap(body), full)
        extended = replace_tilted_prismatic_cap(body, upper_cap(body), small, extend=True)
        self.assertAlmostEqual(actual.volume, extended.volume, places=7)

    def test_rejects_crossing_untouched_cap_and_unproved_blind_stock(self):
        body = stock_with_hole()
        before = _brep(body)
        with self.assertRaisesRegex(ValueError, 'crosses the fixed cap'):
            replace_tilted_prismatic_cap(body, upper_cap(body), cad.Plane(origin=(0., 0., 1.), z_dir=(-.2, 0., 1.)))
        blind = body.cut(cad.Solid.make_cylinder(1., 5., cad.Plane(origin=(-3., -2., 4.))))
        with self.assertRaises(ValueError):
            replace_tilted_prismatic_cap(blind, upper_cap(blind), cad.Plane(origin=(0., 0., 8.), z_dir=(-.2, 0., 1.)))
        self.assertEqual(_brep(body), before)

    def test_graph_preserves_cap_recipe_through_datum_edit_and_archive(self):
        scene = _frozen(stock_with_hole(), cad.Solid.make_box(2., 2., 2., cad.Plane(origin=(30., 0., 0.))))
        datum = Feature.create('Angle plane', 'datum_plane', {
            'origin': [0., 0., 'height'], 'normal': [-.2, 0., 1.], 'x_dir': [0., 1., 0.]})
        graph = FeatureGraph([scene, datum], {'height': 8.})
        stock = graph.latest_solid
        names = graph.body_names[scene.id]
        cap = upper_cap(stock.solids()[0])
        idx = next(i for i, face in enumerate(stock.faces()) if face.is_same(cap))
        ref = make_reference(scene.id, stock, 'face', idx, names, body_frame=True)
        ref['track_survivors'] = False
        step = Feature.create('Tilted cap', 'replace_face', {'target_faces': [ref], TILTED_CAP_REPLACEMENT: True,
            'replacement': {'kind': 'plane', 'feature_id': datum.id}, 'extend_replacement': True}, scene.id)
        self.assertEqual(feature_dependencies(step), {scene.id, datum.id})
        result = graph.inserting(len(graph.features), [step])
        self.assertEqual(result.body_names[step.id], names)
        self.assertTrue(result.latest_solid.solids()[1].is_same(stock.solids()[1]))
        result.set_parameters({'height': 9.})
        self.assertAlmostEqual(result.latest_solid.solids()[0].volume, 20.*16.*9. - math.pi*4.*9.6, places=6)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Tilted end.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            with zipfile.ZipFile(path) as archive:
                original = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(original['manifest.json'])
            self.assertEqual(manifest['version'], TILTED_CAP_REPLACEMENT_VERSION)
            rebuilt = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertAlmostEqual(rebuilt.latest_solid.volume, result.latest_solid.volume, places=6)
            self.assertIn(step.id, rebuilt.with_suppression([datum.id], True).blocked)
            manifest['version'] -= 1
            original['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in original.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'tilted cap replacement'):
                load_snapshot(path, include_feature_graph=True)


class TiltedPrismaticViewportTest(unittest.TestCase):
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

    def test_select_datum_preview_exact_tilt_reopen_and_undo(self):
        scene = _frozen(stock_with_hole())
        datum = Feature.create('Inclined datum', 'datum_plane', {
            'origin': [0., 0., 8.], 'normal': [-.2, 0., 1.], 'x_dir': [0., 1., 0.]})
        graph = FeatureGraph([scene, datum])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        body = manager.current_part
        cap = upper_cap(body)
        index = next(i for i, face in enumerate(body.faces()) if face.is_same(cap))
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        panel = owner.open_face_edit('replace_face')
        self.addCleanup(self.close_owned, panel)
        selection = {'kind': 'plane', 'feature_id': datum.id}
        panel.replacement.setCurrentIndex(panel.replacement.findData(selection))
        panel.prismatic.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertTrue(panel.parameters()[TILTED_CAP_REPLACEMENT])
        self.assertIs(manager.current_part, body)
        panel.ok.click()
        applied = manager.parametric_graph.features[-1]
        self.assertTrue(applied.parameters[TILTED_CAP_REPLACEMENT])
        editor = owner.edit_feature_settings(applied)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.prismatic.isChecked())
        self.assertEqual(editor.replacement.currentData(), selection)
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
