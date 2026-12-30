"""Cross-check compatible legacy classes without certifying a manufactured thread."""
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

from UI.main.parametric_operations import commit_parametric_operation
from UI.main.shell_language import ShellLanguage
from UI.main.solid_detail_dialog import SolidDetailDialog
from UI.model.ActionManager import ActionManager
from UI.model.cosmetic_thread import document_thread_traces
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_details import thread_face
from UI.model.thread_library import UNIFIED_THREADS, match_library_thread, unified_thread_class_options
from UI.model.unified_external_classes import UNIFIED_EXTERNAL_CLASS_ARCHIVE, unified_external_class
from UI.model.unified_internal_classes import (
    UNIFIED_BORE_THREAD_ARCHIVE, UNIFIED_INTERNAL_CLASS_ARCHIVE, unified_internal_class,
)
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_unified_bore_thread_class as bore_fixture
import test_unified_external_thread_class as shaft_fixture
import test_unified_internal_hole_class as hole_fixture
import test_zz_hole_reference_dialog as dialog_fixture


# Exact intersection of the in-project Unified catalog with the compatible
# nominal-diameter engagement rows of the 1949 Tables 4–7.
COARSE = ('1/4-20', '5/16-18', '3/8-16', '7/16-14', '9/16-12', '5/8-11', '3/4-10', '7/8-9')
FINE = ('1/4-28', '5/16-24', '3/8-24', '7/16-20', '1/2-20', '9/16-18', '5/8-18', '3/4-16', '7/8-14')
DISPLAYS = ('1A', '2A', '3A'), ('1B', '2B', '3B')
COVERED = frozenset([*(key+' UNC' for key in COARSE), *(key+' UNF' for key in FINE)])
NUMBERED = {'#4-40 UNC', '#4-48 UNF', '#6-32 UNC', '#6-40 UNF', '#8-32 UNC',
            '#8-36 UNF', '#10-24 UNC', '#10-32 UNF', '#12-24 UNC', '#12-28 UNF'}


class HistoricalUnifiedCatalogTest(TestCase):
    def test_only_exact_catalog_designations_can_select_historical_classes(self):
        for internal, allowed in ((False, DISPLAYS[0]), (True, DISPLAYS[1])):
            for designation in UNIFIED_THREADS:
                with self.subTest(designation=designation, internal=internal):
                    expected = allowed[1:] if designation in NUMBERED else ()
                    if designation in COVERED or designation == '1/2-13 UNC':
                        expected = allowed
                    self.assertEqual(unified_thread_class_options(designation, internal=internal), expected)
            for wrong_pitch in ('1/2-12 UNC', '#10-28 UNC', '1/2-20 UNC', '3/8-16 UNF', '3/8-24 UNC'):
                self.assertEqual(unified_thread_class_options(wrong_pitch, internal=internal), ())
        self.assertEqual(len(COVERED), 17)

    def test_reference_values_respect_the_original_columns_and_shared_class_limits(self):
        coarse = unified_external_class('3/8-16 UNC', '2A')
        fine = unified_external_class('7/8-14 UNF', '3A')
        for row, expected in ((coarse, (.3643, .3737, .3287, .3331)),
                              (fine, (.8647, .8750, .8245, .8286))):
            self.assertEqual(tuple(round(getattr(row, name)/25.4, 4) for name in
                                   ('major_minimum', 'major_maximum', 'pitch_minimum', 'pitch_maximum')), expected)
        for designation, minor_low, minor_high, pitch_low, tops in (
                ('9/16-12 UNC', .4723, .4843, .5084, (.5186, .5152, .5135)),
                ('1/2-20 UNF', .4459, .4537, .4675, (.4759, .4731, .4717))):
            for tolerance, upper in zip(DISPLAYS[1], tops, strict=True):
                row = unified_internal_class(designation, tolerance)
                self.assertEqual(tuple(round(getattr(row, name)/25.4, 4) for name in
                                       ('minor_minimum', 'minor_maximum', 'pitch_minimum', 'pitch_maximum')),
                                 (minor_low, minor_high, pitch_low, upper))
        for designation in COVERED:
            major = UNIFIED_THREADS[designation].diameter
            one_a, two_a, three_a = (unified_external_class(designation, tag) for tag in DISPLAYS[0])
            self.assertEqual(one_a.major_maximum, two_a.major_maximum)
            self.assertEqual(one_a.pitch_maximum, two_a.pitch_maximum)
            self.assertLess(one_a.pitch_minimum, two_a.pitch_minimum)
            self.assertLess(two_a.pitch_minimum, three_a.pitch_minimum)
            self.assertAlmostEqual(three_a.major_maximum, major, places=9)
            one_b, two_b, three_b = (unified_internal_class(designation, tag) for tag in DISPLAYS[1])
            self.assertEqual(one_b.minor_minimum, three_b.minor_minimum)
            self.assertEqual(one_b.minor_maximum, three_b.minor_maximum)
            self.assertEqual(one_b.pitch_minimum, three_b.pitch_minimum)
            self.assertGreater(one_b.pitch_maximum, two_b.pitch_maximum)
            self.assertGreater(two_b.pitch_maximum, three_b.pitch_maximum)

    def test_new_large_bore_and_shaft_windows_hold_at_the_edges_without_cutting(self):
        for designation, internal, tag, low, high in (
                ('7/16-14 UNC', False, '2A', .4258, .4361),
                ('7/16-20 UNF', True, '2B', .3834, .3916),
                ('3/4-16 UNF', False, '3A', .7406, .7500),
                ('9/16-12 UNC', True, '3B', .4723, .4843),
                ('7/8-9 UNC', False, '1A', .8523, .8731),
                ('7/8-14 UNF', True, '1B', .7977, .8068)):
            for position, accepted in ((low*25.4-.01, False), (low*25.4, True),
                                       (high*25.4, True), (high*25.4+.01, False)):
                with self.subTest(designation=designation, tag=tag, diameter=position):
                    body = (cad.Box(48., 46., 12.).cut(cad.Cylinder(position/2., 14.))
                            if internal else cad.Solid.make_cylinder(position/2., 12.))
                    args = {'designation': designation, 'tolerance': tag, 'standard': 'unified_inch', 'modeled': False}
                    face = next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER)
                    if accepted:
                        self.assertTrue(thread_face(body, face, None, None, 1., 3., **args).is_same(body))
                    else:
                        reason = 'outside the selected Unified class minor' if internal else 'outside the .* reference'
                        with self.assertRaisesRegex(ValueError, reason):
                            thread_face(body, face, None, None, 1., 3., **args)
        match = match_library_thread('unified_inch', .4429*25.4, False, tolerance='3A')
        self.assertIsNone(match)  # Gap between the reviewed shaft windows.
        match = match_library_thread('unified_inch', .3860*25.4, True, tolerance='2B')
        self.assertEqual(match.designation, '7/16-20 UNF')

    def test_new_class_hole_and_thread_archives_replay_exact_cosmetic_geometry(self):
        solid, block, index = hole_fixture.stock()
        hole = hole_fixture.tapped(solid, block, index, '7/16-20 UNF', '2B')
        cut = solid.inserting(1, [hole])
        self.assertAlmostEqual(cut.drilled_threads[hole.id][0].radius, .3834 * 25.4 / 2)
        reference = cut.latest_solid.volume

        smooth, drilled, side = bore_fixture.bore(.4500 * 25.4)
        internal = bore_fixture.thread_step(smooth, drilled, side, tolerance='3B', designation='1/2-20 UNF')
        internally_noted = smooth.inserting(len(smooth.features), [internal])

        round_bar, shaft, outer = shaft_fixture.stock(.7425 * 25.4)
        original = shaft_fixture.thread_feature(round_bar, shaft, outer, tolerance='2A')
        external = replace(original, parameters={**original.parameters, 'designation': '3/4-16 UNF'})
        externally_noted = round_bar.inserting(1, [external])
        with TemporaryDirectory() as directory:
            for graph, step, version in ((cut, hole, UNIFIED_INTERNAL_CLASS_ARCHIVE),
                                         (internally_noted, internal, UNIFIED_BORE_THREAD_ARCHIVE),
                                         (externally_noted, external, UNIFIED_EXTERNAL_CLASS_ARCHIVE)):
                target = Path(directory, f'{version}.fcad')
                self.assertTrue(tuple(document_thread_traces(graph, graph.latest_solid)))
                save_snapshot(target, graph.latest_solid, [], [], feature_graph=graph)
                with ZipFile(target) as saved:
                    self.assertEqual(json.loads(saved.read('manifest.json'))['version'], version)
                reopened = load_snapshot(target, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), graph.to_data())
                self.assertAlmostEqual(reopened.latest_solid.volume, graph.latest_solid.volume, places=7)
            update = cut.replacing(replace(hole, parameters={**hole.parameters, 'tolerance': '3B'}))
            self.assertAlmostEqual(update.latest_solid.volume, reference, places=8)
        self.assertTrue(internally_noted.latest_solid.solids()[0].is_same(smooth.latest_solid.solids()[0]))
        self.assertTrue(externally_noted.latest_solid.solids()[0].is_same(round_bar.latest_solid.solids()[0]))


class NativeHistoricalUnifiedCatalogTest(TestCase):
    def test_large_shaft_preview_localizes_reference_and_refuses_incompatible_coarse_class(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, index = shaft_fixture.stock(.7425 * 25.4)
        plotter = pv.Plotter(off_screen=True, window_size=(790, 590))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, window)
        dialog = SolidDetailDialog(manager, 'thread', window, face_indices=[index])
        dialog.controls['modeled'].setChecked(False)
        dialog.thread_type.setCurrentIndex(dialog.thread_type.findData('unified_inch'))
        dialog.refresh_thread_library(select='3/4-16 UNF')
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
        self.assertIn('1949', dialog.external_class_summary.text())
        self.assertIn('19.050', dialog.external_class_summary.text())
        dialog.refresh_thread_library(select='#10-24 UNC')
        dialog.update_preview()
        self.assertEqual(field.currentData(), '2A')
        self.assertIsNone(dialog.result_shape)
        dialog.refresh_thread_library(select='3/4-16 UNF')
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(dialog.parameters()['tolerance'], '2A')
        dialog.accept()
        manager.install_parametric_graph(dialog.candidate)
        self.assertAlmostEqual(manager.current_part.volume, graph.latest_solid.volume, places=8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_large_unf_hole_timeline_and_reference_at_native_scale(self):
        fixture = dialog_fixture.HoleReferenceDialogTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUpClass()
        fixture.setUp()
        graph, _, face_index = hole_fixture.stock()
        z = graph.latest_solid.faces()[face_index].center().Z
        dialog = fixture.scene(graph, face_index, (0., 0., z))
        controls = dialog.controls
        controls['hole_tap_type'].setCurrentIndex(controls['hole_tap_type'].findData('tapped'))
        controls['tap_standard'].setCurrentIndex(controls['tap_standard'].findData('unified_inch'))
        chooser, tolerance = controls['inch_designation'], controls['inch_tolerance']
        chooser.setCurrentIndex(chooser.findData('7/16-20 UNF'))
        dialog.update_preview()
        tolerance.setCurrentIndex(tolerance.findData('3B'))
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        language = ShellLanguage(SimpleNamespace(window=fixture.window))
        language.locale = 'Russian'
        language.translate_hole_thread_panel(dialog)
        self.assertIn('длины свинчивания', dialog.tap_profile.text())
        self.assertIn(f'{(7/16)*25.4:.3f}', dialog.tap_profile.text())
        commit_parametric_operation(fixture.manager, dialog)
        saved = fixture.manager.parametric_graph.features[-1]
        self.assertEqual(saved.parameters['designation'], '7/16-20 UNF')
        self.assertEqual(saved.parameters['tolerance'], '3B')
        self.assertTrue(fixture.manager.undo_solid())
        self.assertEqual(fixture.manager.parametric_graph.to_data(), graph.to_data())
