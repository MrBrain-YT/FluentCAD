"""Historical Unified classes on existing bores are cosmetic, never a cut."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.shell_language import ShellLanguage
from UI.main.solid_detail_dialog import SolidDetailDialog
from UI.model.ActionManager import ActionManager
from UI.model.cosmetic_thread import cosmetic_thread_lines, document_thread_traces
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_details import thread_cylinder, thread_face
from UI.model.thread_library import match_library_thread, unified_thread_class_options
from UI.model.unified_internal_classes import UNIFIED_BORE_THREAD_ARCHIVE, unified_internal_class
from test_sketch_scene_constraints import dispose_viewport_test_widget


def bore(diameter=5.20):
    stock = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [22., 20., 12.]})
    graph = FeatureGraph([stock])
    stock_shape = graph.latest_solid
    top = max(range(len(stock_shape.faces())), key=lambda index: stock_shape.faces()[index].center().Z)
    face = make_reference(stock.id, stock_shape, 'face', top, graph.body_names[stock.id])
    hole = Feature.create('Smooth bore', 'hole', {
        'face': face, 'diameter': diameter, 'depth': 8.,
    }, stock.id)
    graph = graph.inserting(len(graph.features), [hole])
    index = next(i for i, face in enumerate(graph.latest_solid.faces())
                 if face.geom_type == cad.GeomType.CYLINDER and thread_cylinder(face)[2])
    return graph, hole, index


def thread_step(graph, hole, index, *, tolerance='2B', designation='1/4-20 UNC', reverse=False):
    picked = make_reference(hole.id, graph.latest_solid, 'face', index, graph.body_names[hole.id])
    return Feature.create('Bore cosmetic Thread', 'thread', {
        'faces': [{'kind': 'face', 'reference': picked}], 'thread_standard': 'unified_inch',
        'designation': designation, 'tolerance': tolerance, 'offset': 1., 'length': 3.,
        'modeled': False, 'thread_reverse_start': reverse,
    }, hole.id)


class UnifiedBoreThreadClassTest(TestCase):
    def test_all_six_historical_bore_windows_and_two_pitch_matching(self):
        for designation, low, high in (
            ('1/4-20 UNC', .1959, .2067), ('5/16-18 UNC', .2524, .2630), ('3/8-16 UNC', .3073, .3182),
            ('1/4-28 UNF', .2113, .2190), ('5/16-24 UNF', .2674, .2754), ('3/8-24 UNF', .3299, .3372),
        ):
            with self.subTest(designation=designation):
                classes = unified_thread_class_options(designation, internal=True)
                self.assertEqual(classes, ('1B', '2B', '3B'))
                maxima = []
                for value in classes:
                    row = unified_internal_class(designation, value)
                    self.assertTrue(row.accepts_bore(low * 25.4))
                    self.assertTrue(row.accepts_bore(high * 25.4))
                    self.assertFalse(row.accepts_bore(low * 25.4 - .001))
                    self.assertFalse(row.accepts_bore(high * 25.4 + .001))
                    maxima.append(row.pitch_maximum)
                self.assertGreater(maxima[0], maxima[1])
                self.assertGreater(maxima[1], maxima[2])
                graph, _, index = bore((low + high) * 25.4 / 2)
                shape = graph.latest_solid
                face = shape.faces()[index]
                self.assertTrue(thread_face(shape, face, None, None, 1., 3., modeled=False,
                                            designation=designation, standard='unified_inch',
                                            tolerance='3B').is_same(shape))

        for diameter, expected in ((5.20, '1/4-20 UNC'), (5.45, '1/4-28 UNF'), (5.30, None)):
            for tolerance in ('1B', '2B', '3B'):
                with self.subTest(diameter=diameter, tolerance=tolerance):
                    match = match_library_thread('unified_inch', diameter, True, tolerance=tolerance)
                    self.assertEqual(match.designation if match else None, expected)
        self.assertIsNone(match_library_thread('unified_inch', 5.20, False, tolerance='2B'))
        self.assertEqual(unified_thread_class_options('#10-24 UNC', internal=True), ('2B', '3B'))
        self.assertEqual(unified_thread_class_options('1/4-20 UNC', internal=None), ())

    def test_trace_keeps_bore_brep_and_stays_inside_cylinder_with_both_start_directions(self):
        graph, _, index = bore()
        solid, face = graph.latest_solid, graph.latest_solid.faces()[index]
        axis, radius, internal = thread_cylinder(face)
        self.assertTrue(internal)
        opts = {'designation': '1/4-20 UNC', 'standard': 'unified_inch', 'tolerance': '2B'}
        bound_axis = cad.Plane(axis.position, z_dir=axis.direction)
        bounds = bound_axis.to_local_coords(face).bounding_box()
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                value = thread_face(solid, face, None, None, 1., 3., modeled=False, reverse=reverse, **opts)
                self.assertTrue(value.is_same(solid))
                (run,) = cosmetic_thread_lines(face, None, None, 1., 3., reverse=reverse, **opts)
                self.assertGreater(len(run), 20)
                points = [cad.Vector(*point) - axis.position for point in run]
                projected = [point.dot(axis.direction) for point in points]
                self.assertAlmostEqual(projected[0], bounds.max.Z - 1. if reverse else bounds.min.Z + 1., places=6)
                self.assertAlmostEqual(projected[-1] - projected[0], -3. if reverse else 3., places=6)
                for point, station in zip(points, projected, strict=True):
                    trace_radius = (point - axis.direction * station).length
                    self.assertLess(trace_radius, radius)
                    self.assertGreater(trace_radius, radius - 1.e-3)

    def test_modeled_shaft_partial_cylinder_and_wrong_pitch_fail_closed(self):
        opts = {'designation': '1/4-20 UNC', 'standard': 'unified_inch', 'tolerance': '2B'}
        graph, _, index = bore()
        smooth = graph.latest_solid
        with self.assertRaisesRegex(ValueError, 'complete cylindrical bore and cosmetic Thread'):
            thread_face(smooth, smooth.faces()[index], None, None, 1., 3., modeled=True, **opts)
        with self.assertRaisesRegex(ValueError, 'minor diameter'):
            thread_face(smooth, smooth.faces()[index], None, None, 1., 3., modeled=False,
                        **{**opts, 'designation': '1/4-28 UNF'})
        shaft = cad.Solid.make_cylinder(2.6, 9.)
        shaft_side = next(face for face in shaft.faces() if face.geom_type == cad.GeomType.CYLINDER)
        partial = cad.Box(10., 10., 9.).cut(cad.Cylinder(2.6, 13.).moved(cad.Pos(4.4, 0, 0)))
        partial_side = next(face for face in partial.faces() if face.geom_type == cad.GeomType.CYLINDER)
        for solid, face in ((shaft, shaft_side), (partial, partial_side)):
            with self.assertRaisesRegex(ValueError, 'complete cylindrical bore and cosmetic Thread'):
                thread_face(solid, face, None, None, 1., 3., modeled=False, **opts)

    def test_v709_class_roundtrip_and_out_of_range_upstream_bore_refuses_rebuild(self):
        graph, hole, index = bore()
        thread = thread_step(graph, hole, index, reverse=True)
        for value in (None, 0, True):
            invalid = replace(thread, parameters={**thread.parameters, 'modeled': value})
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'cosmetic Thread'):
                graph.inserting(len(graph.features), [invalid])
        graph = graph.inserting(len(graph.features), [thread])
        self.assertTrue(graph.results[thread.id].solids()[0].is_same(graph.results[hole.id].solids()[0]))
        with TemporaryDirectory() as folder:
            filename = Path(folder, 'Existing Unified bore.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), graph.to_data())
            self.assertEqual(reopened.feature_step(thread.id).parameters['tolerance'], '2B')
            trace, = document_thread_traces(reopened, reopened.latest_solid)
            self.assertEqual(trace[:2], (thread.id, 0))
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], UNIFIED_BORE_THREAD_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 708})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unified internal Thread archive'):
                load_snapshot(filename, include_feature_graph=True)
        before = reopened.to_data()
        with self.assertRaises(ValueError):
            reopened.edit(hole.id, parameters={**hole.parameters, 'diameter': 5.30})
        self.assertEqual(reopened.to_data(), before)

    def test_native_russian_class_review_remembers_explicit_choice_and_can_cancel_edit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, hole, index = bore()
        plotter = pv.Plotter(off_screen=True, window_size=(790, 590))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, window)
        language = ShellLanguage(SimpleNamespace(window=window))
        self.addCleanup(app.removeEventFilter, language)
        language.locale = 'Russian'
        dialog = SolidDetailDialog(manager, 'thread', window, face_indices=[index])
        dialog.controls['modeled'].setChecked(False)
        dialog.thread_type.setCurrentIndex(dialog.thread_type.findData('unified_inch'))
        dialog.refresh_thread_library(select='1/4-20 UNC')
        dialog.update_preview()
        field = dialog.unified_external_tolerance
        self.assertEqual([field.itemData(i) for i in range(field.count())], [None, '1B', '2B', '3B'])
        self.assertIsNone(field.currentData())
        field.setCurrentIndex(field.findData('2B'))
        dialog.update_preview()
        language.translate_hole_thread_panel(dialog)
        self.assertIn('диаметр отверстия', dialog.external_class_summary.text())
        self.assertIn('4.976–5.250', dialog.external_class_summary.text())
        self.assertEqual(dialog.parameters()['tolerance'], '2B')
        self.assertIn('cosmetic_thread_trace', plotter.renderer.actors)
        self.assertTrue(dialog.result_shape.solids()[0].is_same(graph.results[hole.id].solids()[0]))
        dialog.thread_designation.setCurrentIndex(dialog.thread_designation.findData('1/4-28 UNF'))
        dialog.update_preview()
        self.assertEqual(field.currentData(), '2B')
        self.assertIsNone(dialog.result_shape)
        dialog.match_thread_designation()
        dialog.update_preview()
        self.assertEqual(dialog.thread_designation.currentData(), '1/4-20 UNC')
        self.assertEqual(field.currentData(), '2B')
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        dialog.accept()
        manager.install_parametric_graph(dialog.candidate)
        saved = manager.parametric_graph.features[-1]
        edit = SolidDetailDialog(manager, 'thread', window, editing=saved)
        language.translate_hole_thread_panel(edit)
        self.assertEqual(edit.unified_external_tolerance.currentData(), '2B')
        edit.unified_external_tolerance.setCurrentIndex(edit.unified_external_tolerance.findData('3B'))
        edit.update_preview()
        self.assertIsNotNone(edit.result_shape, edit.message.text())
        self.assertEqual(edit.parameters()['tolerance'], '3B')
        self.assertNotEqual(dialog.external_class_summary.text(), edit.external_class_summary.text())
        edit.reject()
        self.assertEqual(manager.parametric_graph.feature_step(saved.id).parameters['tolerance'], '2B')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
