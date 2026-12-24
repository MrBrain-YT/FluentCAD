"""Export the real saved historical sketch without entering edit or rolling its model."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import ezdxf
import numpy as np
import pyvista as pv
from OCP.TopoDS import TopoDS
from PySide6 import QtCore, QtWidgets

import test_timeline_reference_ui
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.curve_spans import curve_interval
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.nurbs import periodic_nurbs_edge
from UI.model.sketch_dxf import _exact_dxf_spline, export_sketch_dxf


def sketch_graph():
    stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 12, 14]})
    plane = Feature.create('Vertical plane', 'datum_plane',
                           {'origin': [40, 50, 60], 'x_dir': [0, 1, 0], 'normal': [1, 0, 0]})
    picked = Feature.create('Exact historical piece', 'planar_sketch', {
        'points': {'a': [0, 0], 'b': [3, 0], 'c': [3, 3], 'point': [23, 7]},
        'entities': [
            {'type': 'nurbs', 'points': ['a', 'b', 'c'], 'degree': 2, 'knots': [0, 0, 0, 1, 1, 1],
             'weights': [1, math.sqrt(.5), 1], 'construction': True},
            *[{'type': 'circle', 'center': [11, 7], 'radius': radius} for radius in (3, 6)],
        ]}, plane.id)
    future = Feature.create('Future rectangle', 'rectangle_sketch', {'width': 25, 'height': 15}, plane.id)
    return picked, FeatureGraph([stock, plane, picked, future])


class HistorySketchDXFTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_rolled_back_context_exports_selected_exact_geometry(self):
        owner, _, _ = test_timeline_reference_ui.TimelineReferenceTest.layout(self)
        sketch, graph = sketch_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 480))
        self.addCleanup(plotter.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.plotter = plotter
        owner.model_browser = ModelBrowser(owner.window)
        owner.report_status = Mock()
        manager.install_parametric_graph(graph)
        manager.document_units = 'in'
        manager.timeline_callback = owner.refresh_timeline
        owner.refresh_timeline()
        plotter.show(auto_close=False)
        owner.move_history_marker(3)
        preview = owner.timeline_preview
        self.addCleanup(preview.close)
        self.assertIsNotNone(preview)
        pose = tuple(tuple(item) for item in plotter.camera_position)
        before = graph.to_data()
        selection = manager.project_selection.keys()
        pending = []
        owner.execute_timeline_menu = lambda menu, _position: pending.append(menu)

        def action(row):
            owner.history_preview_context_menu(owner.timeline_widget.item(row), QtCore.QPoint())
            return next((a for a in pending[-1].actions() if a.objectName() == 'timelineExportHistoricalSketchDXF'), None)

        self.assertIsNone(action(4))
        export = action(3)
        self.assertIsNotNone(export)

        def approve(_owner, dialog):
            self.assertEqual(dialog.objectName(), 'sketchDXFExportReview')
            self.assertTrue(dialog.include_construction.isChecked())
            self.assertEqual(dialog.variant().entity_count, 4)
            self.assertEqual(dict(dialog.variant().construction), {'SPLINE': 1})
            dialog.accept()
            return dialog.result()

        with TemporaryDirectory() as directory, \
                patch('UI.main.sketch_dxf_export.run_viewport_tool', side_effect=approve):
            path, stale = [Path(directory) / name for name in ('exact.dxf', 'stale.dxf')]
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=('', '')):
                export.trigger()
            self.assertEqual(list(Path(directory).iterdir()), [])
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(path), 'DXF')), \
                    patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                export.trigger()
                warning.assert_not_called()
            self.assertEqual(graph.to_data(), before)
            self.assertIs(manager.parametric_graph, graph)
            self.assertIs(owner.timeline_preview, preview)
            self.assertEqual(owner.timeline_widget.marker_row, 3)
            self.assertEqual(tuple(tuple(item) for item in plotter.camera_position), pose)
            self.assertEqual(manager.project_selection.keys(), selection)

            drawing = ezdxf.readfile(path)
            self.assertEqual(drawing.units, ezdxf.units.MM)
            self.assertFalse(drawing.audit().has_errors)
            space = drawing.modelspace()
            spline, = space.query('SPLINE')
            self.assertEqual((spline.dxf.layer, spline.dxf.degree), ('Construction', 2))
            np.testing.assert_allclose(spline.control_points, [(0, 0, 0), (3, 0, 0), (3, 3, 0)], atol=1e-10)
            np.testing.assert_allclose(list(spline.weights), [1., math.sqrt(.5), 1.], atol=1e-10)
            np.testing.assert_array_equal(list(spline.knots), [0, 0, 0, 1, 1, 1])
            self.assertEqual(sorted(entity.dxf.radius for entity in space.query('CIRCLE')), [3, 6])
            points = [tuple(entity.dxf.location) for entity in space.query('POINT')]
            np.testing.assert_allclose(points, [(23, 7, 0)], atol=1e-10)

            def invalidate(*_args, **_kwargs):
                owner.move_history_marker(2)
                return str(stale), 'DXF'

            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', side_effect=invalidate):
                export.trigger()
            self.assertFalse(stale.exists())
            self.assertIn('history marker changed', owner.report_status.call_args.args[0])

    def test_dxf_rewrite_error_preserves_original_and_clears_staging(self):
        sketch, graph = sketch_graph()
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'existing.dxf'
            path.write_bytes(b'old DXF content')
            original, calls = ezdxf.document.Drawing.saveas, []

            def fail_second(drawing, *args, **kwargs):
                calls.append(args[0])
                if len(calls) == 2:
                    raise OSError('staged writer failure')
                return original(drawing, *args, **kwargs)

            with patch.object(ezdxf.document.Drawing, 'saveas', fail_second):
                with self.assertRaisesRegex(OSError, 'staged'):
                    export_sketch_dxf(graph.results[sketch.id], path)
            self.assertEqual(path.read_bytes(), b'old DXF content')
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_exact_native_curves_keep_trim_orientation_and_periodic_seam(self):
        loop = periodic_nurbs_edge([(-3, -3, 0), (3, -3, 0), (3, 3, 0), (-3, 3, 0)], 2, [1.] * 4)
        bezier = cad.Edge.make_bezier((0, 0, 0), (1, 3, 0), (3, 0, 0), (4, 4, 0))
        trimmed = curve_interval(bezier, .17, .76)
        reversed_edge = cad.Edge(TopoDS.Edge_s(trimmed.wrapped.Reversed()))
        for edge in (loop, curve_interval(loop, .13, .58), trimmed, reversed_edge):
            with self.subTest(edge=edge.geom_type):
                poles, weights, knots, degree, _ = _exact_dxf_spline(edge)
                baked = ezdxf.math.BSpline(poles, order=degree + 1, knots=knots, weights=weights or None)
                from OCP.BRepAdaptor import BRepAdaptor_Curve
                from OCP.TopAbs import TopAbs_REVERSED
                adaptor = BRepAdaptor_Curve(edge.wrapped)
                first, last = adaptor.FirstParameter(), adaptor.LastParameter()
                if edge.wrapped.Orientation() == TopAbs_REVERSED:
                    first, last = last, first
                for t in np.linspace(0, 1, 21):
                    np.testing.assert_allclose(tuple(baked.point(t)),
                                               adaptor.Value(first + t * (last - first)).Coord(), atol=5e-9)
