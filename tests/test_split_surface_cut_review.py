"""One native dock reviews verified surface cut ownership and restores fresh highlights."""
import math
import unittest

import build123d as cad
from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from UI.main.shell_language import ShellLanguage
from UI.model.split_face import prepare_face_patches
from UI.model.split_face_groups import group_options, review_split_face_groups
from UI.model.split_face_review import same_patch_locus, same_seam_locus
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_split_face_complete_surface import _datum_graph, _pin, _top
from test_zz_split_face_tool_review import select_face


class CompleteCutReviewModelTest(unittest.TestCase):
    def test_native_tool_reports_track_crossed_fragments_per_pinned_face_and_group(self):
        graph, stock, x_plane, y_plane = _datum_graph()
        source = graph.latest_solid
        top = _top(source)['index']
        bottom = select_face(source, (0., 0., -1.))['index']
        rows = [_pin(graph, stock, top, x_plane, y_plane), _pin(graph, stock, bottom, x_plane)]
        reports = []
        shape, seams, _ = review_split_face_groups(source, stock.id, graph.body_names[stock.id], rows,
                                                   graph.results, include_patches=True, section_reviews=reports)
        self.assertAlmostEqual(shape.volume, source.volume)
        self.assertEqual([(r.group_index, r.target_index, r.tool_index) for r in reports],
                         [(0, top, 0), (0, top, 1), (1, bottom, 0)])
        self.assertEqual([len(r.seams) for r in reports], [2, 2, 1])
        self.assertEqual([round(r.length, 7) for r in reports], [16., 20., 16.])
        self.assertAlmostEqual(math.fsum(edge.length for edge in seams), sum(r.length for r in reports))
        self.assertTrue(all(any(edge.is_same(candidate) for candidate in seams)
                            for record in reports for edge in record.seams))

    def test_failed_group_leaves_no_reports_even_after_a_valid_group(self):
        graph, stock, x_plane, y_plane = _datum_graph()
        source = graph.latest_solid
        top = _top(source)['index']
        bottom = select_face(source, (0., 0., -1.))['index']
        good = _pin(graph, stock, top, x_plane)
        bad = _pin(graph, stock, bottom, y_plane, y_plane)
        out = []
        with self.assertRaises(ValueError):
            review_split_face_groups(source, stock.id, graph.body_names[stock.id], [good, bad],
                                     graph.results, section_reviews=out)
        self.assertEqual(out, [])

    def test_equal_region_areas_and_lengths_do_not_imply_same_native_geometry(self):
        first = cad.Face.make_rect(2., 2.)
        identical = cad.Face.make_rect(2., 2.)
        other = first.translate((.5, 0., 0.))
        self.assertTrue(same_patch_locus(first, identical))
        self.assertFalse(same_patch_locus(first, other))
        edges = tuple(first.edges())
        self.assertTrue(same_seam_locus(edges, tuple(reversed(identical.edges()))))
        self.assertFalse(same_seam_locus(edges, tuple(other.edges())))
        self.assertFalse(same_seam_locus(edges, edges[:-1]))


class CompleteCutReviewViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        flow_fixture.FusionModifyFlowTest.setUpClass()
        cls.app = flow_fixture.FusionModifyFlowTest.app

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        dialog = self.owner.active_operation_dialog
        if dialog is not None and isValid(dialog):
            dialog.reject()

    def open_review(self):
        owner, manager = self.owner, self.owner.action_manager
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        palette = owner.window.palette()
        palette.setColor(QtGui.QPalette.Window, QtGui.QColor('#22262d'))
        palette.setColor(QtGui.QPalette.WindowText, QtGui.QColor('#e8edf2'))
        owner.window.setPalette(palette)
        graph, stock, x_plane, y_plane = _datum_graph()
        manager.install_parametric_graph(graph, reset_history=True)
        owner.command_actions['split_face'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.face_indices = {_top(manager.current_part)['index']}
        dialog.tool_kind.setCurrentIndex(dialog.tool_kind.findData('plane'))
        dialog.selected_tools = [{'kind': 'plane', 'feature_id': feature.id} for feature in (x_plane, y_plane)]
        dialog.complete_sections.setChecked(True)
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        return dialog, graph

    def test_same_preview_restores_region_then_tool_with_new_actor_and_one_undo(self):
        dialog, graph = self.open_review()
        manager = self.owner.action_manager
        tree = dialog.patch_summary
        faces = tree.topLevelItem(0)
        tree.setCurrentItem(faces.child(1))
        first_actor = dialog.patch_actor
        self.assertIsNotNone(first_actor)
        old_patch = dialog.reviewed_patches[0].patches[1]
        dialog.update_preview()
        self.assertIsNotNone(tree.currentItem())
        self.assertIsNotNone(dialog.patch_actor)
        self.assertIsNot(dialog.patch_actor, first_actor)
        self.assertFalse(manager.highlight_renderer.HasViewProp(first_actor))
        target, region = tree.currentItem().data(0, QtCore.Qt.UserRole)
        self.assertTrue(same_patch_locus(old_patch, dialog.reviewed_patches[target].patches[region]))

        tool_root = tree.topLevelItem(1)
        self.assertIn('Проверенные разрезы', tool_root.text(0))
        self.assertEqual(tool_root.childCount(), 2)
        first_tool, second_tool = tool_root.child(0), tool_root.child(1)
        self.assertIn('Datum across X', first_tool.text(0))
        self.assertIn('16', first_tool.text(2))
        self.assertIn('Datum across Y', second_tool.text(0))
        self.assertIn('20', second_tool.text(2))
        old_region_actor = dialog.patch_actor
        tree.setCurrentItem(second_tool)
        self.assertFalse(manager.highlight_renderer.HasViewProp(old_region_actor))
        old_seam_actor = dialog.patch_actor
        self.assertIsNotNone(old_seam_actor)
        self.assertFalse(dialog.seam_actor.GetVisibility())
        self.assertFalse(old_seam_actor.GetPickable())
        dialog.update_preview()
        self.assertIn('Datum across Y', tree.currentItem().text(0))
        self.assertIsNotNone(dialog.patch_actor)
        self.assertIsNot(dialog.patch_actor, old_seam_actor)
        self.assertFalse(manager.highlight_renderer.HasViewProp(old_seam_actor))
        self.assertFalse(dialog.seam_actor.GetVisibility())
        self.assertIs(manager.parametric_graph, graph)
        active = dialog.patch_actor
        dialog.accept()
        self.assertFalse(manager.highlight_renderer.HasViewProp(active))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_changed_review_clears_the_selection_and_cancel_never_leaves_preview(self):
        dialog, graph = self.open_review()
        manager = self.owner.action_manager
        tree = dialog.patch_summary
        tree.setCurrentItem(tree.topLevelItem(0).child(0))
        old_patch = dialog.patch_actor
        self.assertIsNotNone(old_patch)
        dialog.selected_tools.pop()
        dialog.update_preview()
        self.assertIsNone(tree.currentItem())
        self.assertIsNone(dialog.patch_actor)
        self.assertFalse(manager.highlight_renderer.HasViewProp(old_patch))
        self.assertEqual(tree.topLevelItem(1).childCount(), 1)
        tree.setCurrentItem(tree.topLevelItem(1).child(0))
        self.assertIsNotNone(dialog.patch_actor)
        ghost = dialog.patch_actor
        dialog.selected_tools.clear()
        dialog.update_preview()
        self.assertEqual(tree.topLevelItemCount(), 0)
        self.assertIsNone(dialog.patch_actor)
        self.assertFalse(manager.highlight_renderer.HasViewProp(ghost))
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.undo_solid())
