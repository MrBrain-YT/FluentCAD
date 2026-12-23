"""One real tapered arc participates in both G1 and G2 without recipe fallback."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.rotational_profile_fillet import ASYMMETRIC_MODE, CONE, CONE_ARC, CURVATURE_MODE
from UI.model.snapshot import load_snapshot, save_snapshot
from test_rotational_profile_fillet import annular_wedge, expected_loss, upper_rim
import test_fusion_fillet_flow as prior_fixture


def stock_feature(angle):
    return Feature.create('Tapered annular sector', 'frozen_body', {
        'brep': encode_body(cad.Part([annular_wedge(angle)])),
    })


class RotationalProfileViewportTest(unittest.TestCase):
    setUpClass = classmethod(prior_fixture.FusionModifyFlowTest.setUpClass.__func__)
    setUp = prior_fixture.FusionModifyFlowTest.setUp
    close_dialog = prior_fixture.FusionModifyFlowTest.close_dialog
    press_f = prior_fixture.FusionModifyFlowTest.press_f

    def choose(self, curvature):
        owner, manager = self.owner, self.owner.action_manager
        graph = FeatureGraph([stock_feature(228.)])
        manager.install_parametric_graph(graph, reset_history=True)
        initial = manager.current_part
        rim, _, first_wall = upper_rim(initial, 4.)
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        if curvature:
            dialog.fillet_continuity.setCurrentIndex(dialog.fillet_continuity.findData('g2'))
        else:
            dialog.radius_type.setCurrentIndex(dialog.radius_type.findData('asymmetric'))
        manager._get_face_under_mouse = Mock(return_value=(first_wall, None))
        manager._edge_on_face = Mock(return_value=rim)
        self.assertEqual(dialog._asymmetric_fillet_hit(), (rim, first_wall))
        manager._on_click()
        dialog.controls['value'].setValue(1.05)
        if curvature:
            dialog.fillet_weight.setValue(.65)
        else:
            dialog.controls['end_radius'].setValue(.75)
        dialog.flush_preview()
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        loss = (expected_loss(4.,1.05,1.05,1,-.1,228.,.65) if curvature
                else expected_loss(4.,.75,1.05,1,-.1,228.))
        self.assertAlmostEqual(initial.volume-dialog.result_shape.volume, loss, delta=1.e-7)
        self.assertFalse(manager.graph_undo)
        dialog.accept()
        return manager, initial, manager.parametric_graph.features[-1], loss

    def test_asymmetric_preview_keeps_first_side_and_body_local_refs(self):
        manager, initial, feature, loss = self.choose(False)
        params = feature.parameters['asymmetric_fillet']
        self.assertEqual(params[ASYMMETRIC_MODE], CONE_ARC)
        self.assertIs(params['edge']['body_frame'], True)
        self.assertEqual(params['edge']['body_id'], params['side']['body_id'])
        self.assertAlmostEqual(initial.volume-manager.current_part.volume, loss, delta=1.e-7)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(initial.volume, manager.current_part.volume, delta=1.e-7)

    def test_g2_edit_snapshot_v527_and_undo(self):
        manager, initial, feature, original_loss = self.choose(True)
        spec = feature.parameters['curvature_fillet']
        self.assertEqual(spec[CURVATURE_MODE], CONE_ARC)
        with self.assertRaisesRegex(ValueError, 'reviewed cylindrical or conical'):
            manager.parametric_graph.replacing(replace(feature, parameters={
                'curvature_fillet': {**spec, CURVATURE_MODE: CONE},
            }))
        with self.assertRaisesRegex(ValueError, 'Invalid native round-rim'):
            manager.parametric_graph.replacing(replace(feature, parameters={
                'curvature_fillet': {**spec, CURVATURE_MODE: 1},
            }))
        self.owner.edit_feature_settings(feature)
        edit = self.owner.active_operation_dialog
        edit.fields['curvature_fillet', 'tangency_weight'][0].setText('1.55')
        edit.accept()
        self.assertIsNone(self.owner.active_operation_dialog)
        graph = manager.parametric_graph
        wanted = expected_loss(4.,1.05,1.05,1,-.1,228.,1.55)
        self.assertAlmostEqual(initial.volume-graph.latest_solid.volume, wanted, delta=1.e-7)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'conical-sector-round.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(feature.id), graph.feature_step(feature.id))
            self.assertAlmostEqual(initial.volume-loaded.latest_solid.volume, wanted, delta=1.e-7)
            with ZipFile(path) as source:
                files = {name: source.read(name) for name in source.namelist()}
            meta = json.loads(files['manifest.json'])
            self.assertEqual(meta['version'], 527)
            meta['version'] -= 1
            files['manifest.json'] = json.dumps(meta)
            with ZipFile(path, 'w') as destination:
                for name, data in files.items():
                    destination.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'round-rim Fillet archive version'):
                load_snapshot(path)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(initial.volume-manager.current_part.volume, original_loss, delta=1.e-7)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(initial.volume, manager.current_part.volume, delta=1.e-7)
