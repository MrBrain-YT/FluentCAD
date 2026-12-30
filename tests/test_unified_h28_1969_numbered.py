"""Printed NBS H28 (1969), p. 2.26, numbered thread classes and persistence."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from UI.model.cosmetic_thread import document_thread_traces
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.thread_library import UNIFIED_THREADS, unified_thread_class_options, match_library_thread
from UI.model.unified_external_classes import unified_external_class
from UI.model.unified_internal_classes import unified_internal_class
from UI.model.unified_numbered_classes import NUMBERED_CLASS_ARCHIVE
from UI.main.unified_hole_class_controls import unified_reference_details
from UI.model.solid_details import thread_face

import test_unified_external_thread_class as shafts
import test_unified_internal_hole_class as holes
import test_unified_bore_thread_class as bores


class NumberedUnifiedReferenceTest(TestCase):
    def test_exact_printed_rows_and_directions(self):
        # Independent check against Table 2.21: external allowance, pitch tolerance
        # and minor/major windows in table order; not computed standard formulas.
        rows = (
            ('#4-40 UNC', .1112, .1061, .0950, .0925, .0939, .0849, .0958, .0991, .0982, .0939),
            ('#4-48 UNF', .1113, .1068, .0978, .0954, .0968, .0894, .0985, .1016, .1008, .0968),
            ('#6-32 UNC', .1372, .1312, .1169, .1141, .114, .104, .1177, .1214, .1204, .1140),
            ('#6-40 UNF', .1372, .1321, .1210, .1184, .119, .111, .1218, .1252, .1243, .1186),
            ('#8-32 UNC', .1631, .1571, .1428, .1399, .139, .130, .1437, .1475, .1465, .1389),
            ('#8-36 UNF', .1632, .1577, .1452, .1424, .142, .134, .1460, .1496, .1487, .1416),
            ('#10-24 UNC', .1890, .1818, .1619, .1586, .156, .145, .1629, .1672, .1661, .1555),
            ('#10-32 UNF', .1891, .1831, .1688, .1658, .164, .156, .1697, .1736, .1726, .1641),
            ('#12-24 UNC', .2150, .2078, .1879, .1845, .181, .171, .1889, .1933, .1922, .1807),
            ('#12-28 UNF', .2150, .2085, .1918, .1886, .186, .177, .1928, .1970, .1959, .1857),
        )
        self.assertEqual({r[0] for r in rows}, {name for name in UNIFIED_THREADS if name.startswith('#')
                                              and unified_thread_class_options(name, internal=False)})
        for name, major_hi, major_lo, ep_hi, ep_lo, bore_hi, bore_lo, ip_lo, ip_hi, ip3_hi, bore3_hi in rows:
            with self.subTest(name=name):
                self.assertEqual(unified_thread_class_options(name, internal=False), ('2A', '3A'))
                self.assertEqual(unified_thread_class_options(name, internal=True), ('2B', '3B'))
                two_a, three_a = (unified_external_class(name, tag) for tag in ('2A', '3A'))
                two_b, three_b = (unified_internal_class(name, tag) for tag in ('2B', '3B'))
                millimeters = lambda *values: tuple(round(value * 25.4, 9) for value in values)
                self.assertEqual(tuple(round(x, 9) for x in (two_a.major_maximum, two_a.major_minimum,
                    two_a.pitch_maximum, two_a.pitch_minimum)), millimeters(major_hi, major_lo, ep_hi, ep_lo))
                self.assertEqual(tuple(round(x, 9) for x in (two_b.minor_maximum, two_b.minor_minimum,
                    two_b.pitch_minimum, two_b.pitch_maximum, three_b.pitch_maximum, three_b.minor_maximum)),
                    millimeters(bore_hi, bore_lo, ip_lo, ip_hi, ip3_hi, bore3_hi))
                self.assertAlmostEqual(three_a.major_maximum, UNIFIED_THREADS[name].diameter)
                self.assertAlmostEqual(three_a.pitch_maximum, two_b.pitch_minimum)
                self.assertGreater(three_a.major_minimum, two_a.major_minimum)
                self.assertGreater(three_a.pitch_minimum, two_a.pitch_minimum)
                self.assertTrue(two_a.reference.uncoated_external_limits)
                self.assertEqual(two_b.reference.three_place_minor_limits, not name.startswith('#4-'))
                for record in (two_a, three_a, two_b, three_b):
                    self.assertEqual(record.reference.table, '2.21')
                    self.assertEqual(record.reference.printed_page, '2.26')
                for getter, tag in ((unified_external_class, '1A'), (unified_internal_class, '1B')):
                    with self.assertRaises(ValueError):
                        getter(name, tag)

    def test_distinct_printed_bore_windows_and_source_scope(self):
        first = unified_internal_class('#10-32 UNF', '2B')
        third = unified_internal_class('#10-32 UNF', '3B')
        measured = .16405 * 25.4
        self.assertFalse(first.accepts_bore(measured))
        self.assertTrue(third.accepts_bore(measured))
        self.assertIsNone(match_library_thread('unified_inch', 2.75, False, tolerance='1A'))
        self.assertIsNone(match_library_thread('unified_inch', 2.20, True, tolerance='1B'))
        # Provenance itself is human-readable and explicitly historical.
        text = unified_reference_details('#10-32 UNF', first.reference)
        self.assertIn('1969', text)
        self.assertIn('2.26', text)
        self.assertIn('three decimal places', text)
        self.assertIn('Uncoated 2A', unified_reference_details('#10-32 UNF',
                      unified_external_class('#10-32 UNF', '2A').reference))

    def test_real_numbered_shaft_bore_and_hole_archives_replay_without_helix(self):
        shaft, stock, index = shafts.stock(.188 * 25.4)
        feature = shafts.thread_feature(shaft, stock, index, tolerance='2A')
        feature = replace(feature, parameters={**feature.parameters, 'designation': '#10-24 UNC'})
        shaft_classed = shaft.inserting(1, [feature])
        smooth, parent, index = bores.bore(.16405 * 25.4)
        bore_feature = bores.thread_step(smooth, parent, index, designation='#10-32 UNF', tolerance='3B')
        bore_classed = smooth.inserting(len(smooth.features), [bore_feature])
        block, root, index = holes.stock()
        hole_feature = holes.tapped(block, root, index, '#6-40 UNF', '2B')
        hole_classed = block.inserting(1, [hole_feature])
        self.assertAlmostEqual(hole_classed.drilled_threads[hole_feature.id][0].radius, .111 * 25.4 / 2)
        self.assertTrue(shaft_classed.latest_solid.solids()[0].is_same(shaft.latest_solid.solids()[0]))
        self.assertTrue(bore_classed.latest_solid.solids()[0].is_same(smooth.latest_solid.solids()[0]))
        with self.assertRaisesRegex(ValueError, 'minor diameter'):
            smooth.inserting(len(smooth.features), [replace(bore_feature, parameters={
                **bore_feature.parameters, 'tolerance': '2B'})])
        with self.assertRaises(ValueError):
            shaft.inserting(1, [replace(feature, parameters={**feature.parameters, 'modeled': True})])
        with TemporaryDirectory() as folder:
            for i, graph in enumerate((shaft_classed, bore_classed, hole_classed)):
                with self.subTest(index=i):
                    path = Path(folder, f'{i}.fcad')
                    self.assertTrue(tuple(document_thread_traces(graph, graph.latest_solid)))
                    self.assertFalse(any(f.geom_type == cad.GeomType.BSPLINE for f in graph.latest_solid.faces()))
                    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
                    with ZipFile(path) as archive:
                        payload = {name: archive.read(name) for name in archive.namelist()}
                    manifest = json.loads(payload['manifest.json'])
                    self.assertEqual(manifest['version'], NUMBERED_CLASS_ARCHIVE)
                    opened = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(opened.to_data(), graph.to_data())
                    self.assertAlmostEqual(opened.latest_solid.volume, graph.latest_solid.volume, places=7)
                    payload['manifest.json'] = json.dumps({**manifest, 'version': NUMBERED_CLASS_ARCHIVE - 1})
                    with ZipFile(path, 'w') as archive:
                        for name, data in payload.items():
                            archive.writestr(name, data)
                    with self.assertRaisesRegex(ValueError, 'numbered Unified class archive'):
                        load_snapshot(path, include_feature_graph=True)


class NumberedUnifiedNativeReviewTest(TestCase):
    def test_existing_bore_class_preview_and_undo_preserve_printed_minor_limits(self):
        from types import SimpleNamespace
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.shell_language import ShellLanguage
        from UI.main.solid_detail_dialog import SolidDetailDialog
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, index = bores.bore(.16405 * 25.4)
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
        dialog.refresh_thread_library(select='#10-32 UNF')
        dialog.update_preview()
        field = dialog.unified_external_tolerance
        self.assertEqual(tuple(field.itemData(i) for i in range(field.count())), (None, '2B', '3B'))
        field.setCurrentIndex(field.findData('2B'))
        dialog.update_preview()
        language.translate_hole_thread_panel(dialog)
        self.assertIsNone(dialog.result_shape)
        self.assertIn('H28 (1969)', dialog.external_class_summary.text())
        self.assertIn('2.21', dialog.external_class_summary.text())
        self.assertIn('тремя знаками', dialog.external_class_summary.text())
        field.setCurrentIndex(field.findData('3B'))
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertNotIn('тремя знаками', dialog.external_class_summary.text())
        self.assertEqual(dialog.parameters()['tolerance'], '3B')
        self.assertTrue(dialog.result_shape.solids()[0].is_same(graph.latest_solid.solids()[0]))
        dialog.accept()
        manager.install_parametric_graph(dialog.candidate)
        self.assertEqual(manager.parametric_graph.features[-1].parameters['tolerance'], '3B')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
