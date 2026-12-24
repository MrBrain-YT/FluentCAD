"""Historical production blanks are editable and exportable without retargeting."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from PySide6 import QtCore, QtWidgets

from UI.main.sheet_flat_pattern_dialog import open_flat_pattern
from UI.model.drawing_flat_pattern import flat_drawing_arguments, read_flat_drawing_source
from UI.model.feature_graph import Feature
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_flat_pattern import SHEET_FLAT_PATTERN_KIND, flat_pattern_parameters
from UI.model.sheet_unfold import REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_edge_flange import flat


class HistoricalFlatPatternTest(unittest.TestCase):
    def test_selected_saved_pattern_keeps_its_own_source_settings_and_export(self):
        from UI.main.content import LayoutManager

        original, base = flat(rotated=True)
        folded = Feature.create('Historical bend', EDGE_FLANGE_KIND, edge_flange_parameters(
            'x-max', 'positive', 3., 12., 90.), base.id)
        first = Feature.create('Same name', SHEET_FLAT_PATTERN_KIND,
                               flat_pattern_parameters(.25, True, False), folded.id)
        unfolded = Feature.create('Open for drilling', UNFOLD_KIND, {'k': .5, 'stationary': 'base'}, folded.id)
        hole = Feature.create('One later hole', UNFOLD_HOLE_KIND,
                              {'x': 10., 'y': 10., 'diameter': 3.}, unfolded.id)
        refolded = Feature.create('Refold with hole', REFOLD_KIND, {}, hole.id)
        newer = Feature.create('Same name', SHEET_FLAT_PATTERN_KIND,
                               flat_pattern_parameters(.7, False, True), refolded.id)
        solid = Feature.create('Later solid', 'primitive',
                               {'type':'box','dimensions':[2.,3.,4.],'position':[-65.,-55.,-45.]})
        graph = original.inserting(len(original.features), [folded, first, unfolded, hole, refolded, newer, solid])
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName() == 'offscreen':
            self.skipTest('Hosted CAD viewport needs a native platform window.')
        with TemporaryDirectory() as work:
            folder = Path(work)
            before_file = folder/'Historical before.fcad'
            save_snapshot(before_file, graph.latest_solid, [], [], feature_graph=graph)
            drawing_before = flat_drawing_arguments(read_flat_drawing_source(before_file), first.id, '1:1')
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
            errors = []

            def drive(action):
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsNotNone(dialog)
                    source = dialog.findChild(QtWidgets.QLabel, 'sheetFlatPatternSource')
                    self.assertIn('Historical bend', source.text())
                    self.assertNotIn('Later solid', source.text())
                    self.assertAlmostEqual(dialog.k.value(), .25)
                    self.assertTrue(dialog.centerline.isChecked())
                    self.assertFalse(dialog.extents.isChecked())
                    self.assertEqual(dialog.pattern, graph.results[first.id])
                    self.assertIs(manager.parametric_graph, graph)
                    if action == 'cancel':
                        dialog.k.setValue(.65)
                        dialog.reject()
                    elif action == 'export':
                        dialog.accept()
                    else:
                        dialog.k.setValue(.45)
                        dialog.save_pattern()
                except BaseException as error:
                    errors.append(error)
                    dialog.reject()

            try:
                self.assertFalse(open_flat_pattern(owner))  # latest solid has no sheet development
                self.assertFalse(open_flat_pattern(owner, edit_id=solid.id))
                target = folder/'Earlier blank.dxf'
                for action in ('cancel', 'export', 'save'):
                    with (patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(target), 'DXF')),
                          patch.object(owner, 'report_status', wraps=owner.report_status) as statuses):
                        QtCore.QTimer.singleShot(100, lambda action=action: drive(action))
                        changed = open_flat_pattern(owner, edit_id=first.id)
                    if errors:
                        raise errors[0]
                    self.assertEqual(changed, action != 'cancel', (action, statuses.call_args_list))
                    self.assertIs(manager.current_part, part)
                    if action != 'save':
                        self.assertIs(manager.parametric_graph, graph)

                data = ezdxf.readfile(target)
                self.assertEqual(len(data.modelspace().query('CIRCLE[layer=="CUT_INNER"]')), 0)
                self.assertEqual(len(graph.results[newer.id].holes), 1)
                outline, = data.modelspace().query('LWPOLYLINE[layer=="CUT_OUTLINE"]')
                self.assertAlmostEqual(max(point[0] for point in outline.get_points('xy')),
                                       graph.results[first.id].length)
                self.assertNotAlmostEqual(max(point[0] for point in outline.get_points('xy')),
                                          graph.results[newer.id].length)
                after = manager.parametric_graph
                self.assertEqual(after.latest_solid_id, solid.id)
                self.assertEqual(after.feature_step(first.id).parameters,
                                 flat_pattern_parameters(.45, True, False))
                self.assertEqual(after.feature_step(first.id).input_id, folded.id)
                self.assertEqual(after.feature_step(newer.id), newer)
                self.assertIs(after.results[newer.id], graph.results[newer.id])
                self.assertIs(after.results[refolded.id], graph.results[refolded.id])
                self.assertNotAlmostEqual(after.results[first.id].length, graph.results[first.id].length)
                self.assertEqual(flat_drawing_arguments(read_flat_drawing_source(before_file), first.id, '1:1'),
                                 drawing_before)
                after_file = folder/'Historical after.fcad'
                save_snapshot(after_file, part, [], [], feature_graph=after)
                reopened = load_snapshot(after_file, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), after.to_data())
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                app.processEvents()
                owner.plotter.close()
                window.close()
