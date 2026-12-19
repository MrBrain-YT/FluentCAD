"""Transactional multi-projection, timeline edits, and reviewed SVG output."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.drawing_base_view_dialog import DrawingBaseViewDialog
from UI.main.drawing_from_design import (add_projected_drawing_view, edit_base_drawing_view, export_drawing_svg,
                                         update_drawing_views)
from UI.main.drawing_svg_dialog import DrawingSvgDialog
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND, PLACEMENTS
from UI.model.drawing_svg import NS, drawing_svg, write_drawing_svg
from UI.model.feature_graph import Feature
from test_drawing_base_view import stock
from test_sheet_bend_relief import StraightBendReliefDockTests as _Fixture


def model():
    graph, seed, body = stock()
    base = Feature.create('Front', DRAWING_BASE_VIEW_KIND,
                          {'body_id': body, 'orientation': 'front', 'scale': '1:2'}, seed.id)
    return graph.inserting(len(graph.features), [base]), base


class ExactDrawingSvgTest(unittest.TestCase):
    def test_closed_ellipse_and_trimmed_ellipse_preserve_radii_axis_and_large_arc(self):
        graph, base = model()
        view = graph.results[base.id]
        local = cad.Plane(origin=(0., 0., 0.), x_dir=(1., 1., 0.), z_dir=(0., 0., 1.))
        loop = cad.Edge.make_ellipse(8., 4., local)
        arc = cad.Edge.make_ellipse(8., 4., local, 15., 240.)
        revised = replace(view, visible=(loop, arc), bounds=(-8., 8., -8., 8.))
        xml = ET.fromstring(drawing_svg(revised, ()))
        element = xml.find(".//s:g[@id='base']/s:ellipse", NS)
        self.assertEqual(element.attrib['rx'], '4')
        self.assertEqual(element.attrib['ry'], '2')
        self.assertEqual(element.attrib['transform'], 'rotate(45 0 0)')
        path = xml.find(".//s:g[@id='base']/s:path", NS).get('d')
        self.assertIn(' A 4 2 45 1 1 ', path)

    def test_writer_removes_staged_file_on_review_failure(self):
        with TemporaryDirectory() as loc:
            target = Path(loc, 'output.svg')
            target.write_bytes(b'old')

            def refuse():
                raise ValueError('destination changed')

            with self.assertRaisesRegex(ValueError, 'destination changed'):
                write_drawing_svg(target, b'new', refuse)
            self.assertEqual(target.read_bytes(), b'old')
            self.assertEqual(list(Path(loc).iterdir()), [target])


class DrawingReviewWorkflowTest(unittest.TestCase):
    _hosted_owner = _Fixture._hosted_owner

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_four_projected_views_are_one_edit_with_single_undo_and_editable_base(self):
        owner = self._hosted_owner()
        manager = owner.action_manager
        graph, base = model()
        manager.install_parametric_graph(graph, reset_history=True)
        errors = []

        def project(mode):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(dialog.objectName(), 'drawingProjectedView')
                self.assertFalse(dialog.isWindow())
                preview = dialog.findChild(QtWidgets.QPushButton, 'previewDrawingProjections')
                for direction in PLACEMENTS:
                    dialog.findChild(QtWidgets.QCheckBox, f'drawingProjection-{direction}').setChecked(True)
                box = owner.operation_panel.hosted_buttons[2]
                ok = box.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertFalse(ok.isEnabled())
                preview.click()
                self.assertTrue(ok.isEnabled())
                gap = dialog.findChild(QtWidgets.QDoubleSpinBox, 'drawingProjectionGap')
                gap.setValue(20.)
                self.assertFalse(ok.isEnabled())
                preview.click()
                self.assertTrue(ok.isEnabled())
                self.assertIs(manager.parametric_graph, graph)
                if mode == 'apply':
                    ok.click()
                else:
                    box.button(QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        for mode in ('cancel', 'apply'):
            QtCore.QTimer.singleShot(0, lambda mode=mode: project(mode))
            self.assertEqual(add_projected_drawing_view(owner), mode == 'apply')
            self.assertFalse(errors)
        active = manager.parametric_graph
        children = [f for f in active.features if f.kind == DRAWING_PROJECTED_VIEW_KIND]
        self.assertEqual(len(children), 4)
        self.assertEqual({s.parameters['placement'] for s in children}, set(PLACEMENTS))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(all(active.results[step.id].parent is active.results[base.id] for step in children))
        self.assertIs(active.latest_solid, graph.latest_solid)

        def edit():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, DrawingBaseViewDialog)
                self.assertFalse(dialog.isWindow())
                dialog.scale.setCurrentIndex(dialog.scale.findData('1:1'))
                dialog.preview_button.click()
                self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
                owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, edit)
        self.assertTrue(edit_base_drawing_view(owner, base.id))
        self.assertFalse(errors)
        updated = manager.parametric_graph
        self.assertEqual(updated.results[base.id].scale, '1:1')
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(all(updated.results[step.id].parent is updated.results[base.id] for step in children))
        before = updated.results[base.id]
        self.assertTrue(update_drawing_views(owner))
        self.assertNotEqual(id(updated.results[base.id]), id(before))
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(all(updated.results[step.id].parent is updated.results[base.id] for step in children))

    def test_drawing_export_review_is_bound_to_active_sheet_and_exact_destination(self):
        owner = self._hosted_owner()
        manager = owner.action_manager
        graph, _ = model()
        manager.install_parametric_graph(graph, reset_history=True)
        owner.documents = Mock()
        active = owner.documents.current
        errors = []

        with TemporaryDirectory() as folder:
            target = Path(folder, 'sheet.svg')
            target.write_bytes(b'original')
            mode = 'cancel'

            def finish():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertEqual(dialog.objectName(), 'drawingSvgOverwrite')
                    self.assertFalse(dialog.isWindow())
                    self.assertEqual(dialog.findChild(QtWidgets.QListWidget).item(0).text(), str(target))
                    buttons = owner.operation_panel.hosted_buttons[2]
                    if mode == 'cancel':
                        buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
                        return
                    if mode == 'race':
                        target.unlink()
                        target.write_bytes(b'changed elsewhere')
                    next(button for button in buttons.buttons() if buttons.buttonRole(button) == QtWidgets.QDialogButtonBox.AcceptRole).click()
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            def fake_picker(dialog):
                self.assertEqual(dialog.acceptMode(), QtWidgets.QFileDialog.AcceptMode.AcceptSave)
                QtCore.QTimer.singleShot(0, finish)
                return QtWidgets.QDialog.Accepted

            def review():
                panel = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(panel, DrawingSvgDialog)
                    self.assertFalse(panel.isWindow())
                    panel.preview_button.click()
                    self.assertTrue(panel.ok.isEnabled(), panel.message.text())
                    if mode == 'switch':
                        owner.documents.current = Mock()
                    owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
                except BaseException as exc:
                    errors.append(exc)
                    if panel is not None:
                        panel.reject()

            for mode in ('switch', 'cancel', 'race', 'apply'):
                owner.documents.current = active
                with (patch.object(QtWidgets.QFileDialog, 'exec', fake_picker),
                      patch.object(QtWidgets.QFileDialog, 'selectedFiles', return_value=[str(target)])):
                    QtCore.QTimer.singleShot(0, review)
                    self.assertEqual(export_drawing_svg(owner), mode == 'apply', errors)
                self.assertFalse(errors)
                if mode in ('switch', 'cancel'):
                    self.assertEqual(target.read_bytes(), b'original')
                if mode == 'race':
                    self.assertEqual(target.read_bytes(), b'changed elsewhere')
                if mode == 'apply':
                    self.assertIsNotNone(ET.fromstring(target.read_bytes()).find(".//s:g[@id='base']", NS))
                self.assertEqual(list(Path(folder).iterdir()), [target])
                self.assertIs(manager.parametric_graph, graph)
                self.assertFalse(manager.graph_undo)


del _Fixture
