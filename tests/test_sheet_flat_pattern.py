"""One-bend developed blank, clean millimeter DXF, and ribbon export workflow."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import ezdxf
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.ribbon_group import RibbonGroup
from UI.main.sheet_flat_pattern_dialog import FlatPatternDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_flat_pattern import (SHEET_FLAT_PATTERN_KIND, export_flat_pattern_dxf,
                                         flat_pattern_input, flat_pattern_parameters)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_edge_flange import flat
from test_sheet_base_flange import archive_version


def bent(side='y-min', direction='negative', *, rotated=False):
    graph, base = flat(rotated=rotated)
    args = edge_flange_parameters(side, direction, 'inside', 'straight', 'bend')
    feature = Feature.create('Edge Flange', EDGE_FLANGE_KIND, args, base.id)
    return graph.inserting(len(graph.features), [feature]), feature


class FlatPatternKernelTest(unittest.TestCase):
    def test_formula_updates_and_thickness_independent_of_camera_and_orientation(self):
        for side, expected_size in (('x-max', (40., 20.)), ('y-min', (20., 40.))):
            graph, edge = bent(side, rotated=True)
            data = graph.to_data()
            p0 = flat_pattern_input(graph, edge.id).develop(0.)
            p1 = flat_pattern_input(graph, edge.id).develop(1.)
            self.assertAlmostEqual(p0.base_length, expected_size[0], places=9)
            self.assertAlmostEqual(p0.width, expected_size[1], places=9)
            self.assertAlmostEqual(p0.allowance, 3 * math.pi / 2)
            self.assertAlmostEqual(p1.length - p0.length, math.pi)
            self.assertAlmostEqual(p1.bend_center, (p1.bend_start + p1.bend_end) / 2)
            self.assertEqual(graph.to_data(), data)
            graph.set_parameters({**graph.parameters, 'gauge': 1., 'bend': 60., 'inside': 4.})
            latest = flat_pattern_input(graph, edge.id).develop(.4)
            self.assertAlmostEqual(latest.allowance, 4.4 * math.pi / 3)
            with self.assertRaises(ValueError):
                flat_pattern_input(graph, edge.id).develop(1.1)

    def test_saved_pattern_updates_and_v35_has_no_solid_or_topology_change(self):
        graph, edge = bent('x-max')
        solid = graph.latest_solid
        args = flat_pattern_parameters(.32, False, True)
        flat_feature = Feature.create('Blank for this bend', SHEET_FLAT_PATTERN_KIND, args, edge.id)
        recorded = graph.inserting(len(graph.features), [flat_feature])
        expected = flat_pattern_input(graph, edge.id).develop(.32)
        self.assertIs(recorded.latest_solid, solid)
        self.assertEqual(recorded.results[flat_feature.id], expected)
        self.assertEqual(recorded.latest_solid_id, edge.id)
        with self.assertRaisesRegex(ValueError, 'already has a saved Flat Pattern'):
            recorded.inserting(len(recorded.features), [Feature.create('Duplicate', SHEET_FLAT_PATTERN_KIND, args, edge.id)])
        recorded.set_parameters({**recorded.parameters, 'straight': 23., 'gauge': 1.})
        updated = recorded.results[flat_feature.id]
        self.assertEqual(updated.straight, 23.)
        self.assertAlmostEqual(updated.allowance, (3 + .32) * math.pi / 2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'developed-sheet.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [], 'redo': [recorded.to_data()]})
            self.assertEqual(archive_version(path), 35)
            save_snapshot(path, recorded.latest_solid, [], [], feature_graph=recorded)
            self.assertEqual(archive_version(path), 35)
            _, _, _, loaded = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(loaded.features[-1], flat_feature)
            self.assertEqual(loaded.results[flat_feature.id], updated)
            self.assertEqual(loaded.latest_solid_id, edge.id)

    def test_dxf_exact_closed_outline_directions_and_independent_guides(self):
        for direction in ('positive', 'negative'):
            graph, feature = bent(direction=direction)
            blank = flat_pattern_input(graph, feature.id).develop(.4)
            with tempfile.TemporaryDirectory() as directory:
                filename = Path(directory) / 'flat'
                target = export_flat_pattern_dxf(blank, filename, extents=True)
                self.assertEqual(target.suffix, '.dxf')
                doc = ezdxf.readfile(target)
                self.assertEqual(doc.units, ezdxf.units.MM)
                entities = doc.modelspace()
                contour, = entities.query('LWPOLYLINE')
                self.assertTrue(contour.closed)
                points = list(contour.get_points('xy'))
                self.assertEqual([tuple(point) for point in points],
                                 [(0, 0), (blank.length, 0), (blank.length, blank.width), (0, blank.width)])
                bit = 'UP' if direction == 'positive' else 'DOWN'
                guide = next(line for line in entities.query('LINE') if line.dxf.layer == 'BEND_CENTER_' + bit)
                self.assertAlmostEqual(guide.dxf.start.x, blank.bend_center)
                extents = [line.dxf.start.x for line in entities.query('LINE') if line.dxf.layer == 'BEND_EXTENTS']
                self.assertEqual(sorted(extents), [blank.bend_start, blank.bend_end])
                previous = target.read_bytes()
                with patch('ezdxf.document.Drawing.saveas', side_effect=OSError('disk error')):
                    with self.assertRaisesRegex(OSError, 'disk error'):
                        export_flat_pattern_dxf(blank, target, centerline=False)
                self.assertEqual(target.read_bytes(), previous)
                self.assertEqual(list(Path(directory).iterdir()), [target])
                export_flat_pattern_dxf(blank, target, centerline=False, extents=False)
                self.assertFalse(list(ezdxf.readfile(target).modelspace().query('LINE')))


class FlatPatternWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_ribbon_preview_and_export_do_not_modify_the_folded_sheet(self):
        plotter = pv.Plotter(off_screen=True, window_size=(460, 360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.plotter = plotter
        owner.report_status = Mock()
        owner.action_manager = manager = ActionManager(plotter)
        manager.document_units = 'cm'
        graph, _ = bent()
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        owner.command_actions = {}
        ribbon = owner.create_sheet_metal_tab()
        self.addCleanup(ribbon.close)
        button = next(group.buttons['sheet_flat_pattern'] for group in ribbon.findChildren(RibbonGroup)
                      if 'sheet_flat_pattern' in group.buttons)
        first = manager.parametric_graph
        original = first.to_data()

        def write(dialog):
            dialog.k.setValue(.28)
            dialog.extents.setChecked(True)
            self.assertIn(' cm', dialog.dimensions.text())
            self.assertTrue(dialog.view.extents)
            self.assertAlmostEqual(dialog.pattern.allowance, (3 + .28 * 2) * math.pi / 2)
            dialog.view.resize(420, 190)
            self.assertFalse(dialog.view.grab().isNull())
            return QtWidgets.QDialog.Accepted

        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / 'shop-blank.dxf'
            with patch.object(FlatPatternDialog, 'exec', lambda _: QtWidgets.QDialog.Rejected), \
                    patch.object(QtWidgets.QFileDialog, 'getSaveFileName') as prompt:
                button.click()
                prompt.assert_not_called()
            self.assertFalse(filename.exists())
            with patch.object(FlatPatternDialog, 'exec', write), \
                    patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(filename), '')):
                button.click()
            drawing = ezdxf.readfile(filename)
            self.assertEqual(drawing.units, ezdxf.units.MM)
            self.assertEqual(len(list(drawing.modelspace().query('LINE'))), 3)
        self.assertIs(manager.parametric_graph, first)
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertEqual(owner.report_status.call_args.args[0], 'Flat pattern exported in millimeters.')
        folded = manager.current_part
        def save(dialog):
            dialog.k.setValue(.27)
            dialog.extents.setChecked(True)
            dialog.save_pattern()
            return dialog.result()
        with patch.object(FlatPatternDialog, 'exec', save), \
                patch.object(QtWidgets.QFileDialog, 'getSaveFileName') as prompt:
            button.click()
            prompt.assert_not_called()
        linked = manager.parametric_graph.features[-1]
        self.assertEqual(linked.kind, SHEET_FLAT_PATTERN_KIND)
        self.assertEqual(linked.parameters, flat_pattern_parameters(.27, True, True))
        self.assertIs(manager.current_part, folded)
        def edit(dialog):
            self.assertAlmostEqual(dialog.k.value(), .27)
            dialog.k.setValue(.36)
            dialog.save_pattern()
            return dialog.result()
        with patch.object(FlatPatternDialog, 'exec', edit):
            self.assertTrue(owner.edit_feature_settings(linked))
        self.assertEqual(manager.parametric_graph.features[-1].id, linked.id)
        self.assertAlmostEqual(manager.parametric_graph.features[-1].parameters['k'], .36)
        self.assertIs(manager.current_part, folded)

        live = manager.parametric_graph
        before = live.to_data()
        expected = live.results[linked.id]
        stale = replace(expected, allowance=999.)
        live.results[linked.id] = stale
        history = tuple(manager.graph_undo)
        camera = tuple(plotter.camera_position)
        update = owner.command_actions['sheet_flat_pattern_update']
        with (patch('UI.main.sheet_flat_pattern_dialog.flat_pattern_input', side_effect=ValueError('bad source')),
              patch('UI.main.sheet_flat_pattern_dialog.run_viewport_tool', return_value=QtWidgets.QDialog.Rejected)):
            update.trigger()
        self.assertIn('bad source', owner.report_status.call_args.args[0])
        self.assertIs(live.results[linked.id], stale)
        with patch('UI.main.sheet_flat_pattern_dialog.run_viewport_tool', return_value=QtWidgets.QDialog.Accepted):
            update.trigger()
        self.assertEqual(live.results[linked.id], expected)
        self.assertIsNot(live.results[linked.id], stale)
        self.assertEqual(owner.report_status.call_args.args[0], 'Flat patterns updated: 1 · Already current: 0')
        self.assertEqual(live.to_data(), before)
        self.assertEqual(tuple(manager.graph_undo), history)
        self.assertIs(manager.current_part, folded)
        self.assertEqual(tuple(plotter.camera_position), camera)
