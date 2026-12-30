"""Real Qt selection, preview, timeline editing, legacy and remember-size paths."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import build123d as cad
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.feature_editor import FeatureEditor
from UI.main.parametric_operations import commit_parametric_operation
from UI.main.solid_detail_dialog import SolidDetailDialog
from UI.model.ActionManager import ActionManager
from UI.model.thread_classes import CLASS_PROFILE, CLASS_PROFILE_V1
from UI.model.modeled_unified_class import MODELED_UNIFIED_CLASS, axial_material_intervals
from UI.model.solid_details import thread_span
from test_sketch_scene_constraints import dispose_viewport_test_widget
import test_unified_bore_thread_class as bore
import test_unified_external_thread_class as shaft
import test_unified_internal_hole_class as tap
import test_zz_hole_reference_dialog as hole_dialog


def choices(field):
    return [field.itemData(i) for i in range(field.count()) if field.model().item(i).isEnabled()]


def select(field, value):
    if value not in choices(field):
        raise AssertionError((value, choices(field)))
    field.setCurrentIndex(field.findData(value))


class ThreadClassDialogTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def scene(self, graph):
        self.window = QtWidgets.QMainWindow()
        plotter = pv.Plotter(off_screen=True, window_size=(790, 590))
        self.addCleanup(plotter.close)
        self.addCleanup(dispose_viewport_test_widget, self.window)
        self.manager = ActionManager(plotter)
        self.manager.install_parametric_graph(graph, record=False)

    def test_expanded_thread_choices_keep_defaults_and_distinguish_legacy(self):
        graph, _, index = shaft.stock(6.35)
        self.scene(graph)
        dialog = SolidDetailDialog(self.manager, 'thread', self.window, face_indices=[index])
        self.addCleanup(dialog.reject)
        select(dialog.thread_type, 'iso_metric')
        self.assertEqual(dialog.thread_designation.currentData(), 'M2x0.4')
        select(dialog.thread_type, 'unified_inch')
        self.assertEqual(dialog.thread_designation.currentData(), '#4-40 UNC')
        dialog.controls['modeled'].setChecked(False)
        select(dialog.thread_size, '1/4')
        dialog.flush_preview()
        self.assertIsNone(dialog.thread_class_profile.currentData())
        select(dialog.thread_designation, '1/4-32 UNEF')
        dialog.flush_preview()
        field = dialog.unified_external_tolerance
        self.assertEqual(choices(field), [None, '2A', '3A'])
        select(field, '2A')
        dialog.flush_preview()
        self.assertIn('32 TPI', dialog.thread_summary.text())
        self.assertEqual(dialog.parameters()[CLASS_PROFILE], CLASS_PROFILE_V1)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        select(dialog.thread_class_profile, None)
        dialog.flush_preview()
        self.assertEqual(choices(field), [None])
        self.assertEqual(field.currentData(), '2A')
        self.assertIsNone(dialog.result_shape)
        select(field, None)
        dialog.flush_preview()
        self.assertNotIn(CLASS_PROFILE, dialog.parameters())
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())

    def test_cosmetic_unef_hole_defaults_to_current_limits_and_reopens_in_editor(self):
        fixture = hole_dialog.HoleReferenceDialogTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        graph, _, i = tap.stock()
        dialog = fixture.scene(graph, i, (0., 0., graph.latest_solid.faces()[i].center().Z))
        c = dialog.controls
        select(c['hole_tap_type'], 'tapped')
        self.assertEqual(c['designation'].currentData(), 'M6x1')
        self.assertEqual(c['inch_designation'].currentData(), '1/4-20 UNC')
        select(c['tap_standard'], 'unified_inch')
        c['modeled'].setChecked(False)
        select(c['inch_designation'], '1/4-32 UNEF')
        c['depth'].setValue(7.)
        dialog.flush_preview()
        self.assertEqual(choices(c['inch_tolerance']), [None, '2B', '3B'])
        select(c['inch_tolerance'], '2B')
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIn('5.5880', dialog.tap_profile.text())
        commit_parametric_operation(fixture.manager, dialog)
        feature = fixture.manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters[CLASS_PROFILE], CLASS_PROFILE_V1)
        editor = FeatureEditor(SimpleNamespace(window=fixture.window, action_manager=fixture.manager), feature)
        self.addCleanup(editor.reject)
        field = editor.fields[('tolerance',)][0]
        self.assertEqual(choices(field), [None, '2B', '3B'])
        select(field, '3B')
        editor.refresh()
        self.assertIsNotNone(editor.edited, editor.message.text())
        self.assertEqual(editor.parameters()['designation'], '1/4-32 UNEF')
        self.assertEqual(editor.parameters()['tolerance'], '3B')

    def test_tiny_metric_hole_rejects_missing_field_until_class_is_reselected(self):
        fixture = hole_dialog.HoleReferenceDialogTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        graph, _, i = tap.stock()
        dialog = fixture.scene(graph, i, (0., 0., graph.latest_solid.faces()[i].center().Z))
        c = dialog.controls
        select(c['hole_tap_type'], 'tapped')
        c['modeled'].setChecked(False)
        c['depth'].setValue(2.)
        dialog.flush_preview()
        self.assertEqual(c['tolerance'].currentData(), '6H')
        select(c['designation'], 'M1x0.2')
        dialog.flush_preview()
        self.assertEqual(choices(c['tolerance']), [None, '4H'])
        self.assertEqual(c['tolerance'].currentData(), '6H')
        self.assertIsNone(dialog.result_shape)
        select(c['tolerance'], '4H')
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIn('0.8020', dialog.tap_profile.text())
        self.assertEqual(dialog.hole_parameters()[CLASS_PROFILE], CLASS_PROFILE_V1)
        select(dialog.thread_class_profile, None)
        dialog.flush_preview()
        self.assertEqual(choices(c['tolerance']), [None])
        self.assertIsNone(dialog.result_shape)
        dialog.reject()

    def test_external_metric_class_changes_preview_and_remembers_only_on_apply(self):
        graph, _, index = shaft.stock(6.)
        self.scene(graph)
        values = {}
        settings = Mock()
        settings.value.side_effect = values.get
        settings.setValue.side_effect = values.__setitem__
        dialog = SolidDetailDialog(self.manager, 'thread', self.window, face_indices=[index], settings=settings)
        select(dialog.thread_type, 'iso_metric')
        dialog.refresh_thread_library(select='M6x1')
        dialog.controls['full'].setChecked(False)
        dialog.flush_preview()
        field = dialog.thread_tolerance
        self.assertIn('4g6g', choices(field))
        self.assertNotIn('6H', choices(field))

        def verify_preview(tolerance, pitch_diameter):
            solid = dialog.result_shape
            self.assertIsNotNone(solid, dialog.message.text())
            self.assertTrue(solid.is_valid)
            face = graph.latest_solid.faces()[index]
            axis, start, *_ = thread_span(face, None, None, length=5., designation='M6x1',
                                          tolerance=tolerance, thread_class_profile=CLASS_PROFILE_V1)
            frame = cad.Plane(start, z_dir=axis.direction)
            # At the pitch diameter a 1 mm thread has 0.5 mm of material per turn.
            rows = axial_material_intervals(solid, frame, pitch_diameter / 2, .29, .4, 4.6)
            widths = [b - a for a, b in rows if a > .400001 and b < 4.599999]
            self.assertGreaterEqual(len(widths), 2)
            for width in widths:
                self.assertAlmostEqual(width, .5, delta=.00016)
            # Default non-adaptive quadrature on helical faces can obscure the
            # small volume difference between two tolerance classes.
            props = GProp_GProps()
            error = BRepGProp.VolumeProperties_s(solid.wrapped, props, 1.e-9)
            self.assertLess(error, 1.e-7)
            return props.Mass()

        select(field, '6g')
        dialog.flush_preview()
        before = verify_preview('6g', 5.268)
        select(field, '4g6g')
        dialog.remember_thread_size.setChecked(True)
        dialog.flush_preview()
        self.assertGreater(verify_preview('4g6g', 5.2885), before + .1)
        self.assertIn('5.2885', dialog.external_class_summary.text())
        self.assertEqual(values, {})
        dialog.accept()
        preset = values['thread/rememberedPreset']
        self.assertEqual(preset[CLASS_PROFILE], CLASS_PROFILE_V1)
        self.assertEqual(preset['tolerance'], '4g6g')
        again = SolidDetailDialog(self.manager, 'thread', self.window, face_indices=[index], settings=settings)
        self.assertEqual(again.parameters()['tolerance'], '4g6g')
        self.assertEqual(again.parameters()[CLASS_PROFILE], CLASS_PROFILE_V1)
        again.reject()

    def test_modeled_inch_bore_and_legacy_edit_do_not_exchange_profiles(self):
        graph, hole, i = bore.bore(5.1)
        self.scene(graph)
        dialog = SolidDetailDialog(self.manager, 'thread', self.window, face_indices=[i])
        select(dialog.thread_type, 'unified_inch')
        dialog.refresh_thread_library(select='1/4-20 UNC')
        dialog.flush_preview()
        field = dialog.unified_external_tolerance
        self.assertEqual(choices(field), [None, '1B', '2B', '3B'])
        select(field, '2B')
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertLess(dialog.result_shape.volume, graph.latest_solid.volume)
        self.assertEqual(dialog.parameters()[CLASS_PROFILE], CLASS_PROFILE_V1)
        self.assertFalse(dialog.form.isRowVisible(dialog.controls[MODELED_UNIFIED_CLASS]))
        dialog.controls['modeled'].setChecked(False)
        dialog.flush_preview()
        self.assertEqual(dialog.parameters()[CLASS_PROFILE], CLASS_PROFILE_V1)
        self.assertAlmostEqual(dialog.result_shape.volume, graph.latest_solid.volume)
        select(field, '1B')
        dialog.refresh_thread_library(select='#4-40 UNC')
        dialog.update_preview()
        self.assertNotIn('1B', choices(field))
        self.assertIsNone(dialog.result_shape)
        dialog.reject()
        old = bore.thread_step(graph, hole, i, tolerance='2B')
        self.manager.install_parametric_graph(graph.inserting(2, [old]), record=False)
        edit = SolidDetailDialog(self.manager, 'thread', self.window, editing=old)
        self.assertIsNone(edit.thread_class_profile.currentData())
        self.assertNotIn(CLASS_PROFILE, edit.parameters())
        self.assertIn('1949', edit.external_class_summary.text())
        select(edit.thread_class_profile, CLASS_PROFILE_V1)
        edit.flush_preview()
        self.assertIn('5.5880', edit.external_class_summary.text())
        self.assertIn('cosmetic_thread_trace', self.manager.plotter.renderer.actors)
        self.assertEqual(edit.parameters()[CLASS_PROFILE], CLASS_PROFILE_V1)
        edit.reject()
        self.assertNotIn(CLASS_PROFILE, self.manager.parametric_graph.feature_step(old.id).parameters)

    def test_hole_and_timeline_use_same_class_or_restore_basic(self):
        fixture = hole_dialog.HoleReferenceDialogTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        graph, _, i = tap.stock()
        dialog = fixture.scene(graph, i, (0., 0., graph.latest_solid.faces()[i].center().Z))
        controls = dialog.controls
        select(controls['hole_tap_type'], 'tapped')
        select(controls['designation'], 'M6x1')
        controls['depth'].setValue(7.)
        dialog.flush_preview()
        self.assertIn('7H', choices(controls['tolerance']))
        self.assertNotIn('6g', choices(controls['tolerance']))
        select(controls['tolerance'], '7H')
        dialog.flush_preview()
        self.assertEqual(dialog.hole_parameters()['tolerance'], '7H')
        select(controls['designation'], 'M2x0.4')
        dialog.flush_preview()
        self.assertNotIn('7H', choices(controls['tolerance']))
        self.assertIsNone(dialog.result_shape)
        select(controls['tap_standard'], 'unified_inch')
        select(controls['inch_designation'], '1/4-20 UNC')
        controls['modeled'].setChecked(True)
        dialog.flush_preview()
        select(controls['inch_tolerance'], '2B')
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIn('5.5880', dialog.tap_profile.text())
        self.assertEqual(dialog.hole_parameters()[CLASS_PROFILE], CLASS_PROFILE_V1)
        commit_parametric_operation(fixture.manager, dialog)
        saved = fixture.manager.parametric_graph.features[-1]
        self.assertEqual(saved.parameters[CLASS_PROFILE], CLASS_PROFILE_V1)
        old_volume = fixture.manager.current_part.volume
        editor = FeatureEditor(SimpleNamespace(window=fixture.window, action_manager=fixture.manager), saved)
        self.assertEqual(editor.thread_class_profile.currentData(), CLASS_PROFILE_V1)
        self.assertNotIn((CLASS_PROFILE,), editor.fields)
        field = editor.fields[('tolerance',)][0]
        select(field, '3B')
        editor.refresh()
        self.assertIsNotNone(editor.edited, editor.message.text())
        self.assertNotAlmostEqual(editor.result_shape.volume, old_volume, places=3)
        self.assertEqual(editor.parameters()['tolerance'], '3B')
        select(field, None)
        editor.refresh()
        self.assertNotIn(CLASS_PROFILE, editor.parameters())
        editor.reject()
        self.assertTrue(fixture.manager.undo_solid())
        self.assertEqual(fixture.manager.parametric_graph.to_data(), graph.to_data())
