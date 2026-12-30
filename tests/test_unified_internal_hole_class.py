"""Bounded Unified tolerance classes for cosmetic tapped holes, not helices."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from UI.main.feature_editor import FeatureEditor
from UI.main.parametric_operations import commit_parametric_operation
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_operations import _build_holes
from UI.model.unified_internal_classes import (
    UNIFIED_INTERNAL_CLASS_ARCHIVE, available_unified_internal_classes, unified_internal_class,
)
import test_zz_hole_reference_dialog as dialog_fixture


def stock():
    block = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [25., 24., 12.]})
    graph = FeatureGraph([block])
    shape = graph.latest_solid
    face_index = max(range(len(shape.faces())), key=lambda index: shape.faces()[index].center().Z)
    return graph, block, face_index


def tapped(graph, block, index, designation, tolerance):
    reference = make_reference(block.id, graph.latest_solid, 'face', index, graph.body_names[block.id])
    return Feature.create('Unified cosmetic hole', 'hole', {
        'face': reference, 'diameter': 2., 'depth': 8., 'tap_standard': 'unified_inch',
        'designation': designation, 'tolerance': tolerance, 'modeled': False,
    }, block.id)


class UnifiedInternalClassTest(TestCase):
    def test_reference_pitch_limits_distinguish_classes_without_changing_shared_minor_bore(self):
        for size, low, high, pitch, maxima in (
            ('1/4-20 UNC', .1959, .2067, .2175, (.2248, .2223, .2211)),
            ('1/4-28 UNF', .2113, .2190, .2268, (.2333, .2311, .2300)),
        ):
            self.assertEqual(available_unified_internal_classes(size), ('1B', '2B', '3B'))
            for tag, upper in zip(('1B', '2B', '3B'), maxima, strict=True):
                with self.subTest(size=size, tag=tag):
                    record = unified_internal_class(size, tag)
                    self.assertAlmostEqual(record.minor_minimum, low * 25.4)
                    self.assertAlmostEqual(record.minor_maximum, high * 25.4)
                    self.assertAlmostEqual(record.pitch_minimum, pitch * 25.4)
                    self.assertAlmostEqual(record.pitch_maximum, upper * 25.4)
        self.assertEqual(available_unified_internal_classes('#10-24 UNC'), ('2B', '3B'))
        for name, tag in (('#10-24 UNC', '1B'), ('1/4-20 UNC', '2A'), ('1/4-20 UNC', '6H')):
            with self.subTest(name=name, tag=tag), self.assertRaisesRegex(ValueError, 'supported Unified internal class'):
                unified_internal_class(name, tag)

    def test_native_bore_and_cosmetic_trace_rebuild_with_same_minor_diameter_on_class_edit(self):
        graph, block, index = stock()
        hole = tapped(graph, block, index, '1/4-20 UNC', '2B')
        graph = graph.inserting(len(graph.features), [hole])
        volume = graph.latest_solid.volume
        (trace,) = graph.drilled_threads[hole.id]
        radius = .1959 * 25.4 / 2
        self.assertAlmostEqual(trace.radius, radius, places=8)
        self.assertTrue(trace.trace_lines())
        self.assertFalse(any(face.geom_type == cad.GeomType.BSPLINE for face in graph.latest_solid.faces()))
        graph.edit(hole.id, parameters={**graph.feature_step(hole.id).parameters, 'tolerance': '3B'})
        self.assertEqual(graph.feature_step(hole.id).parameters['tolerance'], '3B')
        self.assertAlmostEqual(graph.latest_solid.volume, volume, places=8)
        self.assertAlmostEqual(graph.drilled_threads[hole.id][0].radius, radius, places=8)
        self.assertLess(unified_internal_class('1/4-20 UNC', '3B').pitch_maximum,
                        unified_internal_class('1/4-20 UNC', '2B').pitch_maximum)

    def test_modeled_or_unsupported_class_refuses_instead_of_falling_back_to_basic(self):
        graph, _, index = stock()
        shape, opening = graph.latest_solid, graph.latest_solid.faces()[index]
        for name, tag, modeled, reason in (
            ('1/4-20 UNC', '2B', True, 'cosmetic Hole only'),
            ('1/4-20 UNC', '2A', False, 'supported Unified internal class'),
            ('#10-24 UNC', '1B', False, 'supported Unified internal class'),
        ):
            with self.subTest(name=name, tag=tag), self.assertRaisesRegex(ValueError, reason):
                _build_holes(shape, opening, 2., 8., designation=name, tolerance=tag, modeled=modeled,
                             tap_standard='unified_inch')

    def test_archive_706_keeps_supported_class_and_old_basic_archive_is_unchanged(self):
        graph, block, index = stock()
        basic = graph.inserting(1, [tapped(graph, block, index, '1/4-28 UNF', None)])
        classed = graph.inserting(1, [tapped(graph, block, index, '1/4-28 UNF', '1B')])
        self.assertAlmostEqual(classed.drilled_threads[classed.features[-1].id][0].radius,
                               .2113 * 25.4 / 2, places=8)
        with TemporaryDirectory() as folder:
            plain, filename = Path(folder, 'Basic UNC.fcad'), Path(folder, 'Classed UNF.fcad')
            save_snapshot(plain, basic.latest_solid, [], [], feature_graph=basic)
            reopened = load_snapshot(plain, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), basic.to_data())
            with ZipFile(plain) as saved:
                self.assertEqual(json.loads(saved.read('manifest.json'))['version'], 230)
            save_snapshot(filename, classed.latest_solid, [], [], feature_graph=classed)
            opened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), classed.to_data())
            with ZipFile(filename) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'], UNIFIED_INTERNAL_CLASS_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta, 'version': 705})
            with ZipFile(filename, 'w') as saved:
                for name, data in entries.items():
                    saved.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Unified internal class archive'):
                load_snapshot(filename, include_feature_graph=True)


class NativeUnifiedClassHoleTest(dialog_fixture.HoleReferenceDialogTest):
    def test_native_class_selection_reference_russian_timeline_edit_and_undo(self):
        graph, _, index = stock()
        z = graph.latest_solid.faces()[index].center().Z
        dialog = self.scene(graph, index, (0., 0., z))
        controls = dialog.controls
        controls['hole_tap_type'].setCurrentIndex(controls['hole_tap_type'].findData('tapped'))
        controls['tap_standard'].setCurrentIndex(controls['tap_standard'].findData('unified_inch'))
        dialog.update_preview()
        size, field = controls['inch_designation'], controls['inch_tolerance']
        self.assertEqual(tuple(field.itemData(i) for i in range(field.count())), (None, '1B', '2B', '3B'))
        field.setCurrentIndex(field.findData('2B'))
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        language = ShellLanguage(SimpleNamespace(window=self.window))
        language.locale = 'Russian'
        language.translate_hole_thread_panel(dialog)
        self.assertIn('средний диаметр', dialog.tap_profile.text())
        self.assertIn('5.646', dialog.tap_profile.text())
        size.setCurrentIndex(size.findData('#10-24 UNC'))
        dialog.update_preview()
        self.assertEqual(tuple(field.itemData(i) for i in range(field.count())), (None, '2B', '3B'))
        self.assertEqual(field.currentData(), '2B')
        size.setCurrentIndex(size.findData('1/4-20 UNC'))
        dialog.update_preview()
        field.setCurrentIndex(field.findData('2B'))
        dialog.update_preview()
        original = graph.to_data()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        commit_parametric_operation(self.manager, dialog)
        saved = self.manager.parametric_graph.features[-1]
        self.assertEqual(saved.parameters['tolerance'], '2B')
        self.assertEqual(len(self.manager.graph_undo), 1)
        editor = FeatureEditor(SimpleNamespace(window=self.window, action_manager=self.manager), saved)
        edit_class = editor.fields[('tolerance',)][0]
        self.assertEqual(edit_class.currentData(), '2B')
        edit_class.setCurrentIndex(edit_class.findData('3B'))
        editor.refresh()
        self.assertIsNotNone(editor.edited)
        self.assertEqual(editor.parameters()['tolerance'], '3B')
        self.assertIn('5.616', editor.unified_class_reference.text())
        editor.reject()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), original)
