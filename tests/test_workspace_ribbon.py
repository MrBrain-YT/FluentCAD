"""Regression tests for the contextual Design and Sketch toolbar."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.ActionManager import ActionManagerUI
from UI.main.content import LayoutManager
from UI.main.ribbon_group import RibbonGroup
from UI.main.operation_panel import OperationPanel
from UI.main.sketch_palette import SketchPalette
from UI.main.sketch_tool_settings import SketchModifierPanel
from UI.main.theme import apply_theme
from UI.model.ActionManager import ActionManager


def panel_commands(menu):
    for action in menu.actions():
        if action.property('toolKey'):
            yield action
        elif action.menu() and not action.property('toolbarCustomization'):
            yield from panel_commands(action.menu())


class WorkspaceRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def close_workspace(self, window):
        window.close()
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(window, QtCore.QEvent.DeferredDelete)

    def settle_ribbon(self):
        for _ in range(8):
            self.app.processEvents()

    def workspace(self, width=680, settings=None):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(self.close_workspace, owner.window)
        owner.central_widget = QtWidgets.QWidget()
        owner.window.setCentralWidget(owner.central_widget)
        owner.main_layout = owner.get_main_layout()
        owner.tool_tabs_widgets = {}
        owner.command_actions = {}
        owner.global_actions = []
        owner.action_manager = ActionManager(None)
        owner.settings = settings
        owner.add_timeline = Mock()
        owner.add_workspace()
        owner.action_manager_ui = ActionManagerUI(owner.tool_tabs_widgets)
        apply_theme(owner.window, dark=False)
        owner.window.resize(width, 420)
        owner.window.show()
        self.app.processEvents()
        return owner

    def test_materials_ribbon_opens_library_without_a_solid_and_localizes(self):
        from UI.main.material_library_dialog import MaterialLibraryDialog
        from UI.main.shell_language import ShellLanguage

        owner = self.workspace(width=1200)
        locale = owner.shell_language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, locale)
        locale.configure('Russian', True)
        group = next(panel for panel in owner.tool_tabs_widgets['utilities'].findChildren(RibbonGroup)
                     if 'manage_materials' in panel.commands)
        action = group.commands['manage_materials']
        self.assertEqual(action.text(), 'Управление материалами…')
        self.assertFalse(action.icon().isNull())
        self.assertTrue(action.isEnabled())
        observed = []

        def on_open(dialog):
            observed.append((dialog.windowTitle(), dialog.scope.itemText(0), dialog.table.topLevelItemCount()))
            return QtWidgets.QDialog.Rejected

        with patch.object(MaterialLibraryDialog, 'exec', on_open):
            action.trigger()
        self.assertEqual(observed, [('Управление материалами', 'Справочные материалы', 8)])

    def test_arc_family_is_nested_in_create_and_overflow_without_losing_commands(self):
        from UI.main.shell_language import ShellLanguage

        owner = self.workspace(width=1200)
        sketch = owner.tool_tabs_widgets['sketch']
        create = next(group for group in sketch.findChildren(RibbonGroup) if 'curve' in group.commands)
        keys = ('curve', 'center_arc', 'tangent_arc')
        names = ('3-Point Arc', 'Center Point Arc', 'Tangent Arc')
        locale = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, locale)
        menus = (create.menu, sketch.ribbon_overflow.panel_menus[create])

        for menu in menus:
            top_level = menu.actions()
            row = next(a for a in top_level if a.text() == 'Arc')
            index = top_level.index(row)
            self.assertEqual(top_level[index - 1].text(), 'Circle')
            self.assertEqual(top_level[index + 1].text(), 'Polygon')
            self.assertEqual(row.menu().actions(), [create.commands[k] for k in keys])
            self.assertEqual(tuple(a.text() for a in row.menu().actions()), names)
            self.assertTrue(all(not a.icon().isNull() for a in row.menu().actions()))
            self.assertEqual(len({a.icon().cacheKey() for a in row.menu().actions()}), 3)
            self.assertNotIn(create.commands['curve'], top_level)
            self.assertNotIn(create.commands['ellipse_arc'], row.menu().actions())
        self.assertNotIn('curve', create.buttons)
        create.pin_actions['center_arc'].setChecked(True)
        self.assertIsNotNone(create.buttons.get('center_arc'))
        owner.action_manager.sketch_editing = True
        owner.update_tool_state()
        workspace, catalog = owner._active_command_catalog()
        self.assertEqual(workspace, 'sketch')
        self.assertTrue(all(catalog[k] is create.commands[k] for k in keys))

        for language, title, labels in (
            ('Russian', 'Дуга', ('Дуга по трём точкам', 'Дуга из центра', 'Касательная дуга')),
            ('English', 'Arc', names),
        ):
            locale.configure(language, True)
            for menu in menus:
                row = next(a for a in menu.actions() if a.text() == title)
                self.assertEqual(tuple(a.text() for a in row.menu().actions()), labels)

    def test_sketch_palette_switches_the_active_arc_tool_via_the_create_commands(self):
        import numpy as np
        import pyvista as pv
        from UI.main.shell_language import ShellLanguage
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.tools.ArcTools import CenterArc
        from UI.model.tools.Curve import Curve
        from UI.model.tools.TangentArc import TangentArc

        owner, viewport, cube, panel, palette = self.sketch_panels()
        locale = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, locale)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        plotter.camera.parallel_scale = 12.
        manager = owner.action_manager
        manager.plotter = plotter
        manager.snap_to_grid = False
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.sketch_activity_callback = owner.update_tool_state
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'other': [-5, 0], 'joint': [0, 0]},
            'entities': [{'type': 'line', 'points': ['other', 'joint']}],
        }, plane.id)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        geometry = manager.get_current_sketch_data()['sketch_func']
        group = palette.arc_options
        buttons = palette.arc_buttons
        self.assertTrue(group.isHidden())
        self.assertEqual(tuple(buttons), ('curve', 'center_arc', 'tangent_arc'))

        def selected(key, expected):
            self.assertTrue(group.isVisible())
            self.assertIs(type(manager.active_tool), expected)
            self.assertEqual([name for name, button in buttons.items() if button.isChecked()], [key])
            self.assertIs(owner.active_ribbon_action, owner.command_actions[key])
            return manager.active_tool

        owner.command_actions['curve'].trigger()
        arc = selected('curve', Curve)
        self.assertTrue(arc.place_sketch_point((12., 0., 0.)))
        self.assertTrue(arc.place_sketch_point((16., 0., 0.)))
        arc.draw_preview_line(position=np.array([14., 2., 0.]))
        self.assertIn('preview_line_actor', plotter.actors)
        QtTest.QTest.mouseClick(buttons['curve'], QtCore.Qt.LeftButton)
        self.assertIs(manager.active_tool, arc)
        QtTest.QTest.mouseClick(buttons['center_arc'], QtCore.Qt.LeftButton)
        center = selected('center_arc', CenterArc)
        self.assertFalse(any(tool is arc for tool in geometry))
        self.assertNotIn('preview_line_actor', plotter.actors)
        for point in ((13., 7., 0.), (17., 7., 0.), (13., 11., 0.)):
            self.assertTrue(center.place_sketch_point(point))
        next_center = selected('center_arc', CenterArc)
        self.assertTrue(owner.active_ribbon_action.isChecked())
        self.assertIsNot(next_center, center)
        self.assertFalse(next_center.clicks)
        for point in ((21., 7., 0.), (25., 7., 0.), (21., 11., 0.)):
            self.assertTrue(next_center.place_sketch_point(point))
        self.assertIsNot(selected('center_arc', CenterArc), next_center)

        owner.sketch_precision = Mock()
        owner.sketch_precision.confirm.return_value = False
        owner.confirm_sketch_input()
        self.assertTrue(group.isHidden())
        self.assertIsNone(manager.active_tool)
        self.assertTrue(manager.sketch_editing)
        draft = manager.merged_history_graph()
        self.assertEqual([e['type'] for e in draft.features[1].parameters['entities']], ['line', 'arc', 'arc'])
        owner.command_actions['center_arc'].trigger()
        selected('center_arc', CenterArc)
        QtTest.QTest.mouseClick(buttons['tangent_arc'], QtCore.Qt.LeftButton)
        tangent = selected('tangent_arc', TangentArc)
        self.assertTrue(tangent.place_sketch_point((0., 0., 0.)))
        tangent.precision_values['Radius'] = 7.
        tangent.draw_preview_line(position=np.array([4., 4., 0.]))
        self.assertIn('preview_line_actor', plotter.actors)
        QtTest.QTest.mouseClick(buttons['curve'], QtCore.Qt.LeftButton)
        selected('curve', Curve)
        self.assertFalse(any(tool is tangent for tool in geometry))
        self.assertNotIn('preview_line_actor', plotter.actors)
        self.assertEqual(manager.merged_history_graph().to_data(), draft.to_data())

        QtTest.QTest.mouseClick(buttons['tangent_arc'], QtCore.Qt.LeftButton)
        completed = selected('tangent_arc', TangentArc)
        self.assertTrue(completed.place_sketch_point((0., 0., 0.)))
        completed.precision_values['Radius'] = 7.
        self.assertTrue(completed.place_sketch_point((4., 4., 0.)))
        again = selected('tangent_arc', TangentArc)
        self.assertIsNot(again, completed)
        self.assertFalse(again.points)
        self.assertFalse(again.precision_values)
        self.assertNotIn('preview_line_actor', plotter.actors)
        saved = manager.merged_history_graph()
        self.assertIn('arc_radius', [c['kind'] for c in saved.features[1].parameters['constraints']])
        self.assertIn('tangent_line_arc', [c['kind'] for c in saved.features[1].parameters['constraints']])
        self.assertTrue(again.place_sketch_point((0., 0., 0.)))
        owner.confirm_sketch_input()
        self.assertIsNone(manager.active_tool)
        self.assertTrue(group.isHidden())
        self.assertEqual(manager.merged_history_graph().to_data(), saved.to_data())

        owner.command_actions['curve'].trigger()
        final = selected('curve', Curve)
        for point in ((29., 1., 0.), (33., 1., 0.), (31., 3., 0.)):
            self.assertTrue(final.place_sketch_point(point))
        self.assertIsNot(selected('curve', Curve), final)
        self.assertTrue(owner.active_ribbon_action.isChecked())
        owner.confirm_sketch_input()
        self.assertIsNone(manager.active_tool)
        self.assertTrue(manager.sketch_editing)
        self.assertEqual([e['type'] for e in manager.merged_history_graph().features[1].parameters['entities']],
                         ['line', 'arc', 'arc', 'arc', 'arc'])

        locale.configure('Russian', True)
        self.assertEqual(buttons['tangent_arc'].text(), 'Касательная дуга')
        self.assertEqual(buttons['tangent_arc'].accessibleName(), 'Касательная дуга')
        self.assertEqual(buttons['tangent_arc'].toolTip(), 'Касательная дуга')
        self.assertTrue(palette.finish.isVisible())
        owner.command_actions['ellipse_arc'].trigger()
        self.assertTrue(group.isHidden())
        owner.disable_active_tool()
        manager.sketch_editing = False
        palette.refresh()
        self.assertTrue(palette.isHidden())

    def _planar_spline_workspace(self):
        import pyvista as pv
        from UI.model.feature_graph import Feature, FeatureGraph

        owner, viewport, cube, _, palette = self.sketch_panels()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = owner.action_manager
        manager.plotter = plotter
        manager.sketch_activity_callback = owner.update_tool_state
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {'points': {}, 'entities': []}, plane.id)
        manager.sketch_editing = False
        manager.start_history_sketch(sketch.id, draft_graph=FeatureGraph([plane, sketch]))
        manager.snap_to_grid = manager.snap_to_points = False
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 15.
        plotter.render()
        viewport.resize(435, 270)
        cube.move(303, 0)
        self.app.processEvents()
        return owner, manager, palette, sketch.id

    def test_blend_palette_switches_continuity_for_actual_arc_and_fit_spline(self):
        from unittest.mock import patch
        import pyvista as pv
        from test_sketch_curve_blend import scene
        from UI.model.sketch_curve_blend import inspect_blend_continuity

        owner, viewport, cube, operation, palette = self.sketch_panels()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = owner.action_manager
        manager.plotter = plotter
        manager.sketch_activity_callback = owner.update_tool_state
        sketch, original, _ = scene()
        manager.sketch_editing = False
        manager.start_history_sketch(sketch.id, draft_graph=original)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.focal_point = (5., 2., 0.)
        plotter.camera.parallel_scale = 12.
        plotter.render()
        viewport.resize(435, 270)
        cube.move(303, 0)
        self.app.processEvents()
        before = original.to_data()
        self.assertTrue(palette.blend_options.isHidden())
        owner.command_actions['blend'].trigger()
        session = manager.sketch_modifier
        self.assertTrue(palette.blend_options.isVisible())
        self.assertTrue(operation.isHidden())
        self.assertEqual(palette.blend_mode.currentData(), 'G1')

        def move_to(index, station):
            _, _, edge, _ = next(ref for ref in manager.history_segment_actors.values() if ref[:2] == (index, 0))
            renderer = plotter.renderer
            renderer.SetWorldPoint(*edge.position_at(station), 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()

        move_to(0, .86)
        manager._on_click()
        self.assertEqual(session.first[1]['end'], 1)
        manager._on_click()  # Clicking the selected curve again deselects it.
        self.assertIsNone(session.first)
        manager._on_click()
        move_to(1, .2)
        self.assertEqual(session.target[1]['kind'], 'fit_spline')
        self.assertEqual(len(session.preview), 3)
        palette.blend_mode.setCurrentIndex(1)
        self.assertEqual(session.continuity, 'G2')
        self.assertEqual(len(session.preview), 3)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        manager._on_click()
        self.assertEqual(len(manager._constraint_changes), 1)
        state = manager.history_edit_graph.results[sketch.id]
        self.assertTrue(all(result.curvature_error_per_mm < 1e-8 for result in inspect_blend_continuity(state, 2)[1]))
        self.assertEqual(session.preview, [])
        QtTest.QTest.mouseClick(palette.finish_blend, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertTrue(palette.blend_options.isHidden())
        self.assertTrue(palette.finish.isVisible())

        manager.set_history_selection([('entity', 2)])
        pending = QtWidgets.QMenu(owner.window)
        owner.add_sketch_context_items(pending)
        by_name = {action.text(): action for action in pending.actions()}
        self.assertIn('Toggle Curvature Display', by_name)
        with patch.object(QtWidgets.QMessageBox, 'information') as report:
            by_name['Inspect Blend Continuity'].trigger()
        self.assertIn('End 2', report.call_args.args[2])
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.No):
            by_name['Switch to Tangent Blend (G1)…'].trigger()
        self.assertEqual(manager.history_edit_graph.results[sketch.id].entities[2]['continuity'], 'G2')
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            by_name['Switch to Tangent Blend (G1)…'].trigger()
        self.assertEqual(manager.history_edit_graph.results[sketch.id].entities[2]['continuity'], 'G1')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[sketch.id].entities[2]['continuity'], 'G2')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_control_point_spline_degree_preview_capture_and_cancel(self):
        import numpy as np
        from UI.main.shell_language import ShellLanguage
        from UI.main.sketch_guide import finishable_drawing
        from UI.model.nurbs import nurbs_contact

        owner, manager, palette, sketch_id = self._planar_spline_workspace()
        sketch = owner.tool_tabs_widgets['sketch']
        create = next(group for group in sketch.findChildren(RibbonGroup) if 'fit_spline' in group.commands)
        fit, control = (create.commands[key] for key in ('fit_spline', 'control_point_spline'))
        locale = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, locale)
        for language, title in (('Russian', 'Сплайн'), ('English', 'Spline')):
            locale.configure(language, True)
            for menu in (create.menu, sketch.ribbon_overflow.panel_menus[create]):
                self.assertEqual(next(a.menu() for a in menu.actions() if a.text() == title).actions(),
                                 [create.commands['spline'], fit, control, create.commands['nurbs'],
                                  create.commands['periodic_nurbs']])
        control.trigger()
        tool = manager.active_tool
        self.assertTrue(palette.spline_options.isVisible())
        self.assertEqual(palette.spline_degree.currentData(), 5)
        points = ((0., 0., 0.), (3., 6., 0.), (6., 2., 0.), (9., 7., 0.),
                  (11., 3., 0.), (14., 4., 0.))
        for point in points[:4]:
            tool.place_sketch_point(point)
        self.assertTrue(tool.frame.visible)
        self.assertFalse(finishable_drawing(tool))
        owner.finish_sketch_interaction()
        self.assertIs(manager.active_tool, tool)
        self.assertFalse(manager.merged_history_graph().results[sketch_id].entities)
        palette.spline_degree.setCurrentIndex(0)
        self.assertEqual(tool.degree, 3)
        self.assertTrue(finishable_drawing(tool))
        self.assertTrue(tool._preview.visible)
        self.assertTrue(np.allclose(tool.frame.mesh.points, points[:4]))
        owner.finish_sketch_interaction()
        self.assertIsNone(manager.active_tool)
        self.assertTrue(palette.spline_options.isHidden())
        self.assertFalse(tool.frame.visible)
        first = manager.history_edit_graph.results[sketch_id].entities[0]
        self.assertEqual(first['degree'], 3)
        saved = manager.history_edit_graph.to_data()

        control.trigger()
        tool = manager.active_tool
        self.assertEqual(tool.degree, 5)
        for point in points:
            tool.place_sketch_point(np.asarray(point) + (0., -9., 0.))
        self.assertTrue(finishable_drawing(tool))
        self.assertEqual(manager.recoverable_sketch()['graph'], saved)
        owner.disable_active_tool(cancel_drawing=True)
        self.assertEqual(manager.merged_history_graph().to_data(), saved)
        self.assertFalse(tool.frame.visible)
        self.assertFalse(tool.render_obj['points'][0] in manager.plotter.actors.values())

        control.trigger()
        tool = manager.active_tool
        controls = [np.asarray(p) + (0., -9., 0.) for p in points]
        for point in controls:
            tool.place_sketch_point(point)
        owner.finish_sketch_interaction()
        state = manager.history_edit_graph.results[sketch_id]
        native = state.tools[1]
        self.assertEqual([entity['degree'] for entity in state.entities], [3, 5])
        np.testing.assert_allclose(native.points, controls)
        point, _, _ = nurbs_contact(native.points, 5, native.knots, native.weights, .5)
        self.assertGreater(min(np.linalg.norm(point - pole) for pole in controls), .1)
        self.assertEqual(len(manager.history_segment_actors), 2)

    def test_palette_changes_existing_control_spline_degree_and_restores_cancel(self):
        from unittest.mock import patch

        owner, manager, palette, sketch_id = self._planar_spline_workspace()
        owner.command_actions['control_point_spline'].trigger()
        palette.spline_degree.setCurrentIndex(palette.spline_degree.findData(3))
        for point in ((0., 0., 0.), (2., .1, 0.), (4., .1, 0.), (6., 0., 0.)):
            manager.active_tool.place_sketch_point(point)
        owner.finish_sketch_interaction()
        actor, = manager.history_segment_actors
        edge = manager.history_segment_actors[actor][2]
        renderer = manager.plotter.renderer
        renderer.SetWorldPoint(*edge.position_at(.5), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        manager.plotter.iren.interactor.SetEventPosition(round(x), round(y))
        manager._on_click()
        self.assertEqual(manager.history_selected_segments, [(0, 0)])
        self.assertTrue(palette.spline_options.isVisible())
        self.assertEqual(palette.spline_degree_label.text(), 'Change Spline Degree')
        self.assertEqual(palette.spline_degree.currentData(), 3)
        before = manager.history_edit_graph.to_data()
        for response, expected in ((QtWidgets.QMessageBox.No, 3), (QtWidgets.QMessageBox.Yes, 5)):
            with patch.object(QtWidgets.QMessageBox, 'question', return_value=response):
                palette.spline_degree.setCurrentIndex(palette.spline_degree.findData(5))
            self.assertEqual(palette.spline_degree.currentData(), expected)
        self.assertEqual(manager.history_edit_graph.results[sketch_id].entities[0]['degree'], 5)
        owner.panel_inputs = Mock()
        owner.panel_inputs.getText.return_value = ('.001', True)
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.Yes):
            palette.spline_degree.setCurrentIndex(palette.spline_degree.findData(3))
        self.assertEqual(palette.spline_degree.currentData(), 3)
        self.assertEqual(manager.history_edit_graph.results[sketch_id].entities[0]['degree'], 3)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[sketch_id].entities[0]['degree'], 5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)

    def test_fit_point_spline_closes_by_first_point_without_duplicate_or_draft_leak(self):
        import numpy as np
        from UI.model.constraints import fit_spline

        owner, manager, palette, sketch_id = self._planar_spline_workspace()
        action = owner.command_actions['fit_spline']
        points = ((0., 0., 0.), (5., 0., 0.), (5., 5., 0.), (0., 5., 0.))
        action.trigger()
        tool = manager.active_tool
        self.assertTrue(palette.spline_options.isHidden())
        for point in points:
            self.assertTrue(tool.place_sketch_point(point))
        self.assertEqual(len(manager.history_segment_actors), 0)
        self.assertFalse(manager.merged_history_graph().results[sketch_id].entities)
        near_first = (.05, .02, 0.)
        tool.draw_preview(position=near_first)
        self.assertTrue(tool.closure.visible)
        np.testing.assert_allclose(tool._preview.mesh.points[0], tool._preview.mesh.points[-1])
        self.assertTrue(tool.place_sketch_point(near_first))
        self.assertIsNone(manager.active_tool)
        self.assertFalse(tool.closure.visible)
        state = manager.history_edit_graph.results[sketch_id]
        entity, = state.entities
        self.assertTrue(entity['fit_closed'])
        self.assertEqual(len(entity['points']), 4)
        self.assertEqual(len(state.profiles), 1)
        self.assertEqual(len(manager.history_segment_actors), 4)
        curve = fit_spline(state.tools[0].points, closed=True)
        np.testing.assert_allclose(curve(0, 2), curve(4, 2), atol=1e-10)

        action.trigger()
        open_points = ((9., 0., 0.), (11., 4., 0.), (15., 2., 0.))
        for point in open_points:
            manager.active_tool.place_sketch_point(point)
        owner.finish_sketch_interaction()
        state = manager.history_edit_graph.results[sketch_id]
        self.assertEqual(len(state.entities), 2)
        self.assertNotIn('fit_closed', state.entities[1])
        self.assertEqual(len(manager.history_segment_actors), 6)

    def test_sketch_create_groups_projection_and_dimension_and_migrates_existing_pins(self):
        from UI.main.shell_language import ShellLanguage

        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'ribbon.ini')

            def open_ribbon():
                settings = QtCore.QSettings(path, QtCore.QSettings.IniFormat)
                owner = self.workspace(width=620, settings=settings)
                sketch = owner.tool_tabs_widgets['sketch']
                groups = sketch.findChildren(RibbonGroup)
                return owner, sketch, next(group for group in groups if 'curve' in group.commands), groups

            settings = QtCore.QSettings(path, QtCore.QSettings.IniFormat)
            settings.setValue('toolbar/sketch/create', ['spline', 'line'])
            settings.setValue('toolbar/sketch/dimension', ['dimension_radius'])  # Auto was unpinned.
            settings.setValue('toolbar/sketch/project', ['project_face', 'project', 'invalid'])
            settings.sync()
            owner, sketch, create, groups = open_ribbon()
            self.assertNotIn('Dimension', [group.label.property('groupTitle') for group in groups])
            self.assertNotIn('Project / Include', [group.label.property('groupTitle') for group in groups])
            self.assertEqual(list(create.buttons), ['spline', 'line', 'dimension_radius', 'project_face', 'project'])

            owner.action_manager.sketch_editing = True
            owner.update_tool_state()
            menus = (create.menu, sketch.ribbon_overflow.panel_menus[create])
            locale = ShellLanguage(owner)
            self.addCleanup(self.app.removeEventFilter, locale)
            for language, dimension, project in (
                ('English', 'Dimension', 'Project / Include'),
                ('Russian', 'Размер', 'Проецировать / включить'),
            ):
                locale.configure(language, True)
                for menu in menus:
                    self.assertNotIn(create.commands['dimension'], menu.actions())
                    for title, key in ((dimension, 'dimension_radius'), (project, 'project_face')):
                        submenu = next(a.menu() for a in menu.actions() if a.text() == title)
                        self.assertIn(create.commands[key], submenu.actions())
                        if title == dimension:
                            self.assertIs(submenu.actions()[0], create.commands['dimension'])
            _, catalog = owner._active_command_catalog()
            self.assertIs(catalog['project_face'], create.commands['project_face'])
            create.pin_actions['project_face'].setChecked(False)
            create.pin_actions['dimension_radius'].setChecked(False)
            _, _, reopened, _ = open_ribbon()
            self.assertEqual(list(reopened.buttons), ['spline', 'line', 'project'])

    def test_sketch_dimension_pin_default_and_explicit_empty_legacy_group(self):
        owner = self.workspace()
        sketch = owner.tool_tabs_widgets['sketch']
        create = next(group for group in sketch.findChildren(RibbonGroup) if 'curve' in group.commands)
        self.assertIn('dimension', create.buttons)
        with tempfile.TemporaryDirectory() as directory:
            settings = QtCore.QSettings(str(Path(directory) / 'ribbon.ini'), QtCore.QSettings.IniFormat)
            settings.setValue('toolbar/sketch/dimension', [])
            settings.sync()
            owner = self.workspace(settings=settings)
            sketch = owner.tool_tabs_widgets['sketch']
            create = next(group for group in sketch.findChildren(RibbonGroup) if 'curve' in group.commands)
            self.assertNotIn('dimension', create.buttons)
            self.assertIn('line', create.buttons)

    def test_create_sketch_waits_for_plane_and_finish_remains_outside_overflow(self):
        owner = self.workspace()
        manager = owner.action_manager
        sketch = owner.tool_tabs_widgets['sketch']
        index = owner.tool_tabs.indexOf(sketch)
        self.assertIsNone(owner.tool_tabs.cornerWidget(QtCore.Qt.TopRightCorner))
        owner.viewport = QtWidgets.QWidget(owner.window)
        owner.viewport.setGeometry(0, 100, 550, 330)
        owner.viewport.show()
        owner.plotter = QtWidgets.QWidget(owner.viewport)
        owner.sketch_palette = SketchPalette(owner)
        owner.sketch_palette.refresh()
        finish = owner.sketch_palette.finish
        self.assertFalse(finish.isVisible())
        self.assertFalse(owner.tool_tabs.isTabVisible(index))

        def select_plane(*, use_preselection):
            manager.selecting_sketch_plane = True

        manager.activate_sketch_mode = Mock(side_effect=select_plane)
        owner.command_actions['sketch'].trigger()
        owner.command_actions['sketch'].trigger()
        manager.activate_sketch_mode.assert_called_once_with(use_preselection=True)
        self.assertFalse(owner.tool_tabs.isTabVisible(index))
        self.assertFalse(finish.isVisible())

        manager.selecting_sketch_plane = False
        manager.sketch_editing = True
        owner.update_tool_state()
        self.app.processEvents()
        self.assertTrue(owner.tool_tabs.isTabVisible(index))
        self.assertEqual(owner.tool_tabs.currentIndex(), index)
        self.assertTrue(finish.isVisible())
        # Sketch groups may fold on narrow windows; Finish remains accessible.
        self.assertFalse(sketch.isAncestorOf(finish))
        self.assertTrue(any(button.isHidden() for group in sketch.findChildren(RibbonGroup)
                            for button in group.buttons.values()))

        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['solid'])
        owner.update_tool_state()
        self.assertIs(owner.tool_tabs.currentWidget(), owner.tool_tabs_widgets['solid'])
        self.assertTrue(finish.isVisible())
        owner.disable_active_tool = Mock()
        manager.exit_sketch_mode = Mock(side_effect=lambda: setattr(manager, 'sketch_editing', False))
        finish.click()
        manager.exit_sketch_mode.assert_called_once_with()
        self.assertFalse(owner.tool_tabs.isTabVisible(index))
        self.assertFalse(finish.isVisible())

    def test_design_tabs_are_real_translated_commands_and_restore_after_sketch(self):
        from UI.main.shell_language import ShellLanguage
        owner = self.workspace(width=620)
        tabs = owner.tool_tabs
        mapping = owner.tool_tabs_widgets
        expected = ['solid', 'surface', 'mesh', 'sheet_metal', 'plastic', 'manage', 'utilities', 'sketch', 'form']
        self.assertEqual(list(mapping), expected)
        self.assertTrue(tabs.tabBar().usesScrollButtons())
        self.assertTrue(all(mapping[key].findChildren(RibbonGroup) for key in expected))
        owner.shell_language = language = ShellLanguage(owner)
        language.configure('Russian', True)
        labels = ['ТЕЛА', 'ПОВЕРХНОСТЬ', 'СЕТКА', 'ЛИСТОВОЙ МЕТАЛЛ', 'ПЛАСТИК', 'УПРАВЛЕНИЕ', 'ИНСТРУМЕНТЫ', 'ЭСКИЗ', 'ФОРМА']
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())], labels)
        surface = mapping['surface']
        tabs.setCurrentWidget(surface)
        commands = {key for group in surface.findChildren(RibbonGroup) for key in group.commands}
        self.assertIn('surface_thicken', commands)
        self.assertNotIn('surface_thicken', {key for group in mapping['solid'].findChildren(RibbonGroup) for key in group.commands})
        self.assertEqual(owner._last_design_tab, 'surface')
        owner.action_manager.sketch_editing = True
        owner.update_tool_state()
        self.assertIs(tabs.currentWidget(), mapping['sketch'])
        tabs.setCurrentWidget(mapping['solid'])
        self.assertEqual(owner._last_design_tab, 'surface')
        owner.action_manager.sketch_editing = False
        owner.leave_sketch_workspace()
        self.assertIs(tabs.currentWidget(), surface)
        self.assertFalse(tabs.isTabVisible(tabs.indexOf(mapping['sketch'])))

    def test_form_workspace_uses_contextual_ribbon_and_returns_to_design_tab(self):
        owner = self.workspace(width=620)
        tabs = owner.tool_tabs
        form = owner.tool_tabs_widgets['form']
        surface = owner.tool_tabs_widgets['surface']
        tabs.setCurrentWidget(surface)
        self.assertFalse(tabs.isTabVisible(tabs.indexOf(form)))
        self.assertTrue(owner.enter_form_workspace())
        self.assertIs(tabs.currentWidget(), form)
        self.assertEqual(owner.workspace_switcher.text(), 'FORM')
        commands = {key for group in form.findChildren(RibbonGroup) for key in group.commands}
        self.assertTrue({'form_plane', 'form_box', 'form_edit', 'form_bridge',
                         'form_bridge_chain', 'form_mosaic', 'form_mosaic_joint', 'form_body_preflight', 'form_local_rows', 'form_local_tensor_basis', 'form_t_junction', 'form_t_junction_joint', 'form_return'} <= commands)
        for key in ('form_body_preflight', 'form_bridge_chain', 'form_mosaic', 'form_mosaic_joint', 'form_local_rows', 'form_local_tensor_basis', 'form_t_junction', 'form_t_junction_joint'):
            action = next(group.commands[key] for group in form.findChildren(RibbonGroup)
                          if key in group.commands)
            self.assertTrue(action.property('requiresRootContext'))
            self.assertEqual(action.property('designRibbonGroup'), 'modify')
            self.assertFalse(action.icon().isNull())
        self.assertTrue(owner.leave_form_workspace())
        self.assertIs(tabs.currentWidget(), surface)
        self.assertEqual(owner.workspace_switcher.text(), 'DESIGN')
        self.assertFalse(tabs.isTabVisible(tabs.indexOf(form)))

    def test_mesh_context_is_shared_by_s_panel_and_more_in_russian(self):
        from uuid import uuid4
        import build123d as cad
        import pyvista as pv
        from UI.main.command_palette import CommandPalette
        from UI.main.mesh_scene import MeshScene
        from UI.main.shell_language import ShellLanguage
        from UI.model.document_mesh import MeshBody
        from UI.model.document_mesh_tessellate import tessellate_solid_mesh

        with tempfile.TemporaryDirectory() as directory:
            settings = QtCore.QSettings(str(Path(directory) / 'mesh.ini'), QtCore.QSettings.IniFormat)
            owner = self.workspace(width=620, settings=settings)
            plotter = pv.Plotter(off_screen=True)
            self.addCleanup(plotter.close)
            owner.mesh_scene = MeshScene(plotter)
            owner.shell_language = language = ShellLanguage(owner)
            self.addCleanup(self.app.removeEventFilter, language)
            language.configure('Russian', True)
            tab = owner.tool_tabs_widgets['mesh']
            owner.tool_tabs.setCurrentWidget(tab)
            overflow = tab.ribbon_overflow
            groups = {key: group for group in tab.findChildren(RibbonGroup) for key in group.commands}
            workspace, entries = owner._active_command_catalog()
            self.assertEqual(workspace, 'mesh')
            box = cad.Box(2., 3., 4.)
            source = MeshBody(uuid4().hex, 'Сетка', tessellate_solid_mesh(box, 0, 'standard'))

            for part, meshes, has_solid, has_mesh in (
                    (None, (), False, False),
                    (box, (), True, False),
                    (None, (source,), False, True),
                    (box, (source,), True, True)):
                with self.subTest(has_solid=has_solid, has_mesh=has_mesh):
                    owner.action_manager.current_part = part
                    owner.mesh_scene.install(meshes)
                    owner.mesh_commands.refresh_availability()
                    palette = CommandPalette(owner.window, entries, settings, workspace, owner.command_unavailable,
                                             translate=language.text)
                    self.assertEqual(palette.heading.text(), 'Команды сетки')
                    self.assertEqual(palette.query.placeholderText(), 'Поиск команд')
                    try:
                        for key, label, enabled, note in (
                                ('tessellate_body', 'tessellate', has_solid, 'Сначала создайте твёрдое тело.'),
                                ('mesh_plane_cut', 'plane cut', has_mesh, 'Сначала вставьте сетку.'),
                                ('mesh_reduce_ribbon', 'reduce', has_mesh, 'Сначала вставьте сетку.'),
                                ('mesh_convert_faceted', 'faceted', has_mesh, 'Сначала вставьте сетку.')):
                            group, action = groups[key], entries[key]
                            self.assertIs(group.commands[key], action)
                            self.assertIn(action, panel_commands(overflow.panel_menus[group]))
                            self.assertIs(action.isEnabled(), enabled)
                            self.assertIs(group.buttons[key].isEnabled(), enabled)
                            palette.query.setText(label)
                            items = [palette.results.item(i) for i in range(palette.results.count())]
                            row = next(item for item in items if item.data(QtCore.Qt.UserRole) == key)
                            self.assertEqual(row.toolTip(), '' if enabled else note)
                            palette.results.setCurrentItem(row)
                            if enabled:
                                self.assertFalse(row.text().startswith('Недоступно'))
                                self.assertEqual(palette.details.text(), 'Enter: запустить')
                            else:
                                self.assertTrue(row.text().startswith('Недоступно'))
                                self.assertEqual(palette.details.text(), note)
                                self.assertEqual(row.data(QtCore.Qt.AccessibleDescriptionRole), note)
                                self.assertEqual(action.toolTip(), note)
                                self.assertEqual(group.buttons[key].toolTip(), note)
                                palette.results.setCurrentItem(row)
                                palette.confirm()
                                self.assertIsNone(palette.action)
                    finally:
                        palette.deleteLater()
            owner.mesh_scene.install(())
            language.configure('English', True)
            self.assertEqual(owner.command_unavailable('mesh_plane_cut', entries['mesh_plane_cut']), 'Insert a mesh first.')

    def test_surface_palette_keeps_its_own_pins_and_excludes_menu_rows(self):
        from UI.main.command_palette import CommandPalette
        with tempfile.TemporaryDirectory() as directory:
            settings = QtCore.QSettings(str(Path(directory) / 'ribbon.ini'), QtCore.QSettings.IniFormat)
            owner = self.workspace(width=620, settings=settings)
            settings.setValue('commands/solid/pinned', ['hole'])
            owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['surface'])
            workspace, commands = owner._active_command_catalog()
            surface = CommandPalette(owner.window, commands, settings, workspace, lambda *_: '')
            self.assertEqual(workspace, 'surface')
            self.assertIn('patch_surface', surface.pinned)
            self.assertNotIn('hole', commands)
            self.assertNotIn('Pin commands', commands)
            self.assertNotIn('Pin Patch', commands)
            surface.change_pin('surface_thicken')
            self.assertIn('surface_thicken', settings.value('commands/surface/pinned'))
            self.assertEqual(settings.value('commands/solid/pinned'), ['hole'])
            surface.deleteLater()

    def test_ribbon_labels_and_overflow_retranslate_in_both_directions(self):
        from UI.main.shell_language import ShellLanguage
        owner = self.workspace(width=620)
        language = ShellLanguage(owner)
        surface = owner.tool_tabs_widgets['surface']
        owner.tool_tabs.setCurrentWidget(surface)
        group = surface.findChildren(RibbonGroup)[0]
        overflow = surface.ribbon_overflow
        language.configure('Russian', True)
        self.settle_ribbon()
        self.assertEqual(group.label.text(), 'СОЗДАНИЕ  ▾')
        self.assertEqual(overflow.panel_menus[group].title(), 'Создание')
        self.assertEqual(overflow.button.text(), 'Ещё  ▾')
        self.assertEqual(group.locale, 'Russian')
        language.configure('English', True)
        self.settle_ribbon()
        self.assertEqual(group.label.text(), 'CREATE  ▾')
        self.assertEqual(overflow.panel_menus[group].title(), 'Create')
        self.assertEqual(overflow.button.text(), 'More  ▾')
        self.assertEqual(group.locale, 'English')

    def test_long_hover_illustration_from_pin_and_overflow_respects_preference(self):
        from UI.main.ribbon_help import ribbon_help_html
        from UI.main.shell_language import ShellLanguage
        owner = self.workspace(width=1400)
        language = ShellLanguage(owner)
        language.configure('Russian', True)
        solid = owner.tool_tabs_widgets['solid']
        group = next(group for group in solid.findChildren(RibbonGroup) if 'extrude' in group.commands)
        action = group.commands['extrude']
        button = group.buttons['extrude']
        self.assertTrue(button.isVisible())
        # Qt itself must resolve the embedded PNG, not merely display alt text.
        markup = ribbon_help_html(action, 'Russian', 2)
        doc = QtGui.QTextDocument()
        doc.setHtml(markup)
        pic = doc.resource(QtGui.QTextDocument.ImageResource,
                           QtCore.QUrl(markup.split('src="', 1)[1].split('"', 1)[0]))
        self.assertIsInstance(pic, (QtGui.QImage, QtGui.QPixmap))
        self.assertEqual(pic.size(), QtCore.QSize(500, 240))
        self.assertIn('замкнутый профиль', doc.toPlainText())
        from unittest.mock import patch
        with patch.object(QtWidgets.QToolTip, 'showText') as show:
            point = button.rect().center()
            self.app.sendEvent(button, QtGui.QHelpEvent(QtCore.QEvent.ToolTip, point, button.mapToGlobal(point)))
            self.assertEqual(show.call_count, 1)
            self.assertIn('data:image/png;base64,', show.call_args.args[1])
            menu = solid.ribbon_overflow.panel_menus[group]
            menu.ensurePolished()
            menu.adjustSize()
            point = menu.actionGeometry(action).topLeft() + QtCore.QPoint(25, 4)
            self.app.sendEvent(menu, QtGui.QHelpEvent(QtCore.QEvent.ToolTip, point, menu.mapToGlobal(point)))
            self.assertEqual(show.call_count, 2)
            language.configure('Russian', False)
            point = button.rect().center()
            self.app.sendEvent(button, QtGui.QHelpEvent(QtCore.QEvent.ToolTip, point, button.mapToGlobal(point)))
            self.app.sendEvent(menu, QtGui.QHelpEvent(QtCore.QEvent.ToolTip, point, menu.mapToGlobal(point)))
            self.assertEqual(show.call_count, 2)

    def test_operation_help_uses_distinct_diagrams_for_native_commands_in_both_languages(self):
        from UI.main.ribbon_help import ribbon_help_html
        from UI.main.shell_language import ShellLanguage

        owner = self.workspace(width=1400)
        language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, language)
        cases = {
            'sweep': ('closed profile', 'замкнутый профиль'),
            'linear_solid_sweep': ('tool body', 'тело-инструмент'),
            'pipe': ('wall thickness', 'толщину стенки'),
            'loft': ('section boundaries', 'контуры сечений'),
            'loft_surface': ('parallel sketch planes', 'параллельных плоскостях'),
            'ruled_surface_loft': ('two to eight', 'от двух до восьми'),
            'sweep_surface': ('keeps its orientation', 'Ориентация сечения'),
            'coil': ('flat spiral', 'плоской спирали'),
            'select_by_boundary': ('world coordinates', 'мировых координатах'),
        }
        drawings = set()
        for locale, language_index in (('Russian', 1), ('English', 0)):
            language.configure(locale, True)
            self.settle_ribbon()
            for key, descriptions in cases.items():
                with self.subTest(key=key, locale=locale):
                    action = owner.command_actions[key]
                    self.assertEqual(action.property('toolKey'), key)
                    markup = ribbon_help_html(action, locale, 2)
                    url = markup.split('src="', 1)[1].split('"', 1)[0]
                    doc = QtGui.QTextDocument()
                    doc.setHtml(markup)
                    self.assertIn(descriptions[language_index], doc.toPlainText())
                    self.assertIn(action.text().replace('&', ''), doc.toPlainText())
                    image = doc.resource(QtGui.QTextDocument.ImageResource, QtCore.QUrl(url))
                    self.assertIsInstance(image, (QtGui.QImage, QtGui.QPixmap))
                    self.assertEqual(image.size(), QtCore.QSize(500, 240))
                    drawings.add(url)
        self.assertEqual(len(drawings), len(cases))

    def test_arc_hover_illustrations_in_nested_menus_and_on_a_pinned_tool(self):
        from unittest.mock import patch
        from UI.main.ribbon_help import ribbon_help_html
        from UI.main.shell_language import ShellLanguage

        owner = self.workspace(width=1400)
        locale = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, locale)
        owner.action_manager.sketch_editing = True
        owner.update_tool_state()
        sketch = owner.tool_tabs_widgets['sketch']
        create = next(group for group in sketch.findChildren(RibbonGroup) if 'curve' in group.commands)
        locale.configure('Russian', True)
        create.pin_actions['center_arc'].setChecked(True)
        self.settle_ribbon()
        pinned = create.buttons['center_arc']
        self.assertTrue(pinned.isVisible())

        cases = (('curve', 'третьей точки'), ('center_arc', 'угол раствора'), ('tangent_arc', 'касательность'))
        docs = set()
        for key, phrase in cases:
            markup = ribbon_help_html(create.commands[key], 'Russian', 2)
            doc = QtGui.QTextDocument()
            doc.setHtml(markup)
            url = markup.split('src="', 1)[1].split('"', 1)[0]
            pix = doc.resource(QtGui.QTextDocument.ImageResource, QtCore.QUrl(url))
            self.assertIsInstance(pix, (QtGui.QImage, QtGui.QPixmap))
            self.assertEqual(pix.size(), QtCore.QSize(500, 240))
            self.assertIn(phrase, doc.toPlainText())
            image = pix.toImage() if isinstance(pix, QtGui.QPixmap) else pix
            self.assertTrue(any(image.pixelColor(x, y).blue() > 150
                                for x in range(100, 400, 3) for y in range(30, 200, 3)))
            docs.add(url)
        self.assertEqual(len(docs), 3)

        def hover(widget, point):
            self.app.sendEvent(widget, QtGui.QHelpEvent(QtCore.QEvent.ToolTip, point, widget.mapToGlobal(point)))

        def arc_hover_targets():
            for menu in (create.menu, sketch.ribbon_overflow.panel_menus[create]):
                arc = next(action.menu() for action in menu.actions() if action.text() == 'Дуга')
                arc.ensurePolished()
                arc.adjustSize()
                for key, phrase in cases:
                    row = arc.actionGeometry(create.commands[key])
                    yield arc, row.topLeft() + QtCore.QPoint(25, 4), phrase
            yield pinned, pinned.rect().center(), cases[1][1]

        with patch.object(QtWidgets.QToolTip, 'showText') as show:
            for index, (widget, point, phrase) in enumerate(arc_hover_targets(), 1):
                hover(widget, point)
                self.assertEqual(show.call_count, index)
                self.assertIn(phrase, show.call_args.args[1])
                self.assertIn('data:image/png;base64,', show.call_args.args[1])
            locale.configure('Russian', False)
            for widget, point, _ in arc_hover_targets():
                hover(widget, point)
            self.assertEqual(show.call_count, 7)

    def test_short_sketch_palette_scrolls_but_finish_stays_on_the_canvas(self):
        owner = self.workspace()
        owner.viewport = QtWidgets.QWidget(owner.window)
        owner.viewport.setGeometry(0, 40, 560, 150)
        owner.viewport.show()
        owner.plotter = QtWidgets.QWidget(owner.viewport)
        owner.navigation_cube = QtWidgets.QWidget(owner.viewport)
        owner.navigation_cube.setGeometry(450, 0, 100, 65)
        owner.navigation_cube.show()
        owner.action_manager.sketch_editing = True
        owner.finish_current_sketch = Mock()
        palette = owner.sketch_palette = SketchPalette(owner)
        palette.refresh()
        self.app.processEvents()
        self.assertTrue(owner.viewport.rect().contains(palette.geometry()))
        self.assertGreater(palette.scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(palette.finish.isVisible())
        self.assertFalse(palette.scroll.isAncestorOf(palette.finish))
        self.assertFalse(hasattr(palette, 'grid_options'))
        palette.title.click()
        self.assertTrue(palette.scroll.isHidden())
        palette.title.click()
        QtTest.QTest.mouseClick(palette.finish, QtCore.Qt.LeftButton)
        owner.finish_current_sketch.assert_called_once_with()

    def sketch_panels(self):
        owner = self.workspace(width=1160)
        owner.viewport = viewport = QtWidgets.QWidget(owner.window)
        viewport.setGeometry(0, 40, 1000, 340)
        viewport.show()
        owner.plotter = QtWidgets.QWidget(viewport)
        owner.navigation_cube = cube = QtWidgets.QWidget(viewport)
        cube.setGeometry(850, 0, 120, 78)
        cube.set_rotatable = Mock()
        cube.show()
        owner.action_manager.sketch_editing = True
        owner.operation_panel = panel = OperationPanel(viewport)
        panel.navigation_size = lambda: (cube.width() + 8, cube.height() + 8)
        owner.operation_title = panel.title = QtWidgets.QToolButton(panel)
        panel.title.setCheckable(True)
        owner.operation_content = panel.content = QtWidgets.QWidget()
        owner.operation_scroll = panel.scroll = QtWidgets.QScrollArea(panel)
        QtWidgets.QVBoxLayout(panel.content)
        panel.scroll.setWidget(panel.content)
        panel.scroll.setWidgetResizable(True)
        box = QtWidgets.QVBoxLayout(panel)
        box.addWidget(panel.title)
        box.addWidget(panel.scroll)
        panel.hide()
        owner.sketch_palette = palette = SketchPalette(owner)
        panel.visibility_changed.connect(palette.reposition)
        footer = panel.footer = QtWidgets.QFrame()
        QtWidgets.QVBoxLayout(footer)
        box.addWidget(footer)
        footer.hide()
        palette.refresh()
        self.app.processEvents()
        return owner, viewport, cube, panel, palette

    def test_dimension_editor_hides_palette_at_every_width_and_restores_it(self):
        owner, viewport, cube, panel, palette = self.sketch_panels()
        self.assertTrue(palette.isVisible())
        palette.display.title.setChecked(False)
        dialog = QtWidgets.QDialog(owner.window)
        dialog.setWindowTitle('Distance')
        form = QtWidgets.QVBoxLayout(dialog)
        form.addWidget(QtWidgets.QLineEdit('2.0', dialog))
        owner.show_operation_panel(dialog)
        self.app.processEvents()
        self.assertTrue(palette.isHidden())
        self.assertTrue(panel.isVisible())
        self.assertFalse(panel.geometry().intersects(cube.geometry()))
        viewport.resize(435, 270)
        cube.move(303, 0)
        self.app.processEvents()
        self.assertTrue(palette.isHidden())
        self.assertTrue(viewport.rect().contains(panel.geometry()))
        self.assertFalse(panel.geometry().intersects(cube.geometry()))
        viewport.resize(1000, 340)
        cube.move(850, 0)
        self.app.processEvents()
        self.assertTrue(palette.isHidden())
        self.assertTrue(panel.isVisible())
        viewport.resize(435, 270)
        cube.move(303, 0)
        panel.hide()
        self.assertTrue(palette.isVisible())
        self.assertTrue(palette.title.isChecked())
        self.assertTrue(palette.finish.isVisible())
        self.assertFalse(palette.display.title.isChecked())
        self.assertFalse(palette.flags['points'].isVisible())

    def test_sketch_command_done_and_escape_restore_palette_without_resetting_it(self):
        owner, viewport, cube, panel, palette = self.sketch_panels()
        manager = owner.action_manager
        manager.stop_sketch_modifier = Mock(side_effect=lambda: setattr(manager, 'sketch_modifier', None) or True)
        trim = SketchModifierPanel('Trim', None, owner.stop_sketch_modifier)
        owner.scene_selection = None
        owner.timeline_preview = None
        for finish in (trim.done_button.click, owner.cancel_selection):
            with self.subTest(finish=finish):
                palette.title.setChecked(False)
                manager.sketch_modifier = object()
                owner.show_sketch_modifier_panel(trim)
                self.app.processEvents()
                self.assertTrue(palette.isHidden())
                self.assertTrue(panel.isVisible())
                self.assertTrue(panel.footer.isAncestorOf(trim.done_button))
                self.assertTrue(trim.done_button.isVisible())
                panel.title.setChecked(False)
                self.assertTrue(palette.isHidden())
                self.assertTrue(trim.done_button.isVisible())
                finish()
                self.app.processEvents()
                self.assertIsNone(manager.sketch_modifier)
                self.assertTrue(panel.isHidden())
                self.assertTrue(palette.isVisible())
                self.assertFalse(palette.title.isChecked())
                self.assertTrue(trim.isAncestorOf(trim.done_button))
        self.assertEqual(manager.stop_sketch_modifier.call_count, 2)

    def test_solid_wide_ribbon_fills_spare_width_without_displacing_pins(self):
        owner = self.workspace(2283)
        solid = owner.tool_tabs_widgets['solid']
        groups = solid.findChildren(RibbonGroup)
        for group in groups:
            group.configure_pins(False, 28)
        self.settle_ribbon()
        visible = [b for g in groups for b in g.ribbon_buttons() if b.isVisible()]
        self.assertGreater(len(visible), 40)
        self.assertEqual(len({b.icon().cacheKey() for b in visible}), len(visible))
        self.assertLess(solid.viewport().width() - groups[-1].geometry().right(), 24)
        for group in groups:
            self.assertTrue(all(b.isVisible() for b in group.buttons.values()))
            self.assertTrue(any(b.isVisible() for b in group.extra_buttons.values()))
        select = groups[-1]
        filters = select.commands['selection_filters']
        button = select.extra_buttons['selection_filters']
        self.assertIs(filters.property('ribbonControl'), button)
        self.assertFalse(select.pin_actions['selection_filters'].isChecked())
        with patch.object(owner, 'run_ribbon_command') as run:
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
            run.assert_called_once()
            self.assertIs(run.call_args.args[0], filters)

        owner.set_ribbon_action(filters, object())
        for width in (960, 620, 2283):
            owner.window.resize(width, 420)
            self.settle_ribbon()
            self.assertEqual(solid.horizontalScrollBar().maximum(), 0)
            if width < 1000:
                self.assertFalse(any(b.isVisible() for g in groups for b in g.extra_buttons.values()))
                self.assertIs(filters.property('ribbonControl'), select.label)
            else:
                self.assertIs(filters.property('ribbonControl'), button)
                self.assertTrue(button.property('currentTool'))

    def test_solid_wide_ribbon_respects_saved_empty_and_custom_panels(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'wide.ini')
            settings = QtCore.QSettings(path, QtCore.QSettings.IniFormat)
            settings.setValue('toolbar/solid/inspect', [])
            settings.setValue('toolbar/solid/construct', ['datum_point', 'plane'])
            owner = self.workspace(2560, settings)
            solid = owner.tool_tabs_widgets['solid']
            groups = {g.original_title: g for g in solid.findChildren(RibbonGroup)}
            self.settle_ribbon()
            self.assertFalse(groups['Inspect'].ribbon_buttons())
            self.assertEqual([b.tool_key for b in groups['Construct'].ribbon_buttons()], ['datum_point', 'plane'])
            group = groups['Assemble']
            original = [b.tool_key for b in group.ordered_buttons()]
            self.assertTrue(group.extra_buttons['joint_origin'].isVisible())
            self.assertFalse(settings.contains(group.settings_key))
            group.pin_actions['joint_origin'].setChecked(True)
            self.settle_ribbon()
            self.assertEqual(settings.value(group.settings_key), original + ['joint_origin'])
            self.assertFalse(group.extra_buttons)
            self.assertTrue(group.buttons['joint_origin'].isVisible())
            group.pin_actions['joint_origin'].setChecked(False)
            for width in (780, 2560):
                owner.window.resize(width, 420)
                self.settle_ribbon()
                self.assertEqual(settings.value(group.settings_key), original)
                self.assertNotIn('joint_origin', [b.tool_key for b in group.ribbon_buttons()])
                self.assertFalse(settings.contains('toolbar/solid/select'))

    def test_solid_panels_keep_menus_and_some_pins_when_narrow(self):
        owner = self.workspace(1600)
        solid = owner.tool_tabs_widgets['solid']
        overflow = solid.ribbon_overflow
        groups = solid.findChildren(RibbonGroup)
        titles = [group.label.property('groupTitle') for group in groups]
        self.assertEqual(titles, ['Create', 'Modify', 'Assemble', 'Configure', 'Construct', 'Inspect', 'Insert', 'Select'])
        self.assertTrue(all(not pin.isHidden() for group in groups for pin in group.buttons.values()))
        modify = groups[1]
        self.assertEqual(list(modify.buttons)[:2], ['press_pull', 'fillet_selected'])
        owner.window.resize(620, 420)
        self.app.processEvents()
        overflow.update()
        self.settle_ribbon()
        visible_groups = [group for group in groups if group.isVisible()]
        self.assertTrue(set(groups) - set(overflow.folded) == set(visible_groups))
        self.assertTrue(all(any(not pin.isHidden() for pin in group.buttons.values()) for group in visible_groups))
        for folded in overflow.folded:
            self.assertIn(overflow.panel_menus[folded].menuAction(), overflow.menu.actions())
            self.assertCountEqual(folded.commands.values(), panel_commands(overflow.panel_menus[folded]))
        self.assertEqual(solid.horizontalScrollBar().maximum(), 0)
        group = next(group for group in groups if any(button.isHidden() for button in group.buttons.values()))
        button = next(button for button in group.buttons.values() if button.isHidden())
        command = group.commands[button.tool_key]
        self.assertIn(command, panel_commands(group.menu))
        self.assertIs(command.property('ribbonControl'), group.label)
        owner.set_ribbon_action(command, object())
        self.assertTrue(group.label.property('currentTool'))
        self.assertIn(group.label.property('groupTitle').upper(), group.label.text())
        owner.window.resize(1600, 420)
        self.app.processEvents()
        overflow.update()
        self.assertIs(command.property('ribbonControl'), button)
        self.assertTrue(button.property('currentTool'))
        self.assertFalse(group.label.property('currentTool'))
        owner.window.resize(620, 420)
        self.app.processEvents()
        overflow.update()
        owner.set_ribbon_action(None)
        owner.window.resize(1600, 420)
        self.app.processEvents()
        overflow.update()
        self.assertFalse(button.property('currentTool'))

    def test_solid_wide_font_does_not_count_a_second_dropdown_arrow(self):
        owner = self.workspace(620)
        solid = owner.tool_tabs_widgets['solid']
        groups = solid.findChildren(RibbonGroup)
        # Reproduce the caption pressure seen on Linux without depending on
        # a particular workstation's default font, DPI, or native style.
        font = QtGui.QFont('DejaVu Sans')
        font.setPixelSize(14)
        for group in groups:
            group.label.setFont(font)
        self.settle_ribbon()
        solid.ribbon_overflow.update()
        self.settle_ribbon()
        visible = [group for group in groups if group not in solid.ribbon_overflow.folded]
        self.assertTrue(all(group.label.isVisible() for group in visible))
        self.assertTrue({'Create', 'Modify', 'Construct', 'Inspect'}
                        <= {group.label.property('groupTitle') for group in visible})
        for folded in solid.ribbon_overflow.folded:
            self.assertIn(solid.ribbon_overflow.panel_menus[folded].menuAction(),
                          solid.ribbon_overflow.menu.actions())
        for group in visible:
            self.assertTrue(any(button.isVisible() for button in group.buttons.values()))
            metrics = group.label.fontMetrics()
            self.assertGreaterEqual(group.label.width(), metrics.horizontalAdvance(group.label.text()) + 8)
            self.assertTrue(solid.viewport().rect().contains(
                QtCore.QRect(group.label.mapTo(solid.viewport(), QtCore.QPoint()), group.label.size())))
        self.assertEqual(solid.horizontalScrollBar().maximum(), 0)
        self.assertEqual(solid.verticalScrollBar().maximum(), 0)

    def test_ribbon_height_refits_when_a_caption_font_grows(self):
        owner = self.workspace(900)
        solid = owner.tool_tabs_widgets['solid']
        label = solid.findChildren(RibbonGroup)[0].label
        self.settle_ribbon()
        original_height = owner.tool_tabs.height()
        original_font = label.font()
        tall = QtGui.QFont(original_font)
        tall.setPixelSize(32)

        # The tab is already open and has a fixed height. A later font change
        # must refit the active contents without requiring a tab switch.
        label.setFont(tall)
        self.settle_ribbon()
        self.assertGreater(owner.tool_tabs.height(), original_height)
        self.assertTrue(solid.viewport().rect().contains(
            QtCore.QRect(label.mapTo(solid.viewport(), QtCore.QPoint()), label.size())))
        self.assertEqual(solid.verticalScrollBar().maximum(), 0)

        label.setFont(original_font)
        self.settle_ribbon()
        self.assertEqual(owner.tool_tabs.height(), original_height)
        self.assertEqual(solid.verticalScrollBar().maximum(), 0)

    def test_ribbon_row_options_pin_without_triggering_and_persist(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'toolbar.ini')
            settings = QtCore.QSettings(path, QtCore.QSettings.IniFormat)
            owner = self.workspace(900, settings)
            solid = owner.tool_tabs_widgets['solid']
            create = solid.findChildren(RibbonGroup)[0]
            box = create.commands['box']
            triggered = QtTest.QSignalSpy(box.triggered)
            self.assertNotIn('box', create.buttons)

            # Open using the caption keyboard path, then use the dots with a
            # real mouse click on the command row. This must not run Box.
            create.label.setFocus()
            QtTest.QTest.keyClick(create.label, QtCore.Qt.Key_Down)
            self.assertTrue(create.menu.isVisible())
            dots = create.menu.options_rect(box).center()
            QtTest.QTest.mouseMove(create.menu, dots)
            QtTest.QTest.mouseClick(create.menu, QtCore.Qt.LeftButton, pos=dots)
            options = QtWidgets.QApplication.activePopupWidget()
            self.assertIsNot(options, create.menu)
            self.assertIsInstance(options, QtWidgets.QMenu)
            pin = options.actions()[0]
            self.assertEqual(pin.text(), 'Pin to Toolbar')
            self.assertFalse(pin.isChecked())
            QtTest.QTest.mouseClick(options, QtCore.Qt.LeftButton, pos=options.actionGeometry(pin).center())
            self.app.processEvents()
            self.assertEqual(triggered.count(), 0)
            self.assertIn('box', create.buttons)
            self.assertEqual(settings.value('toolbar/solid/create')[-1], 'box')
            create.menu.close()

            restored = self.workspace(900, QtCore.QSettings(path, QtCore.QSettings.IniFormat))
            group = restored.tool_tabs_widgets['solid'].findChildren(RibbonGroup)[0]
            self.assertEqual(group.ordered_buttons()[-1].tool_key, 'box')
            QtTest.QTest.keyClick(group.label, QtCore.Qt.Key_Space)
            group.menu.setActiveAction(group.commands['box'])
            QtTest.QTest.keyClick(group.menu, QtCore.Qt.Key_F10, QtCore.Qt.ShiftModifier)
            options = QtWidgets.QApplication.activePopupWidget()
            self.assertIsNot(options, group.menu)
            self.assertTrue(options.actions()[0].isChecked())
            QtTest.QTest.keyClick(options, QtCore.Qt.Key_Down)
            QtTest.QTest.keyClick(options, QtCore.Qt.Key_Return)
            self.assertNotIn('box', group.buttons)
            group.menu.close()

    def test_ribbon_dots_open_exact_shortcut_without_triggering_model_tool(self):
        owner = self.workspace(width=900)
        owner.shortcut_registry = {'Extrude': (object(), 'E')}
        group = next(group for group in owner.tool_tabs_widgets['solid'].findChildren(RibbonGroup)
                     if 'extrude' in group.commands)
        action = group.commands['extrude']
        group.open_shortcut_settings = Mock()
        self.assertEqual(group.shortcut_for(action), 'Extrude')
        self.assertIsNone(group.shortcut_for(group.commands['box']))
        spy = QtTest.QSignalSpy(action.triggered)
        for menu in (group.menu, owner.tool_tabs_widgets['solid'].ribbon_overflow.panel_menus[group]):
            menu.popup(group.label.mapToGlobal(QtCore.QPoint(0, 0)))
            self.app.processEvents()
            point = menu.options_rect(action).center()
            QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, pos=point)
            options = QtWidgets.QApplication.activePopupWidget()
            self.assertIsNot(options, menu)
            change = next(row for row in options.actions() if row.text() == 'Change Keyboard Shortcut…')
            self.assertTrue(change.isVisible())
            QtTest.QTest.mouseClick(options, QtCore.Qt.LeftButton, pos=options.actionGeometry(change).center())
            self.app.processEvents()
            self.assertFalse(menu.isVisible())
        self.assertEqual(spy.count(), 0)
        self.assertEqual(group.open_shortcut_settings.call_args_list, [(('Extrude',), {}), (('Extrude',), {})])

    def test_arc_dots_assign_a_localized_shortcut_without_stealing_other_keys(self):
        from unittest.mock import patch
        from UI.main.preferences import PreferencesDialog, preference_values
        from UI.main.shell_language import ShellLanguage
        from test_shell_language_controls import _PrintingStub

        with tempfile.TemporaryDirectory() as folder:
            config = str(Path(folder) / 'shortcuts.ini')
            settings = QtCore.QSettings(config, QtCore.QSettings.IniFormat)
            owner = self.workspace(width=1160, settings=settings)
            owner.plotter = QtWidgets.QWidget(owner.window)
            owner.plotter.setGeometry(0, 80, 250, 160)
            owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
            owner.plotter.show()
            owner.shortcut_registry = {}
            owner.sketch_shortcuts = []
            owner.preferences = preference_values(settings)
            owner.shell_language = language = ShellLanguage(owner)
            self.addCleanup(self.app.removeEventFilter, language)
            language.configure('Russian', True)
            owner.register_sketch_tool_shortcuts()
            owner.action_manager.sketch_editing = True
            owner.action_manager.activate_curve_mode = Mock()
            owner.update_tool_state()
            owner.apply_preferences = lambda _settings, keys: owner.apply_shortcut_preferences(keys)

            sketch = owner.tool_tabs_widgets['sketch']
            create = next(group for group in sketch.findChildren(RibbonGroup) if 'curve' in group.commands)
            actions = create.commands
            names = ('Sketch: 3-Point Arc', 'Sketch: Center Point Arc', 'Sketch: Tangent Arc')
            for key, name in zip(('curve', 'center_arc', 'tangent_arc'), names):
                self.assertEqual(create.shortcut_for(actions[key]), name)
                shortcut, default = owner.shortcut_registry[name]
                self.assertEqual(default, '')
                self.assertTrue(shortcut.key().isEmpty())
            self.assertEqual(owner.shortcut_registry['Sketch: Line'][1], 'L')

            dialogs = []
            def focus_preferences(name):
                with patch('UI.main.slicer_preferences.SlicerPreferencesPage', _PrintingStub):
                    dialog = PreferencesDialog(owner)
                self.addCleanup(dialog.close)
                self.assertTrue(dialog.focus_shortcut(name))
                dialogs.append(dialog)

            create.open_shortcut_settings = focus_preferences
            arc = next(action.menu() for action in create.menu.actions() if action.text() == 'Дуга')
            action = actions['tangent_arc']
            spy = QtTest.QSignalSpy(action.triggered)
            arc.popup(create.label.mapToGlobal(QtCore.QPoint(0, 0)))
            self.app.processEvents()
            QtTest.QTest.mouseClick(arc, QtCore.Qt.LeftButton, pos=arc.options_rect(action).center())
            options = QtWidgets.QApplication.activePopupWidget()
            self.assertIsNot(options, arc)
            change = next(row for row in options.actions() if row.data() == names[-1])
            QtTest.QTest.mouseClick(options, QtCore.Qt.LeftButton, pos=options.actionGeometry(change).center())
            self.app.processEvents()
            self.assertEqual(spy.count(), 0)
            self.assertFalse(arc.isVisible())
            dialog, = dialogs
            table = dialog._shortcut_table
            self.assertEqual([table.item(i, 0).text() for i in range(table.rowCount()) if not table.isRowHidden(i)],
                             ['Эскиз: Касательная дуга'])
            field = dialog.key_fields[names[-1]]
            field.setKeySequence(QtGui.QKeySequence('L'))
            self.assertFalse(dialog.apply())
            self.assertIn('Sketch: Line', dialog.message.text())
            field.setKeySequence(QtGui.QKeySequence('Ctrl+8'))
            self.assertTrue(dialog.apply())
            dialog.close()
            settings.sync()
            reopened = QtCore.QSettings(config, QtCore.QSettings.IniFormat)
            self.assertEqual(reopened.value('shortcuts/' + names[-1]), 'Ctrl+8')
            self.assertEqual(action.property('shortcutLabel'),
                             QtGui.QKeySequence('Ctrl+8').toString(QtGui.QKeySequence.NativeText))

            owner.window.activateWindow()
            owner.plotter.setFocus()
            self.settle_ribbon()
            QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_8, QtCore.Qt.ControlModifier)
            self.assertEqual(spy.count(), 1)
            owner.action_manager.activate_curve_mode.assert_called_once_with(tangent=True)
            owner.action_manager.sketch_editing = False
            owner.update_tool_state()
            QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_8, QtCore.Qt.ControlModifier)
            self.assertEqual(spy.count(), 1)

    def test_more_popup_keeps_folded_panels_and_highlights_an_active_command(self):
        # Run the native popup test in its own Qt session. A clean baseline
        # also aborts when changing the Data Panel layout after hundreds of
        # headless VTK/Qt tests in the same process.
        result = subprocess.run([sys.executable, __file__, '--overflow-popup'],
                                capture_output=True, text=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def check_more_popup(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = QtCore.QSettings(str(Path(folder.name) / 'layout.ini'), QtCore.QSettings.IniFormat)
        settings.setValue('layout/data_panel_width', 560)
        settings.setValue('layout/data_panel_visible', True)
        owner = self.workspace(940, settings)
        solid = owner.tool_tabs_widgets['solid']
        overflow = solid.ribbon_overflow
        QtTest.QTest.qWait(30)
        self.assertTrue(owner.data_panel.isVisible())
        self.assertEqual(owner.data_panel.width(), min(560, owner.data_panel.width_limit()))
        self.assertTrue(overflow.button.isVisible())
        folded = overflow.folded
        self.assertTrue(folded)
        submenus = [overflow.panel_menus[group] for group in folded]
        self.assertEqual(overflow.menu.actions(), [menu.menuAction() for menu in submenus])
        self.assertIsNot(submenus[-1], folded[-1].menu)
        active = next(iter(folded[-1].commands.values()))
        owner.set_ribbon_action(active, object())
        self.assertTrue(overflow.button.property('currentTool'))
        self.assertIn(active.text(), overflow.button.toolTip())
        QtTest.QTest.keyClick(overflow.button, QtCore.Qt.Key_Down)
        self.assertTrue(overflow.menu.isVisible())
        self.assertIn(active, panel_commands(submenus[-1]))
        overflow.menu.setActiveAction(submenus[-1].menuAction())
        QtTest.QTest.keyClick(overflow.menu, QtCore.Qt.Key_Right)
        self.assertTrue(submenus[-1].isVisible())
        owner.data_panel_toggle.setChecked(False)
        # The native popup and ribbon layout settle on separate event-loop
        # turns. Wait for the transition, not an arbitrary 30 ms CI deadline.
        for _ in range(40):
            if not (submenus[-1].isVisible() or overflow.menu.isVisible() or overflow.button.isVisible()):
                break
            QtTest.QTest.qWait(25)
        self.assertFalse(submenus[-1].isVisible())
        self.assertFalse(overflow.menu.isVisible())
        self.assertFalse(overflow.button.isVisible())
        self.assertTrue(active.property('ribbonControl').property('currentTool'))
        owner.set_ribbon_action(None)
        self.assertFalse(active.property('ribbonControl').property('currentTool'))

    def test_reorder_only_targets_visible_pins(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QtCore.QSettings(str(Path(directory) / 'toolbar.ini'), QtCore.QSettings.IniFormat)
            owner = self.workspace(650, settings)
            create = owner.tool_tabs_widgets['solid'].findChildren(RibbonGroup)[0]
            self.settle_ribbon()
            before = create.ordered_buttons()
            visible = [button for button in before if button.isVisible()]
            self.assertGreaterEqual(len(visible), 2)
            self.assertLess(len(visible), len(before))
            first, last = visible[0], visible[-1]
            point = last.geometry().center() + QtCore.QPoint(2, 0)
            create.begin_reorder(first)
            create.preview_reorder(first, point)
            self.assertFalse(create.drop_indicator.isHidden())
            create.finish_reorder(first, point)
            ordered = create.ordered_buttons()
            self.assertEqual(ordered, before[1:len(visible)] + [first] + before[len(visible):])
            self.assertEqual(settings.value('toolbar/solid/create'), [b.tool_key for b in ordered])
            self.assertTrue(create.drop_indicator.isHidden())

    def test_file_menu_and_document_tabs_stay_in_application_bar(self):
        owner = self.workspace()
        file_button = owner.window.findChild(QtWidgets.QToolButton, 'fileMenuButton')
        self.assertEqual(file_button.toolButtonStyle(), QtCore.Qt.ToolButtonIconOnly)
        self.assertIs(file_button.menu(), owner.file_menu)
        self.assertTrue(owner.file_menu.actions())
        self.assertEqual(owner.document_tabs.objectName(), 'documentTabs')

    def test_document_strip_fills_space_and_neutral_icons_follow_the_theme(self):
        owner = self.workspace(1050)
        tabs = owner.document_tabs
        tabs.addTab('Model A')
        tabs.addTab('Model B')
        self.settle_ribbon()
        self.assertGreater(tabs.tabRect(0).united(tabs.tabRect(1)).width(), tabs.width() - 12)

        def colors(icon):
            image = icon.pixmap(QtCore.QSize(32, 32)).toImage()
            return [image.pixelColor(x, y) for x in range(image.width()) for y in range(image.height())
                    if image.pixelColor(x, y).alpha() >= 224]

        solid = owner.tool_tabs_widgets['solid']
        create = solid.findChildren(RibbonGroup)[0]
        light = colors(owner.home_button.icon())
        self.assertTrue(light)
        self.assertTrue(all(c.red() == c.green() == c.blue() for c in light))
        self.assertTrue(any(c.saturation() > 0 for c in colors(create.buttons['extrude'].icon())))
        light_ink = min(c.lightness() for c in light)
        apply_theme(owner.window, dark=True)
        self.assertGreater(min(c.lightness() for c in colors(owner.home_button.icon())), light_ink + 64)
        self.assertTrue(any(c.saturation() > 0 for c in colors(create.buttons['extrude'].icon())))

    def test_toggling_viewcube_reanchors_the_sketch_palette(self):
        owner, viewport, cube, panel, palette = self.sketch_panels()
        panel.navigation_size = lambda: (0, 0) if cube.isHidden() else (cube.width() + 8, cube.height() + 8)
        palette.reposition()
        below_cube = palette.y()
        owner.toggle_view_cube()
        self.assertEqual(palette.y(), 12)
        owner.toggle_view_cube()
        self.assertEqual(palette.y(), below_cube)

    def test_workspace_picker_stays_separate_from_scroll_and_tracks_context(self):
        owner = self.workspace(670)
        menu = owner.workspace_switcher.menu()
        owner.refresh_workspace_menu()
        self.assertEqual([(a.text(), a.isChecked(), a.isEnabled()) for a in menu.actions() if not a.isSeparator()],
                         [('Solid', True, True), ('3D Printing', False, True)])
        for key in ('surface', 'mesh', 'sheet_metal', 'plastic', 'manage', 'utilities'):
            self.assertTrue(owner.tool_tabs.isTabVisible(owner.tool_tabs.indexOf(owner.tool_tabs_widgets[key])))
        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['mesh'])
        owner.refresh_workspace_menu()
        self.assertEqual([(a.text(), a.isChecked()) for a in menu.actions() if not a.isSeparator()],
                         [('Solid', False), ('3D Printing', False)])
        menu.actions()[0].trigger()
        self.assertIs(owner.tool_tabs.currentWidget(), owner.tool_tabs_widgets['solid'])
        self.assertIsNone(owner.tool_tabs.cornerWidget(QtCore.Qt.TopLeftCorner))
        self.assertIs(owner.workspace_switcher.parentWidget(), owner.workspace_ribbon)
        owner.action_manager.sketch_editing = True
        owner.update_tool_state()
        owner.refresh_workspace_menu()
        self.assertEqual([(a.text(), a.isChecked(), a.isEnabled()) for a in menu.actions() if not a.isSeparator()],
                         [('Solid', False, True), ('3D Printing', False, False)])
        menu.ensurePolished()
        self.assertTrue(all(not action.icon().isNull() and menu.actionGeometry(action).height() >= 40
                            for action in menu.actions()))
        menu.actions()[0].trigger()
        self.assertIs(owner.tool_tabs.currentWidget(), owner.tool_tabs_widgets['solid'])
        self.assertIsNone(owner.tool_tabs.cornerWidget(QtCore.Qt.TopRightCorner))
        self.assertGreater(owner.tool_tabs.width(), owner.workspace_switcher.width())

    def test_icon_only_ribbon_can_enable_command_names_without_losing_pins(self):
        owner = self.workspace(1050)
        solid = owner.tool_tabs_widgets['solid']
        group = solid.findChildren(RibbonGroup)[0]
        extrude = group.buttons['extrude']
        self.assertEqual(extrude.toolButtonStyle(), QtCore.Qt.ToolButtonIconOnly)
        self.assertEqual(extrude.accessibleName(), 'Extrude')
        self.assertIn('Extrude', extrude.toolTip())
        owner.preferences = {'ribbon_labels': True, 'icon_size': 34}
        owner.configure_ribbon_pins()
        self.app.processEvents()
        self.assertEqual(extrude.toolButtonStyle(), QtCore.Qt.ToolButtonTextUnderIcon)
        self.assertEqual(extrude.iconSize(), QtCore.QSize(34, 34))
        self.assertIs(group.buttons['extrude'], extrude)
        owner.preferences['ribbon_labels'] = False
        owner.configure_ribbon_pins()
        self.assertEqual(extrude.toolButtonStyle(), QtCore.Qt.ToolButtonIconOnly)

    def test_constraint_ribbon_uses_reference_order_and_compact_command_menu(self):
        owner = self.workspace(1600)
        sketch = owner.tool_tabs_widgets['sketch']
        group = next(group for group in sketch.findChildren(RibbonGroup)
                     if group.label.property('groupTitle') == 'Constraints')
        expected = ['horizontal_vertical', 'coincident', 'tangent', 'equal', 'parallel', 'perpendicular',
                    'fixed', 'midpoint', 'concentric', 'collinear', 'symmetric', 'curvature', 'polygon']
        keys = ['constraint_' + mode for mode in expected]
        self.assertEqual(list(group.buttons), keys)
        self.assertEqual(group.menu.objectName(), 'constraintCommandMenu')
        rows = [action for action in group.menu.actions() if action.property('toolKey')]
        self.assertEqual([action.property('toolKey') for action in rows], keys)
        self.assertEqual(rows[0].text(), 'Horizontal/Vertical')
        self.assertIn('common axis', group.commands['constraint_symmetric'].toolTip())
        self.assertEqual(group.label.objectName(), 'constraintRibbonCaption')
        group.menu.popup(group.label.mapToGlobal(group.label.rect().bottomLeft()))
        self.addCleanup(group.menu.hide)
        self.settle_ribbon()
        self.assertTrue(group.label.property('popupOpen'))
        self.assertLessEqual(group.menu.actionGeometry(rows[0]).height(), 26)
        group.menu._show_constraint_help(group.commands['constraint_symmetric'])
        self.assertTrue(group.menu._help.isVisible())
        self.assertIn('common axis', group.menu._help.text())
        group.menu.hide()
        self.settle_ribbon()
        self.assertFalse(group.label.property('popupOpen'))
        self.assertFalse(group.menu._help.isVisible())


    def test_expanded_geometry_help_attaches_to_actual_workspace_actions(self):
        from UI.main.ribbon_help import ribbon_help_html
        from UI.main.ribbon_help_geometry import DIAGRAMS, HELP
        from UI.main.shell_language import ShellLanguage

        owner=self.workspace(width=1400)
        language=ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter,language)
        for locale,i in (('Russian',1),('English',0)):
            language.configure(locale,True)
            self.settle_ribbon()
            for key in DIAGRAMS:
                with self.subTest(key=key,locale=locale):
                    action=owner.command_actions[key]
                    self.assertEqual(action.property('toolKey'),key)
                    markup=ribbon_help_html(action,locale,1)
                    document=QtGui.QTextDocument()
                    document.setHtml(markup)
                    self.assertIn(HELP[key][i],document.toPlainText())
                    self.assertIn(action.text().replace('&',''),document.toPlainText())
        # Solid, Sketch, Sheet and Surface share the same help mechanism.
        # Confirm both visible pinned and overflow representations actually
        # refer to the correct localized command, not a generic icon.
        for workspace,key in (('solid','revolve'),('sketch','center_rectangle'),
                              ('sheet_metal','sheet_hem'),('surface','surface_thicken')):
            tab=owner.tool_tabs_widgets[workspace]
            group=next(group for group in tab.findChildren(RibbonGroup) if key in group.commands)
            self.assertIs(group.commands[key],owner.command_actions[key])
            self.assertTrue(group.commands[key].property('toolKey'))


if __name__ == '__main__':
    if sys.argv[1:] == ['--overflow-popup']:
        unittest.main(argv=[sys.argv[0], 'WorkspaceRibbonTest.check_more_popup'])
    else:
        unittest.main()
