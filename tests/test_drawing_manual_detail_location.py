"""Paper positions are independent of exact detail clipping and source scale."""

from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from test_drawing_child_paper_pick import drawing, pointer
from test_sheet_bend_relief import StraightBendReliefDockTests as _fixture
from UI.main.drawing_annotation_canvas import DrawingAnnotationCanvas
from UI.main.drawing_child_dialog import open_drawing_child
from UI.main.drawing_sheet_dialog import sheet_svg
from UI.model.drawing_detail_view import DRAWING_DETAIL_VIEW_KIND, MANUAL_DETAIL_DESTINATION, detail_destination_circle
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND
from UI.model.drawing_svg import NS
from UI.model.feature_graph import Feature, RebuildError
from UI.model.snapshot import load_snapshot, save_snapshot


def record(parent, destination=None):
    args = {'x': 4., 'y': -3., 'radius': 8., 'scale': '1:1'}
    if destination is not None:
        args[MANUAL_DETAIL_DESTINATION] = list(destination)
    return Feature.create('Enlarged hole', DRAWING_DETAIL_VIEW_KIND, args, parent.id)


class DrawingManualDetailLocationTest(unittest.TestCase):
    _hosted_owner = _fixture._hosted_owner

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_curves_are_identical_when_only_sheet_destination_changes(self):
        graph, base = drawing()
        detail = record(base)
        automatic = graph.inserting(len(graph.features), [detail])
        previous = automatic.results[detail.id]
        manual = automatic.replacing(replace(detail, parameters={**detail.parameters, 'destination': [-60., 35.]}))
        relocated = manual.results[detail.id]
        self.assertNotEqual(relocated.offset, previous.offset)
        self.assertEqual(relocated.offset, (-60., 35.))
        self.assertEqual(relocated.child_circle, (-60., 35., 16.))
        self.assertEqual(relocated.parent_circle, previous.parent_circle)
        self.assertEqual(relocated.child.bounds, previous.child.bounds)
        for before, after in zip(previous.child.visible, relocated.child.visible, strict=True):
            self.assertEqual(before.geom_type, after.geom_type)
            np.testing.assert_allclose([tuple(before.position_at(t)) for t in (0., .3, .7, 1.)],
                                       [tuple(after.position_at(t)) for t in (0., .3, .7, 1.)], atol=1e-8)
        hole, = [curve for curve in relocated.child.visible if curve.geom_type == cad.GeomType.CIRCLE]
        self.assertAlmostEqual(hole.radius, 3.5)
        np.testing.assert_allclose(tuple(hole.arc_center), (38., 14., 0.))
        source = ET.fromstring(sheet_svg(manual, base.id))
        self.assertEqual(source.find(".//s:g[@id='detail']", NS).get('transform'), 'translate(-60 35)')
        self.assertIs(manual.latest_solid, graph.latest_solid)
        self.assertEqual(automatic.feature_step(detail.id).parameters, detail.parameters)

    def test_rejects_bad_coordinates_and_occupied_peer_footprints(self):
        graph, base = drawing()
        projected = Feature.create('Right projection', DRAWING_PROJECTED_VIEW_KIND,
                                   {'placement': 'right', 'gap': 12.}, base.id)
        built = graph.inserting(len(graph.features), [projected])
        peer = built.results[projected.id]
        parent = built.results[base.id]
        for point, reason in (((0., 0.), 'overlaps'), ((135., 0.), 'fit'), ((-60., 90.), 'fit'),
                              ((True, 30.), 'finite'), ((float('nan'), 0.), 'finite'), ((5.,), 'finite')):
            with self.subTest(point=point), self.assertRaisesRegex(ValueError, reason):
                detail_destination_circle(parent, '1:1', 8., point, ((peer.child, peer.offset),))
        with self.assertRaisesRegex(ValueError, 'overlaps'):
            detail_destination_circle(parent, '1:1', 8., peer.offset, ((peer.child, peer.offset),))
        with self.assertRaisesRegex(RebuildError, 'overlaps'):
            built.inserting(len(built.features), [record(base, (0., 0.))])
        self.assertEqual(detail_destination_circle(parent, '1:1', 8., (-60., 35.),
                                                   ((peer.child, peer.offset),)), (-60., 35., 16.))
        self.assertNotIn(DRAWING_DETAIL_VIEW_KIND, tuple(step.kind for step in built.features))

    def test_only_manual_destination_archives_need_the_new_version_active_undo_or_redo(self):
        graph, base = drawing()
        automatic = graph.inserting(len(graph.features), [record(base)])
        detail = record(base, (-60., 35.))
        manual = graph.inserting(len(graph.features), [detail])
        cases = ((automatic, None, False), (manual, None, True),
                 (automatic, {'undo': [manual.to_data()], 'redo': []}, True),
                 (automatic, {'undo': [], 'redo': [manual.to_data()]}, True))
        with TemporaryDirectory() as work:
            for index, (candidate, history, v611) in enumerate(cases):
                with self.subTest(index=index):
                    target = Path(work) / f'detail-{index}.fcad'
                    save_snapshot(target, candidate.latest_solid, [], [], feature_graph=candidate,
                                  **({'graph_history': history} if history is not None else {}))
                    with ZipFile(target) as archive:
                        manifest = json.loads(archive.read('manifest.json'))
                        self.assertEqual(manifest['version'] == 611, v611)
                    *_, restored, loaded_history = load_snapshot(target, include_feature_graph=True,
                                                                  include_graph_history=True)
                    if candidate is manual:
                        self.assertEqual(restored.results[detail.id].offset, (-60., 35.))
                    else:
                        self.assertNotIn(MANUAL_DETAIL_DESTINATION, restored.features[-1].parameters)
                    if history is not None:
                        key, = [direction for direction in ('undo', 'redo') if history[direction]]
                        self.assertEqual(loaded_history[key][0]['features'][-1]['parameters']['destination'], [-60., 35.])

    def test_hosted_manual_detail_follows_pointer_then_saves_exact_paper_position_once(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        self.assertEqual(self.app.platformName(), 'xcb')
        owner = self._hosted_owner()
        manager = owner.action_manager
        desktop = owner.window.screen().availableGeometry()
        owner.window.resize(min(owner.window.width(), desktop.width() - 24),
                            min(owner.window.height(), desktop.height() - 24))
        owner.window.move(desktop.topLeft() + QtCore.QPoint(8, 8))
        self.app.processEvents()
        graph, base = drawing()
        projected = Feature.create('Right projection', DRAWING_PROJECTED_VIEW_KIND,
                                   {'placement': 'right', 'gap': 12.}, base.id)
        graph = graph.inserting(len(graph.features), [projected])
        related = graph.results[projected.id]
        manager.install_parametric_graph(graph, reset_history=True)
        errors, expected = [], []

        def drive(apply):
            panel = owner.panel_inputs.active_dialog
            try:
                self.assertEqual(panel.objectName(), 'drawingDetailView')
                self.assertFalse(panel.isWindow())
                canvas = panel.findChild(DrawingAnnotationCanvas, 'drawingChildPaper')
                scroll = canvas.parentWidget()
                while scroll is not None and not isinstance(scroll, QtWidgets.QScrollArea):
                    scroll = scroll.parentWidget()
                if scroll is not None:
                    scroll.ensureWidgetVisible(canvas, 0, 0)
                    self.app.processEvents()
                self.assertTrue(canvas.isVisible())
                for name, value in (('drawingDetailX', 4.), ('drawingDetailY', -3.)):
                    panel.findChild(QtWidgets.QDoubleSpinBox, name).setValue(value)
                scale = panel.findChild(QtWidgets.QComboBox, 'drawingDetailScale')
                scale.setCurrentIndex(scale.findData('1:1'))
                switch = panel.findChild(QtWidgets.QCheckBox, 'drawingDetailManual')
                switch.click()
                select = panel.findChild(QtWidgets.QCheckBox, 'drawingDetailDestinationPick')
                select.click()
                if scroll is not None:
                    self.app.processEvents()
                    scroll.ensureWidgetVisible(canvas, 0, 0)
                    self.app.processEvents()
                self.assertTrue(select.isChecked())
                self.assertEqual(len(canvas.views), 2)
                pointer(canvas, related.offset)
                self.assertTrue(select.isChecked())
                self.assertIn('overlaps', ' '.join(label.text() for label in panel.findChildren(QtWidgets.QLabel)))
                pointer(canvas, (144., 91.))
                self.assertTrue(select.isChecked())
                self.assertIn('does not fit', ' '.join(label.text() for label in panel.findChildren(QtWidgets.QLabel)))
                self.assertTrue(canvas.visibleRegion().contains(canvas.screen_at((-60., 35.)).toPoint()))
                # QTest click positions do not move the OS cursor. Move to
                # a distinct point first so re-opening still emits MouseMove.
                pointer(canvas, (-50., 42.), move=True)
                samples = []
                canvas.paperHovered.connect(samples.append)
                hovered = pointer(canvas, (-60., 35.), move=True)
                self.assertTrue(samples)
                self.assertEqual(len(canvas.circles), 2)
                tolerance = 1. / canvas._scale()
                np.testing.assert_allclose(samples[-1], hovered, rtol=0., atol=tolerance)
                np.testing.assert_allclose(canvas.circles[1], (*samples[-1], 16.))
                emitted = []
                canvas.paperPicked.connect(emitted.append)
                clicked = pointer(canvas, (-60., 35.))
                self.assertFalse(select.isChecked())
                sampled, = emitted
                np.testing.assert_allclose(sampled, clicked, rtol=0., atol=tolerance)
                expected[:] = [round(value, 3) for value in sampled]
                np.testing.assert_allclose(canvas.circles[1], (*expected, 16.))
                buttons = owner.operation_panel.hosted_buttons[2]
                ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertFalse(ok.isEnabled())
                next(b for b in panel.findChildren(QtWidgets.QPushButton) if b.text() == 'Preview').click()
                self.assertTrue(ok.isEnabled(), [label.text() for label in panel.findChildren(QtWidgets.QLabel)])
                self.assertEqual(len(canvas.views), 3)
                self.assertIs(manager.parametric_graph, graph)
                self.assertFalse(manager.graph_undo)
                buttons.button(QtWidgets.QDialogButtonBox.Ok if apply else QtWidgets.QDialogButtonBox.Cancel).click()
            except BaseException as exc:
                errors.append(exc)
                panel.reject()

        for apply in (False, True):
            QtCore.QTimer.singleShot(100, lambda: drive(apply))
            result = open_drawing_child(owner, section=False)
            if errors:
                raise errors[0]
            self.assertEqual(result, apply)
            if not apply:
                self.assertIs(manager.parametric_graph, graph)
        active = manager.parametric_graph
        detail = active.features[-1]
        self.assertEqual(detail.parameters['destination'], expected)
        self.assertEqual(active.results[detail.id].child_circle, (*expected, 16.))
        self.assertIs(active.latest_solid, graph.latest_solid)
        self.assertEqual(len(manager.graph_undo), 1)

        def edit():
            panel = owner.panel_inputs.active_dialog
            try:
                fields = [panel.findChild(QtWidgets.QDoubleSpinBox, 'drawingDetailDestination' + axis)
                          for axis in ('X', 'Y')]
                self.assertEqual([field.value() for field in fields], expected)
                self.assertTrue(panel.findChild(QtWidgets.QCheckBox, 'drawingDetailManual').isChecked())
                for field, value in zip(fields, (-75., -44.), strict=True):
                    field.setValue(value)
                ok = owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok)
                self.assertFalse(ok.isEnabled())
                next(b for b in panel.findChildren(QtWidgets.QPushButton) if b.text() == 'Preview').click()
                self.assertTrue(ok.isEnabled())
                self.assertIs(manager.parametric_graph, active)
                ok.click()
            except BaseException as exc:
                errors.append(exc)
                panel.reject()

        QtCore.QTimer.singleShot(100, edit)
        changed = open_drawing_child(owner, section=False, edit_id=detail.id)
        if errors:
            raise errors[0]
        self.assertTrue(changed)
        relocated = manager.parametric_graph
        self.assertEqual(relocated.results[detail.id].child_circle, (-75., -44., 16.))
        self.assertEqual(relocated.results[detail.id].child.bounds, active.results[detail.id].child.bounds)
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.results[detail.id].child_circle, (*expected, 16.))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(detail.id, manager.parametric_graph.results)


del _fixture
