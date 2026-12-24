"""Refresh compares native manufacturing records before replacing derived results."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from UI.main.sheet_flat_pattern_dialog import update_saved_flat_patterns
from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_flat_pattern import (CornerFlatPattern, SHEET_FLAT_PATTERN_KIND,
                                         flat_pattern_input, flat_pattern_parameters)
from UI.model.sheet_flat_pattern_refresh import compare_flat_pattern, prepare_flat_pattern_refresh
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_edge_flange import flat


def production_blanks():
    starter, base = flat(rotated=True)
    bend = Feature.create('Before a hole', EDGE_FLANGE_KIND,
                          edge_flange_parameters('x-max', 'positive', 3., 12., 90.), base.id)
    first = Feature.create('Same blank name', SHEET_FLAT_PATTERN_KIND,
                           flat_pattern_parameters(.25, True, False), bend.id)
    opened = Feature.create('Unfold', UNFOLD_KIND, {'k': .5, 'stationary': 'base'}, bend.id)
    cut = Feature.create('Hole', UNFOLD_HOLE_KIND, {'x': 10., 'y': 10., 'diameter': 3.}, opened.id)
    refold = Feature.create('After a hole', REFOLD_KIND, {}, cut.id)
    second = Feature.create('Same blank name', SHEET_FLAT_PATTERN_KIND,
                            flat_pattern_parameters(.75, True, False), refold.id)
    return starter.inserting(len(starter.features), [bend, first, opened, cut, refold, second]), first, second


class FlatPatternDeltaTest(unittest.TestCase):
    def test_move_one_hole_without_changing_bounds_surface_or_counts(self):
        graph, first, second = production_blanks()
        old = graph.results[second.id]
        moved_hole = replace(old, holes=((13., 10., 1.5),))
        self.assertEqual(old.outline, moved_hole.outline)
        self.assertEqual(old.area, moved_hole.area)
        self.assertEqual(len(old.holes), len(moved_hole.holes))
        graph.results[second.id] = moved_hole
        current, changed = prepare_flat_pattern_refresh(graph, flat_pattern_input)
        self.assertEqual([current.feature_id, changed.feature_id], [first.id, second.id])
        self.assertFalse(current.delta.changed)
        self.assertTrue(changed.delta.cut)
        self.assertFalse(changed.delta.bends)
        self.assertFalse(changed.delta.manufacturing)
        self.assertIs(graph.results[second.id], moved_hole)

    def test_shift_bend_indicator_or_arc_midpoint_without_changing_bounding_box(self):
        graph, first, _ = production_blanks()
        old = graph.results[first.id]
        guide = old.bend_guides[0]
        source = CornerFlatPattern(old.length, old.width, old.area, old.allowance, old.outline,
                                   (guide,), outline_arcs=((0, (25., -.1)),))
        guide_shifted = replace(source, bend_guides=(replace(guide, direction='negative'),))
        self.assertFalse(compare_flat_pattern(source, source).changed)
        self.assertTrue(compare_flat_pattern(source, guide_shifted).bends)
        self.assertFalse(compare_flat_pattern(source, guide_shifted).cut)
        arc_shifted = replace(source, outline_arcs=((0, (27., -.1)),))
        self.assertTrue(compare_flat_pattern(source, arc_shifted).cut)
        self.assertFalse(compare_flat_pattern(source, arc_shifted).bends)


class FlatPatternRefreshPanelTest(unittest.TestCase):
    def test_review_cancel_block_stale_and_atomic_apply_without_model_undo(self):
        from UI.main.content import LayoutManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName() == 'offscreen':
            self.skipTest('Hosted CAD viewport needs a native platform window.')
        graph, first, second = production_blanks()
        with TemporaryDirectory() as work:
            folder = Path(work)
            snapshot = folder/'Blank.fcad'
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            graph = load_snapshot(snapshot, include_feature_graph=True)[-1]
            sentinel = folder/'Earlier export.dxf'
            sentinel.write_bytes(b'Previous exported file, must remain untouched.')
            prefs = QtCore.QSettings(str(folder/'preferences.ini'), QtCore.QSettings.IniFormat)
            window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings', return_value=prefs):
                owner = LayoutManager(window, pane)
            window.setCentralWidget(pane)
            window.resize(1150,760)
            window.show()
            manager = owner.action_manager
            manager.install_parametric_graph(graph, record=False)
            part = manager.current_part
            live, history = graph.to_data(), tuple(manager.graph_undo)
            unchanged, rebuilt = graph.results[first.id], graph.results[second.id]
            cache = graph.results
            stale_pattern = replace(rebuilt, holes=((13., 10., 1.5),))
            errors = []

            def review(action):
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.objectName(), 'sheetFlatPatternRefresh')
                    table = dialog.findChild(QtWidgets.QTableWidget, 'sheetFlatPatternRefreshRows')
                    self.assertEqual(table.rowCount(), 2)
                    self.assertNotEqual(table.item(0,0).text(), table.item(1,0).text())
                    self.assertIn('Before a hole', table.item(0,1).text())
                    self.assertIn('After a hole', table.item(1,1).text())
                    self.assertIn('Cut geometry', table.item(1,2).text())
                    self.assertIs(graph.results[second.id], stale_pattern)
                    buttons = owner.operation_panel.hosted_buttons[2]
                    if action == 'blocked':
                        self.assertIn('Blocked', table.item(0,2).text())
                        self.assertIsNone(buttons.button(QtWidgets.QDialogButtonBox.Ok))
                        buttons.button(QtWidgets.QDialogButtonBox.Close).click()
                    else:
                        self.assertIn('Already current', table.item(0,2).text())
                        if action == 'stale':
                            graph.results[first.id] = replace(unchanged, allowance=123.)
                        choice = QtWidgets.QDialogButtonBox.Ok if action in ('stale', 'apply') else QtWidgets.QDialogButtonBox.Cancel
                        buttons.button(choice).click()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                with patch('UI.main.sheet_flat_pattern_dialog.run_viewport_tool') as run:
                    self.assertFalse(update_saved_flat_patterns(owner))
                    run.assert_not_called()
                self.assertIs(graph.results, cache)
                graph.results[second.id] = stale_pattern
                real = flat_pattern_input

                def broken(g, source):
                    if source == first.input_id:
                        raise ValueError('Bad reviewed source')
                    return real(g, source)

                with patch('UI.main.sheet_flat_pattern_dialog.flat_pattern_input', side_effect=broken):
                    QtCore.QTimer.singleShot(100, lambda: review('blocked'))
                    self.assertFalse(update_saved_flat_patterns(owner))
                for action in ('cancel', 'stale', 'apply'):
                    QtCore.QTimer.singleShot(100, lambda action=action: review(action))
                    changed = update_saved_flat_patterns(owner)
                    if errors:
                        raise errors[0]
                    self.assertEqual(changed, action == 'apply')
                    if action != 'apply':
                        self.assertIs(graph.results, cache)
                        self.assertIs(graph.results[second.id], stale_pattern)
                    if action == 'stale':
                        graph.results[first.id] = unchanged
                self.assertIs(graph.results[first.id], unchanged)
                self.assertEqual(graph.results[second.id], rebuilt)
                self.assertEqual(graph.to_data(), live)
                self.assertIs(manager.current_part, part)
                self.assertEqual(tuple(manager.graph_undo), history)
                self.assertEqual(sentinel.read_bytes(), b'Previous exported file, must remain untouched.')
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                owner.plotter.close()
                window.close()
