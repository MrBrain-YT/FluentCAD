"""Scene-picking, reference previews, and History integration for Hole."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.extrude_dialog import SolidFeatureDialog
from UI.main.feature_editor import FeatureEditor
from UI.main.parametric_operations import commit_parametric_operation
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.hole_position_refs import CIRCULAR_HOLE_BRANCH, CIRCULAR_HOLE_REFERENCE
from UI.model.hole_round_limit import ROUND_HOLE_LIMIT
from UI.model.surface_operations import hole_face_offsets
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_hole_round_end import input_scene


class HoleReferenceDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def scene(self, graph, index, initial):
        self.plotter = pv.Plotter(off_screen=True, window_size=(790, 590))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(graph, record=False)
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, self.window)
        dialog = SolidFeatureDialog(self.manager, 'hole', self.window)
        self.addCleanup(dialog.clear_preview)
        dialog.face_index, dialog.face_indices, dialog.selected_body = index, {index}, 0
        dialog.picking_geometry = False
        part = graph.latest_solid
        face = part.faces()[index]
        dialog._set_hole_offsets(*hole_face_offsets(face, initial))
        dialog.controls['diameter'].setValue(1.)
        dialog.controls['depth'].setValue(2.)
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        return dialog

    def cursor(self, xyz):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*xyz, 1.)
        renderer.WorldToDisplay()
        self.plotter.iren.interactor.SetEventPosition(*(round(p) for p in renderer.GetDisplayPoint()[:2]))

    def pick_edge(self, dialog, slot, point):
        dialog.toggle_hole_reference(slot)
        self.cursor(point)
        dialog.hole_scene_hover()
        self.assertEqual(self.manager.hover_target[0], 'edge')
        dialog.scene_click()
        i = dialog.hole_reference_edges[slot]
        self.assertIsNotNone(i, dialog.message.text())
        self.assertIsNone(self.manager.hover_target)
        return self.manager.current_part.edges()[i]

    def test_circle_picker_preview_formula_clear_and_no_history_on_cancel(self):
        cylinder = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': [10, 6]})
        graph = FeatureGraph([cylinder], {'inset':3.})
        part = graph.latest_solid
        index = max(range(len(part.faces())), key=lambda k: part.faces()[k].center().Z)
        z = part.faces()[index].center().Z
        dialog = self.scene(graph, index, (6, 0, z))
        self.plotter.view_xy()
        self.plotter.reset_camera()
        self.plotter.render()
        edge = self.pick_edge(dialog, 0, (10, 0, z))
        self.assertTrue(edge.is_closed)
        field = dialog.controls['reference_1']
        self.assertAlmostEqual(field.value(), 4.)
        field.load_parameter('inset', graph.values_for())
        dialog.update_preview()
        self.assertAlmostEqual(dialog.hole_center_points()[0][0], 7.)
        self.assertFalse(self.plotter.renderer.actors['hole_reference_dimensions'].GetPickable())
        dialog.clear_hole_reference(0)
        self.assertAlmostEqual(dialog.hole_center_points()[0][0], 7.)
        self.assertNotIn('hole_reference_dimensions', self.plotter.renderer.actors)
        dialog.reject()
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)

    def test_russian_panel_translates_visible_choices_without_changing_saved_data(self):
        from UI.main.shell_language import ShellLanguage
        from test_zz_hole_rims import fixture

        graph, _, _, index, face, _ = fixture()
        dialog = self.scene(graph, index, (0., 0., face.center().Z))
        language = ShellLanguage(SimpleNamespace(window=self.window))
        self.addCleanup(self.app.removeEventFilter, language)
        language.locale = 'Russian'
        language.translate_hole_thread_panel(dialog)
        mode = dialog.controls['placement']
        index = mode.findData('rims')
        self.assertGreaterEqual(index, 0)
        self.assertEqual(mode.itemText(index), 'По круглым отверстиям')
        self.assertEqual(dialog.windowTitle(), 'Hole')
        mode.setCurrentIndex(index)
        self.assertEqual(mode.currentData(), 'rims')
        language.locale = 'English'
        language.translate_hole_thread_panel(dialog)
        self.assertEqual(mode.currentText(), 'From Circular Openings')
        self.assertEqual(mode.currentData(), 'rims')
        dialog.reject()

    def test_two_references_preserve_expression_when_first_removed_then_commit_one_undo(self):
        stock = Feature.create('Block', 'primitive', {'type':'box', 'dimensions':[20, 16, 6]})
        # Author the existing reference hole on a real named planar face.
        base = FeatureGraph([stock])
        top = max(range(len(base.latest_solid.faces())), key=lambda k: base.latest_solid.faces()[k].center().Z)
        from UI.model.geometry_references import make_reference

        cut = Feature.create('Existing hole', 'hole', {
            'face': make_reference(stock.id, base.latest_solid, 'face', top, base.body_names[stock.id]),
            'diameter':4., 'depth':10., 'offset_u':0., 'offset_v':0.,
        }, stock.id)
        graph = FeatureGraph([stock, cut], {'inset':3.})
        part = graph.latest_solid
        index = max(range(len(part.faces())), key=lambda k: part.faces()[k].center().Z)
        z = part.faces()[index].center().Z
        dialog = self.scene(graph, index, (4, 3, z))
        self.plotter.view_xy()
        self.plotter.reset_camera()
        self.plotter.render()
        self.pick_edge(dialog, 0, (0, -8, z))
        self.pick_edge(dialog, 1, (2, 0, z))
        dialog.controls['reference_2'].load_parameter('inset', graph.values_for())
        dialog.update_preview()
        params_before = graph.to_data()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertGreater(dialog.hole_center_points()[0][0], 0.)
        dialog.hole_other_branch.setChecked(True)
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertLess(dialog.hole_center_points()[0][0], 0.)
        commit_parametric_operation(self.manager, dialog)
        saved = self.manager.parametric_graph.features[-1]
        self.assertIn(CIRCULAR_HOLE_BRANCH, saved.parameters)
        self.assertEqual(saved.parameters['position_references'][1]['distance'], 'inset')
        self.assertFalse(self.manager.parametric_graph.latest_solid.is_inside((-4., 3., z-1.)))
        self.assertTrue(self.manager.parametric_graph.latest_solid.is_inside((4., 3., z-1.)))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), params_before)
        dialog.clear_hole_reference(0)
        self.assertEqual(dialog.controls['reference_1'].stored_expression(), 'inset')
        self.assertIsNone(dialog.hole_reference_edges[1])
        dialog.reject()
        self.assertEqual(self.manager.parametric_graph.to_data(), params_before)

    def test_picks_two_native_openings_in_scene_and_rebuilds_concentric_counterbore(self):
        from test_zz_hole_rims import fixture
        from UI.model.hole_rims import HOLE_RIMS

        graph, _, _, index, face, _ = fixture()
        z = face.center().Z
        dialog = self.scene(graph, index, (0., 0., z))
        self.plotter.view_xy()
        self.plotter.reset_camera()
        self.plotter.render()
        select = dialog.controls['placement']
        select.setCurrentIndex(select.findData('rims'))
        self.assertTrue(dialog.picking_centers)
        self.assertFalse(dialog.controls['offset_u'].isEnabled())
        kind = dialog.controls['hole_kind']
        kind.setCurrentIndex(kind.findData('counterbore'))
        dialog.controls['diameter'].setValue(4.)
        dialog.controls['head_diameter'].setValue(6.)
        dialog.controls['head_depth'].setValue(1.)
        for xyz in ((-4., 0., z), (4., 0., z)):
            self.cursor(xyz)
            dialog.hole_scene_hover()
            self.assertEqual(self.manager.hover_target[0], 'edge')
            dialog.scene_click()
        self.assertEqual(len(dialog.hole_rim_indices), 2, dialog.message.text())
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertFalse(self.plotter.renderer.actors['hole_rim_edges'].GetPickable())
        commit_parametric_operation(self.manager, dialog)
        result = self.manager.parametric_graph
        self.assertEqual(len(result.features[-1].parameters[HOLE_RIMS]), 2)
        self.assertFalse(result.latest_solid.is_inside((-3.5, 0., z-.5)))
        self.assertTrue(result.latest_solid.is_inside((-3.5, 0., z-1.5)))
        dialog.reject()
        self.assertNotIn('hole_rim_edges', self.plotter.renderer.actors)

    def test_thread_set_clicks_preview_two_separate_traces_and_cancel_is_reversible(self):
        from UI.main.solid_detail_dialog import SolidDetailDialog
        from UI.model.thread_face_sets import THREAD_FACE_SET
        from test_zz_thread_face_sets import fixture, cylinder_indices

        graph, _ = fixture()
        self.plotter = pv.Plotter(off_screen=True, window_size=(790, 590))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(graph, record=False)
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, self.window)
        dialog = SolidDetailDialog(self.manager, 'thread', self.window, face_indices=[])
        dialog.controls[THREAD_FACE_SET].setChecked(True)
        dialog.controls['modeled'].setChecked(False)
        for index in cylinder_indices(graph.latest_solid):
            with patch.object(self.manager, '_get_face_under_mouse', return_value=(index, None)):
                dialog.scene_click()
        self.assertEqual(len(dialog.indices), 2)
        dialog.toggle_faces()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIn('cosmetic_thread_trace', self.plotter.renderer.actors)
        self.assertTrue(dialog.parameters()[THREAD_FACE_SET])
        self.assertEqual(len(dialog.parameters()['faces']), 2)
        self.assertIs(self.manager.parametric_graph, graph)
        dialog.reject()
        self.assertNotIn('cosmetic_thread_trace', self.plotter.renderer.actors)
        self.assertFalse(self.manager.graph_undo)

    def test_thread_station_dropdowns_save_verified_planes_and_restore_in_history(self):
        from UI.main.solid_detail_dialog import SolidDetailDialog
        from UI.model.thread_stations import THREAD_END_STATION, THREAD_START_STATION
        from test_zz_thread_stations import fixture

        f = fixture()
        self.plotter = pv.Plotter(off_screen=True, window_size=(790, 590))
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(f.graph, record=False)
        self.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, self.window)
        dialog = SolidDetailDialog(self.manager, 'thread', self.window, face_indices=[f.index])
        try:
            dialog.controls['modeled'].setChecked(False)
            for key, feature in ((THREAD_START_STATION, f.first), (THREAD_END_STATION, f.last)):
                field = dialog.thread_stations[key]
                target = {'kind':'plane', 'feature_id':feature.id}
                self.assertGreaterEqual(field.findData(target), 1)
                field.setCurrentIndex(field.findData(target))
            dialog.update_preview()
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            self.assertIn('cosmetic_thread_trace', self.plotter.renderer.actors)
            saved = dialog.candidate.features[-1]
            self.assertEqual(saved.parameters[THREAD_END_STATION]['feature_id'], f.last.id)
            graph = dialog.candidate
        finally:
            dialog.reject()
        self.manager.install_parametric_graph(graph, record=False)
        editor = SolidDetailDialog(self.manager, 'thread', self.window, editing=saved)
        self.assertEqual(editor.thread_stations[THREAD_START_STATION].currentData()['feature_id'], f.first.id)
        editor.reject()

    def test_round_limit_scene_selection_commit_and_timeline_recompute(self):
        graph, _, _, _, _, (index, face), end = input_scene()
        dialog = self.scene(graph, index, (1.5, 0, face.center().Z))
        extent = dialog.controls['extent']
        extent.setCurrentIndex(extent.findData('to'))
        dialog.picking_depth = dialog.picking_geometry = True
        with patch.object(self.manager, '_get_face_under_mouse', return_value=(end, None)):
            dialog.hole_scene_hover()
            self.assertEqual(self.manager.hover_target, ('face', end))
            dialog.scene_click()
        self.assertIn(ROUND_HOLE_LIMIT, dialog.hole_parameters(save_expressions=True))
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        commit_parametric_operation(self.manager, dialog)
        saved = self.manager.parametric_graph.features[-1]
        self.assertTrue(saved.parameters[ROUND_HOLE_LIMIT])
        self.assertIn(saved.id, self.manager.parametric_graph.results)
        editor = FeatureEditor(SimpleNamespace(window=self.window, action_manager=self.manager), saved)
        editor.fields['diameter',][0].setText('diam')
        editor.refresh()
        self.assertIsNotNone(editor.edited, editor.message.text())
        self.assertEqual(editor.edited.parameters['diameter'], 'diam')
        self.assertTrue(editor.edited.parameters[ROUND_HOLE_LIMIT])
        editor.reject()
        dialog.reject()
