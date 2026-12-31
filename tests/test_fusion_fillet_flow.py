"""Command-first Modify operations through their actual Design shortcuts."""
import math
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import pyvista as pv
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.transforms import body_index_for_face


class FusionModifyFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.central_widget = QtWidgets.QWidget()
        owner.window.setCentralWidget(owner.central_widget)
        owner.main_layout = owner.get_main_layout()
        owner.tool_tabs_widgets, owner.command_actions, owner.global_actions = {}, {}, []
        owner.add_timeline = Mock()
        owner.report_status = Mock()
        owner.timeline_preview = None
        owner.settings = Mock()
        owner.settings.value.side_effect = lambda name, default=None, **kwargs: default
        owner.shortcuts, owner.shortcut_registry = [], {}
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.add_workspace()
        widgets = QtWidgets.QVBoxLayout(owner.render_container)
        owner.plotter = QtWidgets.QWidget()
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.search = QtWidgets.QLineEdit()
        widgets.addWidget(self.search)
        widgets.addWidget(owner.plotter, 1)
        owner.operation_panel = QtWidgets.QFrame()
        panel = QtWidgets.QVBoxLayout(owner.operation_panel)
        owner.operation_title = QtWidgets.QToolButton()
        panel.addWidget(owner.operation_title)
        owner.operation_scroll = QtWidgets.QScrollArea()
        owner.operation_content = QtWidgets.QWidget()
        owner.operation_scroll.setWidget(owner.operation_content)
        QtWidgets.QVBoxLayout(owner.operation_content)
        panel.addWidget(owner.operation_scroll)
        widgets.addWidget(owner.operation_panel)
        owner.operation_panel.hide()
        owner.active_operation_dialog = None
        owner.register_design_shortcuts()
        feature = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        manager.install_parametric_graph(FeatureGraph([feature]), reset_history=True)
        handles = patch('UI.main.extrude_dialog.create_operation_handles', return_value=None)
        handles.start()
        self.addCleanup(handles.stop)
        for part in ('MoveAxisHandles', 'ParameterHandles'):
            handle = patch(f'UI.main.extrude_dialog.{part}')
            handle.start()
            self.addCleanup(handle.stop)
        self.addCleanup(self.close_dialog)
        owner.window.resize(1000, 620)
        owner.window.show()
        owner.window.activateWindow()
        self.app.processEvents()

    def close_dialog(self):
        if self.owner.active_operation_dialog is not None:
            self.owner.active_operation_dialog.reject()

    def press_f(self, target):
        target.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_F)

    def test_command_first_pick_preview_apply_and_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'fillet_selected')
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertIn('edges', dialog.message.text())
        manager._edge_at_cursor = Mock(return_value=0)
        manager._on_click()
        self.assertEqual(dialog.edge_indices, [0])
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertTrue(ok.isEnabled())
        self.assertLess(dialog.result_shape.volume, original.volume)
        self.assertIn('extrude_preview', manager.plotter.actors)
        self.assertIn('fillet_input_edges', manager.plotter.actors)
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        self.assertIs(manager.current_part, original)
        self.assertFalse(manager.graph_undo)

        dialog.controls['value'].setValue(0)
        dialog.flush_preview()
        self.assertFalse(ok.isEnabled())
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        dialog.controls['value'].setValue(.75)
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        ok.click()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertEqual(len(manager.graph_undo), 1)
        fillet = manager.parametric_graph.features[-1]
        self.assertEqual(fillet.kind, 'fillet')
        self.assertEqual(len(fillet.parameters['edges']), 1)
        self.assertNotIn('fillet_input_edges', manager.plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_locked_preview_ctrl_adds_and_removes_real_edges_without_reopening_picker(self):
        owner, manager = self.owner, self.owner.action_manager
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 30), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 7
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        iren = plotter.iren.interactor

        def point(y, *, ctrl=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(0., y, 3., 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            iren.SetEventPosition(round(x), round(y))
            iren.SetControlKey(int(ctrl))

        point(3.96)
        manager._on_hover()
        self.assertIsNotNone(manager.hover_actor)
        manager._on_click()
        first, = dialog.edge_indices
        dialog.controls['value'].setValue(.6)
        dialog.flush_preview()
        original_preview = dialog.result_shape
        dialog.toggle_edge_pick()
        self.assertFalse(dialog.picking_geometry)
        self.assertIs(dialog.result_shape, original_preview)

        point(-3.96)
        manager._on_hover()
        self.assertIsNone(manager.hover_actor)
        manager._on_click()
        self.assertEqual(dialog.edge_indices, [first])

        point(-3.96, ctrl=True)
        manager._on_hover()
        self.assertIsNotNone(manager.hover_actor)
        manager._on_click()
        self.assertEqual(len(dialog.edge_indices), 2)
        self.assertLess(dialog.result_shape.volume, original_preview.volume)
        self.assertFalse(dialog.picking_geometry)

        manager._on_click()
        self.assertEqual(dialog.edge_indices, [first])
        self.assertAlmostEqual(dialog.result_shape.volume, original_preview.volume)
        self.assertAlmostEqual(dialog.controls['value'].value(), .6)
        point(3.96, ctrl=True)
        manager._on_hover()
        self.assertIsNotNone(manager.hover_actor)
        dialog.reject()
        self.assertIsNone(manager.hover_actor)
        self.assertIsNone(manager.operation_scene_hover)
        self.assertIsNone(manager.operation_scene_click)
        self.assertEqual(manager.selected_edge_indices, set())
        self.assertFalse(manager.graph_undo)

    def test_rule_fillet_command_derives_shared_edges_and_rebuilds_saved_faces(self):
        from UI.model.rule_fillet import rule_fillet_edges
        from UI.model.surface_operations import fillet_edge_groups

        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertFalse(dialog.uses_rule_fillet())
        dialog.fillet_type.setCurrentIndex(dialog.fillet_type.findData('rule'))
        rule = dialog.rule_fillet
        rule.rule.setCurrentIndex(rule.rule.findData('between'))
        faces = list(original.faces())
        top = next(i for i, face in enumerate(faces) if face.normal_at().Z > .9)
        side = next(i for i, face in enumerate(faces) if face.normal_at().Y > .9)
        manager._get_face_under_mouse = Mock(return_value=(top, None))
        manager._on_click()
        self.assertIsNone(dialog.result_shape)
        rule.inputs[1].button.click()
        self.assertEqual(rule.active, 1)
        manager._on_click()
        self.assertIn('other set', dialog.message.text())
        manager._get_face_under_mouse.return_value = side, None
        manager._on_click()
        self.assertEqual(rule.geometry(), ('between', (top,), (side,)))
        edges = rule_fillet_edges(original, 'between', (top,), (side,))
        self.assertEqual(len(edges), 1)
        dialog.controls['rule_radius'].setValue(.75)
        dialog.flush_preview()
        expected = fillet_edge_groups(original, [(edges, .75, None)])
        self.assertAlmostEqual(dialog.result_shape.volume, expected.volume)
        self.assertFalse(manager.graph_undo)
        dlg_ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertTrue(dlg_ok.isEnabled(), dialog.message.text())
        dlg_ok.click()
        self.assertIsNone(owner.active_operation_dialog)
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, 'fillet')
        self.assertNotIn('edges', feature.parameters)
        self.assertEqual(feature.parameters['rule_fillet']['first'][0]['kind'], 'face')
        rebuilt = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(rebuilt.results[feature.id].volume, expected.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_rule_edge_filter_previews_and_edits_only_supported_matches(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.fillet_type.setCurrentIndex(dialog.fillet_type.findData('rule'))
        rule = dialog.rule_fillet
        top = next(i for i, face in enumerate(original.faces()) if face.normal_at().Z > .9)
        manager._get_face_under_mouse = Mock(return_value=(top, None))
        manager._on_click()
        rule.edge_types.setCurrentIndex(rule.edge_types.findData('concave'))
        self.assertIsNone(dialog.result_shape)
        self.assertIn('matching', dialog.message.text())
        rule.edge_types.setCurrentIndex(rule.edge_types.findData('convex'))
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['rule_fillet']['edge_type'], 'convex')
        self.assertLess(manager.current_part.volume, original.volume)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        field = editor.fields['rule_fillet', 'edge_type'][0]
        field.setCurrentIndex(field.findData('concave'))
        editor.refresh()
        self.assertFalse(editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        field.setCurrentIndex(field.findData('both'))
        editor.accept()
        self.assertNotIn('edge_type', manager.parametric_graph.features[-1].parameters['rule_fillet'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['rule_fillet']['edge_type'], 'convex')

    def test_rule_fillet_accepts_operation_sets_and_revalidates_exact_creation_faces(self):
        from UI.model.feature_graph import feature_dependencies
        from UI.model.geometry_references import make_reference

        owner, manager = self.owner, self.owner.action_manager
        prefix = manager.parametric_graph
        block = prefix.features[-1]
        stock = prefix.results[block.id]
        top = next(i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .9)
        hole = Feature.create('Hole 1', 'hole', {
            'face': make_reference(block.id, stock, 'face', top, prefix.body_names[block.id]),
            'diameter': 3., 'depth': 3.,
        }, block.id)
        manager.install_parametric_graph(FeatureGraph([block, hole], previous=prefix), reset_history=True)
        initial = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.fillet_type.setCurrentIndex(dialog.fillet_type.findData('rule'))
        rule = dialog.rule_fillet
        rule.source.setCurrentIndex(rule.source.findData('operations'))
        rule.edge_types.setCurrentIndex(rule.edge_types.findData('concave'))
        dialog.controls['rule_radius'].setValue(.3)
        self.assertEqual(rule.feature_rows[0][1].currentData(), hole.id)
        rule.toggle_operation(0)
        self.assertEqual(rule.feature_rows[0][2].text(), '1')
        result = dialog.result_shape
        self.assertIsNotNone(result, dialog.message.text())
        self.assertGreater(result.volume, initial.volume)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['rule_fillet']['operation_sets'], [[hole.id], []])
        self.assertIn(hole.id, feature_dependencies(feature))
        reopened = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(reopened.results[feature.id].volume, result.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, initial.volume)

    def test_full_round_command_uses_three_roles_and_undoes_one_exact_feature(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.fillet_type.setCurrentIndex(dialog.fillet_type.findData('full_round'))
        full = dialog.full_round
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['value']))
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['rule_radius']))
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        top, side, opposite, wrong_side = [
            next(i for i, face in enumerate(original.faces()) if sign * getattr(face.normal_at(), axis) > .9)
            for axis, sign in [('Z', 1), ('Y', 1), ('Y', -1), ('X', 1)]]
        manager._get_face_under_mouse = Mock()

        def click(index):
            manager._get_face_under_mouse.return_value = index, None
            manager._on_click()

        click(top)
        click(top)
        self.assertIn('already used', dialog.message.text())
        click(side)
        self.assertFalse(ok.isEnabled())
        click(wrong_side)
        self.assertIn('two parallel sides', dialog.message.text())
        self.assertFalse(ok.isEnabled())
        full.inputs[2].clear_button.click()
        click(opposite)
        self.assertTrue(ok.isEnabled(), dialog.message.text())
        self.assertEqual(full.faces, [top, side, opposite])
        preview_volume = dialog.result_shape.volume
        self.assertLess(preview_volume, original.volume)
        self.assertFalse(manager.graph_undo)
        ok.click()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, 'fillet')
        self.assertEqual(set(feature.parameters), {'full_round'})
        self.assertTrue(all(ref['kind'] == 'face' for ref in feature.parameters['full_round'].values()))
        restored = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(restored.results[feature.id].volume, preview_volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_full_round_cap_preserves_nonrectangular_lower_body_in_graph(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        owner, manager = self.owner, self.owner.action_manager
        lower = cad.Solid.make_box(18, 12, 3, cad.Plane(origin=(-4, -2, 0)))
        upper = cad.Solid.make_box(10, 8, 8, cad.Plane(origin=(0, 0, 3)))
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(lower.fuse(upper).clean())})
        manager.install_parametric_graph(FeatureGraph([stock]), reset_history=True)
        initial = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.fillet_type.setCurrentIndex(dialog.fillet_type.findData('full_round'))
        cap, a, b = [next(i for i, face in enumerate(initial.faces())
                          if face.center().Z > 6 and face.normal_at().dot(direction) > .9999)
                     for direction in (cad.Vector(0, 0, 1), cad.Vector(0, 1, 0), cad.Vector(0, -1, 0))]
        manager._get_face_under_mouse = Mock(side_effect=[(cap, None), (a, None), (b, None)])
        for _ in range(3):
            manager._on_click()
        result = dialog.result_shape
        self.assertIsNotNone(result, dialog.message.text())
        self.assertAlmostEqual(initial.volume - result.volume, (32. - 8. * math.pi) * 10.)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertIs(feature.parameters['full_round_cap'], True)
        replay = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(replay.results[feature.id].volume, result.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, initial.volume)

    def test_asymmetric_fillet_pick_first_face_flip_edit_and_rebuild(self):
        owner, manager = self.owner, self.owner.action_manager
        initial = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.radius_type.setCurrentIndex(dialog.radius_type.findData('asymmetric'))
        self.assertFalse(dialog.form.isRowVisible(dialog.fillet_tangent))
        self.assertTrue(dialog.form.isRowVisible(dialog.fillet_flip))
        edge = 0
        first = next(i for i, f in enumerate(initial.faces())
                     if any(e.is_same(initial.edges()[edge]) for e in f.edges()))
        manager._get_face_under_mouse = Mock(return_value=(first, None))
        manager._edge_on_face = Mock(return_value=edge)
        manager._on_click()
        dialog.controls['value'].setValue(1.25)
        dialog.controls['end_radius'].setValue(2.)
        dialog.fillet_flip.setChecked(True)
        dialog.flush_preview()
        result = dialog.result_shape
        self.assertIsNotNone(result, dialog.message.text())
        self.assertFalse(manager.graph_undo)
        self.assertAlmostEqual(initial.volume - result.volume, initial.edges()[edge].length * 2.5 * (1 - math.pi / 4))
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        params = feature.parameters['asymmetric_fillet']
        self.assertTrue(params['flip'])
        self.assertEqual(params['side']['kind'], 'face')
        replay = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(replay.results[feature.id].volume, result.volume)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        editor.fields['asymmetric_fillet', 'second_setback'][0].setText('1.75')
        editor.accept()
        self.assertGreater(manager.current_part.volume, result.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, result.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, initial.volume)

    def test_curvature_fillet_weight_updates_native_preview_and_history(self):
        owner, manager = self.owner, self.owner.action_manager
        initial = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertFalse(dialog.form.isRowVisible(dialog.fillet_weight))
        dialog.fillet_continuity.setCurrentIndex(dialog.fillet_continuity.findData('g2'))
        self.assertTrue(dialog.form.isRowVisible(dialog.fillet_weight))
        index = 0
        face = next(i for i, f in enumerate(initial.faces())
                    if any(e.is_same(initial.edges()[index]) for e in f.edges()))
        manager._get_face_under_mouse = Mock(return_value=(face, None))
        manager._edge_on_face = Mock(return_value=index)
        manager._on_click()
        dialog.controls['value'].setValue(1.75)
        dialog.fillet_weight.setValue(.5)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        low = dialog.result_shape.volume
        dialog.fillet_weight.setValue(1.5)
        dialog.flush_preview()
        high = dialog.result_shape.volume
        self.assertGreater(high, low)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['curvature_fillet']['tangency_weight'], 1.5)
        self.assertAlmostEqual(FeatureGraph.from_data(manager.parametric_graph.to_data()).results[feature.id].volume, high)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        editor.fields['curvature_fillet', 'tangency_weight'][0].setText('.5')
        editor.accept()
        self.assertAlmostEqual(manager.current_part.volume, low)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, high)

    def test_full_round_sets_commit_multiple_bodies_and_keep_untouched_identity(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        owner, manager = self.owner, self.owner.action_manager
        solids = [cad.Solid.make_box(10, 8, 6, cad.Plane(origin=(x, 0, 0))) for x in (0, 20, 40)]
        stock = Feature.create('Three bodies', 'frozen_body', {'brep': encode_body(cad.Part(solids))})
        manager.install_parametric_graph(FeatureGraph([stock]), reset_history=True)
        initial = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.fillet_type.setCurrentIndex(dialog.fillet_type.findData('full_round'))
        full = dialog.full_round

        def roles(center_x):
            return [next(i for i, face in enumerate(initial.faces())
                         if abs(face.center().X - center_x) < .1 and face.normal_at().dot(direction) > .9999)
                    for direction in (cad.Vector(0, 0, 1), cad.Vector(0, 1, 0), cad.Vector(0, -1, 0))]

        first, second = roles(5), roles(45)
        def pick(group):
            manager._get_face_under_mouse = Mock(side_effect=[(index, None) for index in group])
            # A selected set auto-advances its fields and ends picking on completion.
            for _ in range(3):
                manager._on_click()

        pick(first)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        full.set_list.add_button.click()
        self.assertIsNone(dialog.result_shape)
        pick(first)
        self.assertIn('separated rounding bands', dialog.message.text())
        full.set_list.remove_button.click()
        full.set_list.add_button.click()
        pick(second)
        result = dialog.result_shape
        self.assertIsNotNone(result, dialog.message.text())
        self.assertTrue(result.solids()[1].is_same(initial.solids()[1]))
        self.assertAlmostEqual(result.solids()[0].volume, result.solids()[2].volume)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(len(feature.parameters['full_round_sets']), 2)
        replay = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(replay.results[feature.id].volume, result.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, initial.volume)

    def test_full_round_timeline_reselects_original_body_and_keeps_later_move(self):
        import build123d as cad
        from UI.model.full_round_fillet import full_round_references
        from UI.model.geometry_references import make_reference
        from UI.model.legacy_conversion import encode_body
        from test_zz_annular_round import tube, tube_roles

        owner, manager = self.owner, self.owner.action_manager
        stock = Feature.create('Tube','frozen_body',{'brep':encode_body(cad.Part([tube()]))})
        graph = FeatureGraph([stock])
        original = graph.results[stock.id]
        top, bottom = tube_roles(original), tube_roles(original,top=False)
        refs = full_round_references(top, lambda i: make_reference(
            stock.id, original, 'face', i, graph.body_names[stock.id]))
        lip = Feature.create('Lip','fillet',{'full_round':refs,'full_round_cap':True,'extended_full_round':True},stock.id)
        move = Feature.create('Translate','move',{'translation':[20,0,0]},lip.id)
        graph = FeatureGraph([stock, lip, move])
        manager.install_parametric_graph(graph,reset_history=True)
        self.assertTrue(callable(owner.timeline_feature_editor(lip,graph)))
        dialog = owner.edit_feature_settings(lip)
        self.assertEqual(dialog.original_groups,(top,))
        self.assertFalse(dialog.ok.isEnabled())
        dialog.controls.clear(0)
        dialog.review()
        self.assertFalse(dialog.ok.isEnabled())
        with patch.object(dialog.history,'picked_face',return_value=(bottom[0],(0,0,0))):
            with patch.object(manager,'_pick_actor',return_value=object()):
                dialog.scene_click()
        dialog.review()
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        self.assertNotIn('timeline-full-round-edit',manager.plotter.actors)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIs(manager.parametric_graph,graph)

        dialog = owner.edit_feature_settings(lip)
        dialog.controls.clear(0)
        dialog.controls.pick(bottom[0])
        dialog.review()
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        dialog.accept()
        self.assertIsNone(owner.active_operation_dialog)
        updated = manager.parametric_graph
        self.assertEqual(updated.features[-1],move)
        self.assertEqual(updated.features[-2].id,lip.id)
        torus, = [f for f in updated.results[move.id].faces() if f.geom_type == cad.GeomType.TORUS]
        self.assertLess(torus.center().Z,2.01)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-2],lip)

    def test_press_pull_on_exact_round_face_edits_originating_timeline_feature(self):
        from UI.model.geometry_references import make_reference

        owner, manager = self.owner, self.owner.action_manager
        prefix = manager.parametric_graph
        block = prefix.features[-1]
        stock = prefix.results[block.id]
        edge = make_reference(block.id, stock, 'edge', 0, prefix.body_names[block.id])
        rounded = Feature.create('Original Fillet', 'fillet', {'edges': [edge], 'radius': .75}, block.id)
        manager.install_parametric_graph(FeatureGraph([block, rounded], previous=prefix), reset_history=True)
        shape = manager.current_part
        index = next(i for i, face in enumerate(shape.faces()) if face.geom_type.name == 'CYLINDER')
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        owner.open_press_pull()
        editor = owner.active_operation_dialog
        self.assertEqual(editor.feature.id, rounded.id)
        editor.fields['radius',][0].setText('1.25')
        editor.accept()
        self.assertEqual(len(manager.parametric_graph.features), 2)
        self.assertEqual(manager.parametric_graph.features[-1].id, rounded.id)
        self.assertLess(manager.current_part.volume, shape.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, shape.volume)

    def test_radius_type_switches_fields_and_clear_button_empties_selection(self):
        owner, manager = self.owner, self.owner.action_manager
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.radius_type.currentText(), 'Constant')
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['end_radius']))
        self.assertFalse(dialog.edge_input.clear_button.isEnabled())
        manager._edge_at_cursor = Mock(return_value=0)
        manager._on_click()
        dialog.radius_type.setCurrentIndex(1)
        dialog.flush_preview()
        self.assertTrue(dialog.controls['variable'].isChecked())
        self.assertTrue(dialog.form.isRowVisible(dialog.controls['end_radius']))
        self.assertEqual(dialog.form.labelForField(dialog.controls['value']).text(), 'Start Radius')
        self.assertIsNotNone(dialog.result_shape)
        dialog.edge_input.clear_button.click()
        self.assertFalse(dialog.edge_input.clear_button.isEnabled())
        self.assertFalse(dialog.edge_indices)
        self.assertIsNone(dialog.result_shape)

    def test_chord_fillet_preview_history_edit_and_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.radius_type.setCurrentIndex(dialog.radius_type.findData('chord'))
        manager._edge_at_cursor = Mock(return_value=0)
        manager._on_click()
        dialog.controls['value'].setValue(1.25)
        dialog.flush_preview()
        self.assertFalse(dialog.controls['variable'].isChecked())
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['end_radius']))
        self.assertEqual(dialog.form.labelForField(dialog.controls['value']).text(), 'Chord Length')
        self.assertEqual(dialog.fillet_set_list.table.topLevelItem(0).text(1), 'Chord Length')
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        preview_volume = dialog.result_shape.volume
        self.assertFalse(manager.graph_undo)
        dialog.accept()
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.parameters['edge_groups'][0]['chord_length'], 1.25)
        self.assertAlmostEqual(FeatureGraph.from_data(graph.to_data()).results[feature.id].volume, preview_volume)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        editor.fields['edge_groups', 0, 'chord_length'][0].setText('1.5')
        editor.accept()
        self.assertLess(manager.current_part.volume, preview_volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, preview_volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_fillet_face_boundary_adds_and_toggles_exact_edges_as_one_pick(self):
        from UI.model.rule_fillet import rule_fillet_edges

        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        top = next(i for i, face in enumerate(original.faces()) if face.normal_at().Z > .9)
        expected = list(rule_fillet_edges(original, 'all', (top,)))
        dialog.fillet_pick_type.setCurrentIndex(dialog.fillet_pick_type.findData('faces'))
        manager._get_face_under_mouse = Mock(return_value=(top, None))
        manager._on_click()
        self.assertEqual(dialog.edge_indices, expected)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        dialog.controls['value'].setValue(.75)
        dialog.flush_preview()
        volume = dialog.result_shape.volume
        manager._on_click()
        self.assertEqual(dialog.edge_indices, [])
        self.assertIsNone(dialog.result_shape)
        self.assertAlmostEqual(dialog.controls['value'].value(), .75)
        manager._on_click()
        self.assertAlmostEqual(dialog.result_shape.volume, volume)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(len(feature.parameters['edges']), 4)
        self.assertTrue(feature.parameters['reviewed_edges'])
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_fillet_feature_edges_toggle_only_new_brep_rims_without_timeline_rollback(self):
        from UI.model.geometry_references import make_reference

        owner, manager = self.owner, self.owner.action_manager
        graph = manager.parametric_graph
        block = graph.features[-1]
        stock = graph.results[block.id]
        top = next(i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .9)
        hole = Feature.create('Hole 1', 'hole', {
            'face': make_reference(block.id, stock, 'face', top, graph.body_names[block.id]),
            'diameter': 3., 'depth': 3.,
        }, block.id)
        manager.install_parametric_graph(FeatureGraph([block, hole], previous=graph), reset_history=True)
        initial = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.fillet_pick_type.setCurrentIndex(dialog.fillet_pick_type.findData('features'))
        self.assertTrue(dialog.form.isRowVisible(dialog.fillet_feature_choice_group))
        self.assertEqual(dialog.fillet_feature.currentData(), hole.id)
        dialog.controls['value'].setValue(.3)
        dialog.fillet_feature_pick.click()
        self.assertEqual(len(dialog.edge_indices), 2)
        self.assertTrue(all(initial.edges()[i].geom_type.name == 'CIRCLE' for i in dialog.edge_indices))
        result = dialog.result_shape
        self.assertIsNotNone(result, dialog.message.text())
        self.assertIs(manager.current_part, initial)
        dialog.fillet_feature_pick.click()
        self.assertFalse(dialog.edge_indices)
        self.assertIsNone(dialog.result_shape)
        dialog.fillet_feature_pick.click()
        self.assertAlmostEqual(dialog.result_shape.volume, result.volume)
        dialog.accept()
        selected = manager.parametric_graph.features[-1]
        replay = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(replay.results[selected.id].volume, result.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, initial.volume)

    def test_preselection_toggle_clear_and_cancel_restore_source(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        actor = manager.plotter.actors['main_part']
        original_opacity = actor.GetProperty().GetOpacity()
        manager.selected_edge_indices = {0}
        manager.redraw_selected_edges(render=False)
        old_marker = manager.edge_selection_actors[0]
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.edge_indices, [0])
        self.assertIsNotNone(dialog.result_shape)
        self.assertFalse(old_marker.GetVisibility())
        manager._edge_at_cursor = Mock(return_value=0)
        manager._on_click()
        self.assertEqual(dialog.edge_indices, [])
        self.assertIsNone(dialog.result_shape)
        manager._on_click()
        dialog.clear_edge_pick()
        self.assertEqual(dialog.edge_indices, [])
        manager._on_click()
        dialog.reject()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertIs(manager.current_part, original)
        self.assertEqual(manager.selected_edge_indices, {0})
        self.assertTrue(old_marker.GetVisibility())
        self.assertAlmostEqual(actor.GetProperty().GetOpacity(), original_opacity)
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        self.assertFalse(manager.graph_undo)

    def test_fillet_sets_switch_remove_and_edit_as_one_timeline_feature(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        manager._edge_at_cursor = Mock(return_value=0)
        manager._on_click()
        dialog.controls['value'].setValue(.5)
        dialog.fillet_set_list.add_button.click()
        self.assertEqual(len(dialog.fillet_sets), 2)
        self.assertFalse(ok.isEnabled())
        manager._on_click()
        self.assertEqual(dialog.edge_indices, [])
        self.assertIn('already in selection set 1', dialog.message.text())
        manager._edge_at_cursor.return_value = 6
        manager._on_click()
        dialog.controls['value'].setValue(1.1)
        dialog.flush_preview()
        preview = dialog.result_shape
        first_volume = preview.volume
        row = dialog.fillet_set_list.table.topLevelItem(0)
        dialog.fillet_set_list.table.setCurrentItem(row)
        self.assertEqual(dialog.edge_indices, [0])
        self.assertAlmostEqual(dialog.controls['value'].value(), .5)
        self.assertIs(dialog.result_shape, preview)  # Selecting another row must not rerun OCC.
        dialog.fillet_set_list.add_button.click()
        self.assertEqual(len(dialog.fillet_sets), 3)
        dialog.fillet_set_list.remove_button.click()
        self.assertEqual(len(dialog.fillet_sets), 2)
        self.assertEqual(dialog.edge_indices, [6])
        self.assertAlmostEqual(dialog.controls['value'].value(), 1.1)
        self.assertAlmostEqual(dialog.result_shape.volume, first_volume)

        ok.click()
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual([group['radius'] for group in feature.parameters['edge_groups']], [.5, 1.1])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertAlmostEqual(FeatureGraph.from_data(graph.to_data()).results[feature.id].volume, first_volume)

        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        field, _ = editor.fields['edge_groups', 1, 'radius']
        field.setText('100')
        editor.refresh()
        self.assertIsNone(editor.preview)
        self.assertFalse(editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertTrue(editor.history.actor.GetVisibility())
        field.setText('1.35')
        editor.accept()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertLess(manager.current_part.volume, first_volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, first_volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_curved_radius_law_labels_and_preview_commit(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body
        from test_zz_curved_fillet_laws import at_top

        owner, manager = self.owner, self.owner.action_manager
        part = cad.Part([cad.Solid.make_cylinder(8,10,angle=140)])
        stock = Feature.create('Sector','frozen_body',{'brep':encode_body(part)})
        manager.install_parametric_graph(FeatureGraph([stock]),reset_history=True)
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        manager._edge_at_cursor = Mock(return_value=at_top(manager.current_part))
        manager._on_click()
        dialog.radius_type.setCurrentIndex(1)
        dialog.controls['value'].setValue(.7)
        dialog.controls['end_radius'].setValue(.9)
        dialog.flush_preview()
        before = dialog.result_shape.volume
        points = dialog.radius_points
        self.assertTrue(points.add_button.isEnabled())
        points.add_button.click()
        points.position.setValue(35.)
        points.radius.setValue(1.3)
        dialog.flush_preview()
        expected = dialog.result_shape.volume
        self.assertLess(expected,before)
        self.assertIn('fillet_radius_points-labels',manager.plotter.actors)
        dialog.accept()
        self.assertNotIn('fillet_radius_points-labels',manager.plotter.actors)
        graph = manager.parametric_graph
        self.assertTrue(graph.features[-1].parameters['edge_groups'][0]['arc_radius_law'])
        self.assertAlmostEqual(FeatureGraph.from_data(graph.to_data()).latest_solid.volume,expected)

    def test_radius_points_preview_cleanup_and_timeline(self):
        owner, manager = self.owner, self.owner.action_manager
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertTrue(dialog.radius_points.isHidden())
        manager._edge_at_cursor = Mock(return_value=0)
        manager._on_click()
        dialog.radius_type.setCurrentIndex(1)
        dialog.controls['value'].setValue(.5)
        dialog.flush_preview()
        linear_volume = dialog.result_shape.volume
        points = dialog.radius_points
        self.assertTrue(points.add_button.isEnabled())
        points.add_button.click()
        points.position.setValue(25)
        points.radius.setValue(1.25)
        dialog.flush_preview()
        rounded_volume = dialog.result_shape.volume
        self.assertLess(rounded_volume, linear_volume - .5)
        self.assertIn('fillet_radius_points-labels', manager.plotter.actors)
        points.add_button.click()
        points.position.setValue(25)
        dialog.flush_preview()
        self.assertIn('different position', dialog.message.text())
        self.assertIsNone(dialog.result_shape)
        points.remove_button.click()
        dialog.flush_preview()
        self.assertAlmostEqual(dialog.result_shape.volume, rounded_volume)
        dialog.radius_type.setCurrentIndex(0)
        dialog.flush_preview()
        self.assertFalse(points.isEnabled())
        self.assertNotIn('fillet_radius_points-labels', manager.plotter.actors)
        dialog.radius_type.setCurrentIndex(1)
        dialog.flush_preview()
        self.assertAlmostEqual(dialog.result_shape.volume, rounded_volume)
        dialog.accept()
        self.assertNotIn('fillet_radius_points-labels', manager.plotter.actors)
        self.assertNotIn('fillet_radius_points-points', manager.plotter.actors)
        graph = manager.parametric_graph
        feature = graph.features[-1]
        point = feature.parameters['edge_groups'][0]['radius_points'][0]
        self.assertEqual(point, {'position_percent': 25., 'radius': 1.25})
        self.assertAlmostEqual(FeatureGraph.from_data(graph.to_data()).results[feature.id].volume, rounded_volume)

        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        editor.fields['edge_groups', 0, 'radius_points', 0, 'position_percent'][0].setText('60')
        editor.fields['edge_groups', 0, 'radius_points', 0, 'radius'][0].setText('1.55')
        editor.accept()
        self.assertIsNone(owner.active_operation_dialog)
        point = manager.parametric_graph.features[-1].parameters['edge_groups'][0]['radius_points'][0]
        self.assertEqual(point['position_percent'], 60.)
        self.assertLess(manager.current_part.volume, rounded_volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, rounded_volume)

    def test_edge_treatment_tangent_chain_toggle_and_reviewed_replay(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        owner, manager = self.owner, self.owner.action_manager
        slot = cad.extrude(cad.SlotOverall(10, 4), amount=5)
        solid = Feature.create('Slot', 'frozen_body', {'brep': encode_body(slot)})
        base = FeatureGraph([solid])
        for command in ('fillet_selected', 'chamfer_selected'):
            with self.subTest(command=command):
                manager.install_parametric_graph(base, reset_history=True)
                initial = manager.current_part
                top = tuple(i for i, e in enumerate(initial.edges()) if abs(e.center().Z - 5) < 1e-8)
                owner.command_actions[command].trigger()
                dialog = owner.active_operation_dialog
                if command == 'fillet_selected':
                    tangent = dialog.fillet_tangent
                    pick = manager._edge_at_cursor = Mock(return_value=top[0])
                    field = dialog.controls['value']
                    count = lambda: len(dialog.fillet_values()[0][0])
                else:
                    tangent = dialog.tangent
                    pick = manager._edge_on_face = Mock(return_value=top[0])
                    manager._get_face_under_mouse = Mock(return_value=(0, None))
                    field = dialog.distance
                    count = lambda: len(dialog.edge_indices)
                field.setValue(.4)
                manager._on_hover()
                self.assertEqual(manager.hover_target, ('edge_chain', top))
                self.assertIsNotNone(manager.hover_actor)
                manager._on_click()
                self.assertEqual(count(), 4)
                self.assertIsNotNone(dialog.result_shape, dialog.message.text())
                expected = dialog.result_shape.volume
                tangent.setChecked(False)
                self.assertEqual(count(), 1)
                self.assertIsNone(dialog.result_shape)
                self.assertIn('complete tangent chain', dialog.message.text())
                self.assertAlmostEqual(field.value(), .4)
                tangent.setChecked(True)
                self.assertEqual(count(), 4)
                pick.return_value = top[1]
                manager._on_click()
                self.assertEqual(count(), 0)
                self.assertIsNone(dialog.result_shape)
                manager._on_click()
                self.assertEqual(count(), 4)
                self.assertAlmostEqual(dialog.result_shape.volume, expected)
                dialog.accept()
                feature = manager.parametric_graph.features[-1]
                group = feature.parameters.get('edge_groups', [feature.parameters])[0]
                self.assertTrue(group['reviewed_edges'])
                self.assertEqual(len(group.get('edges', group.get('picks'))), 4)
                restored = FeatureGraph.from_data(manager.parametric_graph.to_data())
                self.assertAlmostEqual(restored.results[feature.id].volume, expected)
                self.assertTrue(manager.undo_solid())
                self.assertAlmostEqual(manager.current_part.volume, initial.volume)

    def test_chamfer_locked_preview_ctrl_edits_actual_edge_and_reference_face(self):
        owner, manager = self.owner, self.owner.action_manager
        # Other Qt tests can leave a synthetic global keyboard modifier behind.
        qt_modifiers = self.enterContext(patch.object(QtWidgets.QApplication, 'keyboardModifiers',
                                                       return_value=QtCore.Qt.NoModifier))
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 30), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 7
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        owner.command_actions['chamfer_selected'].trigger()
        dialog = owner.active_operation_dialog
        iren = plotter.iren.interactor

        def point(y, *, ctrl=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(0., y, 3., 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            iren.SetEventPosition(round(x), round(y))
            iren.SetControlKey(int(ctrl))

        point(3.96)
        face, _ = manager._get_face_under_mouse()
        self.assertGreaterEqual(face, 0)
        manager._on_hover()
        self.assertIsNotNone(manager.hover_actor)
        manager._on_click()
        first, = dialog.edge_indices
        self.assertEqual(dialog.groups[0].picks[first], face)
        dialog.mode.setCurrentIndex(dialog.mode.findData('two'))
        dialog.distance.setValue(.65)
        dialog.second.setValue(1.25)
        dialog.flush_preview()
        result = dialog.result_shape
        self.assertIsNotNone(result, dialog.message.text())
        dialog.toggle_pick()
        self.assertFalse(dialog.picking_geometry)
        self.assertIs(dialog.result_shape, result)

        point(-3.96)
        manager._on_hover()
        self.assertIsNone(manager.hover_actor)
        manager._on_click()
        self.assertEqual(dialog.edge_indices, [first])

        point(-3.96, ctrl=True)
        manager._on_hover()
        self.assertIsNotNone(manager.hover_actor)
        manager._on_click()
        self.assertEqual(len(dialog.edge_indices), 2)
        self.assertEqual(set(dialog.groups[0].picks.values()), {face})
        self.assertLess(dialog.result_shape.volume, result.volume)
        self.assertFalse(dialog.picking_geometry)
        manager._on_click()
        self.assertEqual(dialog.groups[0].picks, {first: face})
        self.assertAlmostEqual(dialog.result_shape.volume, result.volume)
        self.assertAlmostEqual(dialog.second.value(), 1.25)

        point(3.96)
        qt_modifiers.return_value = QtCore.Qt.MetaModifier
        manager._on_click()
        self.assertFalse(dialog.edge_indices)
        self.assertTrue(dialog.picking_geometry)
        self.assertIsNone(dialog.result_shape)
        dialog.reject()
        self.assertIsNone(manager.operation_scene_hover)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIsNone(manager.hover_actor)
        self.assertFalse(manager.graph_undo)

    def test_chamfer_command_picks_groups_and_rebuilds_timeline(self):
        from UI.main.chamfer_dialog import ChamferDialog
        from UI.model.chamfer_operations import chamfer_reference_face

        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        dialog = ChamferDialog(manager, owner.window)
        owner.show_scene_operation(dialog, 'Chamfer')
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        manager._get_face_under_mouse = Mock(return_value=(chamfer_reference_face(original, 0), None))
        manager._edge_on_face = Mock(return_value=0)
        manager._on_click()
        self.assertTrue(ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog.edge_indices, [0])
        self.assertIn('chamfer_input_edges', manager.plotter.actors)
        dialog.mode.setCurrentIndex(dialog.mode.findData('two'))
        dialog.second.setValue(1.6)
        dialog.flip.setChecked(True)
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled(), dialog.message.text())
        dialog.set_list.add_button.click()
        self.assertFalse(ok.isEnabled())
        manager._on_click()
        self.assertIn('already', dialog.message.text())
        manager._get_face_under_mouse.return_value = (chamfer_reference_face(original, 6), None)
        manager._edge_on_face.return_value = 6
        manager._on_click()
        dialog.mode.setCurrentIndex(dialog.mode.findData('angle'))
        dialog.angle.setValue(55)
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled(), dialog.message.text())
        preview = dialog.result_shape
        self.assertLess(preview.volume, original.volume)
        self.assertIs(manager.current_part, original)
        ok.click()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertNotIn('chamfer_input_edges', manager.plotter.actors)
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.kind, 'chamfer')
        groups = feature.parameters['edge_groups']
        self.assertEqual([group['mode'] for group in groups], ['two', 'angle'])
        self.assertTrue(groups[0]['flip'])
        self.assertEqual(groups[1]['picks'][0]['side']['kind'], 'face')
        self.assertAlmostEqual(FeatureGraph.from_data(graph.to_data()).results[feature.id].volume, preview.volume)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        field = editor.fields['edge_groups', 1, 'angle'][0]
        field.setText('65')
        editor.accept()
        self.assertLess(manager.current_part.volume, preview.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, preview.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_circular_chamfer_preserves_picked_wall_in_history_and_undo(self):
        from UI.main.chamfer_dialog import ChamferDialog
        from test_zz_circular_chamfer import top_rim

        owner, manager = self.owner, self.owner.action_manager
        stock = Feature.create('Round','primitive',{'type':'cylinder','dimensions':[5,12]})
        manager.install_parametric_graph(FeatureGraph([stock]),reset_history=True)
        original = manager.current_part
        edge, _, wall = top_rim(original,5)
        dialog = ChamferDialog(manager,owner.window)
        owner.show_scene_operation(dialog,'Chamfer')
        manager._get_face_under_mouse = Mock(return_value=(wall,None))
        manager._edge_on_face = Mock(return_value=edge)
        manager._on_click()
        dialog.mode.setCurrentIndex(dialog.mode.findData('two'))
        dialog.second.setValue(2.)
        dialog.flush_preview()
        self.assertEqual(dialog.specs()[0].picks,((edge,wall),))
        self.assertIs(manager.current_part,original)
        expected = dialog.result_shape.volume
        dialog.accept()
        group = manager.parametric_graph.features[-1].parameters['edge_groups'][0]
        self.assertTrue(group['circular_reference_sides'])
        self.assertTrue(group['picks'][0]['side']['body_frame'])
        self.assertAlmostEqual(manager.current_part.volume,expected)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume,original.volume)

    def test_chamfer_corner_combo_switches_native_patch_and_exact_miter(self):
        from UI.main.chamfer_dialog import ChamferDialog

        owner, manager = self.owner, self.owner.action_manager
        shape = manager.current_part
        points = list(shape.vertices())
        corner = min((v.center() for v in points), key=lambda v: tuple(v))
        adjacent = [i for i, edge in enumerate(shape.edges())
                    if any((v.center() - corner).length < 1e-8 for v in edge.vertices())]
        self.assertEqual(len(adjacent), 3)
        manager.selected_edge_indices = set(adjacent)
        dialog = ChamferDialog(manager, owner.window)
        owner.show_scene_operation(dialog, 'Chamfer')
        patched = dialog.result_shape
        self.assertIsNotNone(patched, dialog.message.text())
        self.assertFalse(manager.graph_undo)
        dialog.corner_type.setCurrentIndex(dialog.corner_type.findData('miter'))
        rounded = dialog.result_shape
        self.assertIsNotNone(rounded, dialog.message.text())
        self.assertGreater(rounded.volume, patched.volume)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['corner_type'], 'miter')
        replay = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(replay.results[feature.id].volume, rounded.volume)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        field = editor.fields['corner_type',][0]
        field.setCurrentIndex(field.findData('default'))
        editor.accept()
        self.assertNotIn('corner_type', manager.parametric_graph.features[-1].parameters)
        self.assertAlmostEqual(manager.current_part.volume, patched.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, rounded.volume)

    def open_hole(self):
        from UI.main.extrude_dialog import SolidFeatureDialog

        owner, manager = self.owner, self.owner.action_manager
        dialog = SolidFeatureDialog(manager, 'hole', owner.window)
        owner.show_scene_operation(dialog, 'Hole')
        return dialog

    def test_boundary_fill_picks_exact_overlap_cell_and_reopens_reviewed_selection(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        owner, manager = self.owner, self.owner.action_manager
        first = cad.Solid.make_box(10, 8, 6)
        second = first.translate((5, 0, 0))
        other = first.translate((30, 0, 0))
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([first, second, other]))})
        manager.install_parametric_graph(FeatureGraph([stock]), reset_history=True)
        initial = manager.current_part
        self.assertIn('boundary_fill', owner.command_actions)
        owner.command_actions['boundary_fill'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'boundary_fill')
        dialog.tools.topLevelItem(0).setCheckState(0, QtCore.Qt.Checked)
        dialog.tools.topLevelItem(1).setCheckState(0, QtCore.Qt.Checked)
        dialog.find_button.click()
        self.assertEqual(dialog.cell_list.topLevelItemCount(), 3)
        self.assertFalse(dialog.ok.isEnabled())
        self.assertFalse(manager.graph_undo)

        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (8, 4, 30), (8, 4, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 10
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        plotter.renderer.SetWorldPoint(7.5, 4., 6., 1.)
        plotter.renderer.WorldToDisplay()
        x, y = plotter.renderer.GetDisplayPoint()[:2]
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        selected = [i for i in range(3) if dialog.cell_list.topLevelItem(i).checkState(0) == QtCore.Qt.Checked]
        self.assertEqual(selected, [1])
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.show_result.setChecked(True)
        self.assertIn('boundary_fill_result', plotter.actors)
        self.assertIs(manager.current_part, initial)
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertEqual(result.kind, 'boundary_fill')
        self.assertEqual(result.parameters['boundary_cells'][0]['members'], [0, 1])
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume, 240.)
        self.assertTrue(manager.current_part.solids()[2].is_same(initial.solids()[2]))
        self.assertNotIn('boundary_fill_result', plotter.actors)
        owner.edit_feature_settings(result)
        editor = owner.active_operation_dialog
        self.assertEqual(editor.cell_list.topLevelItem(1).checkState(0), QtCore.Qt.Checked)
        editor.keep.setChecked(False)
        editor.accept()
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.current_part.solids()[0].is_same(initial.solids()[2]))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 4)

    def test_boundary_fill_six_work_planes_and_component_without_existing_solid(self):
        owner, manager = self.owner, self.owner.action_manager
        data = (
            ([0, 0, 0], [1, 0, 0]), ([10, 0, 0], [1, 0, 0]),
            ([0, 0, 0], [0, 1, 0]), ([0, 8, 0], [0, 1, 0]),
            ([0, 0, 0], [0, 0, 1]), ([0, 0, 6], [0, 0, 1]),
        )
        planes = [Feature.create(f'Cap {i + 1}', 'datum_plane', {'origin': origin, 'normal': normal})
                  for i, (origin, normal) in enumerate(data)]
        manager.install_parametric_graph(FeatureGraph(planes), reset_history=True, allow_empty=True)
        self.assertIsNone(manager.current_part)
        dialog = owner.open_boundary_fill()
        self.assertIsNotNone(dialog)
        for i in range(3, 9):
            dialog.tools.topLevelItem(i).setCheckState(0, QtCore.Qt.Checked)
        dialog.find_button.click()
        self.assertEqual(dialog.cell_list.topLevelItemCount(), 1, dialog.message.text())
        self.assertIsNone(manager.current_part)
        dialog.cell_list.topLevelItem(0).setCheckState(0, QtCore.Qt.Checked)
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_component'))
        dialog.component_name.setText('Cell from planes')
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.accept()
        fill, component, assignment = manager.parametric_graph.features[-3:]
        self.assertEqual((fill.kind, component.kind, assignment.kind),
                         ('boundary_fill', 'component_create', 'component_assign'))
        self.assertEqual(component.name, 'Cell from planes')
        self.assertAlmostEqual(manager.current_part.volume, 480.)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)

    def test_combine_new_component_keeps_selected_tools_and_is_one_undo(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        owner, manager = self.owner, self.owner.action_manager
        first = cad.Solid.make_box(10, 8, 6)
        second = first.translate((5, 0, 0))
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([first, second]))})
        manager.install_parametric_graph(FeatureGraph([stock]), reset_history=True)
        initial = manager.current_part
        names = manager.parametric_graph.body_names[stock.id]
        owner.command_actions['combine'].trigger()
        dialog = owner.active_operation_dialog
        first_face, second_face = [next(i for i, face in enumerate(initial.faces())
                                        if body_index_for_face(initial, i) == target) for target in (0, 1)]
        manager._get_face_under_mouse = Mock(side_effect=[(first_face, None), (second_face, None)])
        manager._on_click()
        manager._on_click()
        self.assertEqual(dialog.target, 0)
        self.assertEqual(dialog.tools, {1})
        dialog.new_component.setChecked(True)
        dialog.keep_tools.setChecked(True)
        dialog.component_name.setText('Joined result')
        dialog.flush_preview()
        self.assertIsNotNone(dialog.candidate, dialog.message.text())
        self.assertIs(manager.current_part, initial)
        self.assertFalse(manager.graph_undo)
        dialog.accept()
        combine, component, assign = manager.parametric_graph.features[-3:]
        self.assertEqual((combine.kind, component.kind, assign.kind), ('combine', 'component_create', 'component_assign'))
        self.assertEqual(component.name, 'Joined result')
        self.assertEqual(assign.parameters['body_ids'], [names[0]])
        self.assertTrue(manager.current_part.solids()[1].is_same(initial.solids()[1]))
        self.assertAlmostEqual(manager.current_part.solids()[0].volume, 720.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.features), 1)
        self.assertTrue(manager.current_part.solids()[0].is_same(initial.solids()[0]))

    def test_web_scoped_root_and_one_sided_wall_reopens_native_timeline_editor(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        owner, manager = self.owner, self.owner.action_manager
        body = cad.Solid.make_box(10, 8, 4)
        other = body.translate((30, 0, 0))
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([other, body]))})
        plane = Feature.create('Profile plane', 'datum_plane', {'origin': [0, 0, 4]})
        sketch = Feature.create('Wall sketch', 'planar_sketch',
                                {'points': {'A': [2, 4], 'B': [6, 4]},
                                 'entities': [{'type': 'line', 'points': ['A', 'B']}]}, plane.id)
        manager.install_parametric_graph(FeatureGraph([stock, plane, sketch]), reset_history=True)
        initial = manager.current_part
        self.assertIn('web', owner.command_actions)
        owner.command_actions['web'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'web')
        self.assertEqual(dialog.curve_list.topLevelItemCount(), 1)
        dialog.curve_list.topLevelItem(0).setCheckState(0, QtCore.Qt.Checked)
        dialog.thickness_location.setCurrentIndex(dialog.thickness_location.findData('side_1'))
        dialog.targets.setCurrentIndex(2)
        dialog.fields['depth'].setValue(3.)
        dialog.fields['root_radius'].setValue(.25)
        dialog.refresh()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertTrue(dialog.result_shape.solids()[0].is_same(initial.solids()[0]))
        self.assertGreater(dialog.result_shape.solids()[1].volume, 332.)
        self.assertFalse(manager.graph_undo)
        dialog.accept()
        web = manager.parametric_graph.features[-1]
        self.assertEqual(web.parameters['reinforcement']['wall'], 'side_1')
        self.assertEqual(web.parameters['reinforcement']['root_radius'], .25)
        replay = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(replay.results[web.id].volume, manager.current_part.volume)
        owner.edit_feature_settings(web)
        editor = owner.active_operation_dialog
        self.assertEqual(editor.curve_list.topLevelItem(0).checkState(0), QtCore.Qt.Checked)
        editor.fields['root_radius'].setValue(0.)
        editor.accept()
        self.assertAlmostEqual(manager.current_part.solids()[1].volume, 332.)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, initial.volume)

    def test_rib_from_open_sketch_in_empty_stock_uses_actual_sketch_frame(self):
        owner, manager = self.owner, self.owner.action_manager
        plane = Feature.create('Tilted source', 'datum_plane', {'origin': [2, 3, 5], 'normal': [0, 1, 0],
                                                              'x_dir': [0, 0, 1]})
        sketch = Feature.create('Rib sketch', 'planar_sketch',
                                {'points': {'A': [0, 0], 'B': [0, 6]},
                                 'entities': [{'type': 'line', 'points': ['A', 'B']}]}, plane.id)
        manager.install_parametric_graph(FeatureGraph([plane, sketch]), reset_history=True, allow_empty=True)
        dialog = owner.open_reinforcement('rib')
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.operation.currentData(), 'new_body')
        dialog.curve_list.topLevelItem(0).setCheckState(0, QtCore.Qt.Checked)
        dialog.fields['depth'].setValue(3.)
        dialog.thickness_location.setCurrentIndex(dialog.thickness_location.findData('side_1'))
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 18.)
        box = dialog.result_shape.bounding_box()
        self.assertAlmostEqual(box.min.Y, 3.)
        self.assertAlmostEqual(box.max.Y, 4.)
        self.assertAlmostEqual(box.max.Z, 8.)
        dialog.accept()
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)

    def test_boundary_fill_auto_cut_records_only_visible_reviewed_volume_targets(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        owner, manager = self.owner, self.owner.action_manager
        first = cad.Solid.make_box(10, 8, 6)
        second = first.translate((5, 0, 0))
        other = first.translate((30, 0, 0))
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part([first, second, other]))})
        manager.install_parametric_graph(FeatureGraph([stock]), reset_history=True)
        initial = manager.current_part
        names = manager.parametric_graph.body_names[stock.id]
        dialog = owner.open_boundary_fill()
        dialog.tools.topLevelItem(0).setCheckState(0, QtCore.Qt.Checked)
        dialog.tools.topLevelItem(1).setCheckState(0, QtCore.Qt.Checked)
        dialog.find_button.click()
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        self.assertEqual(dialog.target_scope.currentData(), 'visible')
        dialog.update_body_visibility({names[1]})
        dialog.cell_list.topLevelItem(1).setCheckState(0, QtCore.Qt.Checked)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog.parameters()['boundary_targets'], [names[0]])
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertEqual(result.parameters['boundary_targets'], [names[0]])
        self.assertAlmostEqual(manager.current_part.solids()[0].volume, 240.)
        self.assertTrue(manager.current_part.solids()[1].is_same(initial.solids()[1]))
        self.assertTrue(manager.current_part.solids()[2].is_same(initial.solids()[2]))
        owner.edit_feature_settings(result)
        editor = owner.active_operation_dialog
        self.assertEqual(editor.target_scope.currentData(), 'reviewed')
        self.assertEqual(editor.parameters()['boundary_targets'], [names[0]])
        editor.reject()

    def test_split_body_named_surface_does_not_extend_unless_asked(self):
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        owner, manager = self.owner, self.owner.action_manager
        stock = Feature.create('Stock', 'frozen_body',
                               {'brep': encode_body(cad.Solid.make_box(10, 8, 6))})
        datum = Feature.create('Slice support', 'datum_plane', {'origin': [5, 4, 3], 'normal': [1, 0, 0],
                                                              'x_dir': [0, 1, 0]})
        points = {'A': [-1, -1], 'B': [1, -1], 'C': [1, 1], 'D': [-1, 1]}
        sketch = Feature.create('Trim profile', 'planar_sketch',
                                {'points': points, 'entities': [{'type': 'line', 'points': [a, b]}
                                                                 for a, b in zip('ABCD', 'BCDA')]}, datum.id)
        prefix = FeatureGraph([stock, datum, sketch])
        sheet = Feature.create('Small sheet', 'patch_surface',
                               {'profile_key': prefix.results[sketch.id].profile_keys[0]}, sketch.id)
        graph = prefix.inserting(3, [sheet])
        manager.install_parametric_graph(graph, reset_history=True)
        original = manager.current_part
        owner.command_actions['split_body'].trigger()
        dialog = owner.active_operation_dialog
        link = dialog.plane.findData({'kind': 'surface', 'feature_id': sheet.id})
        self.assertGreaterEqual(link, 0)
        dialog.plane.setCurrentIndex(link)
        self.assertFalse(dialog.extend.isChecked())
        self.assertIsNone(dialog.result_shape)
        self.assertIn('does not divide', dialog.message.text())
        dialog.extend.setChecked(True)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual([round(solid.volume) for solid in dialog.result_shape.solids()], [240, 240])
        self.assertIs(manager.current_part, original)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['surface_tool']['feature_id'], sheet.id)
        self.assertTrue(feature.parameters['extend_tool'])
        reopened = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertEqual(len(reopened.results[feature.id].solids()), 2)
        self.assertAlmostEqual(reopened.results[feature.id].volume, original.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_split_face_sketch_projection_modes_recompute_and_reopen_from_timeline(self):
        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[-1]
        plane = Feature.create('Tilted source', 'datum_plane',
                               {'origin': [0, 0, 9.], 'normal': [1, 0, 1], 'x_dir': [0, 1, 0]})
        sketch = Feature.create('Cutter line', 'planar_sketch',
                                {'points': {'A': [-6, 0], 'B': [6, 0]},
                                 'entities': [{'type': 'line', 'points': ['A', 'B']}]}, plane.id)
        manager.install_parametric_graph(FeatureGraph([stock, plane, sketch]), reset_history=True)
        initial = manager.current_part
        top = next(i for i, face in enumerate(initial.faces()) if face.normal_at().Z > .9)
        manager.selected_face_ids = {top}
        self.assertIn('split_face', owner.command_actions)
        owner.command_actions['split_face'].trigger()
        dialog = owner.active_operation_dialog
        dialog.tool_choices.setCurrentIndex(1)
        self.assertIsNone(dialog.result_shape)
        dialog.projection.setCurrentIndex(dialog.projection.findData('closest'))
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        dialog.projection.setCurrentIndex(dialog.projection.findData('vector'))
        dialog.vector.setCurrentIndex(dialog.vector.findData({'kind': 'world', 'axis': 'X'}))
        self.assertIsNone(dialog.result_shape)
        dialog.vector.setCurrentIndex(dialog.vector.findData({'kind': 'world', 'axis': 'Z'}))
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, initial.volume)
        self.assertEqual(len(dialog.result_shape.faces()), len(initial.faces()) + 1)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['split_projection'], 'vector')
        self.assertEqual(feature.parameters['split_axis'], {'kind': 'world', 'axis': 'Z'})
        owner.edit_split_face(feature.id)
        reopened = owner.active_operation_dialog
        self.assertEqual(reopened.projection.currentData(), 'vector')
        self.assertEqual(reopened.vector.currentData()['axis'], 'Z')
        self.assertIsNotNone(reopened.result_shape, reopened.message.text())
        reopened.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.faces()), len(initial.faces()))

    def test_replace_face_named_plane_preview_cancel_apply_and_timeline_edit(self):
        owner, manager = self.owner, self.owner.action_manager
        block = manager.parametric_graph.features[-1]
        plane = Feature.create('Raised face', 'datum_plane', {'origin': [0, 0, 5.]})
        second = Feature.create('Lowered face', 'datum_plane', {'origin': [0, 0, 2.]})
        graph = FeatureGraph([block, plane, second])
        manager.install_parametric_graph(graph, reset_history=True)
        initial = manager.current_part
        top = next(i for i, face in enumerate(initial.faces()) if face.normal_at().Z > .9)
        manager.selected_face_ids = {top}
        owner.command_actions['replace_face'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'replace_face')
        dialog.replacement.setCurrentIndex(dialog.replacement.findData({'kind': 'plane', 'feature_id': plane.id}))
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 640.)
        self.assertIs(manager.current_part, initial)
        self.assertFalse(manager.graph_undo)
        dialog.reject()
        self.assertIs(manager.current_part, initial)
        self.assertFalse(manager.graph_undo)

        owner.command_actions['replace_face'].trigger()
        dialog = owner.active_operation_dialog
        dialog.replacement.setCurrentIndex(dialog.replacement.findData({'kind': 'plane', 'feature_id': plane.id}))
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['replacement']['feature_id'], plane.id)
        self.assertAlmostEqual(manager.current_part.volume, 640.)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        self.assertEqual(editor.replacement.currentData()['feature_id'], plane.id)
        editor.replacement.setCurrentIndex(editor.replacement.findData({'kind': 'plane', 'feature_id': second.id}))
        editor.accept()
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertAlmostEqual(manager.current_part.volume, 400.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, 640.)

    def test_replace_face_two_sets_commit_atomically_and_can_be_reselected(self):
        owner, manager = self.owner, self.owner.action_manager
        block = manager.parametric_graph.features[-1]
        up = Feature.create('Top replacement', 'datum_plane', {'origin': [0, 0, 5.]})
        side = Feature.create('Side replacement', 'datum_plane', {'origin': [7., 0, 0], 'normal': [1, 0, 0]})
        manager.install_parametric_graph(FeatureGraph([block, up, side]), reset_history=True)
        original = manager.current_part
        top_id = next(i for i, face in enumerate(original.faces()) if face.normal_at().Z > .9)
        side_id = next(i for i, face in enumerate(original.faces()) if face.normal_at().X > .9)
        manager.selected_face_ids = {top_id}
        owner.command_actions['replace_face'].trigger()
        dialog = owner.active_operation_dialog

        def choose_plane(editor, plane):
            editor.replacement.setCurrentIndex(editor.replacement.findData({'kind': 'plane', 'feature_id': plane.id}))

        choose_plane(dialog, up)
        dialog.set_list.add_button.click()
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIs(manager.current_part, original)
        with patch.object(manager, '_get_face_under_mouse', return_value=(side_id, None)):
            dialog.scene_click()
        choose_plane(dialog, side)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 768.)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual([row['replacement']['feature_id'] for row in feature.parameters['replacement_sets']],
                         [up.id, side.id])
        self.assertAlmostEqual(manager.current_part.volume, 768.)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        self.assertEqual(editor.replacement.currentData()['feature_id'], up.id)
        editor.set_list.table.setCurrentItem(editor.set_list.table.topLevelItem(1))
        self.assertEqual(editor.replacement.currentData()['feature_id'], side.id)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, 480.)

    def test_replace_face_picks_coaxial_cylinder_on_another_solid_with_extend(self):
        owner, manager = self.owner, self.owner.action_manager
        stock = Feature.create('Stock', 'primitive', {'type': 'cylinder', 'dimensions': [3., 6.]})
        tool = Feature.create('Replacement', 'primitive', {
            'type': 'cylinder', 'dimensions': [5., 4.], 'position': [0, 0, 20.],
        }, stock.id)
        manager.install_parametric_graph(FeatureGraph([stock, tool]), reset_history=True)
        original = manager.current_part
        walls = {body_index_for_face(original, i): i for i, face in enumerate(original.faces())
                 if face.geom_type.name == 'CYLINDER'}
        self.assertEqual(len(walls), 2)
        manager.selected_face_ids = {walls[0]}
        owner.command_actions['replace_face'].trigger()
        dialog = owner.active_operation_dialog
        dialog.replacement.setCurrentIndex(dialog.replacement.findData('pick_face'))
        with patch.object(manager, '_get_face_under_mouse', return_value=(walls[1], None)):
            dialog.scene_click()
        self.assertFalse(dialog.ok.isEnabled())
        self.assertIn('does not cover', dialog.message.text())
        dialog.extend.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.solids()[0].volume, math.pi * 25 * 6)
        self.assertTrue(dialog.result_shape.solids()[1].is_same(original.solids()[1]))
        dialog.accept()
        edit = manager.parametric_graph.features[-1]
        owner.edit_feature_settings(edit)
        editor = owner.active_operation_dialog
        self.assertEqual(editor.replacement.currentData(), 'pick_face')
        self.assertTrue(editor.extend.isChecked())
        editor.reject()

    def test_delete_face_heal_preview_restores_stock_and_one_undo_restores_hole(self):
        from UI.model.geometry_references import make_reference

        owner, manager = self.owner, self.owner.action_manager
        current = manager.parametric_graph
        block = current.features[-1]
        stock = current.latest_solid
        top = next(i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .9)
        hole = Feature.create('Hole 1', 'hole', {
            'face': make_reference(block.id, stock, 'face', top, current.body_names[block.id]), 'diameter': 3., 'depth': 3.,
        }, block.id)
        manager.install_parametric_graph(FeatureGraph([block, hole], previous=current), reset_history=True)
        original = manager.current_part
        manager.selected_face_ids = {i for i, face in enumerate(original.faces()) if face.geom_type.name == 'CYLINDER'
                                     or face.area < 10 and face.geom_type.name == 'PLANE' and face.normal_at().Z > .9}
        self.assertEqual(len(manager.selected_face_ids), 2)
        owner.command_actions['delete_face_heal'].trigger()
        dialog = owner.active_operation_dialog
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, stock.volume)
        self.assertIn('face_edit_preview', manager.plotter.actors)
        self.assertIs(manager.current_part, original)
        self.assertFalse(manager.graph_undo)
        dialog.accept()
        installed = manager.parametric_graph.features[-1]
        self.assertEqual(installed.kind, 'delete_face_heal')
        self.assertAlmostEqual(manager.current_part.volume, stock.volume)
        owner.edit_feature_settings(installed)
        editor = owner.active_operation_dialog
        editor.targets.clear_button.click()
        self.assertFalse(editor.ok.isEnabled())
        editor.reject()
        self.assertAlmostEqual(manager.current_part.volume, stock.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_move_faces_numeric_world_position_and_pivot_use_original_timeline_feature(self):
        owner, manager = self.owner, self.owner.action_manager
        initial = manager.current_part
        top = next(i for i, face in enumerate(initial.faces()) if face.normal_at().Z > .9)
        manager.selected_face_ids = {top}
        owner.command_actions['move_planar_faces'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'move_planar_faces')
        self.assertAlmostEqual(dialog.motion['pivot'][2].value(), 3.)
        dialog.motion['translation'][2].setValue(2.)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 640.)
        self.assertAlmostEqual(initial.volume, 480.)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['translation'], [0., 0., 2.])
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        editor.motion['translation'][2].setValue(0.)
        editor.motion['rotation'][0].setValue(10.)
        self.assertAlmostEqual(editor.result_shape.volume, 480.)
        self.assertGreater(editor.result_shape.bounding_box().max.Z, 3.)
        editor.accept()
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, 640.)

    def test_coil_open_from_empty_document_mode_switch_edit_and_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(FeatureGraph([]), reset_history=True, allow_empty=True)
        dialog = owner.open_coil()
        self.assertIsNotNone(dialog)
        c = dialog.controls
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIn('coil_preview', manager.plotter.actors)
        self.assertFalse(manager.plotter.actors['coil_preview'].GetPickable())
        self.assertIsNone(manager.current_part)
        self.assertFalse(dialog.form.isRowVisible(c['pitch']))
        c['height'].setValue(18.)
        c['coil_mode'].setCurrentIndex(c['coil_mode'].findData('turns_pitch'))
        self.assertAlmostEqual(c['pitch'].value(), 6.)
        self.assertFalse(dialog.form.isRowVisible(c['height']))
        c['section'].setCurrentIndex(c['section'].findData('square'))
        dialog.accept()
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.kind, 'coil')
        self.assertEqual(feature.parameters['coil_mode'], 'turns_pitch')
        self.assertEqual(feature.parameters['pitch'], 6.)
        self.assertNotIn('height', feature.parameters)
        volume = manager.current_part.volume
        self.assertNotIn('coil_preview', manager.plotter.actors)

        dialog = owner.open_coil(editing=feature)
        self.assertEqual(dialog.controls['section'].currentData(), 'square')
        dialog.controls['turns'].setValue(1.5)
        dialog.accept()
        self.assertLess(manager.current_part.volume, volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, volume)

    def test_coil_preview_cancel_never_installs_a_candidate(self):
        owner, manager = self.owner, self.owner.action_manager
        base = manager.parametric_graph
        dialog = owner.open_coil()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.controls['section_size'].setValue(15.)
        dialog.refresh()
        self.assertFalse(dialog.ok.isEnabled())
        self.assertNotIn('coil_preview', manager.plotter.actors)
        dialog.controls['section_size'].setValue(1.)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.reject()
        self.assertIs(manager.parametric_graph, base)
        self.assertNotIn('coil_preview', manager.plotter.actors)

    def test_thread_inch_family_and_remembered_preset_are_applied_on_accept(self):
        import build123d as cad
        from UI.main.solid_detail_dialog import SolidDetailDialog

        owner, manager = self.owner, self.owner.action_manager
        shaft = Feature.create('Inch stock', 'primitive', {'type': 'cylinder', 'dimensions': [3.175, 10.]})
        manager.install_parametric_graph(FeatureGraph([shaft]), reset_history=True)
        index = next(i for i, face in enumerate(manager.current_part.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        values = {}
        settings = Mock()
        settings.value.side_effect = lambda key, default=None: values.get(key, default)
        settings.setValue.side_effect = lambda key, val: values.update({key: val})
        settings.remove.side_effect = lambda key: values.pop(key, None)
        dialog = SolidDetailDialog(manager, 'thread', owner.window, face_indices=(index,), settings=settings)
        owner.show_scene_operation(dialog, 'Thread')
        dialog.thread_type.setCurrentIndex(dialog.thread_type.findData('unified_inch'))
        dialog.thread_size.setCurrentIndex(dialog.thread_size.findData('1/4'))
        dialog.thread_designation.setCurrentIndex(dialog.thread_designation.findData('1/4-28 UNF'))
        dialog.controls['modeled'].setChecked(False)
        dialog.remember_thread_size.setChecked(True)
        dialog.flush_preview()
        self.assertIn('28 TPI', dialog.thread_summary.text())
        self.assertFalse(dialog.form.isRowVisible(dialog.thread_tolerance))
        self.assertEqual(values, {})
        dialog.accept()
        selected = {'thread_standard': 'unified_inch', 'designation': '1/4-28 UNF', 'tolerance': None}
        self.assertEqual(values.get('thread/rememberedPreset'), selected)
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.parameters['thread_standard'], 'unified_inch')
        self.assertEqual(feature.parameters['designation'], '1/4-28 UNF')
        self.assertIn(f'cosmetic_thread_{feature.id}', manager.plotter.actors)
        reopened = SolidDetailDialog(manager, 'thread', owner.window, face_indices=(index,), settings=settings)
        owner.show_scene_operation(reopened, 'Thread')
        self.assertEqual(reopened.thread_type.currentData(), 'unified_inch')
        self.assertEqual(reopened.thread_size.currentData(), '1/4')
        self.assertEqual(reopened.thread_designation.currentData(), '1/4-28 UNF')
        reopened.remember_thread_size.setChecked(False)
        reopened.reject()
        self.assertEqual(values.get('thread/rememberedPreset'), selected)

    def test_hole_new_depth_diameter_and_position_accept_document_expressions(self):
        manager = self.owner.action_manager
        block = manager.parametric_graph.features[0]
        graph = FeatureGraph([block], {'bore': 2., 'drill': 3., 'position': 1.})
        manager.install_parametric_graph(graph, reset_history=True)
        dialog = self.open_hole()
        c = dialog.controls
        manager._get_face_under_mouse = Mock(return_value=(next(
            i for i, face in enumerate(manager.current_part.faces()) if face.normal_at().Z > .99), None))
        manager.cell_picker = Mock()
        manager.cell_picker.GetPickPosition.return_value = (0., 0., 3.)
        manager._on_click()
        for key, expression in (('diameter', 'bore'), ('depth', 'drill + 1'), ('offset_u', 'position')):
            self.assertTrue(c[key].apply_input(expression))
        dialog.flush_preview()
        preview = dialog.result_shape
        self.assertIsNotNone(preview)
        dialog.accept()
        graph = manager.parametric_graph
        self.assertAlmostEqual(graph.latest_solid.volume, preview.volume)
        hole = graph.features[-1]
        self.assertEqual(hole.parameters['diameter'], 'bore')
        self.assertEqual(hole.parameters['depth'], 'drill + 1')
        self.assertEqual(hole.parameters['offset_u'], 'position')
        edited = FeatureGraph.from_data(graph.to_data())
        edited.set_parameters({'bore': 3., 'drill': 3., 'position': 1.})
        self.assertLess(edited.latest_solid.volume, preview.volume)

    def test_thread_cosmetic_trace_preview_commit_visibility_and_edit(self):
        import build123d as cad
        from UI.main.solid_detail_dialog import SolidDetailDialog

        owner, manager = self.owner, self.owner.action_manager
        shaft = Feature.create('Shaft', 'primitive', {'type': 'cylinder', 'dimensions': [5., 16.]})
        manager.install_parametric_graph(FeatureGraph([shaft]), reset_history=True)
        body = manager.current_part
        index = next(i for i, face in enumerate(body.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        dialog = SolidDetailDialog(manager, 'thread', owner.window, face_indices=(index,))
        owner.show_scene_operation(dialog, 'Thread')
        c = dialog.controls
        self.assertFalse(dialog.form.isRowVisible(c['offset']))
        c['modeled'].setChecked(False)
        c['full'].setChecked(False)
        c['offset'].setValue(1.5)
        c['thread_reverse_start'].setChecked(True)
        dialog.flush_preview()
        self.assertTrue(dialog.form.isRowVisible(c['offset']))
        trace = manager.plotter.actors['cosmetic_thread_trace']
        self.assertFalse(trace.GetPickable())
        self.assertGreater(trace.mapper.dataset.n_points, 100)
        self.assertAlmostEqual(dialog.result_shape.volume, body.volume)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        name = f'cosmetic_thread_{feature.id}'
        self.assertNotIn('cosmetic_thread_trace', manager.plotter.actors)
        self.assertIn(name, manager.plotter.actors)
        actor = manager.plotter.actors[name]
        self.assertFalse(actor.GetPickable())
        self.assertTrue(actor.GetVisibility())
        manager.thread_scene.set_hidden({0})
        self.assertFalse(actor.GetVisibility())
        manager.thread_scene.set_hidden(set())
        self.assertTrue(actor.GetVisibility())
        self.assertIs(feature.parameters['thread_reverse_start'], True)
        self.assertEqual(feature.parameters['offset'], 1.5)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(name, manager.plotter.actors)
        self.assertTrue(manager.redo_solid())
        self.assertIn(name, manager.plotter.actors)
        owner.edit_thread(feature.id)
        editor = owner.active_operation_dialog
        self.assertIn('cosmetic_thread_trace', manager.plotter.actors)
        editor.controls['full'].setChecked(True)
        editor.accept()
        params = manager.parametric_graph.features[-1].parameters
        self.assertNotIn('thread_reverse_start', params)
        self.assertNotIn('length', params)
        self.assertEqual(params['offset'], 0.)

    def test_hole_at_named_plane_respects_hidden_and_manually_selected_bodies(self):
        import math
        import build123d as cad
        from UI.model.legacy_conversion import encode_body

        manager = self.owner.action_manager
        blocks = [cad.Box(10., 8., 4.).translate((0., 0., z)) for z in (4., -4., -12.)]
        stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part(blocks))})
        start = Feature.create('Start', 'datum_plane', {'origin': [0., 0., 8.]})
        end = Feature.create('End', 'datum_plane', {'origin': [0., 0., -4.]})
        graph = FeatureGraph([stock, start, end])
        manager.install_parametric_graph(graph, reset_history=True)
        names = graph.body_names[stock.id]
        dialog = self.open_hole()
        c = dialog.controls
        dialog.update_hole_visibility((names[1],))
        c['placement'].setCurrentIndex(c['placement'].findData('plane'))
        self.assertIsNone(dialog.result_shape)
        c['hole_start_plane'].setCurrentIndex(c['hole_start_plane'].findData({'kind': 'plane', 'feature_id': start.id}))
        c['extent'].setCurrentIndex(c['extent'].findData('all'))
        dialog.flush_preview()
        self.assertEqual(dialog.hole_cut.reviewed, (names[0], names[2]))
        self.assertEqual(dialog.hole_cut.summary.text(), 'Body 1, Body 3')
        self.assertFalse(dialog.hole_cut.named[names[1]].isVisible())

        dialog.hole_cut.mode.setCurrentIndex(dialog.hole_cut.mode.findData('manual'))
        dialog.flush_preview()
        self.assertIsNone(dialog.result_shape)
        dialog.hole_cut.named[names[2]].setChecked(True)
        dialog.flush_preview()
        self.assertAlmostEqual(graph.latest_solid.volume - dialog.result_shape.volume, 4 * math.pi)

        c['extent'].setCurrentIndex(c['extent'].findData('to'))
        c['hole_depth_plane'].setCurrentIndex(c['hole_depth_plane'].findData({'kind': 'plane', 'feature_id': end.id}))
        dialog.flush_preview()
        self.assertIsNone(dialog.result_shape)
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        dialog.hole_cut.named[names[0]].setChecked(True)
        dialog.flush_preview()
        self.assertEqual(dialog.hole_cut.reviewed, (names[0],))
        preview = dialog.result_shape
        dialog.accept()
        result = manager.parametric_graph
        hole = result.features[-1]
        self.assertEqual(hole.parameters['hole_placement'], {'kind': 'plane', 'feature_id': start.id})
        self.assertEqual(hole.parameters['depth_target'], {'kind': 'plane', 'feature_id': end.id})
        self.assertEqual(hole.parameters['hole_body_scope'], [names[0]])
        self.assertNotIn('body_face', hole.parameters)
        self.assertAlmostEqual(manager.current_part.volume, preview.volume)
        self.assertTrue(result.latest_solid.solids()[2].is_same(result.results[stock.id].solids()[2]))

    def test_hole_from_sketch_plane_only_picks_named_points_and_follows_datum(self):
        from dataclasses import replace

        manager = self.owner.action_manager
        block = manager.parametric_graph.features[0]
        plane = Feature.create('Drill Plane', 'datum_plane', {'origin': [0., 0., 5.]})
        sketch = Feature.create('Centers above stock', 'planar_sketch',
                                {'points': {'A': [-2, 1], 'B': [2, -1]}, 'entities': []}, plane.id)
        manager.install_parametric_graph(FeatureGraph([block, plane, sketch]), reset_history=True)
        manager.show_browser_sketch(sketch.id)
        dialog = self.open_hole()
        c = dialog.controls
        c['placement'].setCurrentIndex(c['placement'].findData('sketch'))
        c['hole_sketch_base'].setCurrentIndex(c['hole_sketch_base'].findData('sketch'))
        self.assertTrue(dialog.picking_centers)
        self.assertEqual(dialog.face_index, -1)
        self.assertIsNone(dialog.result_shape)

        renderer = manager.plotter.renderer
        renderer.ResetCamera()
        for x, y, modifier in ((-2, 1, QtCore.Qt.NoModifier), (2, -1, QtCore.Qt.ControlModifier)):
            renderer.SetWorldPoint(x, y, 5., 1.)
            renderer.WorldToDisplay()
            with (patch.object(manager.plotter.iren, 'get_event_position', return_value=renderer.GetDisplayPoint()[:2]),
                  patch.object(QtWidgets.QApplication, 'keyboardModifiers', return_value=modifier)):
                manager._on_click()
        self.assertEqual(dialog.center_names, ['A', 'B'])
        self.assertFalse(dialog.result_shape.is_inside((-2., 1., 1.)))
        self.assertFalse(dialog.result_shape.is_inside((2., -1., 1.)))
        self.assertTrue(dialog.result_shape.is_inside((0., 0., 1.)))
        dialog.accept()
        graph = manager.parametric_graph
        hole = graph.features[-1]
        self.assertEqual(hole.parameters['hole_placement'], {'kind': 'sketch_plane', 'feature_id': sketch.id})
        self.assertEqual(hole.parameters['centers'], {'sketch_id': sketch.id, 'points': ['A', 'B']})
        higher = graph.replacing(replace(plane, parameters={'origin': [0., 0., 7.]}))
        self.assertTrue(higher.results[hole.id].is_inside((-2., 1., 1.)))
        self.assertFalse(higher.results[hole.id].is_inside((-2., 1., 2.5)))

    def test_hole_npt_is_labeled_cosmetic_and_retains_editable_history(self):
        import build123d as cad

        owner, manager = self.owner, self.owner.action_manager
        block = Feature.create('Test NPT stock', 'primitive', {'type': 'box', 'dimensions': [32, 32, 24]})
        manager.install_parametric_graph(FeatureGraph([block]), reset_history=True)
        original = manager.current_part
        dialog = self.open_hole()
        c = dialog.controls
        manager._get_face_under_mouse = Mock(return_value=(next(
            i for i, face in enumerate(original.faces()) if face.normal_at().Z > .99), None))
        manager.cell_picker = Mock()
        manager.cell_picker.GetPickPosition.return_value = (0., 0., 12.)
        manager._on_click()
        c['hole_tap_type'].setCurrentIndex(c['hole_tap_type'].findData('taper'))
        c['depth'].setValue(12.)
        dialog.flush_preview()
        self.assertIn('Cosmetic', dialog.taper_description.text())
        self.assertFalse(dialog.form.isRowVisible(c['modeled']))
        self.assertFalse(dialog.form.isRowVisible(c['drill_point']))
        self.assertTrue(any(f.geom_type == cad.GeomType.CONE for f in dialog.result_shape.faces()))
        c['custom_taper_length'].setChecked(True)
        c['taper_length'].setValue(5.)
        dialog.flush_preview()
        volume = dialog.result_shape.volume
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['taper_tap'], {'standard': 'npt', 'size': '1/8'})
        self.assertEqual(feature.parameters['taper_length'], 5.)
        self.assertNotIn('modeled', feature.parameters)
        self.assertAlmostEqual(manager.current_part.volume, volume)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        self.assertNotIn(('diameter',), editor.fields)
        size = editor.fields['taper_tap', 'size'][0]
        size.setCurrentIndex(size.findData('1/4'))
        editor.accept()
        self.assertLess(manager.current_part.volume, volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, volume)

    def test_hole_clearance_controls_preview_timeline_and_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        dialog = self.open_hole()
        c = dialog.controls
        self.assertTrue(dialog.form.isRowVisible(c['diameter']))
        self.assertFalse(dialog.form.isRowVisible(c['clearance_size']))
        manager._get_face_under_mouse = Mock(return_value=(next(
            i for i, face in enumerate(original.faces()) if face.normal_at().Z > .99), None))
        manager.cell_picker = Mock()
        manager.cell_picker.GetPickPosition.return_value = (0., 0., 3.)
        manager._on_click()
        raw = dialog.result_shape.volume
        c['hole_tap_type'].setCurrentIndex(c['hole_tap_type'].findData('clearance'))
        dialog.flush_preview()
        self.assertEqual(dialog.clearance_value.text(), '6.6 mm')
        self.assertFalse(c['diameter'].isEnabled())
        self.assertFalse(dialog.form.isRowVisible(c['designation']))
        self.assertLess(dialog.result_shape.volume, raw)
        c['clearance_fit'].setCurrentIndex(c['clearance_fit'].findData('coarse'))
        dialog.flush_preview()
        coarse_volume = dialog.result_shape.volume
        self.assertEqual(dialog.clearance_value.text(), '7 mm')
        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['clearance'], {'standard': 'iso273', 'size': 'M6', 'fit': 'coarse'})
        self.assertNotIn('designation', feature.parameters)
        self.assertAlmostEqual(manager.current_part.volume, coarse_volume)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        self.assertNotIn(('diameter',), editor.fields)
        size = editor.fields['clearance', 'size'][0]
        size.setCurrentIndex(size.findData('M5'))
        self.assertEqual(editor.clearance_value.text(), '5.8 mm')
        editor.accept()
        self.assertGreater(manager.current_part.volume, coarse_volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, coarse_volume)

    def test_hole_at_point_face_picker_extent_and_history(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        dialog = self.open_hole()
        self.assertEqual(dialog.controls['placement'].currentText(), 'At Point')
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        face = next(i for i, face in enumerate(original.faces()) if face.normal_at().Z > .99)
        manager._get_face_under_mouse = Mock(return_value=(face, None))
        manager.cell_picker = Mock()
        manager.cell_picker.GetPickPosition.return_value = (2., 1., 3.)
        manager._on_click()
        self.assertTrue(ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(dialog.controls['offset_u'].value(), -2.)
        self.assertAlmostEqual(dialog.controls['offset_v'].value(), -1.)
        self.assertFalse(dialog.result_shape.is_inside((2., 1., 1.)))
        self.assertTrue(dialog.result_shape.is_inside((0., 0., 1.)))
        self.assertIn('hole_centers', manager.plotter.actors)

        dialog.controls['extent'].setCurrentIndex(dialog.controls['extent'].findData('to'))
        dialog.flush_preview()
        self.assertFalse(ok.isEnabled())
        dialog.depth_button.click()
        bottom = next(i for i, face in enumerate(original.faces()) if face.normal_at().Z < -.99)
        manager._get_face_under_mouse.return_value = (bottom, None)
        manager._on_click()
        self.assertTrue(ok.isEnabled(), dialog.message.text())
        to_volume = dialog.result_shape.volume

        dialog.controls['extent'].setCurrentIndex(dialog.controls['extent'].findData('all'))
        dialog.flush_preview()
        self.assertAlmostEqual(dialog.result_shape.volume, to_volume)
        ok.click()
        graph = manager.parametric_graph
        hole = graph.features[-1]
        self.assertTrue(hole.parameters['through_all'])
        self.assertNotIn('depth_target', hole.parameters)
        self.assertAlmostEqual(hole.parameters['offset_u'], -2.)
        self.assertNotIn('hole_centers', manager.plotter.actors)
        reopened = FeatureGraph.from_data(graph.to_data())
        self.assertFalse(reopened.results[hole.id].is_inside((2., 1., 1.)))
        self.assertTrue(reopened.results[hole.id].is_inside((0., 0., 1.)))
        owner.edit_feature_settings(hole)
        editor = owner.active_operation_dialog
        editor.fields['offset_u',][0].setText('-3.5')
        editor.accept()
        self.assertTrue(manager.current_part.is_inside((2., 1., 1.)))
        self.assertFalse(manager.current_part.is_inside((3.5, 1., 1.)))
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, to_volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_hole_reference_pick_rejects_parallel_and_edits_history(self):
        owner, manager = self.owner, self.owner.action_manager
        part = manager.current_part
        dialog = self.open_hole()
        face = next(i for i, face in enumerate(part.faces()) if face.normal_at().Z > .99)
        manager._get_face_under_mouse = Mock(return_value=(face, None))
        manager.cell_picker = Mock()
        manager.cell_picker.GetPickPosition.return_value = (2., 1., 3.)
        manager._on_click()
        boundary = part.faces()[face].edges()

        def edge_index(edge):
            return next(i for i, candidate in enumerate(part.edges()) if candidate.is_same(edge))

        left = edge_index(min(boundary, key=lambda edge: edge.center().X))
        right = edge_index(max(boundary, key=lambda edge: edge.center().X))
        front = edge_index(min(boundary, key=lambda edge: edge.center().Y))
        dialog.reference_inputs[0].button.click()
        manager._edge_on_face = Mock(return_value=left)
        manager._on_click()
        self.assertAlmostEqual(dialog.controls['reference_1'].value(), 7.)
        self.assertEqual(dialog.hole_reference_edges, [left, None])
        dialog.reference_inputs[1].button.click()
        manager._edge_on_face.return_value = right
        manager._on_click()
        self.assertIn('parallel', dialog.message.text())
        self.assertEqual(dialog.hole_reference_edges, [left, None])
        manager._edge_on_face.return_value = front
        manager._on_click()
        self.assertEqual(dialog.hole_reference_edges, [left, front])
        self.assertFalse(dialog.controls['offset_u'].isEnabled())
        self.assertAlmostEqual(dialog.controls['reference_2'].value(), 5.)
        dialog.controls['reference_1'].setValue(4.)
        dialog.controls['reference_2'].setValue(2.)
        dialog.flush_preview()
        self.assertFalse(dialog.result_shape.is_inside((-1., -2., 1.)))
        self.assertIn('hole_reference_edges', manager.plotter.actors)
        dialog.reference_inputs[1].clear_button.click()
        self.assertTrue(dialog.controls['offset_v'].isEnabled())
        self.assertFalse(dialog.result_shape.is_inside((-1., -2., 1.)))
        dialog.reference_inputs[1].button.click()
        manager._on_click()
        dialog.accept()
        self.assertNotIn('hole_reference_edges', manager.plotter.actors)
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual([ref['distance'] for ref in feature.parameters['position_references']], [4., 2.])
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        self.assertNotIn(('offset_u',), editor.fields)
        editor.fields['position_references', 0, 'distance'][0].setText('6')
        editor.accept()
        self.assertFalse(manager.current_part.is_inside((1., -2., 1.)))
        self.assertTrue(manager.current_part.is_inside((-1., -2., 1.)))
        self.assertTrue(manager.undo_solid())
        self.assertFalse(manager.current_part.is_inside((-1., -2., 1.)))

    def test_hole_from_sketch_no_fallback_and_points_follow_edits(self):
        from dataclasses import replace

        owner, manager = self.owner, self.owner.action_manager
        base = manager.parametric_graph.features[0]
        plane = Feature.create('Top', 'datum_plane', {'origin': [0, 0, 3]})
        sketch = Feature.create('Centers', 'planar_sketch',
                                {'points': {'A': [-2, 1], 'B': [2, -1]}, 'entities': []}, plane.id)
        manager.install_parametric_graph(FeatureGraph([base, plane, sketch]), reset_history=True)
        manager.show_browser_sketch(sketch.id)
        self.assertTrue(manager.sketch_spatial_by_feature[sketch.id])
        shape = manager.current_part
        face = next(i for i, side in enumerate(shape.faces()) if side.normal_at().Z > .99)
        manager._get_face_under_mouse = Mock(return_value=(face, None))
        manager.cell_picker = Mock()
        manager.cell_picker.GetPickPosition.return_value = (0., 2., 3.)
        dialog = self.open_hole()
        manager._on_click()
        self.assertAlmostEqual(dialog.controls['offset_v'].value(), -2.)
        dialog.controls['placement'].setCurrentIndex(1)
        self.assertIsNone(dialog.result_shape)
        self.assertTrue(dialog.picking_centers)
        self.assertAlmostEqual(dialog.controls['offset_v'].value(), 0.)
        renderer = manager.plotter.renderer
        renderer.ResetCamera()

        def pick(x, y, modifiers):
            renderer.SetWorldPoint(x, y, 3., 1.)
            renderer.WorldToDisplay()
            position = renderer.GetDisplayPoint()[:2]
            with (patch.object(manager.plotter.iren, 'get_event_position', return_value=position),
                  patch.object(QtWidgets.QApplication, 'keyboardModifiers', return_value=modifiers)):
                manager._on_click()

        pick(-2, 1, QtCore.Qt.NoModifier)
        self.assertEqual(dialog.center_names, ['A'])
        pick(2, -1, QtCore.Qt.ControlModifier)
        self.assertEqual(dialog.center_names, ['A', 'B'])
        self.assertFalse(dialog.result_shape.is_inside((-2., 1., 1.)))
        self.assertFalse(dialog.result_shape.is_inside((2., -1., 1.)))
        dialog.controls['placement'].setCurrentIndex(0)
        self.assertAlmostEqual(dialog.controls['offset_v'].value(), -2.)
        self.assertFalse(dialog.result_shape.is_inside((0., 2., 1.)))
        dialog.controls['placement'].setCurrentIndex(1)
        self.assertEqual(dialog.center_names, ['A', 'B'])
        dialog.accept()
        graph = manager.parametric_graph
        hole = graph.features[-1]
        self.assertEqual(hole.parameters['centers']['points'], ['A', 'B'])
        edited = replace(sketch, parameters={'points': {'A': [-3.5, 1], 'B': [2, -1]}, 'entities': []})
        rebuilt = graph.replacing(edited).results[hole.id]
        self.assertTrue(rebuilt.is_inside((-2., 1., 1.)))
        self.assertFalse(rebuilt.is_inside((-3.5, 1., 1.)))

    def test_text_focus_and_sketch_mode_do_not_open_solid_fillet(self):
        self.press_f(self.search)
        self.assertEqual(self.search.text(), 'f')
        self.assertIsNone(self.owner.active_operation_dialog)
        self.owner.action_manager.sketch_editing = True
        self.press_f(self.owner.plotter)
        self.assertIsNone(self.owner.active_operation_dialog)

    def setup_two_bodies(self):
        manager = self.owner.action_manager
        first = manager.parametric_graph.features[0]
        second = Feature.create('Second', 'primitive', {
            'type': 'box', 'dimensions': [3, 3, 3], 'position': [20, 0, 0],
        }, first.id)
        manager.install_parametric_graph(FeatureGraph([first, second]), reset_history=True)
        return manager

    def press_m(self, target):
        target.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_M)

    def test_scale_xyz_from_ribbon_preview_selected_copy_timeline_and_undo(self):
        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        source = manager.parametric_graph.features[-1]
        source_names = manager.parametric_graph.body_names[source.id]
        moving = max(range(2), key=lambda i: original.solids()[i].center().X)
        manager.selected_face_id = next(i for i, _ in enumerate(original.faces())
                                        if body_index_for_face(original, i) == moving)
        owner.command_actions['scale'].trigger()
        dialog = owner.active_operation_dialog
        c = dialog.controls
        self.assertEqual(dialog.scope.currentData(), 'selected')
        self.assertEqual(dialog.scale_parameters(), 1.)
        self.assertFalse(dialog._scale_form.isRowVisible(c['factorX']))
        c['scale_mode'].setCurrentIndex(c['scale_mode'].findData('non_uniform'))
        self.assertTrue(dialog._scale_form.isRowVisible(c['factorX']))
        self.assertFalse(dialog._scale_form.isRowVisible(c['factor']))
        c['factorX'].setValue(2.)
        c['factorY'].setValue(3.)
        c['factorZ'].setValue(.5)
        c['pX'].setValue(20.)
        c['copy'].setChecked(True)
        dialog.flush_preview()
        self.assertIs(manager.current_part, original)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(len(dialog.result_shape.solids()), 3)
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        c['factorZ'].setValue(0.)
        dialog.flush_preview()
        self.assertFalse(ok.isEnabled())
        c['factorZ'].setValue(.5)
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        dialog.accept()
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.parameters['factors'], [2., 3., .5])
        self.assertEqual(len(manager.graph_undo), 1)
        rebuilt = FeatureGraph.from_data(graph.to_data())
        names = rebuilt.body_names[feature.id]
        self.assertTrue(all(name in names for name in source_names))
        copy_name = f'{source_names[moving]}/copy:{feature.id}'
        copied = rebuilt.results[feature.id].solids()[names.index(copy_name)]
        bbox = copied.bounding_box()
        for actual, expected in zip(bbox.size, (6., 9., 1.5)):
            self.assertAlmostEqual(actual, expected, places=5)
        self.assertAlmostEqual(copied.center().X, 20., places=6)
        owner.edit_feature_settings(feature)
        edit = owner.active_operation_dialog
        edit.fields['factors', 0][0].setText('4')
        edit.accept()
        self.assertEqual(manager.parametric_graph.features[-1].parameters['factors'], ['4', 3., .5])
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.current_part.solids()), 3)

    def pick_move_vertex(self, part, expected_x):
        manager = self.owner.action_manager
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (20, 0, 100), (20, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 18
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        face_id, face = next((i, face) for i, face in enumerate(part.faces()) if
                             math.isclose(face.center().X, expected_x))
        point = tuple(max(face.vertices(), key=lambda vertex: vertex.center().Z).center())
        body = part.solids()[body_index_for_face(part, face_id)]
        toward = tuple(body.center())
        renderer = plotter.renderer

        def project(p):
            renderer.SetWorldPoint(*p, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()[:2]

        hit, inner = project(point), project(toward)
        distance = math.dist(hit, inner)
        cursor = [round(a + 2. * (b - a) / distance) for a, b in zip(hit, inner)]
        plotter.iren.interactor.SetEventPosition(*cursor)
        picked, _ = manager._get_face_under_mouse()
        self.assertGreaterEqual(picked, 0)
        self.assertEqual(manager._vertex_on_face(picked), point)
        manager._on_click()
        return point

    def test_move_point_to_point_three_bodies_and_history_recompute(self):
        from dataclasses import replace
        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        third = Feature.create('Third', 'primitive', {
            'type': 'box', 'dimensions': [2, 4, 6], 'position': [40, 0, 0],
        }, graph.features[-1].id)
        manager.install_parametric_graph(FeatureGraph([*graph.features, third]), reset_history=True)
        original = manager.current_part
        manager.selected_face_ids.update(i for i, face in enumerate(original.faces()) if abs(face.center().X) < 30)
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(len(dialog.move_target_indices()), 2)
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('points'))
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        dialog.move_anchor_buttons['origin'].click()
        origin = self.pick_move_vertex(original, -5.)
        self.assertEqual(dialog.move_anchor_pick, 'destination')
        self.pick_move_vertex(original, 18.5)
        self.assertIn('stationary', dialog.message.text())
        self.assertFalse(ok.isEnabled())
        target = self.pick_move_vertex(original, 39.)
        self.assertTrue(ok.isEnabled())
        delta = [b - a for a, b in zip(origin, target)]
        preview = dialog._move_display.actors['moving'].GetUserMatrix()
        self.assertEqual([preview.GetElement(i, 3) for i in range(3)], delta)
        self.assertIs(manager.current_part, original)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['move_origin']['kind'], 'vertex')
        self.assertEqual(feature.parameters['move_destination']['kind'], 'vertex')
        self.assertNotIn('translation', feature.parameters)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertFalse(dialog.move_anchor_actors)
        reference = FeatureGraph.from_data(result.to_data())
        self.assertEqual(reference.body_names[feature.id], result.body_names[third.id])

        def centers(current):
            return sorted(tuple(round(axis, 6) for axis in body.center())
                          for body in current.results[feature.id].solids())

        expected = sorted([tuple(delta), (20 + delta[0], delta[1], delta[2]), (40., 0., 0.)])
        self.assertEqual(centers(reference), expected)
        moved_target = replace(third, parameters={**third.parameters, 'position': [47, 0, 0]})
        updated = reference.replacing(moved_target)
        self.assertEqual(centers(updated), [(x + 7, y, z) for x, y, z in expected])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.features), 3)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(centers(manager.parametric_graph), expected)

    def test_move_point_to_world_position_copy(self):
        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        manager.selected_face_id = next(i for i, face in enumerate(original.faces()) if face.center().X > 15)
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('position'))
        dialog.move_anchor_buttons['origin'].click()
        self.assertTrue(dialog.cancel_geometry_pick())
        self.assertIsNone(dialog.move_anchor_pick)
        dialog.move_anchor_buttons['origin'].click()
        origin = self.pick_move_vertex(original, 18.5)
        goal = (100., 10., -4.)
        for axis, value in zip('XYZ', goal):
            dialog.controls['t' + axis].setValue(value)
        dialog.controls['copy'].setChecked(True)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['position'], list(goal))
        self.assertNotIn('move_destination', feature.parameters)
        self.assertEqual(len(manager.current_part.solids()), 3)
        centers = sorted(tuple(round(axis, 5) for axis in body.center()) for body in manager.current_part.solids())
        self.assertEqual(centers[-1], tuple(a + b - c for a, b, c in zip((20., 0., 0.), goal, origin)))

    def test_solid_patterns_live_under_create_pattern_family_with_canonical_actions(self):
        from UI.main.ribbon_group import RibbonGroup

        ribbon = self.owner.tool_tabs_widgets['solid']
        groups = {group.settings_key: group for group in ribbon.findChildren(RibbonGroup)}
        create = groups['toolbar/solid/create']
        modify = groups['toolbar/solid/modify']
        family = next(action.menu() for action in create.menu.actions() if action.text() == 'Pattern')
        component_commands = {
            'rectangular_component_pattern': {'circular': False, 'along_path': False},
            'circular_component_pattern': {'circular': True, 'along_path': False},
            'path_component_pattern': {'circular': False, 'along_path': True},
        }
        keys = ['rectangular_pattern', 'circular_pattern', 'path_pattern', 'face_pattern',
                'feature_pattern', 'construction_pattern', 'spatial_component_pattern', *component_commands]
        actions = {action.property('toolKey'): action for action in family.actions()}
        self.assertEqual([action.property('toolKey') for action in family.actions()], keys)
        for key in keys:
            self.assertIs(actions[key], create.commands[key])
            self.assertIs(actions[key], self.owner.command_actions[key])
            self.assertNotIn(key, modify.commands)
        with patch('UI.main.component_pattern_dialog.open_component_pattern', return_value=True) as open_pattern:
            for key, options in component_commands.items():
                with self.subTest(key=key):
                    open_pattern.reset_mock()
                    actions[key].trigger()
                    open_pattern.assert_called_once_with(self.owner, **options)

    def test_ordered_feature_pattern_ribbon_preview_cancel_apply_and_timeline_edit(self):
        from test_ordered_feature_pattern import fixture, inside
        from UI.model.ordered_feature_pattern import ORDERED_FIELD

        owner, manager = self.owner, self.owner.action_manager
        graph, _, boss, notch, bore, neighbor = fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        source = manager.current_part
        owner.command_actions['feature_pattern'].trigger()
        panel = owner.active_operation_dialog
        self.assertEqual(panel.windowTitle(), 'Feature Pattern')
        # Automatic selection should prefer the most recent operation on an existing body.
        self.assertEqual(panel.selected_steps(), [bore.id])
        for i in range(panel.operations.count()):
            item = panel.operations.item(i)
            checked = item.data(QtCore.Qt.UserRole) in (boss.id, bore.id)
            item.setCheckState(QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
        self.assertEqual(panel.selected_steps(), [boss.id, bore.id])
        panel.fields['x'].setValue(12.)
        panel.sizes['x'][0].setValue(3)
        panel.canvas_slots.setChecked(True)
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIn('ordered_feature_pattern_preview', manager.plotter.actors)
        self.assertFalse(manager.plotter.actors['ordered_feature_pattern_preview'].GetPickable())
        self.assertIs(manager.current_part, source)
        self.assertFalse(manager.graph_undo)
        self.assertEqual(set(panel.slot_points), {'1,0', '2,0'})
        before = panel.result_shape

        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 100), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 21
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        plotter.renderer.SetWorldPoint(*panel.slot_points['1,0'], 1.)
        plotter.renderer.WorldToDisplay()
        x, y = plotter.renderer.GetDisplayPoint()[:2]
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        panel.refresh()
        self.assertEqual(panel.slots.item(0).checkState(), QtCore.Qt.Unchecked)
        self.assertAlmostEqual(before.volume - panel.result_shape.volume, (3.**2 * 4. - 1.25**2 * 7.) * math.pi)
        self.assertTrue(inside(panel.result_shape.solids()[0], 17., 5., 3.))
        panel.accept()
        actual = manager.parametric_graph
        feature = actual.features[-1]
        spec = feature.parameters[ORDERED_FIELD]
        self.assertEqual([row['step_id'] for row in spec['steps']], [boss.id, bore.id])
        self.assertNotIn(notch.id, [row['step_id'] for row in spec['steps']])
        self.assertNotIn('ordered_feature_pattern_preview', plotter.actors)
        self.assertEqual(len(manager.graph_undo), 1)
        committed = manager.current_part
        editor = owner.edit_feature_settings(feature)
        self.assertTrue(editor.input_actor.GetPickable())
        self.assertEqual(editor.selected_steps(), [boss.id, bore.id])
        self.assertEqual(editor.slots.item(0).checkState(), QtCore.Qt.Unchecked)
        editor.slots.item(0).setCheckState(QtCore.Qt.Checked)
        editor.refresh()
        self.assertIs(manager.current_part, committed)
        editor.reject()
        self.assertIs(manager.current_part, committed)
        self.assertNotIn('ordered_feature_pattern_preview', plotter.actors)
        editor = owner.edit_feature_settings(feature)
        editor.slots.item(0).setCheckState(QtCore.Qt.Checked)
        editor.accept()
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertAlmostEqual(manager.current_part.volume, before.volume)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, committed.volume)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.current_part.volume, before.volume)

    def test_feature_pattern_adjust_recalculates_a_hole_at_two_new_native_stations(self):
        from test_ordered_feature_pattern import hole_adjust_fixture
        from UI.model.ordered_feature_pattern import ORDERED_FIELD

        owner, manager = self.owner, self.owner.action_manager
        graph, _, seed = hole_adjust_fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        baseline = manager.current_part
        owner.command_actions['feature_pattern'].trigger()
        panel = owner.active_operation_dialog
        self.assertEqual(panel.selected_steps(), [seed.id])
        panel.fields['x'].setValue(10.)
        panel.sizes['x'][0].setValue(3)
        panel.refresh()
        self.assertFalse(panel.ok.isEnabled())
        self.assertIn('whole cut', panel.message.text())
        panel.calculation.setCurrentIndex(panel.calculation.findData('adjust'))
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertAlmostEqual(baseline.volume-panel.result_shape.volume, 14.*math.pi, places=7)
        self.assertIs(manager.current_part, baseline)
        self.assertIn('ordered_feature_pattern_preview', manager.plotter.actors)
        panel.accept()
        operation = manager.parametric_graph.features[-1]
        self.assertEqual(operation.parameters[ORDERED_FIELD]['mode'], 'adjust')
        result = manager.current_part
        walls = sorted((face for face in result.faces() if face.geom_type.name == 'CYLINDER'),
                       key=lambda face: face.bounding_box().center().X)
        self.assertEqual(len(walls), 3)
        for wall, floor in zip(walls, (2., 4., 6.), strict=True):
            self.assertAlmostEqual(wall.bounding_box().min.Z, floor-.2, places=6)
        editor = owner.edit_feature_settings(operation)
        self.assertEqual(editor.calculation.currentData(), 'adjust')
        editor.slots.item(0).setCheckState(QtCore.Qt.Unchecked)
        editor.accept()
        self.assertAlmostEqual(result.volume - manager.current_part.volume, -8.*math.pi, places=7)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, result.volume, places=7)

    def test_rectangular_body_pattern_only_checked_bodies_and_marker_keeps_identity(self):
        from UI.model.body_pattern import BODY_PATTERN_OPTIONS

        owner, manager = self.owner, self.setup_two_bodies()
        original_graph = manager.parametric_graph
        original = manager.current_part
        original_names = original_graph.body_names[original_graph.latest_solid_id]
        owner.command_actions['rectangular_pattern'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(len(dialog.selected_indices()), 2)
        second = max(range(2), key=lambda i: original.solids()[i].center().X)
        dialog.body_picker.item(second).setCheckState(QtCore.Qt.Unchecked)
        first = 1 - second
        self.assertEqual(dialog.selected_indices(), [first])
        dialog.count_inputs['x'][0].setValue(3)
        dialog.inputs['x'].setValue(6.)
        dialog.canvas_slots.setChecked(True)
        dialog.flush_preview()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(set(dialog.slot_points), {'1,0', '2,0'})
        self.assertEqual(len(dialog.result_shape.solids()), 4)
        self.assertIs(manager.current_part, original)
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (10, 0, 100), (10, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 15
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        plotter.renderer.SetWorldPoint(*dialog.slot_points['1,0'], 1.)
        plotter.renderer.WorldToDisplay()
        x, y = plotter.renderer.GetDisplayPoint()[:2]
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        dialog.flush_preview()
        self.assertEqual(dialog.slot_list.item(0).checkState(), QtCore.Qt.Unchecked)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['body_targets'], [original_names[first]])
        self.assertEqual(feature.parameters[BODY_PATTERN_OPTIONS]['suppressed_slots'], ['1,0'])
        slot_name = f'{original_names[first]}/pattern:{feature.id}:2,0'
        self.assertEqual(result.body_names[feature.id], (*original_names, slot_name))
        self.assertNotIn('native_body_pattern_preview', plotter.actors)
        editor = owner.edit_feature_settings(feature)
        self.assertEqual(editor.selected_indices(), [first])
        self.assertEqual(editor.slot_list.item(0).checkState(), QtCore.Qt.Unchecked)
        editor.slot_list.item(0).setCheckState(QtCore.Qt.Checked)
        editor.accept()
        self.assertEqual(manager.parametric_graph.body_names[feature.id][-1], slot_name)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.body_names[feature.id], (*original_names, slot_name))
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.body_names[feature.id][-1], slot_name)

    def test_path_body_pattern_picks_start_percentage_and_signed_slots_in_real_view(self):
        from UI.model.body_pattern import BODY_PATTERN_OPTIONS

        owner, manager = self.owner, self.owner.action_manager
        seed = manager.parametric_graph.features[0]
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Line guide', 'planar_sketch', {
            'points': {'a': [0, 8], 'b': [20, 8]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        graph = FeatureGraph([seed, plane, sketch])
        manager.install_parametric_graph(graph, reset_history=True)
        owner.command_actions['path_pattern'].trigger()
        dialog = owner.active_operation_dialog
        dialog.path_picker.setCurrentIndex(1)
        dialog.count_inputs['p'][0].setValue(5)
        dialog.symmetric_path.setChecked(True)
        dialog.flush_preview()
        self.assertEqual(dialog.inputs['path_start'].value(), 50.)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(dialog.slot_list.count(), 4)
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (10, 0, 100), (10, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 20
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        point = dialog.path_wire.position_at(.25)
        plotter.renderer.SetWorldPoint(*point, 1.)
        plotter.renderer.WorldToDisplay()
        x, y = plotter.renderer.GetDisplayPoint()[:2]
        dialog.pick_start.click()
        dialog.flush_preview()
        self.assertFalse(dialog.ok.isEnabled())
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        dialog.flush_preview()
        self.assertAlmostEqual(dialog.inputs['path_start'].value(), 25., delta=.3)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        slot = dialog.slot_list.item(1)
        self.assertEqual(slot.data(QtCore.Qt.UserRole), '-1')
        slot.setCheckState(QtCore.Qt.Unchecked)
        dialog.accept()
        operation = manager.parametric_graph.features[-1]
        options = operation.parameters[BODY_PATTERN_OPTIONS]
        self.assertTrue(options['symmetric_path'])
        self.assertEqual(options['suppressed_slots'], ['-1'])
        self.assertAlmostEqual(options['path_start_percent'], 25., delta=.3)
        self.assertEqual(len(manager.current_part.solids()), 4)
        self.assertTrue(manager.parametric_graph.body_names[operation.id][-1].endswith(':-2'))

    def test_pattern_faces_selects_local_blind_hole_preview_suppression_and_timeline_edit(self):
        from UI.model.geometry_references import make_reference

        owner, manager = self.owner, self.owner.action_manager
        plate = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [48., 34., 8.]})
        original = FeatureGraph([plate])
        stock = original.latest_solid
        top = next(i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .9)
        hole = Feature.create('Blind hole', 'hole', {
            'face': make_reference(plate.id, stock, 'face', top, original.body_names[plate.id], body_frame=True),
            'diameter': 3., 'depth': 3.,
        }, plate.id)
        original = FeatureGraph([plate, hole], previous=original)
        manager.install_parametric_graph(original, reset_history=True)
        baseline = manager.current_part
        selected = {i for i, face in enumerate(baseline.faces()) if face.geom_type.name == 'CYLINDER'
                    or face.geom_type.name == 'PLANE' and face.area < 10 and face.normal_at().Z > .9}
        self.assertEqual(len(selected), 2)
        owner.command_actions['face_pattern'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'face_pattern')
        self.assertFalse(dialog.ok.isEnabled())
        for fid in sorted(selected):
            with patch.object(manager, '_get_face_under_mouse', return_value=(fid, None)):
                dialog.scene_click()
        dialog.sizes['x'].setValue(3)
        dialog.fields['x'].setValue(8.)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(baseline.volume-dialog.result_shape.volume, 2 * math.pi * 1.5**2 * 3)
        self.assertIs(manager.current_part, baseline)
        self.assertIn('native_face_pattern_preview', manager.plotter.actors)
        dialog.slot_list.item(1).setCheckState(QtCore.Qt.Unchecked)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertAlmostEqual(baseline.volume-dialog.result_shape.volume, math.pi * 1.5**2 * 3)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.kind, 'face_pattern')
        self.assertEqual(feature.parameters['seed_operation'], 'cut')
        self.assertEqual(feature.parameters['suppressed_slots'], ['2,0'])
        self.assertEqual(len(manager.graph_undo), 1)
        committed = manager.current_part
        editor = owner.edit_feature_settings(feature)
        self.assertEqual(editor.windowTitle(), 'Edit Face Pattern')
        self.assertEqual(editor.slot_list.item(1).checkState(), QtCore.Qt.Unchecked)
        editor.slot_list.item(1).setCheckState(QtCore.Qt.Checked)
        editor.refresh()
        self.assertIs(manager.current_part, committed)
        editor.reject()
        self.assertIs(manager.current_part, committed)
        self.assertNotIn('native_face_pattern_preview', manager.plotter.actors)
        editor = owner.edit_feature_settings(feature)
        editor.slot_list.item(1).setCheckState(QtCore.Qt.Checked)
        editor.refresh()
        editor.accept()
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertAlmostEqual(committed.volume-manager.current_part.volume, math.pi * 1.5**2 * 3)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, committed.volume)

    def test_pattern_faces_on_path_suppresses_copy_from_rendered_marker(self):
        from UI.model.geometry_references import make_reference

        owner, manager = self.owner, self.owner.action_manager
        datum = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Pattern guide', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [20, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        plate = Feature.create('Plate', 'primitive', {'type': 'box', 'dimensions': [48., 34., 8.]})
        graph = FeatureGraph([datum, sketch, plate])
        stock = graph.latest_solid
        top = next(i for i, face in enumerate(stock.faces()) if face.normal_at().Z > .9)
        hole = Feature.create('Through hole', 'hole', {
            'face': make_reference(plate.id, stock, 'face', top, graph.body_names[plate.id], body_frame=True),
            'diameter': 3., 'depth': 8., 'through_all': True,
        }, plate.id)
        manager.install_parametric_graph(graph.inserting(len(graph.features), [hole]), reset_history=True)
        baseline = manager.current_part
        manager.selected_face_ids = {i for i, face in enumerate(baseline.faces()) if face.geom_type.name == 'CYLINDER'}
        owner.command_actions['face_pattern'].trigger()
        dialog = owner.active_operation_dialog
        dialog.pattern.setCurrentIndex(dialog.pattern.findData('path'))
        dialog.path_list.setCurrentIndex(1)
        dialog.canvas_slots.setChecked(True)
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertEqual(set(dialog.slot_points), {'1', '2'})
        previous = dialog.result_shape
        dialog.result_preview.setChecked(False)
        dialog.refresh()
        self.assertIs(dialog.result_shape, previous)
        dialog.result_preview.setChecked(True)
        dialog.refresh()

        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (10, 0, 100), (10, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 26
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        plotter.renderer.SetWorldPoint(*dialog.slot_points['1'], 1.)
        plotter.renderer.WorldToDisplay()
        x, y, _ = plotter.renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        dialog.refresh()
        self.assertEqual(dialog.suppression['path'], {'1'})
        self.assertEqual(dialog.slot_list.item(0).checkState(), QtCore.Qt.Unchecked)
        self.assertAlmostEqual(dialog.result_shape.volume - previous.volume, 18*math.pi)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['layout'], 'path')
        self.assertEqual(feature.parameters['suppressed_slots'], ['1'])
        self.assertEqual(feature.parameters['path'][0][0], sketch.id)
        self.assertFalse(dialog.slot_points)
        self.assertNotIn('native_face_pattern_preview', plotter.actors)

    def test_align_exact_vertices_hide_orientation_and_commit_native_references(self):
        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        faces = original.faces()
        tops = sorted((i for i, face in enumerate(faces) if face.normal_at().Z > .9),
                      key=lambda i: faces[i].center().X)
        manager.selected_face_ids = {tops[0]}
        owner.command_actions['align'].trigger()
        dialog = owner.active_operation_dialog
        dialog.align_geometry.setCurrentIndex(dialog.align_geometry.findData('vertex'))
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['flip']))
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['align_roll']))
        points = [tuple(faces[i].vertices()[0].center()) for i in tops]
        dialog.move_anchor_buttons['origin'].click()
        for index, point in zip(tops, points, strict=True):
            with (patch.object(manager, '_get_face_under_mouse', return_value=(index, None)),
                  patch.object(manager, '_vertex_on_face', return_value=point)):
                dialog.scene_click()
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        matrix = dialog._move_display.actors['moving'].GetUserMatrix()
        for actual, expected in zip(matrix.MultiplyPoint((*points[0], 1.))[:3], points[1]):
            self.assertAlmostEqual(actual, expected)
        self.assertIs(manager.current_part, original)
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertEqual(result.parameters['align_mode'], 'vertex')
        self.assertEqual(result.parameters['align_destination']['kind'], 'vertex')
        from UI.model.body_visibility import describe_body
        self.assertEqual(describe_body(manager.current_part.solids()[1]), describe_body(original.solids()[1]))
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.redo_solid())

    def test_align_circular_rims_pick_the_native_edge_from_rendered_caps(self):
        owner, manager = self.owner, self.owner.action_manager
        first = Feature.create('Small cylinder', 'primitive', {
            'type': 'cylinder', 'dimensions': [3., 6.],
        })
        second = Feature.create('Large cylinder', 'primitive', {
            'type': 'cylinder', 'dimensions': [5., 8.], 'position': [16., 0., 0.],
        }, first.id)
        manager.install_parametric_graph(FeatureGraph([first, second]), reset_history=True)
        source = manager.current_part
        caps = sorted((i for i, face in enumerate(source.faces()) if face.normal_at().Z > .9),
                      key=lambda i: source.faces()[i].center().X)
        manager.selected_face_ids = {caps[0]}
        owner.command_actions['align'].trigger()
        dialog = owner.active_operation_dialog
        dialog.align_geometry.setCurrentIndex(dialog.align_geometry.findData('circle'))
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (8, 0, 100), (8, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 16
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        dialog.move_anchor_buttons['origin'].click()

        for expected, fid in zip(('origin', 'destination'), caps, strict=True):
            cap = source.faces()[fid]
            edge = cap.edges()[0]
            world = edge.position_at(.25)
            world += (cap.center() - world).normalized() * .15
            plotter.renderer.SetWorldPoint(*world, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            self.assertEqual(manager._get_face_under_mouse()[0], fid)
            manager._on_click()
            selected = dialog.move_anchors[expected]
            self.assertIsNotNone(selected, dialog.message.text())
            self.assertTrue(source.edges()[selected].is_same(edge))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        dialog.reject()
        self.assertIs(manager.current_part, source)
        self.assertFalse(manager.graph_undo)
        self.assertFalse(dialog.move_anchor_actors)

    def test_align_circular_rim_angle_changes_preview_without_losing_center(self):
        from UI.model.geometry_references import resolve_reference

        owner, manager = self.owner, self.owner.action_manager
        first = Feature.create('Small cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [3., 6.]})
        second = Feature.create('Large cylinder', 'primitive', {
            'type': 'cylinder', 'dimensions': [5., 8.], 'position': [20, 0, 0],
        }, first.id)
        manager.install_parametric_graph(FeatureGraph([first, second]), reset_history=True)
        original = manager.current_part
        faces = original.faces()
        caps = sorted((i for i, face in enumerate(faces) if face.normal_at().Z > .9),
                      key=lambda i: faces[i].center().X)
        edges = [next(i for i, edge in enumerate(original.edges())
                      if any(edge.is_same(candidate) for candidate in faces[face].edges())) for face in caps]
        manager.selected_face_ids = {caps[0]}
        owner.command_actions['align'].trigger()
        dialog = owner.active_operation_dialog
        dialog.align_geometry.setCurrentIndex(dialog.align_geometry.findData('circle'))
        dialog.move_anchor_buttons['origin'].click()
        for face, edge in zip(caps, edges, strict=True):
            with (patch.object(manager, '_get_face_under_mouse', return_value=(face, None)),
                  patch.object(manager, '_edge_on_face', return_value=edge)):
                dialog.scene_click()
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        dialog.controls['flip'].setChecked(True)
        dialog.controls['align_roll'].click()
        dialog.finish_move_drag()
        matrix = dialog._move_display.actors['moving'].GetUserMatrix()
        for actual, expected in zip(matrix.MultiplyPoint((*faces[caps[0]].center(), 1.))[:3], faces[caps[1]].center()):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(matrix.GetElement(1, 0), 1.)
        self.assertIs(manager.current_part, original)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['align_mode'], 'circle')
        self.assertEqual(feature.parameters['align_roll'], 1)
        self.assertTrue(feature.parameters['flip'])
        self.assertEqual(resolve_reference(feature.parameters['align_destination'], original, second.id,
                                          body_names=manager.parametric_graph.body_names[second.id]), edges[1])
        from UI.model.body_visibility import describe_body
        self.assertEqual(describe_body(manager.current_part.solids()[1]), describe_body(original.solids()[1]))
        committed = manager.current_part
        current = manager.parametric_graph
        editor = owner.edit_feature_settings(feature)
        self.assertEqual(editor.windowTitle(), 'Edit Align')
        self.assertIs(editor.candidate, current)
        self.assertEqual(editor.angle, 1)
        self.assertIn('align_edit_preview', manager.plotter.actors)
        editor.roll.click()
        self.assertEqual(editor.angle, 2)
        self.assertIs(manager.current_part, committed)
        editor.reject()
        self.assertIs(manager.parametric_graph, current)
        self.assertNotIn('align_edit_preview', manager.plotter.actors)

        editor = owner.edit_feature_settings(feature)
        editor.roll.click()
        editor.inputs['destination'].button.click()
        self.assertEqual(editor.role, 'destination')
        other_cap = next(i for i, face in enumerate(original.faces()) if face.normal_at().Z < -.9
                         and body_index_for_face(original, i) == 1)
        other_edge = next(i for i, edge in enumerate(original.edges())
                          if any(edge.is_same(candidate) for candidate in original.faces()[other_cap].edges()))
        with (patch.object(manager, '_get_face_under_mouse', return_value=(other_cap, None)),
              patch.object(manager, '_nearest_edge', return_value=other_edge)):
            editor.scene_click()
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.accept()
        revised = manager.parametric_graph.features[-1]
        self.assertEqual(revised.id, feature.id)
        self.assertEqual(revised.parameters['align_roll'], 2)
        self.assertEqual(resolve_reference(revised.parameters['align_destination'], original, second.id,
                                          body_names=manager.parametric_graph.body_names[second.id]), other_edge)
        self.assertNotIn('align_edit_preview', manager.plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['align_roll'], 1)

    def test_align_single_body_to_origin_and_edit_destination_to_named_point(self):
        owner, manager = self.owner, self.owner.action_manager
        block = manager.parametric_graph.features[-1]
        point = Feature.create('Fixed fixture point', 'datum_point',
                               {'method': 'point', 'references': [{'kind': 'coordinates', 'point': [9., 7., 5.]}]})
        manager.install_parametric_graph(FeatureGraph([block, point]), reset_history=True)
        original = manager.current_part
        face_index = next(i for i, f in enumerate(original.faces()) if f.normal_at().Z > .9)
        coordinate = tuple(original.faces()[face_index].vertices()[0].center())
        owner.command_actions['align'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.move_target_indices(), (0,))
        dialog.align_geometry.setCurrentIndex(dialog.align_geometry.findData('vertex'))
        origin = {'kind': 'align_world', 'target': 'Origin'}
        dialog.align_fixed_target.setCurrentIndex(dialog.align_fixed_target.findData(origin))
        dialog.move_anchor_buttons['origin'].click()
        with (patch.object(manager, '_get_face_under_mouse', return_value=(face_index, None)),
              patch.object(manager, '_vertex_on_face', return_value=coordinate)):
            dialog.scene_click()
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['align_destination'], origin)
        self.assertTrue(any(v.center().length < 1.e-8 for v in manager.current_part.vertices()))
        editor = owner.edit_feature_settings(feature)
        named = {'kind': 'align_datum', 'feature_id': point.id}
        editor.fixed.setCurrentIndex(editor.fixed.findData(named))
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.accept()
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertEqual(manager.parametric_graph.features[-1].parameters['align_destination'], named)
        self.assertTrue(any(math.dist(tuple(v.center()), (9., 7., 5.)) < 1.e-8 for v in manager.current_part.vertices()))
        self.assertTrue(manager.undo_solid())
        self.assertTrue(any(v.center().length < 1.e-8 for v in manager.current_part.vertices()))

    def test_align_named_coordinate_frames_maps_full_pose_and_remains_editable(self):
        import numpy as np
        from UI.model.feature_graph import feature_dependencies
        from UI.model.user_coordinate_system import USER_FRAME

        owner, manager = self.owner, self.owner.action_manager
        block = manager.parametric_graph.features[-1]
        point = {'kind': 'coordinates', 'point': [0., 0., 0.]}
        source = Feature.create('Fixture UCS', 'datum_plane', {
            'method': USER_FRAME, 'references': [point], 'angles': [0., 25., 35.], 'offsets': [2., 4., 5.]})
        target = Feature.create('Work table UCS', 'datum_plane', {
            'method': USER_FRAME, 'references': [point], 'angles': [9., -30., 80.], 'offsets': [15., 3., 12.]})
        manager.install_parametric_graph(FeatureGraph([block, source, target]), reset_history=True)
        graph, original = manager.parametric_graph, manager.current_part
        source_frame, target_frame = graph.results[source.id], graph.results[target.id]
        owner.command_actions['align'].trigger()
        dialog = owner.active_operation_dialog
        dialog.align_geometry.setCurrentIndex(dialog.align_geometry.findData('frame'))
        self.assertFalse(dialog.form.isRowVisible(dialog.move_anchor_buttons['origin']))
        initial_ref = {'kind': 'align_datum', 'feature_id': source.id}
        goal_ref = {'kind': 'align_datum', 'feature_id': target.id}
        dialog.align_fixed_source.setCurrentIndex(dialog.align_fixed_source.findData(initial_ref))
        dialog.align_fixed_target.setCurrentIndex(dialog.align_fixed_target.findData(goal_ref))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        matrix = dialog._move_display.actors['moving'].GetUserMatrix()
        np.testing.assert_allclose(matrix.MultiplyPoint((*source_frame.origin, 1.))[:3], tuple(target_frame.origin), atol=1e-8)
        np.testing.assert_allclose(matrix.MultiplyPoint((*source_frame.x_dir, 0.))[:3], tuple(target_frame.x_dir), atol=1e-8)
        np.testing.assert_allclose(matrix.MultiplyPoint((*source_frame.y_dir, 0.))[:3], tuple(target_frame.y_dir), atol=1e-8)
        np.testing.assert_allclose(matrix.MultiplyPoint((*source_frame.z_dir, 0.))[:3], tuple(target_frame.z_dir), atol=1e-8)
        self.assertIs(manager.current_part, original)
        dialog.accept()
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['align_mode'], 'frame')
        self.assertEqual(feature_dependencies(feature), {block.id, source.id, target.id})
        previous_depth = len(manager.graph_undo)
        untouched = owner.edit_feature_settings(feature)
        untouched.accept()
        self.assertEqual(len(manager.graph_undo), previous_depth)
        edit = owner.edit_feature_settings(feature)
        self.assertEqual(edit.fixed_origin.currentData(), initial_ref)
        self.assertEqual(edit.fixed.currentData(), goal_ref)
        world = {'kind': 'align_world', 'target': 'World frame'}
        edit.fixed.setCurrentIndex(edit.fixed.findData(world))
        edit.roll.click()
        self.assertTrue(edit.ok.isEnabled(), edit.message.text())
        edit.accept()
        revised = manager.parametric_graph.features[-1]
        self.assertEqual(revised.id, feature.id)
        self.assertEqual(revised.parameters['align_destination'], world)
        self.assertEqual(revised.parameters['align_roll'], 1)

    def test_align_planar_faces_ribbon_flip_multi_body_and_rebuild(self):
        from dataclasses import replace

        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        third = Feature.create('Third', 'primitive', {
            'type': 'box', 'dimensions': [7, 11, 9], 'position': [40, 4, 0],
        }, graph.latest_solid_id)
        manager.install_parametric_graph(FeatureGraph([*graph.features, third]), reset_history=True)
        graph, original = manager.parametric_graph, manager.current_part
        names = graph.body_names[third.id]
        faces = original.faces()
        tops = sorted((i for i, face in enumerate(faces) if face.normal_at().Z > .9),
                      key=lambda i: faces[i].center().X)
        manager.selected_face_ids.update(tops[:2])
        source, target = (faces[tops[i]] for i in (0, 2))
        source_name = names[body_index_for_face(original, tops[0])]
        owner.command_actions['align'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.windowTitle(), 'Align')
        self.assertEqual(len(dialog.move_target_indices()), 2)
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (20, 0, 120), (20, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 21
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)

        def click_top(i):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*faces[tops[i]].center(), 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            self.assertEqual(manager._get_face_under_mouse()[0], tops[i])
            manager._on_click()

        dialog.move_anchor_buttons['origin'].click()
        click_top(0)
        click_top(1)
        self.assertIn('stationary', dialog.message.text())
        self.assertFalse(ok.isEnabled())
        click_top(2)
        self.assertTrue(ok.isEnabled())
        preview = dialog._move_display.actors['moving']
        source_center = tuple(source.center())
        target_center = tuple(target.center())

        def check_preview(normal_z):
            matrix = preview.GetUserMatrix()
            for actual, expected in zip(matrix.MultiplyPoint((*source_center, 1.))[:3], target_center):
                self.assertAlmostEqual(actual, expected)
            self.assertAlmostEqual(matrix.GetElement(2, 2), normal_z)

        check_preview(-1.)
        dialog.controls['flip'].setChecked(True)
        dialog.finish_move_drag()
        check_preview(1.)
        self.assertIs(manager.current_part, original)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['align_origin']['kind'], 'face')
        self.assertEqual(feature.parameters['align_destination']['kind'], 'face')
        self.assertTrue(feature.parameters['flip'])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertFalse(dialog.move_anchor_actors)
        reference = FeatureGraph.from_data(result.to_data())
        self.assertEqual(reference.body_names[feature.id], names)

        def aligned_faces(current):
            solid = current.results[feature.id]
            return solid.solids()[names.index(source_name)].faces()

        def nearest_face(current, position):
            return min(aligned_faces(current), key=lambda face: math.dist(tuple(face.center()), position))

        aligned = nearest_face(reference, target_center)
        self.assertLess(math.dist(tuple(aligned.center()), target_center), 1e-8)
        self.assertAlmostEqual(aligned.normal_at().dot(target.normal_at()), 1.)
        shifted = reference.replacing(replace(third, parameters={**third.parameters, 'position': [45, 4, 0]}))
        shifted_center = (target_center[0] + 5, *target_center[1:])
        self.assertLess(math.dist(tuple(nearest_face(shifted, shifted_center).center()), shifted_center), 1e-8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.features), 3)
        self.assertTrue(manager.redo_solid())

    def test_align_straight_edges_native_flip_multibody_undo_and_rebuild(self):
        from dataclasses import replace
        from tempfile import TemporaryDirectory
        import numpy as np
        from UI.model.snapshot import load_snapshot, save_snapshot

        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        third = Feature.create('Target', 'primitive', {
            'type': 'box', 'dimensions': [8, 12, 9], 'position': [40, 6, 0],
        }, graph.latest_solid_id)
        manager.install_parametric_graph(FeatureGraph([*graph.features, third]), reset_history=True)
        graph, original = manager.parametric_graph, manager.current_part
        names = graph.body_names[third.id]
        faces = original.faces()
        tops = sorted((i for i, face in enumerate(faces) if face.normal_at().Z > .9),
                      key=lambda i: faces[i].center().X)
        manager.selected_face_ids.update(tops[:2])
        source_name = names[body_index_for_face(original, tops[0])]
        owner.command_actions['align'].trigger()
        dialog = owner.active_operation_dialog
        dialog.align_geometry.setCurrentIndex(dialog.align_geometry.findData('edge'))
        self.assertEqual(len(dialog.move_target_indices()), 2)
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (20, 0, 120), (20, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 20
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)

        def click_edge(i, axis):
            face = faces[tops[i]]
            edge = min((e for e in face.edges() if abs(tuple(e.tangent_at(.5))[axis]) > .99),
                       key=lambda e: (e.center().X, e.center().Y))
            # The native picker first identifies the visible adjacent face.
            # Offset a fraction of a model unit inward to avoid a raster tie.
            point = edge.center() + (face.center() - edge.center()).normalized() * .15
            plotter.renderer.SetWorldPoint(*point, 1.)
            plotter.renderer.WorldToDisplay()
            x, y = plotter.renderer.GetDisplayPoint()[:2]
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            self.assertEqual(manager._get_face_under_mouse()[0], tops[i])
            self.assertTrue(original.edges()[manager._edge_at_cursor(straight_only=True)].is_same(edge))
            manager._on_click()
            return edge

        dialog.move_anchor_buttons['origin'].click()
        source = click_edge(0, 0)
        click_edge(1, 1)
        self.assertIn('stationary', dialog.message.text())
        self.assertFalse(ok.isEnabled())
        target = click_edge(2, 1)
        self.assertTrue(ok.isEnabled())
        self.assertEqual(len(dialog.move_anchor_actors), 2)
        preview = dialog._move_display.actors['moving']
        direction = lambda edge: tuple((edge.position_at(1) - edge.position_at(0)).normalized())

        def check_preview(sign):
            matrix = preview.GetUserMatrix()
            np.testing.assert_allclose(matrix.MultiplyPoint((*source.center(), 1.))[:3],
                                       tuple(target.center()), atol=1e-8)
            np.testing.assert_allclose(matrix.MultiplyPoint((*direction(source), 0.))[:3],
                                       np.asarray(direction(target)) * sign, atol=1e-8)

        check_preview(1.)
        dialog.controls['flip'].setChecked(True)
        dialog.finish_move_drag()
        check_preview(-1.)
        self.assertIs(manager.current_part, original)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(len(feature.parameters['body_targets']), 2)
        for key in ('align_origin', 'align_destination'):
            edge_ref = feature.parameters[key]
            self.assertEqual(edge_ref['kind'], 'edge')
            self.assertTrue(edge_ref['body_frame'])
            self.assertTrue(edge_ref['align_start']['body_frame'])
        self.assertFalse(dialog.move_anchor_actors)

        with TemporaryDirectory() as folder:
            import json
            from zipfile import ZipFile

            path = Path(folder) / 'straight-align.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=result)
            reference = load_snapshot(path, include_feature_graph=True)[-1]
            mislabeled = path.with_name('old-straight-align.fcad')
            with ZipFile(path) as archive, ZipFile(mislabeled, 'w') as changed:
                for name in archive.namelist():
                    value = archive.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(value)
                        self.assertEqual(manifest['version'], 31)
                        manifest['version'] = 1
                        value = json.dumps(manifest)
                    changed.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'straight-edge Align'):
                load_snapshot(mislabeled)
            for slot in ('undo', 'redo'):
                history = {key: [result.to_data()] if key == slot else [] for key in ('undo', 'redo')}
                save_snapshot(path, original, [], [], graph_history=history,
                              feature_graph=graph)
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 31)
                load_snapshot(path, include_feature_graph=True, include_graph_history=True)

        def nearest_edge(current, position):
            body = current.results[feature.id].solids()[names.index(source_name)]
            return min(body.edges(), key=lambda edge: math.dist(tuple(edge.center()), position))

        center = tuple(target.center())
        self.assertLess(math.dist(tuple(nearest_edge(reference, center).center()), center), 1.e-8)
        shifted = reference.replacing(replace(third, parameters={**third.parameters, 'position': [45, 6, 0]}))
        new_center = (center[0] + 5, *center[1:])
        self.assertLess(math.dist(tuple(nearest_edge(shifted, new_center).center()), new_center), 1.e-8)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.features), 3)
        self.assertTrue(manager.redo_solid())

    def test_mirror_plane_face_ribbon_preview_copy_and_rebuild(self):
        from dataclasses import replace
        from UI.model.geometry_references import make_reference

        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        graph = manager.parametric_graph
        source = graph.features[-1]
        names = graph.body_names[source.id]
        faces = original.faces()
        picked = next(i for i, face in enumerate(faces) if math.isclose(face.center().X, 18.5))
        manager.selected_face_id = next(i for i, face in enumerate(faces) if math.isclose(face.center().X, -5.))
        selected = body_index_for_face(original, manager.selected_face_id)
        owner.command_actions['mirror'].trigger()
        dialog = owner.active_operation_dialog
        c = dialog.controls
        self.assertEqual(c['plane'].currentData(), 'XY')
        self.assertEqual(dialog.scope.currentData(), 'selected')
        c['plane'].setCurrentIndex(c['plane'].findData('face'))
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertTrue(dialog.picking_geometry)
        self.assertFalse(ok.isEnabled())
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (-70, 18, 30), (10, 0, 0), (0, 0, 1)
        camera.parallel_projection = True
        camera.parallel_scale = 16
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        # Isolate the target body by viewing from the near side but above the
        # shorter ray across the source. Pick the exact face in the renderer.
        renderer = plotter.renderer
        renderer.SetWorldPoint(*faces[picked].center(), 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        self.assertEqual(manager._get_face_under_mouse()[0], picked)
        manager._on_click()
        self.assertFalse(dialog.picking_geometry)
        self.assertTrue(ok.isEnabled())
        self.assertIs(manager.current_part, original)
        self.assertEqual(sorted(round(body.center().X, 6) for body in dialog.result_shape.solids()), [0., 20., 37.])
        anchor, normal = dialog.mirror_offset_handle_frame()
        self.assertAlmostEqual(anchor[0], 18.5)
        self.assertEqual(normal, (-1., 0., 0.))
        dialog.accept()
        actual = manager.parametric_graph
        feature = actual.features[-1]
        self.assertTrue(feature.parameters['copy'])
        self.assertEqual(feature.parameters['mirror_plane']['reference'],
                         make_reference(source.id, original, 'face', picked, names, body_frame=True))
        self.assertEqual(len(manager.graph_undo), 1)
        reference = FeatureGraph.from_data(actual.to_data())
        self.assertEqual(set(reference.body_names[feature.id]), {*names, f'{names[selected]}/copy:{feature.id}'})
        moved_plane_body = replace(source, parameters={**source.parameters, 'position': [26., 0., 0.]})
        shifted = reference.replacing(moved_plane_body)
        self.assertEqual(sorted(round(body.center().X, 6) for body in shifted.results[feature.id].solids()), [0., 26., 49.])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.current_part.solids()), 3)

    def test_mirror_datum_replaces_bodies_preserves_identity_and_depends_on_plane(self):
        from dataclasses import replace

        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        datum = Feature.create('Mirror support', 'datum_plane', {
            'origin': [7., 0., 0.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.],
        })
        manager.install_parametric_graph(FeatureGraph([*graph.features, datum]), reset_history=True)
        owner.command_actions['mirror'].trigger()
        dialog = owner.active_operation_dialog
        mode = dialog.controls['plane']
        mode.setCurrentIndex(mode.findData('YZ'))
        dialog.controls['copy'].setChecked(False)
        dialog.controls['offset'].setValue(1.)
        dialog.flush_preview()
        self.assertEqual(sorted(round(body.center().X, 6) for body in dialog.result_shape.solids()), [-18., 2.])
        mode.setCurrentIndex(next(i for i in range(mode.count()) if isinstance(mode.itemData(i), dict)))
        dialog.controls['offset'].setValue(2.)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['mirror_plane'], {'kind': 'plane', 'feature_id': datum.id})
        self.assertEqual(result.body_names[feature.id], result.body_names[feature.input_id])
        reference = FeatureGraph.from_data(result.to_data())
        self.assertEqual(sorted(round(body.center().X, 6) for body in reference.results[feature.id].solids()), [-2., 18.])
        self.assertEqual([item.id for item in reference.deletion_order(datum.id)], [datum.id, feature.id])
        changed = reference.replacing(replace(datum, parameters={**datum.parameters, 'origin': [10, 0, 0]}))
        self.assertEqual(sorted(round(body.center().X, 6) for body in changed.results[feature.id].solids()), [4., 24.])
        suppressed = reference.replacing(replace(datum, suppressed=True))
        self.assertIn(feature.id, suppressed.blocked)

    def test_circular_pattern_straight_edge_ribbon_preview_and_rebuild(self):
        from dataclasses import replace
        from UI.model.geometry_references import make_reference

        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        graph = manager.parametric_graph
        source = graph.features[-1]
        names = graph.body_names[source.id]
        faces = original.faces()
        manager.selected_face_id = next(i for i, face in enumerate(faces) if face.center().X < -4.)
        moving = body_index_for_face(original, manager.selected_face_id)
        edge_index = next(i for i, edge in enumerate(original.edges())
                          if math.isclose(edge.center().X, 18.5) and math.isclose(edge.center().Z, 1.5))
        edge = original.edges()[edge_index]
        owner.command_actions['circular_pattern'].trigger()
        dialog = owner.active_operation_dialog
        axis = dialog.axis_choices['c']
        self.assertEqual(axis.currentData(), 'Z')
        self.assertEqual(dialog.selected_indices(), [moving])
        dialog.count_inputs['c'][0].setValue(2)
        dialog.circular_direction.setCurrentIndex(dialog.circular_direction.findData('partial'))
        dialog.inputs['angle'].setValue(180)
        axis.setCurrentIndex(axis.findData('edge'))
        dialog.flush_preview()
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertEqual(dialog.pick_role, 'c')
        self.assertFalse(ok.isEnabled())
        self.assertFalse(dialog.layout_form.isRowVisible(dialog.inputs['center_x']))
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (10, 0, 100), (10, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 15
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        renderer = plotter.renderer

        def project(point):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()[:2]

        hit = project(tuple(edge.center()))
        inward = project((20, 0, 1.5))
        cursor = [round(x + 2. * (y - x) / math.dist(hit, inward)) for x, y in zip(hit, inward)]
        plotter.iren.interactor.SetEventPosition(*cursor)
        self.assertEqual(manager._edge_at_cursor(straight_only=True), edge_index)
        manager._on_click()
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        self.assertIs(manager.current_part, original)
        self.assertEqual(sorted(round(body.center().X, 6) for body in dialog.result_shape.solids()), [0., 20., 37.])
        anchor, direction = dialog.operation_handle_frame('pattern')
        self.assertAlmostEqual(anchor[0], 18.5)
        self.assertAlmostEqual(abs(direction[1]), 1.)
        dialog.accept()
        actual = manager.parametric_graph
        feature = actual.features[-1]
        self.assertEqual(feature.parameters['axis_selection']['reference'],
                         make_reference(source.id, original, 'edge', edge_index, names, body_frame=True))
        self.assertNotIn('center', feature.parameters)
        self.assertEqual(len(manager.graph_undo), 1)
        reference = FeatureGraph.from_data(actual.to_data())
        self.assertEqual(set(reference.body_names[feature.id]), {*names, f'{names[moving]}/pattern:{feature.id}:1'})
        updated = reference.replacing(replace(source, parameters={**source.parameters, 'position': [26., 0., 0.]}))
        self.assertEqual(sorted(round(body.center().X, 6) for body in updated.results[feature.id].solids()), [0., 26., 49.])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.current_part.solids()), 3)

    def test_circular_pattern_datum_tracks_dependency_and_preserves_world_axis(self):
        from dataclasses import replace

        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        refs = [{'kind': 'coordinates', 'point': point} for point in ([8, 0, 0], [8, 0, 7])]
        datum = Feature.create('Pattern support', 'datum_axis', {'method': 'two_points', 'references': refs})
        manager.install_parametric_graph(FeatureGraph([*graph.features, datum]), reset_history=True)
        owner.command_actions['circular_pattern'].trigger()
        dialog = owner.active_operation_dialog
        mode = dialog.axis_choices['c']
        dialog.count_inputs['c'][0].setValue(2)
        dialog.circular_direction.setCurrentIndex(dialog.circular_direction.findData('partial'))
        dialog.inputs['angle'].setValue(180.)
        dialog.inputs['center_x'].setValue(6.)
        dialog.flush_preview()
        self.assertEqual(sorted(round(body.center().X, 6) for body in dialog.result_shape.solids()), [-8., 0., 12., 20.])
        mode.setCurrentIndex(next(i for i in range(mode.count()) if isinstance(mode.itemData(i), dict)))
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['axis_selection'], {'kind': 'datum_axis', 'feature_id': datum.id})
        reference = FeatureGraph.from_data(result.to_data())
        self.assertEqual(sorted(round(body.center().X, 6) for body in reference.results[feature.id].solids()), [-4., 0., 16., 20.])
        self.assertEqual([item.id for item in reference.deletion_order(datum.id)], [datum.id, feature.id])
        shifted = [{'kind': 'coordinates', 'point': [point[0] + 3, *point[1:]]}
                   for point in (item['point'] for item in refs)]
        changed = reference.replacing(replace(datum, parameters={**datum.parameters, 'references': shifted}))
        self.assertEqual(sorted(round(body.center().X, 6) for body in changed.results[feature.id].solids()), [0., 2., 20., 22.])
        self.assertIn(feature.id, reference.replacing(replace(datum, suppressed=True)).blocked)

    def test_rectangular_pattern_real_edge_and_datum_keep_independent_steps(self):
        from dataclasses import replace

        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        axis_refs = [{'kind': 'coordinates', 'point': point} for point in ([6, 0, 0], [9, 0, 4])]
        datum = Feature.create('Second direction', 'datum_axis', {'method': 'two_points', 'references': axis_refs})
        manager.install_parametric_graph(FeatureGraph([*graph.features, datum]), reset_history=True)
        original = manager.current_part
        faces = original.faces()
        manager.selected_face_id = next(i for i, face in enumerate(faces) if face.center().X < -4.)
        edge_idx = next(i for i, edge in enumerate(original.edges())
                        if math.isclose(edge.center().X, 18.5) and math.isclose(edge.center().Z, 1.5))
        edge = original.edges()[edge_idx]
        owner.command_actions['rectangular_pattern'].trigger()
        dialog = owner.active_operation_dialog
        axes = dialog.axis_choices
        self.assertEqual(dialog.selected_indices(), [body_index_for_face(original, manager.selected_face_id)])
        self.assertEqual([axes[key].currentData() for key in 'xy'], ['X', 'Y'])

        def centers(shape):
            return sorted(tuple(round(value, 6) for value in body.center()) for body in shape.solids())

        dialog.inputs['x'].setValue(4)
        dialog.flush_preview()
        self.assertEqual(centers(dialog.result_shape), [(0., 0., 0.), (4., 0., 0.), (20., 0., 0.)])
        axes['x'].setCurrentIndex(axes['x'].findData('edge'))
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        dialog.flush_preview()
        self.assertEqual(dialog.pick_role, 'x')
        self.assertFalse(ok.isEnabled())
        plotter = manager.plotter
        camera = plotter.camera
        camera.position, camera.focal_point, camera.up = (10, 0, 100), (10, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 15
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        renderer = plotter.renderer

        def project(point):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            return renderer.GetDisplayPoint()[:2]

        hit, inward = project(tuple(edge.center())), project((20, 0, 1.5))
        cursor = [round(x + 2. * (y - x) / math.dist(hit, inward)) for x, y in zip(hit, inward)]
        plotter.iren.interactor.SetEventPosition(*cursor)
        self.assertEqual(manager._edge_at_cursor(straight_only=True), edge_idx)
        manager._on_click()
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        _, direction = dialog.operation_handle_frame('X')
        step = round(4. * direction[1], 6)
        self.assertEqual(abs(step), 4.)
        dialog.count_inputs['y'][0].setValue(2)
        dialog.flush_preview()
        self.assertFalse(ok.isEnabled())
        self.assertIn('parallel', dialog.message.text())
        self.assertNotIn('native_body_pattern_preview', manager.plotter.actors)
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        axes['y'].setCurrentIndex(next(i for i in range(axes['y'].count()) if isinstance(axes['y'].itemData(i), dict)))
        dialog.inputs['y'].setValue(5)
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        expected = sorted([(0., 0., 0.), (0., step, 0.), (3., 0., 4.), (3., step, 4.), (20., 0., 0.)])
        self.assertEqual(centers(dialog.result_shape), expected)
        self.assertIs(manager.current_part, original)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['direction_x']['reference']['kind'], 'edge')
        self.assertEqual(feature.parameters['direction_y'], {'kind': 'datum_axis', 'feature_id': datum.id})
        self.assertEqual(len(manager.graph_undo), 1)
        reopened = FeatureGraph.from_data(result.to_data())
        self.assertEqual(centers(reopened.results[feature.id]), expected)
        self.assertEqual(sum(f'/pattern:{feature.id}:' in name for name in reopened.body_names[feature.id]), 3)
        updated = reopened.replacing(replace(datum, parameters={**datum.parameters, 'references': [
            {'kind': 'coordinates', 'point': [6, 0, 0]}, {'kind': 'coordinates', 'point': [6, 0, 7]},
        ]}))
        self.assertEqual(centers(updated.results[feature.id]),
                         sorted([(0., 0., 0.), (0., step, 0.), (0., 0., 5.), (0., step, 5.), (20., 0., 0.)]))
        self.assertIn(feature.id, reopened.replacing(replace(datum, suppressed=True)).blocked)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(centers(manager.current_part), expected)

    def test_rectangular_pattern_extent_and_symmetric_world_spacing_and_history(self):
        owner, manager = self.owner, self.setup_two_bodies()
        manager.selected_face_id = next(i for i, face in enumerate(manager.current_part.faces()) if face.center().X < -4.)
        owner.command_actions['rectangular_pattern'].trigger()
        dialog = owner.active_operation_dialog
        c = dialog.inputs
        dialog.count_inputs['x'][0].setValue(4)
        dialog.count_inputs['y'][0].setValue(2)
        c['x'].setValue(4.)
        c['y'].setValue(7.)
        dialog.modes['x'].setCurrentIndex(dialog.modes['x'].findData('extent'))
        self.assertAlmostEqual(c['x'].value(), 12.)
        dialog.flush_preview()
        self.assertEqual(dialog.pattern_type.currentData(), 'rectangular')
        self.assertTrue(dialog.common_form.isRowVisible(dialog.pattern_type))
        self.assertTrue(dialog.layout_form.isRowVisible(c['x']))
        self.assertEqual(dialog.layout_form.labelForField(c['x']).text(), 'Extent X')
        c['x'].setValue(18.)

        def centers(shape):
            return sorted(tuple(round(value, 6) for value in body.center()) for body in shape.solids())

        def expected(xs):
            return sorted([*((x, y, 0.) for x in xs for y in (0., 7.)), (20., 0., 0.)])

        dialog.flush_preview()
        self.assertEqual(centers(dialog.result_shape), expected([0., 6., 12., 18.]))
        c['symmetric_x'].setChecked(True)
        dialog.flush_preview()
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        self.assertIn('odd count', dialog.message.text())
        self.assertNotIn('native_body_pattern_preview', manager.plotter.actors)
        dialog.count_inputs['x'][0].setValue(5)
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        self.assertEqual(centers(dialog.result_shape), expected([-9., -4.5, 0., 4.5, 9.]))
        handle = dialog.handle.handles[0]
        center, axis, lead = handle.geometry()
        actual = handle.rep.GetWorldPosition()
        self.assertAlmostEqual(sum((p - o) * d for p, o, d in zip(actual, center, axis)), lead + 9.)
        handle._pointer_position = (100., 150.)
        handle.start_drag()
        handle._pointer_position = (110., 150.)
        with patch('UI.main.extrude_handle.projected_axis_delta', return_value=3.):
            handle.drag()
        handle.end_drag()
        self.assertAlmostEqual(c['x'].value(), 24.)
        self.assertEqual(centers(dialog.result_shape), expected([-12., -6., 0., 6., 12.]))
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['extent_x'], 24.)
        self.assertIn('symmetric_x', feature.parameters)
        self.assertNotIn('spacing_x', feature.parameters)
        self.assertEqual(feature.parameters['spacing_y'], 7.)
        self.assertEqual(len(manager.graph_undo), 1)
        reopened = FeatureGraph.from_data(result.to_data())
        self.assertEqual(centers(reopened.results[feature.id]), expected([-12., -6., 0., 6., 12.]))
        names = reopened.body_names[feature.id]
        self.assertTrue(any(name.endswith(f'/pattern:{feature.id}:-2,1') for name in names))
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        editor.inputs['x'].setValue(36.)
        editor.accept()
        self.assertEqual(centers(manager.current_part), expected([-18., -9., 0., 9., 18.]))
        self.assertEqual(manager.parametric_graph.body_names[feature.id], names)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(centers(manager.current_part), expected([-12., -6., 0., 6., 12.]))

    def test_path_pattern_ribbon_explicit_subset_curved_preview_rebuild_and_undo(self):
        from dataclasses import replace

        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.parametric_graph
        plane = Feature.create('Rail plane', 'datum_plane', {})
        path = Feature.create('Named curved rail', 'planar_sketch', {
            'points': {'a': [10, 0], 'b': [0, 10], 'm': [math.sqrt(50), math.sqrt(50)]},
            'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']}],
        }, plane.id)
        graph = FeatureGraph([*original.features, plane, path])
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        source = graph.latest_solid_id
        names = graph.body_names[source]
        index = min(range(2), key=lambda i: part.solids()[i].center().X)
        owner.command_actions['path_pattern'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.windowTitle(), 'Body Pattern')
        self.assertEqual(dialog.pattern_type.currentData(), 'path')
        self.assertEqual(dialog.pattern_type.currentText(), 'Pattern on Path')
        self.assertTrue(dialog.common_form.isRowVisible(dialog.pattern_type))
        self.assertTrue(dialog.layout_form.isRowVisible(dialog.path_picker))
        self.assertEqual(owner.operation_title.text(), 'Body Pattern')
        for layout, (page, _) in dialog.layout_pages.items():
            self.assertEqual(dialog.common_form.isRowVisible(page), layout == 'path')
        self.assertEqual(dialog.path_picker.count(), 3)
        self.assertEqual(dialog.path_picker.itemData(2), 'model')
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        dialog.path_picker.setCurrentIndex(1)
        dialog.flush_preview()
        self.assertFalse(ok.isEnabled())  # Body selection was deliberately empty.
        self.assertIsNotNone(dialog.path_actor)
        dialog.body_picker.item(index).setCheckState(QtCore.Qt.Checked)
        dialog.path_distribution.setCurrentIndex(dialog.path_distribution.findData('spacing'))
        dialog.inputs['distance'].setValue(10.)
        dialog.flush_preview()
        self.assertFalse(ok.isEnabled())
        self.assertIn('past the end', dialog.message.text())
        dialog.inputs['distance'].setValue(7.8)
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        dialog.path_distribution.setCurrentIndex(dialog.path_distribution.findData('full_path'))
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        self.assertIs(manager.current_part, part)

        def centers(shape):
            return sorted(tuple(round(value, 5) for value in body.center()) for body in shape.solids())

        expected = [(-10., 10., 0.), (-2.92893, 7.07107, 0.), (0., 0., 0.), (20., 0., 0.)]
        self.assertEqual(centers(dialog.result_shape), expected)
        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertIsNone(dialog.path_actor)
        self.assertEqual(feature.parameters['body_targets'], [names[index]])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(feature.parameters['path'][0][0], path.id)
        reference = FeatureGraph.from_data(result.to_data())
        self.assertEqual(centers(reference.results[feature.id]), expected)
        ids = reference.body_names[feature.id]
        self.assertEqual(set(ids), {*names, f'{names[index]}/path-pattern:{feature.id}:1',
                                    f'{names[index]}/path-pattern:{feature.id}:2'})
        amended = replace(path, parameters={**path.parameters, 'points': {
            'a': [16, 0], 'b': [0, 16], 'm': [math.sqrt(128), math.sqrt(128)]}})
        updated = reference.replacing(amended)
        self.assertEqual(updated.body_names[feature.id], ids)
        self.assertEqual(centers(updated.results[feature.id])[0], (-16., 16., 0.))
        self.assertIn(feature.id, reference.replacing(replace(path, suppressed=True)).blocked)
        self.assertEqual([item.id for item in reference.deletion_order(path.id)], [path.id, feature.id])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(centers(manager.current_part), expected)

    def test_tangent_plane_from_real_cylinder_selection_edit_and_undo(self):
        from dataclasses import replace
        from build123d import GeomType
        from UI.main.panel_inputs import PanelInputs
        from UI.model.native_tangent_plane import TANGENT_CAD_FACE
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        owner, manager = self.owner, self.owner.action_manager
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [4, 10]})
        manager.install_parametric_graph(FeatureGraph([cylinder]), reset_history=True)
        part = manager.current_part
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (30, 0, 0), (0, 0, 0), (0, 0, 1)
        camera.parallel_projection = True
        camera.parallel_scale = 10
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        renderer.SetWorldPoint(4., 0., 0., 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        scene.iren.interactor.SetEventPosition(round(x), round(y))
        face_index, _ = manager._get_face_under_mouse()
        self.assertGreaterEqual(face_index, 0)
        self.assertEqual(part.faces()[face_index].geom_type, GeomType.CYLINDER)
        manager.scene_priority = 'face'
        manager._on_click()
        self.assertEqual(manager.selected_face_id, face_index)
        owner.panel_inputs = PanelInputs(owner)

        def run(command, angle, accept):
            errors, widgets = [], []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                widgets.append(dialog)
                try:
                    self.assertTrue(dialog.angle.apply_input(str(angle)))
                    dialog.update_preview()
                    self.assertIsNotNone(dialog.plane, dialog.message.text())
                    if accept:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except BaseException as exc:
                    errors.append(exc)
                    dialog.reject()

            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(drive)
            timer.start(0)
            command()
            timer.stop()
            for dialog in widgets:
                dispose_viewport_test_widget(dialog)
            self.assertEqual(len(widgets), 1)
            if errors:
                raise errors[0]

        run(owner.command_actions['plane_tangent'].trigger, 90., False)
        self.assertEqual(len(manager.parametric_graph.features), 1)
        run(owner.command_actions['plane_tangent'].trigger, 90., True)
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.name, 'Tangent Plane')
        self.assertEqual(feature.parameters['method'], TANGENT_CAD_FACE)
        self.assertTrue(feature.parameters['references'][0]['reference']['body_frame'])
        self.assertIn(feature.id, manager.visible_datum_planes)
        self.assertAlmostEqual(manager.current_part.volume, part.volume)
        self.assertEqual(len(manager.graph_undo), 1)
        reference = FeatureGraph.from_data(graph.to_data())
        target = reference.results[feature.id]
        self.assertAlmostEqual(math.hypot(target.origin.X, target.origin.Y), 4.)
        self.assertAlmostEqual(target.x_dir.Z, 1.)
        updated = reference.replacing(replace(cylinder, parameters={'type': 'cylinder', 'dimensions': [7, 10]}))
        changed = updated.results[feature.id]
        self.assertAlmostEqual(math.hypot(changed.origin.X, changed.origin.Y), 7.)
        self.assertEqual([item.id for item in reference.deletion_order(cylinder.id)], [cylinder.id, feature.id])
        run(lambda: owner.edit_feature_settings(feature), 0., True)
        new_normal = manager.parametric_graph.results[feature.id].z_dir
        self.assertAlmostEqual(target.z_dir.dot(new_normal), 0., places=8)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.features), 1)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, manager.parametric_graph.results)

    def test_plane_through_two_real_model_edges_construct_rebuild_and_undo(self):
        from dataclasses import replace
        from build123d import GeomType
        from UI.model.geometry_references import resolve_reference

        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        part = manager.current_part
        edges = list(part.edges())
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (10, 0, 70), (10, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 15
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        indices = []
        manager.scene_priority = 'edge'
        interactor = scene.iren.interactor
        for x_target, y_target, z_target in ((0., 4., 3.), (20., 1.5, 1.5)):
            index = next(i for i, edge in enumerate(edges) if edge.geom_type == GeomType.LINE and
                         math.dist(tuple(edge.center()), (x_target, y_target, z_target)) < 1e-7)
            renderer.SetWorldPoint(x_target, y_target - .08, z_target, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))
            interactor.SetControlKey(bool(indices))
            self.assertEqual(manager._edge_at_cursor(straight_only=True), index)
            manager._on_click()
            indices.append(index)
            if len(indices) == 1:
                owner.command_actions['plane_two_edges'].trigger()
                self.assertEqual(len(manager.parametric_graph.features), 2)
                self.assertIn('Ctrl-click', owner.report_status.call_args.args[0])
        interactor.SetControlKey(0)
        self.assertEqual(manager.selected_edge_indices, set(indices))
        owner.command_actions['plane_two_edges'].trigger()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.name, 'Plane Through Two Edges')
        refs = feature.parameters['references']
        self.assertTrue(all(ref['body_frame'] for ref in refs))
        self.assertEqual(len({ref['body_id'] for ref in refs}), 2)
        self.assertIn(feature.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)

        def check(candidate):
            source = result.features[-2].id
            shape, plane = candidate.results[source], candidate.results[feature.id]
            for ref in refs:
                i = resolve_reference(ref, shape, source, body_names=candidate.body_names[source])
                for end in (0, 1):
                    point = shape.edges()[i].position_at(end)
                    self.assertLess(abs((point - plane.origin).dot(plane.z_dir)), 1e-8)
            return plane

        reopened = FeatureGraph.from_data(result.to_data())
        initial = check(reopened)
        second = graph.features[-1]
        updated = reopened.replacing(replace(second, parameters={**second.parameters, 'position': [20, 0, 5]}))
        moved = check(updated)
        self.assertLess(abs(initial.z_dir.dot(moved.z_dir)), .9)
        self.assertEqual(len(updated.results[second.id].solids()), 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.features), 2)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, manager.parametric_graph.results)

    def test_axis_through_two_real_datum_plane_picks_drives_circular_pattern(self):
        from dataclasses import replace

        owner, manager = self.owner, self.owner.action_manager
        box = manager.parametric_graph.features[0]
        level = Feature.create('Level', 'datum_plane', {'origin': [0., 0., 3.]})
        side = Feature.create('Side', 'datum_plane', {
            'origin': [7., 0., 3.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.],
        })
        manager.install_parametric_graph(FeatureGraph([box, level, side]), reset_history=True)
        manager.set_datum_plane_visible(level.id, True)
        manager.set_datum_plane_visible(side.id, True)
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (36, -40, 42), (7, 0, 3), (0, 0, 1)
        camera.parallel_projection = True
        camera.parallel_scale = 18
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        interactor = scene.iren.interactor
        for i, (datum, point) in enumerate(((level, (-8., 6., 3.)), (side, (7., -6., 9.)))):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))
            interactor.SetControlKey(bool(i))
            actor = scene.actors[manager.datum_actor_name(datum.id)]
            target = manager._pick_scene_target()
            self.assertIsNotNone(target)
            self.assertEqual(target, ('actor', actor))
            manager._on_click()
            self.assertTrue(manager.scene_target_selected(('actor', actor)))
        interactor.SetControlKey(0)
        owner.command_actions['axis_two_planes'].trigger()
        result = manager.parametric_graph
        axis = result.features[-1]
        self.assertEqual(axis.name, 'Axis Through Two Planes')
        self.assertEqual(axis.parameters['method'], 'axis_two_planes')
        self.assertEqual({ref['feature_id'] for ref in axis.parameters['references']}, {level.id, side.id})
        self.assertEqual(tuple(result.results[axis.id].position), (7., 0., 3.))
        self.assertAlmostEqual(abs(result.results[axis.id].direction.Y), 1.)
        self.assertIn(axis.id, manager.visible_datum_planes)

        owner.command_actions['circular_pattern'].trigger()
        dialog = owner.active_operation_dialog
        mode = dialog.axis_choices['c']
        mode.setCurrentIndex(next(i for i in range(mode.count()) if isinstance(mode.itemData(i), dict)
                                  and mode.itemData(i)['feature_id'] == axis.id))
        dialog.count_inputs['c'][0].setValue(2)
        dialog.circular_direction.setCurrentIndex(dialog.circular_direction.findData('partial'))
        dialog.inputs['angle'].setValue(180.)
        dialog.accept()
        result = manager.parametric_graph
        pattern = result.features[-1]
        self.assertEqual(pattern.parameters['axis_selection'], {'kind': 'datum_axis', 'feature_id': axis.id})

        def centers(candidate):
            return sorted(tuple(round(value, 6) for value in body.center())
                          for body in candidate.results[pattern.id].solids())

        reopened = FeatureGraph.from_data(result.to_data())
        self.assertEqual(centers(reopened), [(0., 0., 0.), (14., 0., 6.)])
        shifted = reopened.replacing(replace(side, parameters={**side.parameters, 'origin': [9., 0., 3.]}))
        self.assertEqual(centers(shifted), [(0., 0., 0.), (18., 0., 6.)])
        self.assertEqual([item.id for item in reopened.deletion_order(side.id)], [side.id, axis.id, pattern.id])
        suppressed = reopened.replacing(replace(side, suppressed=True))
        self.assertIn(axis.id, suppressed.blocked)
        self.assertIn(pattern.id, suppressed.blocked)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(axis.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIn(axis.id, manager.parametric_graph.results)

    def test_axis_through_two_planar_faces_uses_body_local_references(self):
        from dataclasses import replace

        owner, manager = self.owner, self.owner.action_manager
        graph = manager.parametric_graph
        stock = graph.features[0]
        shape = manager.current_part
        faces = shape.faces()
        top = next(index for index, face in enumerate(faces) if face.normal_at().Z > .9)
        right = next(index for index, face in enumerate(faces) if face.normal_at().X > .9)
        manager.select_scene_target(('face', top))
        manager.select_scene_target(('face', right), extend=True)
        owner.command_actions['axis_two_planes'].trigger()
        result = manager.parametric_graph
        axis = result.features[-1]
        self.assertEqual(axis.kind, 'datum_axis')
        refs = [item['reference'] for item in axis.parameters['references']]
        self.assertTrue(all(ref['body_frame'] for ref in refs))
        self.assertEqual(len({ref['body_id'] for ref in refs}), 1)
        origin = result.results[axis.id].position
        self.assertAlmostEqual(origin.X, 5.)
        self.assertAlmostEqual(origin.Z, 3.)
        updated = result.replacing(replace(stock, parameters={**stock.parameters, 'position': [6., 0., 2.]}))
        origin = updated.results[axis.id].position
        self.assertAlmostEqual(origin.X, 11.)
        self.assertAlmostEqual(origin.Z, 5.)

    def test_plane_along_real_edge_relative_endpoints_distance_edit_and_rebuild(self):
        from dataclasses import replace
        from UI.model.plane_along_path import resolve_path_frame

        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[0]
        part = manager.current_part
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 40), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 12
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        renderer.SetWorldPoint(0., 3.9, 3., 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        scene.iren.interactor.SetEventPosition(round(x), round(y))
        index = manager._edge_at_cursor(straight_only=True)
        self.assertIsNotNone(index)
        self.assertAlmostEqual(part.edges()[index].center().Y, 4.)
        manager.scene_priority = 'edge'
        manager._on_click()
        self.assertEqual(manager.selected_edge_indices, {index})
        owner.command_actions['plane_along_path'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.windowTitle(), 'Plane Along Path')
        refs = dialog.feature.parameters['references']
        self.assertTrue(all(ref['body_frame'] for ref in refs))
        edge, start, _ = resolve_path_frame(refs, dialog.graph.results, dialog.graph.body_names)
        dialog.relative.setValue(0.)
        first = dialog.result_shape
        self.assertLess((first.origin - start).length, 1e-8)
        dialog.relative.setValue(1.)
        last = dialog.result_shape
        self.assertAlmostEqual((last.origin - start).length, edge.length)
        self.assertAlmostEqual(last.z_dir.dot((last.origin - start).normalized()), 1.)
        self.assertIs(manager.current_part, part)
        dialog.mode.setCurrentIndex(dialog.mode.findData('distance'))
        self.assertAlmostEqual(dialog.distance.value(), 10.)
        dialog.distance.setValue(11.)
        self.assertIsNone(dialog.candidate)
        self.assertIsNone(dialog.preview)
        dialog.distance.setValue(3.25)
        self.assertIsNotNone(dialog.preview)
        self.assertAlmostEqual((dialog.result_shape.origin - start).length, 3.25)
        dialog.accept()
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.parameters['distance'], 3.25)
        self.assertNotIn('relative', feature.parameters)
        self.assertIn(feature.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)
        reopened = FeatureGraph.from_data(graph.to_data())
        updated = reopened.replacing(replace(stock, parameters={**stock.parameters, 'dimensions': [20., 8., 6.]}))
        edge, start, _ = resolve_path_frame(refs, updated.results, updated.body_names)
        self.assertAlmostEqual(edge.length, 20.)
        self.assertAlmostEqual((updated.results[feature.id].origin - start).length, 3.25)
        owner.edit_feature_settings(feature)
        editor = owner.active_operation_dialog
        self.assertEqual(editor.windowTitle(), 'Edit Plane Along Path')
        editor.mode.setCurrentIndex(editor.mode.findData('relative'))
        editor.relative.setValue(.75)
        editor.accept()
        self.assertEqual(manager.parametric_graph.features[-1].parameters['relative'], .75)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, manager.parametric_graph.results)

    def test_point_at_real_edge_and_datum_plane_construct_visibility_and_undo(self):
        from dataclasses import replace

        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[0]
        support = Feature.create('Support', 'datum_plane', {
            'origin': [1., 0., 0.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.],
        })
        manager.install_parametric_graph(FeatureGraph([stock, support]), reset_history=True)
        part = manager.current_part
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (24, -32, 55), (0, 0, 0), (0, 0, 1)
        camera.parallel_projection = True
        camera.parallel_scale = 13
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        interactor = scene.iren.interactor

        def move_cursor(point):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))

        # Near screen edge on the near side, so the exact B-rep edge
        # outranks the surrounding face but the ray stays within the box.
        move_cursor((0., -3.9, 3.))
        index = manager._edge_at_cursor(straight_only=True)
        self.assertIsNotNone(index)
        self.assertAlmostEqual(part.edges()[index].center().Y, -4.)
        manager.scene_priority = 'edge'
        manager._on_click()
        self.assertEqual(manager.selected_edge_indices, {index})
        owner.command_actions['point_edge_plane'].trigger()
        self.assertEqual(len(manager.parametric_graph.features), 2)
        self.assertIn('Ctrl-click', owner.report_status.call_args.args[0])
        manager.set_datum_plane_visible(support.id, True)
        scene.render()
        move_cursor((1., -8., 7.))
        interactor.SetControlKey(1)
        actor = scene.actors[manager.datum_actor_name(support.id)]
        self.assertEqual(manager._pick_scene_target(), ('actor', actor))
        manager._on_click()
        interactor.SetControlKey(0)
        owner.command_actions['point_edge_plane'].trigger()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.name, 'Point At Edge and Plane')
        self.assertEqual(feature.kind, 'datum_point')
        refs = feature.parameters['references']
        self.assertTrue(refs[0]['body_frame'])
        self.assertEqual(refs[1]['feature_id'], support.id)
        self.assertEqual(tuple(result.results[feature.id]), (1., -4., 3.))
        self.assertIn(feature.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)
        reopened = FeatureGraph.from_data(result.to_data())
        amended = replace(support, parameters={**support.parameters, 'origin': [3., 0., 0.]})
        updated = reopened.replacing(amended)
        self.assertEqual(tuple(updated.results[feature.id]), (3., -4., 3.))
        beyond = replace(support, parameters={**support.parameters, 'origin': [9., 0., 0.]})
        with self.assertRaisesRegex(ValueError, 'outside the selected edge'):
            reopened.replacing(beyond)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(tuple(manager.parametric_graph.results[feature.id]), (1., -4., 3.))

    def test_point_at_center_from_real_circular_edge_and_sphere_face(self):
        from dataclasses import replace
        from build123d import GeomType

        owner, manager = self.owner, self.owner.action_manager
        cylinder = Feature.create('Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [4, 6]})
        sphere = Feature.create('Sphere', 'primitive', {
            'type': 'sphere', 'dimensions': [3], 'position': [20, 0, 0],
        }, cylinder.id)
        manager.install_parametric_graph(FeatureGraph([cylinder, sphere]), reset_history=True)
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (10, 0, 80), (10, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 13
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        interactor = scene.iren.interactor

        def move_cursor(point):
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))

        diagonal = 3.88 / math.sqrt(2)
        move_cursor((diagonal, diagonal, 3.))
        index = manager._edge_at_cursor()
        self.assertIsNotNone(index)
        edge = manager.current_part.edges()[index]
        self.assertEqual(edge.geom_type, GeomType.CIRCLE)
        self.assertAlmostEqual(edge.position_at(0).Z, 3.)
        manager.scene_priority = 'edge'
        manager._on_click()
        self.assertEqual(manager.selected_edge_indices, {index})
        owner.command_actions['point_center'].trigger()
        ring_point = manager.parametric_graph.features[-1]
        self.assertEqual(ring_point.name, 'Point At Center')
        self.assertEqual(ring_point.parameters['references'][0]['kind'], 'edge')
        self.assertTrue(ring_point.parameters['references'][0]['body_frame'])
        self.assertEqual(tuple(manager.parametric_graph.results[ring_point.id]), (0., 0., 3.))

        move_cursor((20., 0., 3.))
        face_index, _ = manager._get_face_under_mouse()
        self.assertGreaterEqual(face_index, 0)
        self.assertEqual(manager.current_part.faces()[face_index].geom_type, GeomType.SPHERE)
        manager.scene_priority = 'face'
        manager._on_click()
        self.assertEqual(manager.selected_face_id, face_index)
        owner.command_actions['point_center'].trigger()
        graph = manager.parametric_graph
        sphere_point = graph.features[-1]
        self.assertEqual(sphere_point.parameters['references'][0]['kind'], 'face')
        self.assertTrue(sphere_point.parameters['references'][0]['body_frame'])
        self.assertIn(sphere_point.id, manager.visible_datum_planes)
        self.assertEqual(tuple(graph.results[sphere_point.id]), (20., 0., 0.))
        self.assertEqual(len(manager.graph_undo), 2)
        reopened = FeatureGraph.from_data(graph.to_data())
        updated = reopened.replacing(replace(sphere, parameters={**sphere.parameters, 'position': [25, 3, 4]}))
        self.assertEqual(tuple(updated.results[sphere_point.id]), (25., 3., 4.))
        self.assertEqual(tuple(updated.results[ring_point.id]), (0., 0., 3.))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(sphere_point.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(tuple(manager.parametric_graph.results[sphere_point.id]), (20., 0., 0.))

    def test_axis_perpendicular_real_off_plane_vertex_and_datum_plane_rebuild(self):
        from dataclasses import replace

        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[0]
        support = Feature.create('Under the part', 'datum_plane', {'origin': [0., 0., -5.]})
        manager.install_parametric_graph(FeatureGraph([stock, support]), reset_history=True)
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (25, -30, 55), (0, 0, 0), (0, 0, 1)
        camera.parallel_projection = True
        camera.parallel_scale = 15
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        interactor = scene.iren.interactor

        def cursor(position):
            renderer.SetWorldPoint(*position, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))

        manager.scene_priority = 'vertex'
        cursor((4.92, -3.92, 3.))
        self.assertEqual(manager._pick_scene_target(), ('vertex', (5., -4., 3.)))
        manager._on_click()
        owner.command_actions['axis_normal_through_point'].trigger()
        self.assertEqual(len(manager.parametric_graph.features), 2)
        self.assertIn('Ctrl-click', owner.report_status.call_args.args[0])
        manager.set_datum_plane_visible(support.id, True)
        scene.render()
        cursor((-8., -8., -5.))
        interactor.SetControlKey(1)
        actor = scene.actors[manager.datum_actor_name(support.id)]
        self.assertEqual(manager._pick_scene_target(), ('actor', actor))
        manager._on_click()
        interactor.SetControlKey(0)
        owner.command_actions['axis_normal_through_point'].trigger()
        graph = manager.parametric_graph
        axis = graph.features[-1]
        self.assertEqual(axis.name, 'Axis Perpendicular To Face')
        self.assertEqual(axis.parameters['references'][0]['feature_id'], support.id)
        self.assertTrue(axis.parameters['references'][1]['body_frame'])
        self.assertEqual(tuple(graph.results[axis.id].position), (5., -4., 3.))
        self.assertEqual(tuple(graph.results[axis.id].direction), (0., 0., 1.))
        self.assertIn('even off the face', owner.report_status.call_args.args[0])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertIn(axis.id, manager.visible_datum_planes)
        reopened = FeatureGraph.from_data(graph.to_data())
        shifted = reopened.replacing(replace(stock, parameters={**stock.parameters, 'position': [7., 1., 2.]}))
        self.assertEqual(tuple(shifted.results[axis.id].position), (12., -3., 5.))
        tilted = shifted.replacing(replace(support, parameters={**support.parameters,
                                                               'normal': [0., 1., 0.], 'x_dir': [1., 0., 0.]}))
        self.assertEqual(tuple(tilted.results[axis.id].position), (12., -3., 5.))
        self.assertEqual(tuple(tilted.results[axis.id].direction), (0., 1., 0.))
        self.assertEqual([item.id for item in reopened.deletion_order(stock.id)], [stock.id, axis.id])
        self.assertIn(axis.id, reopened.replacing(replace(support, suppressed=True)).blocked)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(axis.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIn(axis.id, manager.parametric_graph.results)

    def test_axis_perpendicular_planar_face_and_named_construction_point(self):
        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[0]
        point = Feature.create('Target point', 'datum_point', {
            'method': 'point', 'references': [{'kind': 'coordinates', 'point': [8, -7, 2]}],
        })
        manager.install_parametric_graph(FeatureGraph([stock, point]), reset_history=True)
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 45), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 13
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        interactor = scene.iren.interactor

        def cursor(position):
            renderer.SetWorldPoint(*position, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))

        manager.scene_priority = 'face'
        cursor((0., 0., 3.))
        index, _ = manager._get_face_under_mouse()
        self.assertGreaterEqual(index, 0)
        manager._on_click()
        manager.set_datum_plane_visible(point.id, True)
        scene.render()
        cursor((8., -7., 2.))
        interactor.SetControlKey(1)
        actor = scene.actors[manager.datum_actor_name(point.id)]
        self.assertEqual(manager._pick_scene_target(), ('actor', actor))
        manager._on_click()
        interactor.SetControlKey(0)
        owner.command_actions['axis_normal_through_point'].trigger()
        graph = manager.parametric_graph
        axis = graph.features[-1]
        self.assertTrue(axis.parameters['references'][0]['reference']['body_frame'])
        self.assertEqual(axis.parameters['references'][1], {'kind': 'datum_point', 'feature_id': point.id})
        self.assertEqual(tuple(graph.results[axis.id].position), (8., -7., 2.))
        self.assertAlmostEqual(abs(graph.results[axis.id].direction.Z), 1.)

    def test_move_set_pivot_keeps_pose_and_actor_then_persists_numeric_pivot(self):
        import numpy as np

        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        xs = [body.center().X for body in original.solids()]
        moving = xs.index(max(xs))
        fixed = xs.index(min(xs))
        faces = {body: next(i for i, _ in enumerate(original.faces()) if body_index_for_face(original, i) == body)
                 for body in (moving, fixed)}
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        manager._get_face_under_mouse = Mock(return_value=(faces[moving], None))
        manager._on_click()
        dialog.controls['dX'].setValue(3.)
        dialog.controls['dY'].setValue(-2.5)
        dialog.controls['rZ'].setValue(40.)
        dialog.finish_move_drag()
        moving_actor = dialog._move_display.actors['moving']
        source_actor = manager.plotter.actors['main_part']
        opacity = source_actor.GetProperty().GetOpacity()

        def pose():
            matrix = moving_actor.GetUserMatrix()
            return np.asarray([[matrix.GetElement(row, col) for col in range(4)] for row in range(4)])

        original_pose = pose()
        dialog.pivot_button.click()
        self.assertEqual(dialog.move_anchor_pick, 'pivot')
        self.assertTrue(source_actor.GetVisibility())
        self.assertLess(source_actor.GetProperty().GetOpacity(), opacity)
        self.assertIs(dialog._move_display.actors['moving'], moving_actor)
        manager._get_face_under_mouse.return_value = (faces[fixed], None)
        manager._vertex_on_face = Mock(return_value=np.asarray(tuple(original.faces()[faces[fixed]].vertices()[0].center())))
        manager._on_click()
        self.assertEqual(dialog.move_anchor_pick, 'pivot')
        np.testing.assert_array_equal(pose(), original_pose)
        manager._get_face_under_mouse.return_value = (faces[moving], None)
        vertex = np.asarray(tuple(original.faces()[faces[moving]].vertices()[0].center()))
        manager._vertex_on_face.return_value = vertex
        manager._on_click()
        self.assertIsNone(dialog.move_anchor_pick)
        self.assertTrue(dialog.move_pivot_set)
        self.assertIs(dialog._move_display.actors['moving'], moving_actor)
        self.assertFalse(source_actor.GetVisibility())
        self.assertAlmostEqual(source_actor.GetProperty().GetOpacity(), opacity)
        np.testing.assert_allclose(pose(), original_pose, atol=.0006)
        np.testing.assert_allclose([dialog.controls['p' + axis].value() for axis in 'XYZ'], vertex, atol=.0006)
        self.assertIs(manager.current_part, original)

        dialog.pivot_button.click()
        self.assertTrue(dialog.cancel_geometry_pick())
        self.assertFalse(source_actor.GetVisibility())
        self.assertAlmostEqual(source_actor.GetProperty().GetOpacity(), opacity)
        np.testing.assert_allclose(pose(), original_pose, atol=.0006)
        dialog.accept()
        self.assertIsNone(owner.active_operation_dialog)
        move = manager.parametric_graph.features[-1]
        self.assertEqual(move.kind, 'move')
        np.testing.assert_allclose(move.parameters['pivot'], vertex, atol=.0006)
        self.assertTrue(manager.undo_solid())

    def test_numeric_pivot_keeps_two_rotated_bodies_exactly_in_place(self):
        import numpy as np

        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        third = Feature.create('Third', 'primitive', {
            'type': 'box', 'dimensions': [2, 4, 6], 'position': [40, 0, 0],
        }, graph.features[-1].id)
        manager.install_parametric_graph(FeatureGraph([*graph.features, third]), reset_history=True)
        original = manager.current_part
        manager.selected_face_ids.update(i for i, face in enumerate(original.faces()) if abs(face.center().X) < 30)
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        indices = dialog.move_target_indices()
        self.assertEqual(len(indices), 2)

        def type_value(key, value):
            field = dialog.controls[key]
            field.setFocus()
            editor = field.lineEdit()
            editor.selectAll()
            QtTest.QTest.keyClicks(editor, value)
            QtTest.QTest.keyClick(editor, QtCore.Qt.Key_Tab)

        # Arbitrary free pivot alone cannot commit a move.
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        type_value('pX', '2.123')
        dialog.finish_move_drag()
        self.assertEqual(dialog.controls['pX'].value(), 2.123)
        self.assertFalse(ok.isEnabled())

        for key, value in (('dX', 3.5), ('dY', -2.3), ('rX', 12.7), ('rZ', 43.1)):
            dialog.controls[key].setValue(value)
        dialog.finish_move_drag()
        actor = dialog._move_display.actors['moving']

        def matrix():
            user = actor.GetUserMatrix()
            return np.asarray([[user.GetElement(r, c) for c in range(4)] for r in range(4)])

        def centers(shape):
            return np.asarray(sorted(tuple(body.center()) for body in shape.solids()))

        expected, expected_centers = matrix(), centers(dialog.build_shape())
        for key, value in (('pX', '18.245'), ('pY', '-13.021'), ('pZ', '33.021'),
                           ('pX', '2.123'), ('pY', '11.099'), ('pZ', '-5.341')):
            type_value(key, value)
            dialog.finish_move_drag()
            self.assertEqual(dialog.controls[key].value(), float(value))
            self.assertEqual(dialog.move_target_indices(), indices)
            np.testing.assert_allclose(matrix(), expected, atol=2e-13, rtol=0.)
        self.assertIs(dialog._move_display.actors['moving'], actor)
        np.testing.assert_allclose(centers(dialog.build_shape()), expected_centers, atol=1e-10, rtol=0.)
        self.assertIs(manager.current_part, original)
        self.assertTrue(ok.isEnabled())

        dialog.accept()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['pivot'], [2.123, 11.099, -5.341])
        self.assertEqual(len(feature.parameters['body_targets']), 2)
        reopened = FeatureGraph.from_data(result.to_data())
        np.testing.assert_allclose(centers(reopened.results[feature.id]), expected_centers, atol=1e-10, rtol=0.)
        np.testing.assert_allclose(expected_centers[-1], (40., 0., 0.), atol=1e-10, rtol=0.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.parametric_graph.features), 3)
        self.assertTrue(manager.redo_solid())
        np.testing.assert_allclose(centers(manager.current_part), expected_centers, atol=1e-10, rtol=0.)

    def test_point_through_three_real_planar_faces_reopen_resize_and_undo(self):
        from dataclasses import replace

        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[0]
        part = manager.current_part
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (31, -37, 43), (0, 0, 0), (0, 0, 1)
        camera.parallel_projection = True
        camera.parallel_scale = 12
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        manager.scene_priority = 'face'
        renderer = scene.renderer
        interactor = scene.iren.interactor
        indices = []
        for position in ((5., 0., 0.), (0., -4., 0.), (0., 0., 3.)):
            expected = next(i for i, face in enumerate(part.faces())
                            if math.dist(tuple(face.center()), position) < 1e-7)
            renderer.SetWorldPoint(*position, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))
            self.assertEqual(manager._get_face_under_mouse()[0], expected)
            interactor.SetControlKey(bool(indices))
            manager._on_click()
            indices.append(expected)
            self.assertEqual(manager.selected_face_ids, set(indices))
            if len(indices) == 2:
                owner.command_actions['point_three_planes'].trigger()
                self.assertEqual(len(manager.parametric_graph.features), 1)
                self.assertIn('Ctrl-click three', owner.report_status.call_args.args[0])
        interactor.SetControlKey(0)
        owner.command_actions['point_three_planes'].trigger()
        graph = manager.parametric_graph
        point = graph.features[-1]
        self.assertEqual(point.name, 'Point Through Three Planes')
        self.assertTrue(all(ref['reference']['body_frame'] for ref in point.parameters['references']))
        self.assertEqual(tuple(graph.results[point.id]), (5., -4., 3.))
        self.assertIn(point.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)
        saved = FeatureGraph.from_data(graph.to_data())
        self.assertEqual(tuple(saved.results[point.id]), (5., -4., 3.))
        updated = saved.replacing(replace(stock, parameters={**stock.parameters, 'dimensions': [12, 10, 8]}))
        self.assertEqual(tuple(updated.results[point.id]), (6., -5., 4.))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(point.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(tuple(manager.parametric_graph.results[point.id]), (5., -4., 3.))

    def test_point_through_two_real_finite_edges_construct_rebuild_and_undo(self):
        from dataclasses import replace

        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[0]
        part = manager.current_part
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 65), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 12
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        interactor = scene.iren.interactor
        manager.scene_priority = 'edge'
        indices = []
        for edge_center, inside in (((0., 4., 3.), (0., 3.9, 3.)), ((5., 0., 3.), (4.9, 0., 3.))):
            index = next(i for i, edge in enumerate(part.edges())
                         if math.dist(tuple(edge.center()), edge_center) < 1e-7)
            renderer.SetWorldPoint(*inside, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))
            interactor.SetControlKey(bool(indices))
            self.assertEqual(manager._edge_at_cursor(straight_only=True), index)
            manager._on_click()
            indices.append(index)
            self.assertEqual(manager.selected_edge_indices, set(indices))
            if len(indices) == 1:
                owner.command_actions['point_two_edges'].trigger()
                self.assertEqual(len(manager.parametric_graph.features), 1)
                self.assertIn('Ctrl-click two', owner.report_status.call_args.args[0])
        interactor.SetControlKey(0)
        owner.command_actions['point_two_edges'].trigger()
        graph = manager.parametric_graph
        point = graph.features[-1]
        self.assertEqual(point.name, 'Point Through Two Edges')
        self.assertEqual(point.kind, 'datum_point')
        self.assertTrue(all(ref['body_frame'] for ref in point.parameters['references']))
        self.assertEqual(tuple(graph.results[point.id]), (5., 4., 3.))
        self.assertIn(point.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)
        reopened = FeatureGraph.from_data(graph.to_data())
        updated = reopened.replacing(replace(stock, parameters={**stock.parameters, 'dimensions': [12, 10, 8]}))
        self.assertEqual(tuple(updated.results[point.id]), (6., 5., 4.))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(point.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(tuple(manager.parametric_graph.results[point.id]), (5., 4., 3.))

    def test_perpendicular_plane_from_real_edge_and_face_pick_rebuild_and_undo(self):
        from dataclasses import replace
        from UI.model.geometry_references import resolve_reference

        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[0]
        part = manager.current_part
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 65), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 12
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        interactor = scene.iren.interactor

        def cursor(position):
            renderer.SetWorldPoint(*position, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))

        manager.scene_priority = 'edge'
        cursor((0., 3.9, 3.))
        index = manager._edge_at_cursor(straight_only=True)
        self.assertIsNotNone(index)
        self.assertAlmostEqual(part.edges()[index].center().Y, 4.)
        manager._on_click()
        self.assertEqual(manager.selected_edge_indices, {index})
        owner.command_actions['plane_perpendicular'].trigger()
        self.assertEqual(len(manager.parametric_graph.features), 1)
        self.assertIn('Ctrl-click', owner.report_status.call_args.args[0])

        manager.scene_priority = 'face'
        cursor((0., 0., 3.))
        face_index, _ = manager._get_face_under_mouse()
        self.assertGreaterEqual(face_index, 0)
        self.assertAlmostEqual(part.faces()[face_index].normal_at().Z, 1.)
        interactor.SetControlKey(1)
        manager._on_click()
        interactor.SetControlKey(0)
        self.assertEqual(manager.selected_face_id, face_index)
        self.assertEqual(manager.selected_edge_indices, {index})
        owner.command_actions['plane_perpendicular'].trigger()
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(feature.name, 'Perpendicular Plane')
        support, edge_ref = feature.parameters['references']
        self.assertTrue(support['reference']['body_frame'])
        self.assertTrue(edge_ref['body_frame'])
        self.assertIn(feature.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)

        def check(candidate):
            shape = candidate.results[stock.id]
            names = candidate.body_names[stock.id]
            i = resolve_reference(edge_ref, shape, stock.id, body_names=names)
            j = resolve_reference(support['reference'], shape, stock.id, body_names=names)
            edge, face = shape.edges()[i], shape.faces()[j]
            plane = candidate.results[feature.id]
            self.assertAlmostEqual(plane.z_dir.dot(face.normal_at()), 0.)
            for end in (0, 1):
                self.assertLess(abs((edge.position_at(end) - plane.origin).dot(plane.z_dir)), 1e-8)
            return plane

        reopened = FeatureGraph.from_data(graph.to_data())
        self.assertAlmostEqual(check(reopened).origin.Y, 4.)
        updated = reopened.replacing(replace(stock, parameters={**stock.parameters, 'dimensions': [12, 10, 8]}))
        self.assertAlmostEqual(check(updated).origin.Y, 5.)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, manager.parametric_graph.results)

    def test_construction_axis_from_real_cone_and_torus_face_picks(self):
        from dataclasses import replace
        from build123d import GeomType

        owner, manager = self.owner, self.owner.action_manager
        cone = Feature.create('Cone', 'primitive', {'type': 'cone', 'dimensions': [5., 2., 8.]})
        torus = Feature.create('Torus', 'primitive', {'type': 'torus', 'dimensions': [6., 2.],
                                                     'position': [0., 20., 0.]}, cone.id)
        manager.install_parametric_graph(FeatureGraph([cone, torus]), reset_history=True)
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (80, 10, 0), (0, 10, 0), (0, 0, 1)
        camera.parallel_projection = True
        camera.parallel_scale = 15
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        interactor = scene.iren.interactor
        created = []
        manager.scene_priority = 'face'
        for position, geom_type in (((4., 0., 0.), GeomType.CONE), ((8., 20., 0.), GeomType.TORUS)):
            renderer.SetWorldPoint(*position, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            interactor.SetEventPosition(round(x), round(y))
            index, _ = manager._get_face_under_mouse()
            self.assertGreaterEqual(index, 0)
            self.assertEqual(manager.current_part.faces()[index].geom_type, geom_type)
            manager._on_click()
            self.assertEqual(manager.selected_face_id, index)
            owner.command_actions['axis_geometry'].trigger()
            feature = manager.parametric_graph.features[-1]
            self.assertEqual(feature.name, 'Construction Axis')
            self.assertEqual(feature.kind, 'datum_axis')
            self.assertTrue(feature.parameters['references'][0]['reference']['body_frame'])
            self.assertIn(feature.id, manager.visible_datum_planes)
            axis = manager.parametric_graph.results[feature.id]
            self.assertAlmostEqual(abs(axis.direction.Z), 1.)
            self.assertAlmostEqual(axis.position.X, 0.)
            self.assertAlmostEqual(axis.position.Y, position[1])
            created.append(feature)
        graph = manager.parametric_graph
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertNotEqual(*(feature.parameters['references'][0]['reference']['body_id'] for feature in created))
        reopened = FeatureGraph.from_data(graph.to_data())
        shifted = reopened.replacing(replace(torus, parameters={**torus.parameters, 'position': [-4., 25., 3.]}))
        self.assertAlmostEqual(shifted.results[created[0].id].position.Y, 0.)
        self.assertEqual(tuple(shifted.results[created[1].id].position), (-4., 25., 3.))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(created[1].id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIn(created[1].id, manager.parametric_graph.results)

    def test_point_along_real_edge_relative_absolute_units_timeline_and_undo(self):
        from dataclasses import replace
        from UI.model.plane_along_path import resolve_path_frame

        owner, manager = self.owner, self.owner.action_manager
        stock = manager.parametric_graph.features[0]
        manager.document_units = 'cm'
        scene = manager.plotter
        camera = scene.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 40), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 12
        scene.reset_camera_clipping_range()
        scene.show(auto_close=False)
        renderer = scene.renderer
        renderer.SetWorldPoint(0., 3.9, 3., 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        scene.iren.interactor.SetEventPosition(round(x), round(y))
        index = manager._edge_at_cursor(straight_only=True)
        self.assertIsNotNone(index)
        manager.scene_priority = 'edge'
        manager._on_click()
        self.assertEqual(manager.selected_edge_indices, {index})
        owner.command_actions['point_along_path'].trigger()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.windowTitle(), 'Point Along Path')
        refs = dialog.feature.parameters['references']
        self.assertTrue(all(ref['body_frame'] for ref in refs))
        edge, start, _ = resolve_path_frame(refs, dialog.graph.results, dialog.graph.body_names)
        dialog.relative.setValue(0.)
        self.assertEqual(tuple(dialog.result_shape), tuple(start))
        dialog.relative.setValue(1.)
        self.assertAlmostEqual((dialog.result_shape - start).length, edge.length)
        self.assertIsNotNone(dialog.preview)
        dialog.mode.setCurrentIndex(dialog.mode.findData('distance'))
        self.assertTrue(dialog.distance.apply_input('1.1 cm'))
        self.assertIsNone(dialog.candidate)
        self.assertTrue(dialog.distance.apply_input('0.325 cm'))
        self.assertAlmostEqual((dialog.result_shape - start).length, 3.25)
        dialog.accept()
        actual = manager.parametric_graph
        point = actual.features[-1]
        self.assertEqual(point.kind, 'datum_point')
        # Store the authored unit, while measuring and rebuilding in millimeters.
        self.assertEqual(point.parameters['distance'], '0.325 cm')
        self.assertIn(point.id, manager.visible_datum_planes)
        self.assertEqual(len(manager.graph_undo), 1)
        reopened = FeatureGraph.from_data(actual.to_data())
        resized = reopened.replacing(replace(stock, parameters={**stock.parameters, 'dimensions': [20., 8., 6.]}))
        edge, new_start, _ = resolve_path_frame(refs, resized.results, resized.body_names)
        self.assertAlmostEqual(edge.length, 20.)
        self.assertAlmostEqual((resized.results[point.id] - new_start).length, 3.25)
        owner.edit_feature_settings(point)
        editor = owner.active_operation_dialog
        self.assertEqual(editor.windowTitle(), 'Edit Point Along Path')
        editor.mode.setCurrentIndex(editor.mode.findData('relative'))
        editor.relative.setValue(.75)
        editor.accept()
        edited = manager.parametric_graph
        self.assertEqual(edited.features[-1].parameters['relative'], .75)
        self.assertAlmostEqual((edited.results[point.id] - start).length, 7.5)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(point.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual((manager.parametric_graph.results[point.id] - start).length, 3.25)

    def test_move_shortcut_opens_on_empty_document_without_arming_scene_or_commit(self):
        owner, manager = self.owner, self.owner.action_manager
        graph = FeatureGraph()
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.assertIsNone(manager.current_part)
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'move')
        self.assertTrue(manager.interaction_locked)
        self.assertIsNone(manager.operation_scene_click)
        self.assertFalse(dialog.body_button.isEnabled())
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertFalse(dialog.flush_preview())
        self.assertIn('Create or import a solid body', dialog.message.text())
        dialog.move_mode_group.button(dialog.move_mode.findData('position')).click()
        self.assertEqual(dialog.move_mode.currentData(), 'position')
        self.assertFalse(dialog.move_anchor_buttons['origin'].isEnabled())
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.reject()
        self.assertFalse(manager.interaction_locked)
        self.assertIs(owner.active_operation_dialog, None)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

    def test_move_mode_icons_remain_in_sync_and_do_not_apply_on_mode_change(self):
        owner, manager = self.owner, self.owner.action_manager
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        graph = manager.parametric_graph
        buttons = dialog.move_mode_group
        self.assertEqual([buttons.button(i).accessibleName() for i in range(5)],
                         ['Free Move', 'Translate', 'Rotate', 'Point to Point', 'Point to Position'])
        self.assertEqual(len({buttons.button(i).icon().cacheKey() for i in range(5)}), 5)
        self.assertEqual(buttons.checkedId(), 0)
        buttons.button(dialog.move_mode.findData('points')).click()
        self.assertEqual(dialog.move_mode.currentData(), 'points')
        self.assertTrue(dialog.form.isRowVisible(dialog.move_anchor_buttons['destination']))
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('position'))
        self.assertEqual(buttons.checkedId(), 4)
        self.assertFalse(dialog.form.isRowVisible(dialog.move_anchor_buttons['destination']))
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

    def test_move_translation_and_rotation_modes_enable_only_requested_motion(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        mode = dialog.move_mode
        self.assertTrue(dialog.form.isRowVisible(dialog.controls['dX']))
        dialog.controls['dX'].setValue(9.)
        dialog.controls['rZ'].setValue(90.)

        dialog.move_mode_group.button(mode.findData('translate')).click()
        self.assertTrue(dialog.form.isRowVisible(dialog.controls['dX']))
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['rZ']))
        self.assertFalse(dialog.form.isRowVisible(dialog.pivot_button))
        self.assertEqual(dialog._move_values()[:2], ((9., 0., 0.), (0., 0., 0.)))
        from UI.main.extrude_dialog import MoveAxisHandles
        self.assertIs(dialog.handle, MoveAxisHandles.return_value)
        self.assertTrue(dialog.flush_preview())
        moved = dialog.result_shape
        self.assertAlmostEqual(moved.center().X, original.center().X + 9.)
        self.assertAlmostEqual(moved.bounding_box().size.X, original.bounding_box().size.X)
        self.assertIs(manager.current_part, original)

        dialog.move_mode_group.button(mode.findData('rotate')).click()
        self.assertFalse(dialog.form.isRowVisible(dialog.controls['dX']))
        self.assertTrue(dialog.form.isRowVisible(dialog.controls['rZ']))
        self.assertTrue(dialog.form.isRowVisible(dialog.pivot_button))
        self.assertEqual(dialog._move_values()[:2], ((0., 0., 0.), (0., 0., 90.)))
        before_pivot = tuple(dialog.build_shape().center())
        dialog._set_move_pivot((2., 3., 1.))
        for observed, expected in zip(dialog.build_shape().center(), before_pivot):
            self.assertAlmostEqual(observed, expected, places=7)
        self.assertEqual(dialog.controls['dX'].value(), 9.)
        dialog.accept()
        self.assertIsNone(owner.active_operation_dialog)
        moved = manager.current_part
        self.assertAlmostEqual(moved.center().X, original.center().X)
        self.assertAlmostEqual(moved.bounding_box().size.X, original.bounding_box().size.Y)
        self.assertEqual(manager.parametric_graph.features[-1].kind, 'move')
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.center().X, original.center().X)
        self.assertAlmostEqual(manager.current_part.bounding_box().size.X, original.bounding_box().size.X)

    def test_move_after_open_applies_to_one_body_and_undoes(self):
        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        xs = [body.center().X for body in original.solids()]
        moving = xs.index(max(xs))
        face = next(i for i, _ in enumerate(original.faces()) if body_index_for_face(original, i) == moving)
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'move')
        self.assertEqual(dialog.scope.currentData(), 'selected')
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        self.assertIsNone(dialog.selected_body)
        dialog.controls['dX'].setValue(5)
        dialog.flush_preview()
        self.assertFalse(ok.isEnabled())
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        manager._get_face_under_mouse = Mock(return_value=(face, None))
        manager._on_click()
        self.assertEqual(dialog.selected_body, moving)
        self.assertTrue(ok.isEnabled())
        self.assertEqual(manager.selected_face_id, -1)
        self.assertIsNone(dialog.result_shape)
        moving_preview = dialog._move_display.actors['moving']
        self.assertAlmostEqual(moving_preview.GetUserMatrix().GetElement(0, 3), 5.)
        self.assertIs(manager.current_part, original)

        field = dialog.controls['dX']
        field.lineEdit().setText('oops')
        dialog.accept()
        self.assertIs(owner.active_operation_dialog, dialog)
        self.assertFalse(manager.graph_undo)
        field.lineEdit().setText('5')
        dialog.accept()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertEqual(len(manager.graph_undo), 1)
        move = manager.parametric_graph.features[-1]
        self.assertEqual(move.kind, 'move')
        self.assertIn('body_face', move.parameters)
        self.assertEqual(sorted(round(body.center().X, 4) for body in manager.current_part.solids()),
                         sorted([round(min(xs), 4), round(max(xs) + 5, 4)]))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(sorted(round(body.center().X, 4) for body in manager.current_part.solids()),
                         sorted(round(x, 4) for x in xs))

    def test_move_handle_drag_reuses_display_mesh_and_only_builds_exact_result_on_accept(self):
        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        from UI.main.extrude_handle import MoveAxisHandles, ParameterHandles
        with patch('UI.main.extrude_dialog.MoveAxisHandles', MoveAxisHandles), \
                patch('UI.main.extrude_dialog.ParameterHandles', ParameterHandles):
            self.press_m(owner.plotter)
            dialog = owner.active_operation_dialog
            dialog.scope.setCurrentIndex(dialog.scope.findData('all'))
        handle, rotation = dialog.handle.handles
        manager.plotter.view_xy()
        manager.plotter.enable_parallel_projection()
        dialog.handle.sync(render=False)
        with patch.object(dialog, 'build_shape', wraps=dialog.build_shape) as exact, \
                patch.object(dialog, 'preview_mesh', wraps=dialog.preview_mesh) as mesh:
            handle._pointer_position = (50, 50)
            handle.start_drag('X')
            _, start, _, (a, b, _length) = handle.drag_start
            self.assertGreater(math.dist(a[:2], b[:2]), 3)
            for fraction in (.2, .4, .6):
                handle._pointer_position = tuple(origin + (right - left) * fraction
                                                 for origin, left, right in zip(start, a, b))
                handle.drag('X')
                dialog.finish_move_drag()
                self.assertIs(manager.current_part, original)
                self.assertIsNone(dialog.result_shape)
            handle.end_drag()
            moving = dialog._move_display.actors['moving']
            dataset = moving.GetMapper().GetInput()
            renderer = manager.plotter.renderer
            center = handle.plane_center
            old_x, old_y, old_z = (dialog.controls['d' + axis].value() for axis in 'XYZ')

            def project(offset):
                renderer.SetWorldPoint(*(left + right for left, right in zip(center, offset)), 1.)
                renderer.WorldToDisplay()
                return renderer.GetDisplayPoint()[:2]

            handle._pointer_position = project((1., 1., 0.))
            self.assertTrue(handle.start_drag('XY'))
            handle._pointer_position = project((3., 4., 0.))
            handle.drag('XY')
            handle.end_drag()
            self.assertAlmostEqual(dialog.controls['dX'].value(), old_x + 2.)
            self.assertAlmostEqual(dialog.controls['dY'].value(), old_y + 3.)
            self.assertEqual(dialog.controls['dZ'].value(), old_z)
            self.assertIs(dialog._move_display.actors['moving'], moving)
            self.assertIs(moving.GetMapper().GetInput(), dataset)
            self.assertAlmostEqual(moving.GetUserMatrix().GetElement(1, 3), old_y + 3.)
            before = moving.GetUserMatrix().GetElement(0, 0)
            dialog.controls['rZ'].setValue(23.)
            rotation.end_drag()
            self.assertIs(dialog._move_display.actors['moving'], moving)
            self.assertIs(moving.GetMapper().GetInput(), dataset)
            self.assertNotEqual(moving.GetUserMatrix().GetElement(0, 0), before)
            exact.assert_not_called()
            mesh.assert_not_called()
            dialog.accept()
            exact.assert_called_once()
            mesh.assert_not_called()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertFalse(any(key.startswith('fluent_move_preview_') for key in manager.plotter.actors))

    def test_plastic_ribbon_launches_real_shell_host_and_commits_screw_boss(self):
        from UI.main.plastic_screw_boss_dialog import ScrewBossDialog
        from test_plastic_screw_boss import stock_graph
        owner, manager = self.owner, self.owner.action_manager
        graph = stock_graph()
        manager.install_parametric_graph(graph, reset_history=True)
        scene = manager.plotter
        scene.camera_position = [(0., 0., 75.), (0., 0., 0.), (0., 1., 0.)]
        scene.camera.SetParallelProjection(True)
        scene.camera.SetParallelScale(22.)
        manager.refresh_camera_clipping()
        scene.show(auto_close=False)
        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['plastic'])
        owner.command_actions['plastic_screw_boss'].trigger()
        dialog = owner.active_operation_dialog
        self.assertIsInstance(dialog, ScrewBossDialog)
        renderer = scene.renderer
        renderer.SetWorldPoint(0., 0., 2., 1.)
        renderer.WorldToDisplay()
        scene.iren.interactor.SetEventPosition(*map(round, renderer.GetDisplayPoint()[:2]))
        manager._on_click()
        self.assertIsNotNone(dialog.candidate)
        self.assertIs(manager.parametric_graph, graph)
        dialog.accept()
        self.assertIsNone(owner.active_operation_dialog)
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, 'plastic_screw_boss')
        owner.edit_feature_settings(feature)
        editing = owner.active_operation_dialog
        self.assertEqual(editing.editing.id, feature.id)
        editing.reject()
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_move_all_is_explicit_and_abort_does_not_change_model(self):
        owner, manager = self.owner, self.setup_two_bodies()
        original = manager.current_part
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.scope.setCurrentIndex(dialog.scope.findData('all'))
        self.assertFalse(dialog.picking_geometry)
        self.assertIsNone(dialog.result_shape)  # No-op move does not create an operation.
        dialog.controls['dY'].setValue(4)
        dialog.flush_preview()
        for body in dialog.result_shape.solids():
            self.assertAlmostEqual(body.center().Y, 4)
        dialog.scope.setCurrentIndex(dialog.scope.findData('selected'))
        self.assertTrue(dialog.picking_geometry)
        self.assertIsNone(dialog.result_shape)
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        dialog.reject()
        self.assertIs(manager.current_part, original)
        self.assertFalse(manager.graph_undo)
        self.assertIsNone(manager.operation_scene_click)

    def test_move_copy_retains_one_original_and_copies_only_selected_body(self):
        owner, manager = self.owner, self.setup_two_bodies()
        original_x = sorted(round(body.center().X, 4) for body in manager.current_part.solids())
        faces = manager.current_part.faces()
        manager.selected_face_id = next(i for i, face in enumerate(faces) if face.center().X > 15)
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertFalse(dialog.picking_geometry)
        dialog.controls['dX'].setValue(8)
        dialog.controls['copy'].setChecked(True)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(len(dialog.result_shape.solids()), 3)
        dialog.accept()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertEqual(sorted(round(body.center().X, 4) for body in manager.current_part.solids()),
                         original_x + [original_x[-1] + 8])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 2)

    def test_move_subset_keeps_other_bodies_and_history_after_reopen(self):
        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        third = Feature.create('Third', 'primitive', {
            'type': 'box', 'dimensions': [2, 4, 6], 'position': [40, 0, 0],
        }, graph.latest_solid_id)
        manager.install_parametric_graph(graph.inserting(len(graph.features), [third]), reset_history=True)
        graph = manager.parametric_graph
        originals = graph.body_names[graph.latest_solid_id]
        part = manager.current_part
        xs = [round(body.center().X) for body in part.solids()]
        indices = tuple(index for index, x in enumerate(xs) if x != 20)
        faces = [next(i for i, _ in enumerate(part.faces()) if body_index_for_face(part, i) == body)
                 for body in indices]
        # Preselection enters Move with both bodies, not just the primary face.
        manager.selected_face_ids.update(faces)
        manager.selected_face_id = faces[0]
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.move_target_indices(), indices)
        self.assertEqual(len(dialog.move_target_shape().solids()), 2)
        dialog.controls['dY'].setValue(7)
        dialog.flush_preview()
        actual = [round(body.center().Y, 4) for body in dialog.result_shape.solids()]
        self.assertEqual(actual, [7 if index in indices else 0 for index in range(3)])
        dialog.accept()
        self.assertIsNone(owner.active_operation_dialog)
        graph = manager.parametric_graph
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(graph.features[-1].parameters['body_targets'], [originals[index] for index in indices])
        self.assertEqual(graph.body_names[graph.latest_solid_id], originals)
        reopened = FeatureGraph.from_data(graph.to_data())
        self.assertEqual([round(body.center().Y, 4) for body in reopened.latest_solid.solids()], actual)
        self.assertTrue(manager.undo_solid())
        self.assertEqual([round(body.center().Y, 4) for body in manager.current_part.solids()], [0, 0, 0])

    def test_move_picker_can_toggle_multiple_targets_then_copy_only_those(self):
        owner, manager = self.owner, self.setup_two_bodies()
        graph = manager.parametric_graph
        third = Feature.create('Third', 'primitive', {
            'type': 'box', 'dimensions': [2, 4, 6], 'position': [40, 0, 0],
        }, graph.latest_solid_id)
        manager.install_parametric_graph(graph.inserting(len(graph.features), [third]), reset_history=True)
        graph = manager.parametric_graph
        originals = graph.body_names[graph.latest_solid_id]
        part = manager.current_part
        faces = [next(i for i, _ in enumerate(part.faces()) if body_index_for_face(part, i) == body)
                 for body in range(3)]
        self.press_m(owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.body_button.click()
        for i in [0, 1, 2, 1]:
            manager._get_face_under_mouse = Mock(return_value=(faces[i], None))
            manager._on_click()
        self.assertTrue(dialog.picking_geometry)
        self.assertEqual(dialog.move_target_indices(), (0, 2))
        dialog.body_button.click()
        self.assertFalse(dialog.picking_geometry)
        dialog.controls['dY'].setValue(9)
        dialog.controls['copy'].setChecked(True)
        dialog.flush_preview()
        self.assertEqual(len(dialog.result_shape.solids()), 5)
        dialog.accept()
        graph, move = manager.parametric_graph, manager.parametric_graph.features[-1]
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(graph.body_names[move.id], (*originals, *(f'{originals[i]}/copy:{move.id}' for i in (0, 2))))
        self.assertEqual([round(body.center().Y, 4) for body in manager.current_part.solids()], [0, 0, 0, 9, 9])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()), 3)

    def test_move_uses_sketch_action_and_leaves_text_input_alone(self):
        owner = self.owner
        self.press_m(self.search)
        self.assertEqual(self.search.text(), 'm')
        self.assertIsNone(owner.active_operation_dialog)
        owner.action_manager.sketch_editing = True
        action = next(a for a in owner.move_commands() if a is not owner.command_actions['move'])
        self.assertIsInstance(action, QtGui.QAction)
        owner.sketch_tools.start = Mock()
        self.press_m(owner.plotter)
        owner.sketch_tools.start.assert_called_once_with('move')
        self.assertIsNone(owner.active_operation_dialog)

    def press_q(self, target):
        target.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_Q)

    def test_press_pull_picks_face_offsets_and_undoes(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_q(owner.plotter)
        picker = owner.active_operation_dialog
        self.assertEqual(picker.windowTitle(), 'Press Pull')
        self.assertTrue(manager.interaction_locked)
        with patch.object(manager, 'press_pull_target', return_value=None):
            manager._on_click()
        self.assertIs(owner.active_operation_dialog, picker)
        face = max(enumerate(original.faces()), key=lambda pair: pair[1].center().Z)[0]
        with patch.object(manager, 'press_pull_target', return_value=('face', face, None)):
            manager._on_click()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.windowTitle(), 'Offset Face')
        self.assertEqual(dialog.indices, [face])
        self.assertEqual(manager.selected_face_id, -1)
        self.assertIs(manager.current_part, original)
        self.assertFalse(manager.graph_undo)
        self.assertGreater(dialog.result_shape.volume, original.volume)
        dialog.controls['distance'].setValue(0)
        dialog.flush_preview()
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.controls['distance'].setValue(-1.5)
        dialog.flush_preview()
        self.assertLess(dialog.result_shape.volume, original.volume)
        dialog.accept()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertEqual(manager.parametric_graph.features[-1].kind, 'press_pull')
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_press_pull_edge_routes_and_cancel_restores_original(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_q(owner.plotter)
        with patch.object(manager, 'press_pull_target', return_value=('edge', 0, None)):
            manager._on_click()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'fillet_selected')
        self.assertEqual(dialog.edge_indices, [0])
        self.assertFalse(manager.selected_edge_indices)
        self.assertLess(dialog.result_shape.volume, original.volume)
        dialog.reject()
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(manager.operation_scene_click)
        self.assertIs(manager.current_part, original)
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        self.assertFalse(manager.graph_undo)

    def test_press_pull_extrudes_a_profile_without_an_existing_body(self):
        owner, manager = self.owner, self.owner.action_manager
        datum = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch',
                                {'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 2}]}, datum.id)
        manager.install_parametric_graph(FeatureGraph([datum, sketch]), allow_empty=True, reset_history=True)
        manager.show_parametric_profiles(sketch.id)
        profile = manager.profiles[0]
        actor = manager.plotter.actors[profile['name']]
        self.assertIsNone(manager.current_part)
        self.press_q(owner.plotter)
        picker = Mock()
        picker.GetActor.return_value = actor
        picker.GetPickPosition.return_value = (0., 0., 0.)
        with patch.object(manager, '_pick_actor', return_value=picker) as pick:
            manager._on_click()
        pick.assert_called_once_with([actor])
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.windowTitle(), 'Extrude')
        self.assertEqual(dialog.indices, (0,))
        self.assertEqual(dialog.distance.value(), 0.)
        self.assertIsNone(dialog.result_shape)
        dialog.distance.setValue(10.)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        dialog.reject()
        self.assertFalse(manager.selected_profile_indices)
        self.assertNotIn('pick_point', profile)

        self.press_q(owner.plotter)
        with patch.object(manager, '_pick_actor', return_value=picker):
            manager._on_click()
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.distance.value(), 0.)
        dialog.distance.setValue(10.)
        dialog.accept()
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertAlmostEqual(manager.current_part.volume, 40 * math.pi)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)

    def test_press_pull_respects_text_focus_and_existing_operations(self):
        owner, manager = self.owner, self.owner.action_manager
        self.press_q(self.search)
        self.assertEqual(self.search.text(), 'q')
        self.assertIsNone(owner.active_operation_dialog)
        manager.sketch_editing = True
        self.press_q(owner.plotter)
        self.assertIsNone(owner.active_operation_dialog)
        self.assertTrue(manager.sketch_editing)
        manager.sketch_editing = False
        manager.selected_edge_indices = {0}
        self.press_q(owner.plotter)
        fillet = owner.active_operation_dialog
        self.assertEqual(fillet.edge_indices, [0])
        owner.open_press_pull()
        self.assertIs(owner.active_operation_dialog, fillet)
        fillet.reject()

        manager.selected_edge_indices.clear()
        self.press_q(owner.plotter)
        owner.cancel_selection()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertIsNone(manager.operation_scene_click)
        self.assertFalse(manager.graph_undo)

    def test_press_pull_distinguishes_edge_and_face_and_skips_hidden_body(self):
        manager = self.owner.action_manager
        actor = manager.plotter.actors['main_part']
        picker = Mock()
        picker.GetActor.return_value = actor
        picker.GetCellId.return_value = 0
        face_id = int(actor.mapper.dataset.cell_data['face_id'][0])
        with patch.object(manager, '_pick_actor', return_value=picker), patch.object(manager, '_edge_on_face') as edge:
            edge.return_value = 0
            self.assertEqual(manager.press_pull_target(), ('edge', 0, None))
            edge.assert_called_once_with(face_id, tolerance=8.)
            edge.return_value = None
            self.assertEqual(manager.press_pull_target(), ('face', face_id, None))
        actor.SetVisibility(False)
        with patch.object(manager, '_pick_actor', return_value=None) as pick:
            self.assertIsNone(manager.press_pull_target())
        pick.assert_called_once_with([])


if __name__ == '__main__':
    unittest.main()
