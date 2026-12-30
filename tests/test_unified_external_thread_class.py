"""A sourced Unified class can annotate an existing shaft but not machine it."""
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
from UI.model.cosmetic_thread import cosmetic_thread_lines
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_details import thread_face
from UI.model.thread_library import match_library_thread
from UI.model.unified_external_classes import (
    UNIFIED_EXTERNAL_CLASS_ARCHIVE, available_unified_external_classes, unified_external_class,
)
from test_sketch_scene_constraints import dispose_viewport_test_widget


def stock(diameter=.2480 * 25.4):
    cylinder = Feature.create('Shaft', 'primitive', {'type': 'cylinder', 'dimensions': [diameter / 2., 12.]})
    graph = FeatureGraph([cylinder])
    shape = graph.latest_solid
    index = next(i for i, face in enumerate(shape.faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return graph, cylinder, index


def thread_feature(graph, cylinder, face_index, *, tolerance='2A', modeled=False):
    picked = make_reference(cylinder.id, graph.latest_solid, 'face', face_index, graph.body_names[cylinder.id])
    params = {'faces': [{'kind': 'face', 'reference': picked}], 'thread_standard': 'unified_inch',
              'designation': '1/4-20 UNC', 'offset': 1., 'length': 5., 'modeled': modeled}
    if tolerance is not None:
        params['tolerance'] = tolerance
    return Feature.create('External cosmetic Thread', 'thread', params, cylinder.id)


class UnifiedExternalClassTest(TestCase):
    def test_reference_windows_restrict_matching_to_supported_external_sizes(self):
        for size, data in (
            ('1/4-20 UNC', ((.2367, .2489, .2108, .2164), (.2408, .2489, .2127, .2164),
                            (.2419, .2500, .2147, .2175))),
            ('1/4-28 UNF', ((.2392, .2490, .2208, .2258), (.2425, .2490, .2225, .2258),
                           (.2435, .2500, .2243, .2268))),
        ):
            self.assertEqual(available_unified_external_classes(size), ('1A', '2A', '3A'))
            for tag, values in zip(('1A', '2A', '3A'), data, strict=True):
                record = unified_external_class(size, tag)
                observed = (record.major_minimum, record.major_maximum, record.pitch_minimum, record.pitch_maximum)
                for actual, expected in zip(observed, values, strict=True):
                    self.assertAlmostEqual(actual, expected * 25.4)
                self.assertTrue(record.accepts(record.major_maximum))
                self.assertFalse(record.accepts(record.major_maximum + .001))
        self.assertEqual(match_library_thread('unified_inch', 6.35, False, tolerance='3A').size, '1/4')
        self.assertIsNone(match_library_thread('unified_inch', 6.35, False, tolerance='2A'))
        self.assertIsNone(match_library_thread('unified_inch', 6.3, True, tolerance='2A'))
        self.assertEqual(available_unified_external_classes('#10-24 UNC'), ('2A', '3A'))

    def test_cosmetic_preserves_shaft_and_refuses_outside_blank_internal_and_modeled(self):
        graph, _, index = stock()
        shape, face = graph.latest_solid, graph.latest_solid.faces()[index]
        opts = {'designation': '1/4-20 UNC', 'standard': 'unified_inch', 'tolerance': '2A'}
        result = thread_face(shape, face, None, None, 1., 5., modeled=False, **opts)
        self.assertTrue(result.is_same(shape))
        (line,) = cosmetic_thread_lines(face, None, None, 1., 5., **opts)
        self.assertGreater(len(line), 20)
        self.assertTrue(all(abs((p[0] ** 2 + p[1] ** 2) ** .5 - face.radius) < .001 for p in line))
        with self.assertRaisesRegex(ValueError, 'cosmetic threads on shafts'):
            thread_face(shape, face, None, None, 1., 5., modeled=True, **opts)
        outside = cad.Solid.make_cylinder(6.35 / 2., 12.)
        side = next(f for f in outside.faces() if f.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'outside the 2A reference'):
            thread_face(outside, side, None, None, 1., 5., modeled=False, **opts)
        self.assertTrue(thread_face(outside, side, None, None, 1., 5., modeled=False,
                                    **{**opts, 'tolerance': '3A'}).is_same(outside))
        bore = cad.Box(20., 20., 12.).cut(cad.Cylinder(3.1, 14.))
        inner = next(f for f in bore.faces() if f.geom_type == cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'cosmetic threads on shafts'):
            thread_face(bore, inner, None, None, 1., 5., modeled=False, **opts)

    def test_v707_roundtrips_class_without_changing_brep_or_old_basic_archive(self):
        graph, cylinder, index = stock()
        feature = thread_feature(graph, cylinder, index)
        candidate = graph.inserting(1, [feature])
        basic_thread = thread_feature(graph, cylinder, index, tolerance=None)
        basic = graph.inserting(1, [basic_thread])
        self.assertTrue(candidate.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        with TemporaryDirectory() as root:
            filename, classic = Path(root, 'External class.fcad'), Path(root, 'Basic thread.fcad')
            save_snapshot(filename, candidate.latest_solid, [], [], feature_graph=candidate)
            save_snapshot(classic, basic.latest_solid, [], [], feature_graph=basic)
            with ZipFile(classic) as saved:
                self.assertNotEqual(json.loads(saved.read('manifest.json'))['version'], UNIFIED_EXTERNAL_CLASS_ARCHIVE)
            self.assertEqual(load_snapshot(classic, include_feature_graph=True)[-1].to_data(), basic.to_data())
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), candidate.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], UNIFIED_EXTERNAL_CLASS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 706})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unified external class archive'):
                load_snapshot(filename, include_feature_graph=True)

    def test_native_thread_class_in_russian_can_edit_and_undo_without_machining(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, index = stock()
        plotter = pv.Plotter(off_screen=True, window_size=(790, 590))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, window)
        dialog = SolidDetailDialog(manager, 'thread', window, face_indices=[index])
        dialog.controls['modeled'].setChecked(False)
        dialog.thread_type.setCurrentIndex(dialog.thread_type.findData('unified_inch'))
        dialog.refresh_thread_library(select='1/4-20 UNC')
        dialog.update_preview()
        field = dialog.unified_external_tolerance
        field.setCurrentIndex(field.findData('2A'))
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        language = ShellLanguage(SimpleNamespace(window=window))
        self.addCleanup(app.removeEventFilter, language)
        language.locale = 'Russian'
        language.translate_hole_thread_panel(dialog)
        self.assertIn('диаметр вала', dialog.external_class_summary.text())
        self.assertEqual(dialog.parameters()['tolerance'], '2A')
        self.assertIn('cosmetic_thread_trace', plotter.renderer.actors)
        before = graph.to_data()
        dialog.accept()
        manager.install_parametric_graph(dialog.candidate)
        saved = manager.parametric_graph.features[-1]
        self.assertEqual(saved.parameters['tolerance'], '2A')
        edit = SolidDetailDialog(manager, 'thread', window, editing=saved)
        self.assertEqual(edit.unified_external_tolerance.currentData(), '2A')
        edit.unified_external_tolerance.setCurrentIndex(edit.unified_external_tolerance.findData('3A'))
        edit.update_preview()
        self.assertEqual(edit.parameters()['tolerance'], '3A')
        self.assertIsNotNone(edit.result_shape, edit.message.text())
        edit.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
