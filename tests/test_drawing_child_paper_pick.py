"""Actual paper-pointer coordinates at a non-1:1 parent scale."""

import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

from test_sheet_bend_relief import StraightBendReliefDockTests as fixture
from test_zz_drawing_annotations import source_parameters
from UI.main.drawing_annotation_canvas import DrawingAnnotationCanvas
from UI.main.drawing_child_dialog import open_drawing_child
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_detail_view import DRAWING_DETAIL_VIEW_KIND
from UI.model.drawing_section_view import DRAWING_SECTION_VIEW_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def drawing():
    box = cad.Solid.make_box(60., 40., 5.)
    bores = [cad.Solid.make_cylinder(radius, 5., cad.Plane(origin=(x, y, 0.)))
             for x, y, radius in ((38., 14., 3.5), (9., 29., 2.))]
    plate = Feature.create('Asymmetric plate', 'frozen_body', source_parameters(box.cut(*bores).solids()[0]))
    graph = FeatureGraph([plate])
    base = Feature.create('Half-size top', DRAWING_BASE_VIEW_KIND,
                          {'body_id': graph.body_names[plate.id][0], 'orientation': 'top', 'scale': '1:2'}, plate.id)
    return graph.inserting(1, (base,)), base


def pointer(canvas, coordinate, *, move=False):
    screen = canvas.screen_at(coordinate).toPoint()
    if move:
        QtTest.QTest.mouseMove(canvas, screen)
        QtTest.QTest.qWait(50)
    else:
        QtTest.QTest.mouseClick(canvas, QtCore.Qt.LeftButton, pos=screen)
    return canvas.paper_from(screen)


class DrawingChildPaperPickTest(unittest.TestCase):
    _hosted_owner = fixture._hosted_owner

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        self.assertEqual(self.app.platformName(), 'xcb')
        self.owner = self._hosted_owner()
        self.graph, self.base = drawing()
        self.owner.action_manager.install_parametric_graph(self.graph, reset_history=True)
        self.errors = []

    def drive(self, callback, *, section, apply):
        def delegate():
            panel = self.owner.panel_inputs.active_dialog
            try:
                self.assertFalse(panel.isWindow())
                canvas = panel.findChild(DrawingAnnotationCanvas, 'drawingChildPaper')
                self.assertTrue(canvas.isVisible())
                self.assertGreater(canvas.width(), 50)
                scroll = canvas.parentWidget()
                while scroll is not None and not isinstance(scroll, QtWidgets.QScrollArea):
                    scroll = scroll.parentWidget()
                if scroll is not None:
                    scroll.ensureWidgetVisible(canvas, 0, 0)
                    self.app.processEvents()
                buttons = self.owner.operation_panel.hosted_buttons[2]
                key = QtWidgets.QDialogButtonBox.Ok if apply else QtWidgets.QDialogButtonBox.Cancel
                ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
                callback(panel, canvas, ok)
                self.assertIs(self.owner.action_manager.parametric_graph, self.graph)
                self.assertFalse(self.owner.action_manager.graph_undo)
                buttons.button(key).click()
            except BaseException as exc:
                self.errors.append(exc)
                panel.reject()

        QtCore.QTimer.singleShot(100, delegate)
        changed = open_drawing_child(self.owner, section=section)
        if self.errors:
            raise self.errors[0]
        self.assertEqual(changed, apply)

    def test_detail_centre_and_rim_hover_anchored_paper_values_clip_the_intended_native_hole(self):
        expected = []
        def inspect(panel, canvas, ok):
            button = panel.findChild(QtWidgets.QCheckBox, 'drawingDetailCentreAndRim')
            scale = panel.findChild(QtWidgets.QComboBox, 'drawingDetailScale')
            scale.setCurrentIndex(scale.findData('1:1'))
            radius = panel.findChild(QtWidgets.QDoubleSpinBox, 'drawingDetailRadius')
            button.click()
            pointer(canvas, (24., 0.))
            self.assertTrue(button.isChecked())
            self.assertFalse(canvas.lines)
            measured = tuple(round(v, 3) for v in pointer(canvas, (4., -3.)))
            self.assertEqual(len(canvas.lines), 2)
            radius.setValue(9.)
            self.assertFalse(button.isChecked())
            self.assertEqual(canvas.circles, ((0., 0., 9.),))
            radius.setValue(8.)
            button.click()
            pointer(canvas, (4., -3.))
            pointer(canvas, (4., -3.))
            self.assertTrue(button.isChecked())
            self.assertEqual(radius.value(), 8.)
            first = pointer(canvas, (10., 5.), move=True)
            self.assertGreater(canvas.circles[0][2], 8.)
            np.testing.assert_array_equal(canvas.circles[0][:2], measured)
            label_at = canvas.labels[0][1]
            pointer(canvas, (10., 3.), move=True)
            self.assertEqual(canvas.labels[0][1], label_at)
            pick = pointer(canvas, (10., 5.))
            calculated = round(math.dist(measured, pick), 3)
            self.assertAlmostEqual(math.dist(measured, first), calculated, places=2)
            self.assertEqual(radius.value(), calculated)
            self.assertFalse(button.isChecked())
            self.assertFalse(ok.isEnabled())
            expected[:] = [*measured, calculated]
            next(b for b in panel.findChildren(QtWidgets.QPushButton) if b.text() == 'Preview').click()
            self.assertTrue(ok.isEnabled())

        self.drive(inspect, section=False, apply=False)
        self.assertIs(self.owner.action_manager.parametric_graph, self.graph)
        self.drive(inspect, section=False, apply=True)
        manager = self.owner.action_manager
        result = manager.parametric_graph
        step = result.features[-1]
        self.assertEqual(step.kind, DRAWING_DETAIL_VIEW_KIND)
        self.assertEqual([step.parameters[key] for key in ('x', 'y', 'radius')], expected)
        view = result.results[step.id]
        radius = expected[-1] * 2.
        self.assertAlmostEqual(view.child_circle[-1], radius)
        px, py = 30. + 2. * expected[0], 20. + 2. * expected[1]
        np.testing.assert_allclose(view.child.bounds, (px - radius, px + radius, py - radius, py + radius))
        hole, = [edge for edge in view.child.visible if edge.geom_type == cad.GeomType.CIRCLE]
        np.testing.assert_allclose(tuple(hole.arc_center), (38., 14., 0.), atol=1e-8)
        self.assertAlmostEqual(hole.radius, 3.5)
        self.assertEqual(len(manager.graph_undo), 1)
        with TemporaryDirectory() as work:
            path = Path(work) / 'detail.fcad'
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(loaded.results[step.id].parent_circle, view.parent_circle)

    def test_horizontal_and_vertical_station_use_paper_mm_and_preserve_draft_on_reject(self):
        observed = []
        def pick(axis_value, remember=False):
            def inspect(panel, canvas, ok):
                axis = panel.findChild(QtWidgets.QComboBox, 'drawingSectionAxis')
                axis.setCurrentIndex(axis.findData(axis_value))
                button = panel.findChild(QtWidgets.QCheckBox, 'drawingChildPointPick')
                field = panel.findChild(QtWidgets.QDoubleSpinBox, 'drawingSectionStation')
                button.click()
                pointer(canvas, (25., -3.))
                self.assertTrue(button.isChecked())
                self.assertEqual(field.value(), 0.)
                measured = pointer(canvas, (4., -3.))
                station = round(measured[1 if axis_value == 'horizontal' else 0], 3)
                self.assertEqual(field.value(), station)
                self.assertFalse(button.isChecked())
                self.assertFalse(ok.isEnabled())
                mark, = canvas.lines
                index = 1 if axis_value == 'horizontal' else 0
                self.assertEqual((mark[0][index], mark[1][index]), (station, station))
                next(b for b in panel.findChildren(QtWidgets.QPushButton) if b.text() == 'Preview').click()
                self.assertTrue(ok.isEnabled(), [label.text() for label in panel.findChildren(QtWidgets.QLabel)])
                if remember:
                    observed.append(station)
            return inspect

        self.drive(pick('vertical'), section=True, apply=False)
        self.drive(pick('horizontal', True), section=True, apply=True)
        manager = self.owner.action_manager
        committed = manager.parametric_graph
        step = committed.features[-1]
        self.assertEqual(step.kind, DRAWING_SECTION_VIEW_KIND)
        self.assertEqual(step.parameters, {'axis': 'horizontal', 'station': observed[0], 'side': 1})
        view = committed.results[step.id]
        self.assertTrue(view.hatch)
        # Through-hole side walls appear at the exact intersection with the
        # model plane y = midpoint + paper station / 0.5.
        y = 20. + 2. * observed[0]
        extent = math.sqrt(3.5**2 - (y - 14.)**2)
        stations = [edge.start_point().X for edge in view.child.visible if edge.geom_type == cad.GeomType.LINE
                    and abs(edge.start_point().X - edge.end_point().X) < 1e-8]
        for x in (38. - extent, 38. + extent):
            self.assertTrue(any(abs(x - coordinate) < 1e-6 for coordinate in stations), (x, stations))
        self.assertEqual(len(manager.graph_undo), 1)


del fixture
