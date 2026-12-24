"""Existing drawing views can move on paper without moving the CAD source."""

from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from test_drawing_child_paper_pick import drawing, pointer
from test_sheet_bend_relief import StraightBendReliefDockTests as _fixture
from test_zz_drawing_annotations import note, stage
from UI.main.drawing_child_dialog import open_drawing_child
from UI.main.drawing_sheet_dialog import sheet_svg
from UI.main.drawing_view_position import DrawingViewPositionDialog, drawing_view_offset_args, position_drawing_view
from UI.model.drawing_annotation_anchors import projection_frame
from UI.model.drawing_detail_view import DRAWING_DETAIL_VIEW_KIND
from UI.model.drawing_paper_position import point_for_projection_gap
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND, PLACEMENTS
from UI.model.drawing_section_view import DRAWING_SECTION_VIEW_KIND
from UI.model.drawing_svg import NS
from UI.model.feature_graph import Feature, RebuildError
from UI.model.snapshot import load_snapshot, save_snapshot


def with_views(oblique=False):
    graph, base = drawing()
    args = {'axis': 'horizontal', 'station': -3., 'side': 1}
    if oblique:
        args = {'axis': 'oblique', 'points': [[8., 7.], [47., 20.]], 'side': 1,
                'frame': projection_frame(graph.results[base.id]), 'placement': 'bottom', 'gap': 14.}
    section = Feature.create('Section', DRAWING_SECTION_VIEW_KIND, args, base.id)
    projection = Feature.create('Right projection', DRAWING_PROJECTED_VIEW_KIND,
                                {'placement': 'right', 'gap': 15.}, base.id)
    return graph.inserting(len(graph.features), [section, projection]), base, section, projection


class DrawingViewPositionTest(unittest.TestCase):
    _hosted_owner = _fixture._hosted_owner

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_exact_section_geometry_remains_identical_for_orthogonal_and_oblique_placement(self):
        for oblique in (False, True):
            with self.subTest(oblique=oblique):
                graph, base, feature, projection = with_views(oblique)
                section, other = graph.results[feature.id], graph.results[projection.id]
                peers = ((other.parent, (0., 0.)), (other.child, other.offset))
                args, offset = drawing_view_offset_args(feature, section, (-64., 40.), peers)
                updated = graph.replacing(replace(feature, parameters=args))
                current = updated.results[feature.id]
                self.assertEqual(current.offset, offset)
                self.assertEqual({key: value for key, value in args.items() if key != 'destination'}, feature.parameters)
                self.assertEqual(current.cut_line, section.cut_line)
                self.assertEqual(current.arrows, section.arrows)
                np.testing.assert_array_equal(current.hatch, section.hatch)
                self.assertTrue(current.hatch)
                self.assertEqual(current.child.frame, section.child.frame)
                self.assertEqual(current.child.bounds, section.child.bounds)
                self.assertEqual(len(current.child.visible), len(section.child.visible))
                for before, after in zip(section.child.visible, current.child.visible, strict=True):
                    self.assertEqual(before.geom_type, after.geom_type)
                    np.testing.assert_allclose([tuple(before.position_at(t)) for t in (0., .4, 1.)],
                                               [tuple(after.position_at(t)) for t in (0., .4, 1.)], atol=1e-8)
                image = ET.fromstring(sheet_svg(updated, base.id))
                self.assertEqual(image.find(".//s:g[@id='section']", NS).get('transform'), 'translate(-64 40)')
                original = ET.fromstring(sheet_svg(graph, base.id))
                self.assertEqual(image.find(".//s:path[@id='section-line']", NS).get('d'),
                                 original.find(".//s:path[@id='section-line']", NS).get('d'))
                self.assertIs(updated.latest_solid, graph.latest_solid)
                with self.assertRaisesRegex(ValueError, 'overlap'):
                    drawing_view_offset_args(feature, section, other.offset, peers)
                with self.assertRaisesRegex(ValueError, 'outside'):
                    drawing_view_offset_args(feature, section, (145., 100.), peers)
                with self.assertRaisesRegex(RebuildError, 'overlap'):
                    graph.replacing(replace(feature, parameters={**feature.parameters, 'destination': [0., 0.]}))

    def test_projection_gap_pointer_snaps_to_every_existing_rail_without_scale_or_side_changes(self):
        graph, base = drawing()
        for direction in PLACEMENTS:
            with self.subTest(direction=direction):
                step = Feature.create('Aligned detail', DRAWING_PROJECTED_VIEW_KIND,
                                      {'placement': direction, 'gap': 12.}, base.id)
                linked = graph.inserting(len(graph.features), [step])
                before = linked.results[step.id]
                expected_shift = {'right': (7., 0.), 'left': (-7., 0.),
                                  'above': (0., 7.), 'below': (0., -7.)}[direction]
                expected_offset = tuple(a + b for a, b in zip(before.offset, expected_shift, strict=True))
                point = ((expected_offset[0], 35.) if direction in ('left', 'right') else
                         (37., expected_offset[1]))
                args, offset = drawing_view_offset_args(step, before, point, ((before.parent, (0., 0.)),))
                np.testing.assert_array_equal(offset, expected_offset)
                self.assertEqual(args, {'placement': direction, 'gap': 19.})
                changed = linked.replacing(replace(step, parameters=args))
                after = changed.results[step.id]
                np.testing.assert_array_equal(after.offset, offset)
                self.assertEqual(after.child.scale, before.child.scale)
                self.assertEqual(after.child.frame, before.child.frame)
                self.assertEqual(after.child.bounds, before.child.bounds)
                for precise in (1., 14.123, 75.):
                    xy = point_for_projection_gap(before, precise)
                    back, location = drawing_view_offset_args(step, before, xy, ((before.parent, (0., 0.)),))
                    self.assertEqual(back['gap'], precise)
                    np.testing.assert_array_equal(location, xy)
                too_close = ((expected_offset[0] - 25. * float(np.sign(expected_shift[0])), 0.)
                             if direction in ('left', 'right') else
                             (0., expected_offset[1] - 25. * float(np.sign(expected_shift[1]))))
                with self.assertRaisesRegex(ValueError, '1 to 75'):
                    drawing_view_offset_args(step, before, too_close, ((before.parent, (0., 0.)),))

    def test_only_manual_section_semantics_require_v612_in_live_and_both_history_directions(self):
        graph, _, feature, _ = with_views(True)
        manual = graph.replacing(replace(feature, parameters={**feature.parameters, 'destination': [-64., 40.]}))
        with TemporaryDirectory() as work:
            for index, (candidate, history) in enumerate(((manual, None), (graph, None),
                (graph, {'undo': [manual.to_data()], 'redo': []}), (graph, {'undo': [], 'redo': [manual.to_data()]}))):
                with self.subTest(index=index):
                    target = Path(work) / f'section-{index}.fcad'
                    save_snapshot(target, candidate.latest_solid, [], [], feature_graph=candidate,
                                  **({'graph_history': history} if history is not None else {}))
                    with ZipFile(target) as package:
                        manifest = json.loads(package.read('manifest.json'))
                        self.assertEqual(manifest['version'], 258 if index == 1 else 612)
                    *_, restored, loaded_history = load_snapshot(target, include_feature_graph=True,
                                                                  include_graph_history=True)
                    if candidate is manual:
                        self.assertEqual(restored.results[feature.id].offset, (-64., 40.))
                    else:
                        self.assertNotIn('destination', restored.feature_step(feature.id).parameters)
                    if history is not None:
                        key, = [name for name in ('undo', 'redo') if history[name]]
                        found, = [row for row in loaded_history[key][0]['features'] if row['id'] == feature.id]
                        self.assertEqual(found['parameters']['destination'], [-64., 40.])
                    if index in (0, 3):
                        downgraded = Path(work) / f'incompatible-{index}.fcad'
                        with ZipFile(target) as source, ZipFile(downgraded, 'w') as archive:
                            for entry in source.namelist():
                                if entry == 'manifest.json':
                                    data = dict(manifest, version=611)
                                    archive.writestr(entry, json.dumps(data).encode('utf-8'))
                                else:
                                    archive.writestr(entry, source.read(entry))
                        with self.assertRaisesRegex(ValueError, 'Unsupported native drawing archive'):
                            load_snapshot(downgraded, include_feature_graph=True, include_graph_history=True)
                        # The unmodified file still decodes, independent of the
                        # attempted format downgrade on the copied test file.
                        reopened = load_snapshot(target, include_feature_graph=True)[-1]
                        self.assertEqual(reopened.feature_step(feature.id).parameters,
                                         candidate.feature_step(feature.id).parameters)

    def test_typed_position_invalidates_previous_review_and_checks_existing_annotations(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        owner = self._hosted_owner()
        graph, base, section, projection = with_views()
        graph, notes = stage(graph, base, [note('Reserved here', -65., 40.)])
        manager = owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        errors = []

        def typed_free():
            panel = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(panel, DrawingViewPositionDialog)
                self.assertIsNone(panel.gap)
                np.testing.assert_allclose((panel.x.value(), panel.y.value()),
                                           graph.results[section.id].offset, atol=.0005, rtol=0.)
                panel.x.setValue(-60.123)
                panel.y.setValue(-45.321)
                panel.numeric_preview.click()
                self.assertEqual(panel.selected.offset, (-60.123, -45.321))
                buttons = owner.operation_panel.hosted_buttons[2]
                ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertTrue(ok.isEnabled())
                panel.y.setValue(40.)
                self.assertFalse(ok.isEnabled())
                self.assertIsNone(panel.candidate)
                panel.accept()
                self.assertNotEqual(panel.result(), QtWidgets.QDialog.Accepted)
                panel.numeric_preview.click()
                self.assertFalse(ok.isEnabled())
                self.assertIn('outside every drawing view', panel.message.text())
                self.assertIs(manager.parametric_graph, graph)
                self.assertIn(notes.id, manager.parametric_graph.results)
                self.assertFalse(manager.graph_undo)
                panel.y.setValue(-45.321)
                panel.numeric_preview.click()
                self.assertTrue(ok.isEnabled())
                # Keyboard tracking is disabled: editing the text, before
                # spinbox parsing/focus-out, must still retire the prior review.
                panel.y.setFocus()
                panel.y.lineEdit().selectAll()
                QtTest.QTest.keyClicks(panel.y.lineEdit(), '-46.789')
                self.assertEqual(panel.y.value(), -45.321)
                self.assertFalse(ok.isEnabled())
                self.assertIsNone(panel.candidate)
                panel.numeric_preview.click()
                self.assertTrue(ok.isEnabled(), panel.message.text())
                self.assertEqual(panel.selected.offset, (-60.123, -46.789))
                ok.click()
            except BaseException as exc:
                errors.append(exc)
                panel.reject()

        QtCore.QTimer.singleShot(100, typed_free)
        accepted = position_drawing_view(owner, section.id)
        if errors:
            raise errors[0]
        self.assertTrue(accepted)
        linked = manager.parametric_graph
        self.assertEqual(linked.feature_step(section.id).parameters['destination'], [-60.123, -46.789])
        self.assertEqual(linked.results[notes.id].items[0].texts[0].caption, 'Reserved here')
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertIs(linked.latest_solid, graph.latest_solid)

        def typed_aligned():
            panel = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(panel.gap.value(), 15.)
                self.assertIsNone(panel.x)
                self.assertIsNone(panel.y)
                panel.gap.setValue(18.237)
                panel.numeric_preview.click()
                self.assertEqual(panel.candidate.feature_step(projection.id).parameters['gap'], 18.237)
                self.assertEqual(panel.selected.offset[1], 0.)
                self.assertEqual(panel.selected.child.frame, linked.results[projection.id].child.frame)
                buttons = owner.operation_panel.hosted_buttons[2]
                buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            except BaseException as exc:
                errors.append(exc)
                panel.reject()

        QtCore.QTimer.singleShot(100, typed_aligned)
        accepted = position_drawing_view(owner, projection.id)
        if errors:
            raise errors[0]
        self.assertTrue(accepted)
        current = manager.parametric_graph
        self.assertEqual(current.results[section.id].offset, (-60.123, -46.789))
        self.assertEqual(current.feature_step(projection.id).parameters['gap'], 18.237)
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.feature_step(projection.id).parameters['gap'], 15.)

    def test_switching_document_after_review_does_not_move_a_view_in_either_document(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        owner = self._hosted_owner()
        owner.documents = SimpleNamespace(current=object(), refresh=Mock())
        graph, _, section, _ = with_views()
        manager = owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        initial = owner.documents.current

        def decide(_owner, panel):
            panel.x.setValue(-60.)
            panel.y.setValue(-45.)
            panel.numeric_preview.click()
            self.assertIsNotNone(panel.candidate)
            owner.documents.current = object()
            panel.accept()
            return panel.result()

        with patch('UI.main.drawing_view_position.run_viewport_tool', side_effect=decide):
            self.assertFalse(position_drawing_view(owner, section.id))
        self.assertIsNot(owner.documents.current, initial)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertNotIn('destination', graph.feature_step(section.id).parameters)
        self.assertIn('drawing changed', owner.report_status.call_args.args[0])

    def test_detail_reposition_and_automatic_reset_leave_source_circle_and_old_format_intact(self):
        graph, base = drawing()
        detail = Feature.create('Hole detail', DRAWING_DETAIL_VIEW_KIND,
                                {'x': 4., 'y': -3., 'radius': 8., 'scale': '1:1'}, base.id)
        original = graph.inserting(len(graph.features), [detail])
        previous = original.results[detail.id]
        point = (-67.421, 42.275)
        args, position = drawing_view_offset_args(detail, previous, point, ((previous.parent, (0., 0.)),))
        moved = original.replacing(replace(detail, parameters=args))
        current = moved.results[detail.id]
        self.assertEqual(position, point)
        self.assertEqual(current.child_circle, (*point, 16.))
        self.assertEqual(current.parent_circle, previous.parent_circle)
        self.assertEqual(current.child.bounds, previous.child.bounds)
        self.assertEqual(current.child.body_id, previous.child.body_id)
        self.assertIs(moved.latest_solid, original.latest_solid)
        reset = moved.replacing(detail)
        self.assertEqual(reset.results[detail.id].offset, previous.offset)
        self.assertEqual(sheet_svg(reset, base.id), sheet_svg(original, base.id))
        with TemporaryDirectory() as work:
            output = Path(work) / 'automatic.fcad'
            save_snapshot(output, reset.latest_solid, [], [], feature_graph=reset)
            with ZipFile(output) as package:
                descriptor = json.loads(package.read('manifest.json'))
                self.assertEqual(descriptor['version'], 144)
            loaded = load_snapshot(output, include_feature_graph=True)[-1]
            self.assertNotIn('destination', loaded.feature_step(detail.id).parameters)

    def test_editing_native_section_cut_keeps_manual_position_association(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        owner = self._hosted_owner()
        previous, _, section, _ = with_views()
        step = replace(section, parameters={**section.parameters, 'destination': [-65., -38.]})
        graph = previous.replacing(step)
        manager = owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        errors = []

        def adjust_cut():
            panel = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(panel.objectName(), 'drawingSectionView')
                station = panel.findChild(QtWidgets.QDoubleSpinBox, 'drawingSectionStation')
                self.assertEqual(station.value(), -3.)
                station.setValue(-2.5)
                next(control for control in panel.findChildren(QtWidgets.QPushButton)
                     if control.text() == 'Preview').click()
                buttons = owner.operation_panel.hosted_buttons[2]
                ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertTrue(ok.isEnabled(), [label.text() for label in panel.findChildren(QtWidgets.QLabel)])
                self.assertIs(manager.parametric_graph, graph)
                ok.click()
            except BaseException as exc:
                errors.append(exc)
                panel.reject()

        QtCore.QTimer.singleShot(100, adjust_cut)
        changed = open_drawing_child(owner, section=True, edit_id=step.id)
        if errors:
            raise errors[0]
        self.assertTrue(changed)
        current = manager.parametric_graph
        self.assertEqual(current.feature_step(step.id).parameters, {**step.parameters, 'station': -2.5})
        self.assertEqual(current.results[step.id].offset, (-65., -38.))
        self.assertNotEqual(current.results[step.id].cut_line, graph.results[step.id].cut_line)
        self.assertIs(current.latest_solid, graph.latest_solid)
        self.assertEqual(len(manager.graph_undo), 1)

    def test_actual_timeline_position_command_is_shift_safe_and_undoes_one_view_per_operation(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        self.assertEqual(self.app.platformName(), 'xcb')
        with TemporaryDirectory() as work:
            settings = QtCore.QSettings(str(Path(work) / 'prefs.ini'), QtCore.QSettings.IniFormat)
            window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings', return_value=settings):
                owner = LayoutManager(window, pane)
            window.setCentralWidget(pane)
            desktop = window.screen().availableGeometry()
            window.resize(min(1200, desktop.width() - 24), min(800, desktop.height() - 24))
            window.move(desktop.topLeft() + QtCore.QPoint(8, 8))
            window.show()
            owner.shell_language.locale = 'Russian'
            self.app.processEvents()
            graph, base, section, projection = with_views()
            manager = owner.action_manager
            manager.install_parametric_graph(graph, reset_history=True)
            errors = []

            def choose(menu, _position):
                item = next(action for action in menu.actions() if action.objectName() == 'timelinePositionDrawingView')
                self.assertTrue(item.isEnabled())
                return item

            def review(feature, point, *, cancel=False, automatic=False):
                launch = manager.parametric_graph
                result = launch.results[feature.id]
                expected = []

                def drive():
                    dialog = owner.panel_inputs.active_dialog
                    try:
                        self.assertIsInstance(dialog, DrawingViewPositionDialog)
                        self.assertEqual(dialog.windowTitle(), 'Разместить вид на листе…')
                        self.assertFalse(dialog.isWindow())
                        self.assertEqual(tuple(dialog.view.offset), result.offset)
                        self.assertIs(dialog.view.child, result.child)
                        buttons = owner.operation_panel.hosted_buttons[2]
                        ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
                        self.assertFalse(ok.isEnabled())
                        if automatic:
                            dialog.reset.click()
                        else:
                            # Reject the base center, then select an actual native sheet position.
                            pointer(dialog.paper, (0., 0.))
                            self.assertFalse(ok.isEnabled())
                            samples = []
                            dialog.paper.paperPicked.connect(samples.append)
                            pointer(dialog.paper, point)
                            self.assertEqual(len(samples), 1)
                            expected.append(drawing_view_offset_args(feature, result, samples[0], dialog.peers)[1])
                        self.assertTrue(ok.isEnabled(), dialog.message.text())
                        self.assertIs(manager.parametric_graph, launch)
                        self.assertIsNotNone(dialog.selected)
                        # Crossing the canvas after clicking does not change the selected preview.
                        selected = dialog.selected.offset
                        with patch.object(dialog, 'prepare', side_effect=AssertionError('hover rebuilt model')):
                            pointer(dialog.paper, (5., -18.), move=True)
                        self.assertEqual(dialog.selected.offset, selected)
                        if cancel:
                            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        else:
                            ok.click()
                    except BaseException as exc:
                        errors.append(exc)
                        dialog.reject()

                QtCore.QTimer.singleShot(100, drive)
                if feature.id == section.id and not automatic:
                    index = next(i for i, step in enumerate(launch.features) if step.id == feature.id)
                    with patch.object(owner, 'execute_timeline_menu', side_effect=choose):
                        owner.parametric_context_menu(index, QtCore.QPoint())
                else:
                    self.assertEqual(position_drawing_view(owner, feature.id), not cancel, errors)
                if errors:
                    raise errors[0]
                if cancel:
                    self.assertIs(manager.parametric_graph, launch)
                elif expected:
                    self.assertEqual(manager.parametric_graph.results[feature.id].offset, expected[0])

            try:
                review(section, (-64., 40.), cancel=True)
                self.assertFalse(manager.graph_undo)
                review(section, (-64., 40.))
                first = manager.parametric_graph
                self.assertEqual(len(manager.graph_undo), 1)
                self.assertEqual(first.results[section.id].cut_line, graph.results[section.id].cut_line)
                self.assertIs(first.latest_solid, graph.latest_solid)
                self.assertIn('destination', first.feature_step(section.id).parameters)
                review(projection, (65., -40.))
                next_graph = manager.parametric_graph
                self.assertEqual(next_graph.results[projection.id].offset[1], 0.)
                self.assertEqual(next_graph.results[section.id].offset, first.results[section.id].offset)
                self.assertEqual(len(manager.graph_undo), 2)
                review(section, (0., 0.), automatic=True)
                self.assertNotIn('destination', manager.parametric_graph.feature_step(section.id).parameters)
                self.assertEqual(manager.parametric_graph.results[section.id].offset, graph.results[section.id].offset)
                self.assertEqual(len(manager.graph_undo), 3)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.results[section.id].offset, first.results[section.id].offset)
                self.assertTrue(manager.undo_solid())
                self.assertEqual(manager.parametric_graph.results[projection.id].offset, graph.results[projection.id].offset)
            finally:
                owner.recovery.timer.stop()
                window.removeEventFilter(owner.recovery)
                self.app.processEvents()
                owner.plotter.close()
                window.close()


del _fixture
