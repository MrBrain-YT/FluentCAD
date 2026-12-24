"""Drawing-specific evidence from the source revisions used for native updates."""

from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from test_drawing_base_view import stock
from test_zz_drawing_annotations import bore_plate, note, source_parameters, stage, table_for
from UI.main.drawing_from_design import update_drawing_source
from UI.main.drawing_revision_review import DrawingRevisionReview
from UI.main.drawing_sheet_dialog import sheet_svg
from UI.model.derive_solid import prepare_derive_insert, prepare_derive_update, read_derive_source
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_dimensions import DRAWING_DIMENSIONS_KIND
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND
from UI.model.drawing_revision_review import compare_linked_drawing_sheets
from UI.model.drawing_svg import NS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def save_source(path, graph):
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)


def linked(path, *, dimensions=False):
    source = read_derive_source(path)
    graph, derive = prepare_derive_insert(FeatureGraph(), source, (source.bodies[0].identity,))
    key, = graph.body_names[derive]
    base = Feature.create('Main view', DRAWING_BASE_VIEW_KIND,
                          {'body_id': key, 'orientation': 'top', 'scale': '1:1'}, derive)
    child = Feature.create('Dependent view', DRAWING_PROJECTED_VIEW_KIND, {'placement': 'right', 'gap': 15.}, base.id)
    steps = [base, child]
    if dimensions:
        steps.append(Feature.create('Sizes', DRAWING_DIMENSIONS_KIND,
                                    {'width': 'bottom', 'height': 'none', 'offset': 12.}, base.id))
    graph = graph.inserting(len(graph.features), steps)
    graph, notes = stage(graph, base, [note('Preserve this note', -80., -63.)])
    return graph, derive, base, child, notes


def plate_with_hole(x):
    box = cad.Solid.make_box(48., 30., 5.)
    hole = cad.Solid.make_cylinder(3., 5., cad.Plane(origin=(x, 12., 0.)))
    return box.cut(hole).solids()[0]


class DrawingSourceRevisionReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_equal_volume_same_bounds_still_reports_changed_outline_and_unchanged_note(self):
        earlier, later = plate_with_hole(10.), plate_with_hole(19.)
        self.assertAlmostEqual(earlier.volume, later.volume)
        np.testing.assert_array_equal(tuple(earlier.bounding_box().size), tuple(later.bounding_box().size))
        root = Feature.create('Drilled plate', 'frozen_body', source_parameters(earlier))
        previous = FeatureGraph([root])
        path = self.directory / 'plate.fcad'
        save_source(path, previous)
        graph, derive, base, child, notes = linked(path)
        edited = previous.replacing(replace(root, parameters=source_parameters(later)))
        save_source(path, edited)
        candidate = prepare_derive_update(graph, derive, read_derive_source(path))
        prior = graph.to_data()
        review, = compare_linked_drawing_sheets(graph, candidate, derive)
        self.assertEqual(review.identity, base.id)
        self.assertEqual(review.previous, sheet_svg(graph, base.id))
        self.assertEqual(review.candidate, sheet_svg(candidate, base.id))
        results = {row.key: row for row in review.rows}
        self.assertIs(results[base.id].changed, True)
        self.assertIs(results[child.id].changed, False)
        self.assertIs(results[notes.id + ':note'].changed, False)
        def x_of_hole(payload):
            node = ET.fromstring(payload).find(".//s:g[@id='base']/s:circle", NS)
            return float(node.get('cx'))
        self.assertAlmostEqual(x_of_hole(review.candidate) - x_of_hole(review.previous), 9.)
        self.assertEqual(graph.to_data(), prior)

    def test_svg_unavailable_is_marked_not_compared_not_unchanged(self):
        source, _, _ = stock()
        path = self.directory / 'stock.fcad'
        save_source(path, source)
        graph, derive, base, _, _ = linked(path)
        with patch('UI.model.drawing_revision_review.drawing_svg', side_effect=ValueError('unsupported curve')):
            sheet, = compare_linked_drawing_sheets(graph, graph, derive)
        self.assertIsNone(sheet.previous)
        self.assertIsNone(sheet.candidate)
        self.assertTrue(all(row.changed is None for row in sheet.rows))
        widget = DrawingRevisionReview((sheet,))
        self.addCleanup(widget.close)
        self.assertEqual(widget.sheet.currentData(), base.id)
        self.assertEqual(widget.rows.topLevelItem(0).text(1), 'Not compared')
        self.assertTrue(widget.paper.isHidden())
        self.assertFalse(widget.unavailable.isHidden())

    def test_dimensions_and_projection_are_compared_per_identity_across_same_named_sheets(self):
        source, _, _ = stock()
        path = self.directory / 'source.fcad'
        save_source(path, source)
        graph, derive, base, child, notes = linked(path, dimensions=True)
        other = Feature.create('Main view', DRAWING_BASE_VIEW_KIND, dict(base.parameters), derive)
        graph = graph.inserting(len(graph.features), [other])
        # Source body spans change along X (not Y). Right projection moves
        # on the paper even when its own literal profile dimensions do not.
        edited = FeatureGraph.from_data(source.to_data())
        edited.set_parameters({'span': '35'})
        save_source(path, edited)
        candidate = prepare_derive_update(graph, derive, read_derive_source(path))
        sheets = compare_linked_drawing_sheets(graph, candidate, derive)
        self.assertEqual(tuple(sheet.identity for sheet in sheets), (base.id, other.id))
        self.assertEqual(sheets[0].caption, sheets[1].caption)
        comparison = {row.kind: row for row in sheets[0].rows}
        self.assertTrue(comparison['base'].changed)
        self.assertTrue(comparison['projected'].changed)
        self.assertEqual(comparison['projected'].key, child.id)
        self.assertTrue(comparison['dimension'].changed)
        self.assertEqual((comparison['dimension'].before, comparison['dimension'].after), ('20 mm', '35 mm'))
        self.assertEqual(comparison['note'].key, notes.id + ':note')
        self.assertFalse(comparison['note'].changed)
        self.assertEqual(len(sheets[1].rows), 1)
        self.assertEqual(compare_linked_drawing_sheets(graph, candidate, 'unrelated-source-id'), ())
        broken = FeatureGraph.from_data(candidate.to_data())
        broken.results.pop(child.id)
        with self.assertRaisesRegex(ValueError, 'blocked drawing'):
            compare_linked_drawing_sheets(graph, broken, derive)

    def test_circle_table_reports_exact_changed_model_values_but_not_unchanged_note(self):
        stock_step = Feature.create('Bored part', 'frozen_body', source_parameters(bore_plate(2.)))
        source = FeatureGraph([stock_step])
        path = self.directory / 'bored.fcad'
        save_source(path, source)
        graph, derive, base, _, notes = linked(path)
        view = graph.results[base.id]
        statements = [table_for(view), note('Unchanged footer', 45., 57.)]
        updated_note = replace(graph.feature_step(notes.id), parameters={'annotations': statements})
        graph = graph.replacing(updated_note)
        old_draw = graph.results[notes.id]
        new_source = source.replacing(replace(stock_step, parameters=source_parameters(bore_plate(2.4))))
        save_source(path, new_source)
        candidate = prepare_derive_update(graph, derive, read_derive_source(path))
        changed, = compare_linked_drawing_sheets(graph, candidate, derive)
        table, = [row for row in changed.rows if row.kind == 'table']
        self.assertEqual(table.key, notes.id + ':tab')
        self.assertTrue(table.changed)
        footer, = [row for row in changed.rows if row.kind == 'note']
        self.assertFalse(footer.changed)

        def values(payload):
            node = ET.fromstring(payload).find(".//s:g[@id='annotation-tab']", NS)
            return tuple(map(float, node.attrib['data-model-mm'].split()))

        before, after = values(changed.previous), values(changed.candidate)
        self.assertEqual(before, old_draw.items[0].values_mm)
        self.assertEqual(before[:3], (10., 8., 4.))
        self.assertEqual(after[:3], (10., 8., 4.8))
        self.assertEqual(before[3:], after[3:])

    def test_native_source_review_cancels_rejects_stale_file_and_applies_one_undo(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        self.assertEqual(self.app.platformName(), 'xcb')
        source, _, _ = stock()
        path = self.directory / 'stock.fcad'
        save_source(path, source)
        graph, derive, base, child, _ = linked(path, dimensions=True)
        old_svg = sheet_svg(graph, base.id)
        new = FeatureGraph.from_data(source.to_data())
        new.set_parameters({'span': '35'})
        save_source(path, new)
        reviewed_bytes = path.read_bytes()
        prefs = QtCore.QSettings(str(self.directory / 'prefs.ini'), QtCore.QSettings.IniFormat)
        window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=prefs):
            owner = LayoutManager(window, pane)
        owner.shell_language.locale = 'Russian'
        owner.report_status = Mock()
        window.setCentralWidget(pane)
        window.resize(1150, 770)
        window.show()
        manager = owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        errors = []

        def drive(mode):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'deriveRevisionReview')
                self.assertEqual(dialog.windowTitle(), 'Проверка обновления источника чертежа')
                panel = dialog.findChild(DrawingRevisionReview)
                self.assertIsNotNone(panel)
                self.assertEqual(panel.sheet.currentData(), base.id)
                self.assertTrue(panel.paper.renderer().isValid())
                self.assertEqual(panel.sheets[0].previous, old_svg)
                old_bitmap = panel.paper.grab().toImage()
                self.assertFalse(old_bitmap.isNull())
                panel.version.setFocus()
                QtTest.QTest.keyClick(panel.version, QtCore.Qt.Key_Down)
                self.assertEqual(panel.version.currentData(), 'candidate')
                self.assertTrue(panel.paper.renderer().isValid())
                new_bitmap = panel.paper.grab().toImage()
                self.assertNotEqual(bytes(new_bitmap.constBits()), bytes(old_bitmap.constBits()))
                self.assertIs(manager.parametric_graph, graph)
                self.assertFalse(manager.graph_undo)
                if mode == 'stale':
                    save_source(path, source)
                buttons = owner.operation_panel.hosted_buttons[2]
                key = QtWidgets.QDialogButtonBox.Cancel if mode == 'cancel' else QtWidgets.QDialogButtonBox.Ok
                buttons.button(key).click()
            except BaseException as exc:
                errors.append(exc)
                dialog.reject()

        try:
            for mode in ('cancel', 'stale', 'apply'):
                with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(path), '')):
                    QtCore.QTimer.singleShot(100, lambda: drive(mode))
                    result = update_drawing_source(owner)
                if errors:
                    raise errors[0]
                self.assertEqual(result, mode == 'apply')
                if mode != 'apply':
                    self.assertIs(manager.parametric_graph, graph)
                    self.assertFalse(manager.graph_undo)
                    if mode == 'stale':
                        path.write_bytes(reviewed_bytes)
            updated = manager.parametric_graph
            self.assertIsNot(updated, graph)
            self.assertEqual(len(manager.graph_undo), 1)
            self.assertIs(updated.results[child.id].parent, updated.results[base.id])
            candidate_svg = sheet_svg(updated, base.id)
            self.assertNotEqual(candidate_svg, old_svg)
            saved_drawing = self.directory / 'drawing.fcad'
            save_source(saved_drawing, updated)
            _, _, _, loaded = load_snapshot(saved_drawing, include_feature_graph=True)
            self.assertEqual(sheet_svg(loaded, base.id), candidate_svg)
            self.assertEqual(path.read_bytes(), reviewed_bytes)
        finally:
            owner.recovery.timer.stop()
            window.removeEventFilter(owner.recovery)
            self.app.processEvents()
            owner.plotter.close()
            window.close()
