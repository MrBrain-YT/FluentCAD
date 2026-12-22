"""One reviewed full-edge teardrop hem, native sheet and exact development."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
import zipfile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sheet_edge_flange_dialog import EdgeFlangeDialog
from UI.model.sheet_edge_flange import (
    TEARDROP_HEM, TEARDROP_HEM_ARCHIVE, open_hem_dimensions, teardrop_hem_parameters,
)
from UI.model.sheet_flat_pattern import flat_pattern_input
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat
from test_sheet_unfold import append


class TeardropGeometryTest(unittest.TestCase):
    def test_native_radii_volume_and_lineage_for_both_sides_and_directions(self):
        for side, direction, width in [('x-min', 'positive', 20.), ('y-max', 'negative', 40.)]:
            with self.subTest(side=side, direction=direction):
                graph, base = flat('reverse', rotated=True, stock_location=(-70., 5., 8.))
                original, blank = graph.latest_solid.solids()
                result, step = append(graph, 'sheet_edge_flange',
                                      teardrop_hem_parameters(side, direction, 4., 2., 225.))
                unchanged, hem = result.latest_solid.solids()
                self.assertTrue(original.is_same(unchanged))
                self.assertTrue(hem.is_valid)
                self.assertEqual(result.body_names[step.id], graph.body_names[base.id])
                self.assertEqual(sorted(round(face.radius, 8) for face in hem.faces()
                                        if face.geom_type == cad.GeomType.CYLINDER), [2., 4.])
                allowance = math.radians(225.) * 3.
                self.assertAlmostEqual(hem.volume, blank.volume + 2. * width * (2. + allowance), places=5)
                spec = flat_pattern_input(result, step.id)
                self.assertEqual((spec.angle, spec.radius, spec.straight), (225., 2., 2.))
                self.assertAlmostEqual(spec.develop(.5).area * 2., hem.volume, places=5)
                self.assertEqual(spec.develop(.5).bend_directions, (direction,))
                for stationary in ('base', 'flange'):
                    opened, _ = append(result, UNFOLD_KIND, {'k': .5, 'stationary': stationary})
                    self.assertAlmostEqual(opened.latest_solid.solids()[-1].volume, hem.volume, places=5)
                    refolded, _ = append(opened, REFOLD_KIND, {})
                    self.assertTrue(refolded.latest_solid.solids()[-1].is_same(hem))

    def test_long_return_or_small_gap_cannot_reenter_stock(self):
        graph, _ = flat()
        invalid = (
            (teardrop_hem_parameters('x-max', 'positive', 4., 12., 225.), 'clear gap'),
            (teardrop_hem_parameters('y-max', 'positive', 50., 2., 240.), 'opposite edge'),
            (teardrop_hem_parameters('x-max', 'positive', 4., 2., 180.), '185° to 265°'),
            (teardrop_hem_parameters('x-max', 'positive', 4., 2., 270.), '185° to 265°'),
        )
        for params, message in invalid:
            with self.subTest(params=params), self.assertRaisesRegex(ValueError, message):
                append(graph, 'sheet_edge_flange', params)
        valid = teardrop_hem_parameters('x-max', 'positive', 4., 2., 225.)
        for invalid in ({**valid, TEARDROP_HEM: False}, {**valid, 'rolled_hem': True},
                        {**valid, 'radius': 2.}):
            with self.assertRaisesRegex(ValueError, 'Invalid open hem'):
                open_hem_dimensions(invalid, float)

    def test_parameter_replay_and_clear_cutouts_preserved_without_refabricating_base(self):
        graph, base = flat(circles=True)
        args = teardrop_hem_parameters('x-max', 'positive', 'inside', 1., 225., base_cutouts=True)
        folded, feature = append(graph, 'sheet_edge_flange', args)
        original_names = folded.body_names[feature.id]
        self.assertAlmostEqual(folded.latest_solid.volume,
                               graph.latest_solid.volume + 40. * (1. + 2.5 * math.radians(225.)))
        folded.set_parameters({**graph.parameters, 'inside': 5.})
        self.assertEqual(folded.body_names[feature.id], original_names)
        pattern = flat_pattern_input(folded, feature.id).develop(.5)
        self.assertEqual(len(pattern.holes), 2)
        self.assertAlmostEqual(pattern.area * 2., folded.latest_solid.volume, places=5)

    def test_unfold_punch_on_tangent_return_refolds_to_exact_native_cut_and_updates_blank(self):
        graph, _ = flat('normal', rotated=True)
        folded, feature = append(graph, 'sheet_edge_flange',
                                 teardrop_hem_parameters('x-max', 'negative', 6., 4., 220.))
        spec = flat_pattern_input(folded, feature.id)
        blank = spec.develop(.5)
        opened, _ = append(folded, UNFOLD_KIND, {'k': .5, 'stationary': 'flange'})
        cut, _ = append(opened, UNFOLD_HOLE_KIND,
                        {'x': blank.bend_end + 2., 'y': 10., 'diameter': 1.})
        restored, final = append(cut, REFOLD_KIND, {})
        removed = math.pi * .25 * 2.
        self.assertAlmostEqual(folded.latest_solid.volume - restored.latest_solid.volume, removed, places=5)
        self.assertEqual(restored.body_names[final.id], folded.body_names[feature.id])
        pattern = flat_pattern_input(restored, final.id).develop(.5)
        self.assertEqual(pattern.holes, ((blank.bend_end + 2., 10., .5),))
        self.assertAlmostEqual(pattern.area * 2., restored.latest_solid.volume, places=5)
        self.assertIn(round(.5, 6), [round(face.radius, 6) for face in restored.latest_solid.faces()
                                    if face.geom_type == cad.GeomType.CYLINDER])

    def test_snapshot_live_and_redo_require_new_version_and_legacy_gate_is_strict(self):
        graph, _ = flat()
        bent, _ = append(graph, 'sheet_edge_flange', teardrop_hem_parameters('x-max', 'positive', 4., 2., 225.))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'hem.fcad'
            for live, history in ((bent, None), (graph, {'undo': [], 'redo': [bent.to_data()]})):
                kwargs = {} if history is None else {'graph_history': history}
                save_snapshot(target, live.latest_solid, [], [], feature_graph=live, **kwargs)
                self.assertEqual(archive_version(target), TEARDROP_HEM_ARCHIVE)
                self.assertEqual(load_snapshot(target, include_feature_graph=True)[-1].to_data(), live.to_data())
                with zipfile.ZipFile(target) as source:
                    files = {name: source.read(name) for name in source.namelist()}
                manifest = json.loads(files['manifest.json'])
                manifest['version'] = 148
                files['manifest.json'] = json.dumps(manifest)
                with zipfile.ZipFile(target, 'w') as archive:
                    for name, data in files.items():
                        archive.writestr(name, data)
                with self.assertRaisesRegex(ValueError, 'sheet metal archive'):
                    load_snapshot(target, include_feature_graph=True)


class TeardropDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_switching_between_bend_and_teardrop_keeps_independent_values(self):
        owner = Mock()
        owner.window = QtWidgets.QWidget()
        rebuild = Mock(side_effect=lambda args: args)
        preview = Mock()
        dialog = EdgeFlangeDialog(owner, 'Sheet', 'mm', None, rebuild, preview, lambda text: text)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(owner.window.deleteLater)
        dialog.fields['angle'].setText('87')
        dialog.fields['length'].setText('15')
        dialog.mode.setCurrentIndex(dialog.mode.findData('teardrop'))
        self.assertEqual(dialog.fields['angle'].text(), '225')
        self.assertEqual(dialog.fields['length'].text(), '2')
        self.assertTrue(dialog.layout().isRowVisible(dialog.fields['angle']))
        self.assertFalse(dialog.layout().isRowVisible(dialog.fields['radius']))
        self.assertFalse(dialog.layout().isRowVisible(dialog.relief_mode))
        dialog.fields['angle'].setText('215')
        dialog.fields['length'].setText('1.5')
        self.assertTrue(dialog.update_preview())
        self.assertEqual(dialog.accepted_values[TEARDROP_HEM], True)
        self.assertEqual(float(dialog.accepted_values['angle']), 215.)
        dialog.mode.setCurrentIndex(dialog.mode.findData('bend'))
        self.assertEqual(dialog.fields['angle'].text(), '87')
        self.assertEqual(dialog.fields['length'].text(), '15')
        self.assertIsNone(dialog.candidate)
        preview.assert_called_with(None)
        dialog.mode.setCurrentIndex(dialog.mode.findData('teardrop'))
        self.assertEqual(dialog.fields['angle'].text(), '215')
        self.assertEqual(dialog.fields['length'].text(), '1.5')

    def test_saved_teardrop_reopens_original_expression_and_cancel_is_noncommitting(self):
        owner = Mock()
        owner.window = QtWidgets.QWidget()
        params = teardrop_hem_parameters('y-max', 'negative', 'inside', '2 mm', 'point_angle')
        rebuild, preview = Mock(return_value=object()), Mock()
        dialog = EdgeFlangeDialog(owner, 'Sheet', 'cm', params, rebuild, preview, lambda text: text)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(owner.window.deleteLater)
        self.assertEqual(dialog.mode.currentData(), 'teardrop')
        self.assertEqual(dialog.direction.currentData(), 'negative')
        self.assertTrue(dialog.update_preview())
        self.assertEqual(rebuild.call_args.args[0], params)
        dialog.reject()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)


class TeardropRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_hem_ribbon_preview_cancel_commit_edit_and_undo(self):
        from unittest.mock import patch
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.ribbon_group import RibbonGroup
        from UI.model.ActionManager import ActionManager

        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        owner.report_status = Mock()
        owner.action_manager = manager = ActionManager(plotter)
        manager.document_units = 'mm'
        graph, base = flat()
        manager.install_parametric_graph(graph, reset_history=True)
        plotter.show(auto_close=False)
        owner.command_actions = {}
        ribbon = owner.create_sheet_metal_tab()
        self.addCleanup(ribbon.close)
        group = next(group for group in ribbon.findChildren(RibbonGroup) if 'sheet_hem' in group.buttons)
        first = manager.parametric_graph
        original = manager.current_part
        picked = next(i for i, edge in enumerate(original.edges())
                      if abs(edge.length - 40.) < 1e-7 and abs(edge.center().Y - 4.) < 1e-7)

        def operate(dialog, *, accept):
            self.assertEqual(dialog.mode.currentData(), 'open')
            self.assertEqual(dialog.side.currentData(), 'y-min')
            dialog.mode.setCurrentIndex(dialog.mode.findData('teardrop'))
            dialog.fields['gap'].setText('6')
            dialog.fields['angle'].setText('235')
            dialog.fields['length'].setText('2')
            self.assertTrue(dialog.update_preview(), dialog.message.text())
            actor = plotter.actors['sheet-edge-flange-preview']
            self.assertFalse(actor.GetPickable())
            self.assertIs(manager.current_part, original)
            dialog.fields['length'].setText('50')
            self.assertFalse(dialog.update_preview())
            self.assertIn('clear gap', dialog.message.text())
            self.assertNotIn('sheet-edge-flange-preview', plotter.actors)
            dialog.fields['length'].setText('2')
            self.assertTrue(dialog.update_preview(), dialog.message.text())
            if accept:
                dialog.accept()
            else:
                dialog.reject()
            return dialog.result()

        for accepted in (False, True):
            manager.selected_edge_indices = {picked}
            with patch.object(EdgeFlangeDialog, 'exec', lambda dialog: operate(dialog, accept=accepted)):
                group.buttons['sheet_hem'].click()
            self.assertNotIn('sheet-edge-flange-preview', plotter.actors)
            if not accepted:
                self.assertIs(manager.parametric_graph, first)
                self.assertFalse(manager.graph_undo)
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters[TEARDROP_HEM], True)
        self.assertEqual(feature.parameters['side'], 'y-min')
        self.assertAlmostEqual(float(feature.parameters['angle']), 235.)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(manager.parametric_graph.body_names[feature.id], first.body_names[base.id])

        def edit(dialog):
            self.assertEqual(dialog.mode.currentData(), 'teardrop')
            dialog.fields['angle'].setText('220')
            dialog.accept()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            return dialog.result()

        with patch.object(EdgeFlangeDialog, 'exec', edit):
            self.assertTrue(owner.edit_feature_settings(feature))
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertEqual(float(manager.parametric_graph.features[-1].parameters['angle']), 220.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(float(manager.parametric_graph.features[-1].parameters['angle']), 235.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
