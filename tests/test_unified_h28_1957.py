"""Half-inch 13-TPI reviewed separately from the 1949 nominal-engagement rows."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from PySide6 import QtWidgets
import pyvista as pv

from UI.main.feature_editor import FeatureEditor
from UI.main.parametric_operations import commit_parametric_operation
from UI.main.shell_language import ShellLanguage
from UI.main.solid_detail_dialog import SolidDetailDialog
from UI.model.ActionManager import ActionManager
from UI.model.cosmetic_thread import document_thread_traces
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_details import thread_face
from UI.model.thread_library import match_library_thread, unified_thread_class_options
from UI.model.unified_class_reference import H28_1957, H28_1957_PROVISIONAL_MINOR
from UI.model.unified_external_classes import unified_external_class
from UI.model.unified_internal_classes import unified_internal_class
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_unified_bore_thread_class as bore_fixture
import test_unified_external_thread_class as shaft_fixture
import test_unified_internal_hole_class as hole_fixture
import test_zz_hole_reference_dialog as dialog_fixture


DESIGNATION = '1/2-13 UNC'


def inches(record, fields):
    return tuple(round(getattr(record, name)/25.4, 4) for name in fields)


class H28ReviewedClassTest(TestCase):
    def test_exact_designation_uses_both_edition_records_and_per_class_minor_limits(self):
        for inner, classes, columns, promised in (
                (False, ('1A', '2A', '3A'), ('major_minimum', 'major_maximum', 'pitch_minimum', 'pitch_maximum'),
                 ((.4822, .4985, .4411, .4485), (.4876, .4985, .4435, .4485), (.4891, .5000, .4463, .4500))),
                (True, ('1B', '2B', '3B'), ('minor_minimum', 'minor_maximum', 'pitch_minimum', 'pitch_maximum'),
                 ((.417, .434, .4500, .4597), (.417, .434, .4500, .4565), (.4170, .4284, .4500, .4548)))):
            getter = unified_internal_class if inner else unified_external_class
            self.assertEqual(unified_thread_class_options(DESIGNATION, internal=inner), classes)
            for tag, values in zip(classes, promised, strict=True):
                result = getter(DESIGNATION, tag)
                self.assertEqual(inches(result, columns), values)
                expected_source = H28_1957_PROVISIONAL_MINOR if tag in ('1B', '2B') else H28_1957
                self.assertEqual(result.reference, expected_source)
                self.assertEqual(result.reference.printed_page, 27)
                self.assertEqual(result.reference.table, 'III.10')
                self.assertFalse(result.reference.nominal_engagement)
            old = getter('1/2-20 UNF', classes[1])
            self.assertTrue(old.reference.nominal_engagement)
            self.assertIn('Circular 479', old.reference.publication)
            for invalid in ('1/2-12 UNC', '#4-48 UNC', '#12-24 UNF'):
                self.assertEqual(unified_thread_class_options(invalid, internal=inner), ())

    def test_oversize_for_3b_and_hot_rolled_alternate_are_not_admitted(self):
        graph, _, index = bore_fixture.bore(.432 * 25.4)
        body, face = graph.latest_solid, graph.latest_solid.faces()[index]
        args = {'designation': DESIGNATION, 'standard': 'unified_inch', 'modeled': False}
        for tag in ('1B', '2B'):
            self.assertTrue(thread_face(body, face, None, None, 1., 3., tolerance=tag, **args).is_same(body))
            self.assertEqual(match_library_thread('unified_inch', .432*25.4, True, tolerance=tag).designation, DESIGNATION)
        with self.assertRaisesRegex(ValueError, 'outside the selected Unified class minor'):
            thread_face(body, face, None, None, 1., 3., tolerance='3B', **args)
        self.assertIsNone(match_library_thread('unified_inch', .432*25.4, True, tolerance='3B'))

        graph, _, index = shaft_fixture.stock(.484 * 25.4)
        body, face = graph.latest_solid, graph.latest_solid.faces()[index]
        self.assertTrue(thread_face(body, face, None, None, 1., 3., tolerance='1A', **args).is_same(body))
        with self.assertRaisesRegex(ValueError, 'outside the 2A reference major'):
            thread_face(body, face, None, None, 1., 3., tolerance='2A', **args)
        self.assertIsNone(match_library_thread('unified_inch', .484*25.4, False, tolerance='2A'))

    def test_narrower_bore_reopens_with_exact_cosmetic_trace_and_no_modeled_cut(self):
        base, hole, index = bore_fixture.bore(.423 * 25.4)
        step = bore_fixture.thread_step(base, hole, index, designation=DESIGNATION, tolerance='3B', reverse=True)
        graph = base.inserting(len(base.features), [step])
        self.assertTrue(base.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        before = tuple(document_thread_traces(graph, graph.latest_solid))
        self.assertTrue(before)
        with TemporaryDirectory() as work:
            filename = Path(work, 'Half-inch H28 bore.fcad')
            save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(), graph.to_data())
        self.assertEqual(opened.feature_step(step.id).parameters['tolerance'], '3B')
        self.assertAlmostEqual(opened.latest_solid.volume, base.latest_solid.volume, places=8)
        self.assertTrue(tuple(document_thread_traces(opened, opened.latest_solid)))
        face = base.latest_solid.faces()[index]
        with self.assertRaisesRegex(ValueError, 'cosmetic Thread'):
            thread_face(base.latest_solid, face, None, None, 1., 3., designation=DESIGNATION,
                        standard='unified_inch', tolerance='3B', modeled=True)


class NativeH28ReviewedClassTest(TestCase):
    def test_existing_bore_class_switch_blocks_preview_and_shows_exact_h28_scope(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, index = bore_fixture.bore(.432 * 25.4)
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
        dialog.refresh_thread_library(select=DESIGNATION)
        dialog.update_preview()
        field = dialog.unified_external_tolerance
        field.setCurrentIndex(field.findData('2B'))
        dialog.update_preview()
        language.translate_hole_thread_panel(dialog)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIn('H28 (1957)', dialog.external_class_summary.text())
        self.assertIn('III.10', dialog.external_class_summary.text())
        self.assertIn('ожидали пересмотра', dialog.external_class_summary.text())
        self.assertNotIn('1949', dialog.external_class_summary.text())
        self.assertNotIn('длины свинчивания', dialog.external_class_summary.text())
        field.setCurrentIndex(field.findData('3B'))
        dialog.update_preview()
        self.assertIsNone(dialog.result_shape)
        self.assertNotIn('ожидали пересмотра', dialog.external_class_summary.text())
        self.assertEqual(field.currentData(), '3B')
        field.setCurrentIndex(field.findData('2B'))
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        dialog.accept()
        manager.install_parametric_graph(dialog.candidate)
        self.assertEqual(manager.parametric_graph.features[-1].parameters['tolerance'], '2B')
        self.assertAlmostEqual(manager.current_part.volume, graph.latest_solid.volume, places=8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_timeline_editor_uses_same_edition_and_class_when_switching_cosmetic_hole(self):
        fixture = dialog_fixture.HoleReferenceDialogTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUpClass()
        fixture.setUp()
        graph, _, index = hole_fixture.stock()
        z = graph.latest_solid.faces()[index].center().Z
        dialog = fixture.scene(graph, index, (0., 0., z))
        controls = dialog.controls
        controls['hole_tap_type'].setCurrentIndex(controls['hole_tap_type'].findData('tapped'))
        controls['tap_standard'].setCurrentIndex(controls['tap_standard'].findData('unified_inch'))
        controls['inch_designation'].setCurrentIndex(controls['inch_designation'].findData(DESIGNATION))
        dialog.update_preview()
        chooser = controls['inch_tolerance']
        chooser.setCurrentIndex(chooser.findData('3B'))
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        language = ShellLanguage(SimpleNamespace(window=fixture.window))
        language.locale = 'Russian'
        language.translate_hole_thread_panel(dialog)
        self.assertIn('Справочник NBS H28 (1957)', dialog.tap_profile.text())
        commit_parametric_operation(fixture.manager, dialog)
        saved = fixture.manager.parametric_graph.features[-1]
        self.assertEqual(saved.parameters['designation'], DESIGNATION)
        self.assertEqual(saved.parameters['tolerance'], '3B')
        edited = FeatureEditor(SimpleNamespace(window=fixture.window, action_manager=fixture.manager,
                                              shell_language=language), saved)
        self.addCleanup(edited.reject)
        field = edited.fields[('tolerance',)][0]
        self.assertEqual(field.currentData(), '3B')
        field.setCurrentIndex(field.findData('1B'))
        edited.refresh()
        self.assertIsNotNone(edited.edited)
        self.assertEqual(edited.parameters()['tolerance'], '1B')
        self.assertIn('H28 (1957)', edited.unified_class_reference.text())
        self.assertIn('ожидали пересмотра', edited.unified_class_reference.text())
        self.assertAlmostEqual(edited.result_shape.volume, fixture.manager.current_part.volume, places=8)
        edited.reject()
        self.assertTrue(fixture.manager.undo_solid())
        self.assertEqual(fixture.manager.parametric_graph.to_data(), graph.to_data())
