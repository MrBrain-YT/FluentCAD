"""Opt-in X11 integration: drag an actual Qt swatch onto a rendered CAD face."""

import ctypes
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from test_body_appearance import model
from UI.main.appearance_dialog import COLOR_ROLE, AppearanceDialog
from UI.main.content import LayoutManager
from UI.model.body_appearance import resolve_body_appearances
from UI.model.snapshot import load_snapshot, save_snapshot


class LocalPointer:
    def __init__(self):
        x11 = self.x11 = ctypes.CDLL('libX11.so.6')
        xtst = self.xtst = ctypes.CDLL('libXtst.so.6')
        x11.XOpenDisplay.argtypes = (ctypes.c_char_p,)
        x11.XOpenDisplay.restype = ctypes.c_void_p
        for name in ('XFlush', 'XCloseDisplay'):
            getattr(x11, name).argtypes = (ctypes.c_void_p,)
        xtst.XTestFakeButtonEvent.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong)
        self.display = x11.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError('No isolated test X11 display.')
        self.pressed = False

    def button(self, pressed):
        if not self.xtst.XTestFakeButtonEvent(self.display, 1, pressed, 0):
            raise RuntimeError('X11 test pointer button event failed.')
        self.pressed = pressed
        self.x11.XFlush(self.display)

    def close(self):
        if self.pressed:
            self.button(False)
        self.x11.XCloseDisplay(self.display)


class NativeAppearanceDragTest(TestCase):
    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native pointer test requires an explicitly isolated X11 display.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Requires an X11 Qt viewport.')
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.folder = folder
        preferences = QtCore.QSettings(str(folder / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.window = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=preferences):
            self.view = LayoutManager(self.window, central)
        self.window.setCentralWidget(central)
        self.window.resize(1000, 630)
        self.window.show()
        self.view.set_theme('dark')
        self.graph, self.part = model()
        self.manager = self.view.action_manager
        self.plotter = self.view.plotter
        self.browser = self.view.model_browser
        self.addCleanup(self.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.view.recovery.timer.stop)
        self.addCleanup(self.reject_panel)
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.plotter.camera_position = [(4., 0., 35.), (4., 0., 0.), (0., 1., 0.)]
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 8.
        self.plotter.reset_camera_clipping_range()
        self.app.processEvents()
        self.plotter.render()
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)

    def reject_panel(self):
        dialog = getattr(self.view, 'active_operation_dialog', None)
        if isinstance(dialog, AppearanceDialog):
            dialog.reject()

    def top_faces(self):
        return [next(index for index, face in enumerate(self.part.faces())
                     if face.normal_at().Z > .99 and any(face.is_same(side) for side in body.faces()))
                for body in self.part.solids()]

    def screen_face(self, index):
        return self.screen_world(self.part.faces()[index].center())

    def screen_world(self, point):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*tuple(point), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        w, h = self.plotter.ren_win.GetSize()
        local = QtCore.QPoint(round(x * self.plotter.width() / w),
                              round((h - 1 - y) * self.plotter.height() / h))
        self.assertTrue(self.plotter.rect().contains(local))
        self.assertTrue(self.plotter.isVisible())
        return self.plotter.mapToGlobal(local)

    def drag_swatch(self, dialog, face, *, expected=None, browser_item=None):
        swatches = dialog.library
        swatch = next(swatches.item(index) for index in range(swatches.count())
                      if swatches.item(index).data(COLOR_ROLE) == '#b62f3f')
        dialog.search.setText('#b62f3f')
        swatches.scrollToItem(swatch)
        self.app.processEvents()
        scroll = self.view.operation_scroll
        visible = swatches.viewport().mapTo(scroll.widget(), swatches.visualItemRect(swatch).center())
        scroll.ensureVisible(visible.x(), visible.y(), 0, 30)
        self.app.processEvents()
        source = swatches.viewport().mapToGlobal(swatches.visualItemRect(swatch).center())
        if browser_item is None:
            destination = self.screen_face(face)
            surface = self.plotter
        else:
            self.browser.scrollToItem(browser_item)
            self.app.processEvents()
            area = self.browser.visualItemRect(browser_item)
            surface = self.browser.viewport()
            destination = surface.mapToGlobal(QtCore.QPoint(area.left() + 76, area.center().y()))
        self.assertIs(self.app.widgetAt(source), swatches.viewport())
        self.assertIs(self.app.widgetAt(destination), surface)
        QtGui.QCursor.setPos(source)
        QtTest.QTest.qWait(60)
        self.pointer.button(True)
        QtTest.QTest.qWait(90)
        highlights = []
        QtCore.QTimer.singleShot(50, lambda: QtGui.QCursor.setPos(source + QtCore.QPoint(23, 0)))
        QtCore.QTimer.singleShot(210, lambda: QtGui.QCursor.setPos(destination))
        QtCore.QTimer.singleShot(350, lambda: QtGui.QCursor.setPos(destination + QtCore.QPoint(2, 1)))
        QtCore.QTimer.singleShot(490, lambda: highlights.append(dialog.drop_outline_faces))
        QtCore.QTimer.singleShot(620, lambda: self.pointer.button(False))
        QtTest.QTest.qWait(850)
        highlighted = {face} if expected is None else expected
        self.assertEqual(highlights, [frozenset(highlighted)])
        self.assertFalse(dialog.drop_outline_faces)
        self.assertFalse(self.pointer.pressed)
        return swatch.data(COLOR_ROLE)

    def test_drag_feedback_paints_only_visible_target_and_done_persists_the_face(self):
        target, other = self.top_faces()
        self.assertTrue(self.view.open_appearance([('face', other)]))
        dialog = self.view.active_operation_dialog
        self.assertIsInstance(dialog, AppearanceDialog)
        self.assertEqual(dialog.targets, {other})
        self.app.processEvents()
        color = self.drag_swatch(dialog, target)
        self.assertEqual(dialog.targets, {target})
        self.assertFalse(self.browser.face_appearance_snapshot())
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), {target: color})
        self.assertTrue(dialog.step_preview())
        self.assertFalse(dialog.faces)
        self.assertTrue(dialog.step_preview(redo=True))
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), {target: color})
        dialog.accept()
        records = self.browser.face_appearance_snapshot()
        self.assertEqual(self.browser.face_appearance_index().resolve(records), {target: color})
        self.assertFalse(self.browser.body_appearance_snapshot())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())
        filename = self.folder / 'Appearance face drag.fcad'
        save_snapshot(filename, self.manager.current_part, [], [], feature_graph=self.graph,
                      view={'face_appearances': records})
        archived = load_snapshot(filename, include_view=True)[-1]
        self.assertEqual(archived['face_appearances'], records)

    def test_drag_on_a_hidden_face_does_not_fall_back_to_the_selected_body(self):
        target, other = self.top_faces()
        self.browser.set_object_visibility({('body', 0): False})
        self.assertIn(0, self.browser.hidden_bodies)
        self.assertTrue(self.view.open_appearance([('face', other)]))
        dialog = self.view.active_operation_dialog
        self.assertIsInstance(dialog, AppearanceDialog)
        self.assertEqual(dialog.targets, {other})
        self.drag_swatch(dialog, target, expected=set())
        self.assertEqual(dialog.targets, {other})
        self.assertFalse(dialog.faces)
        self.assertFalse(dialog.preview_history.can_undo)
        dialog.accept()
        self.assertFalse(self.browser.face_appearance_snapshot())
        self.assertFalse(self.browser.body_appearance_snapshot())

    def test_cancel_drops_preview_and_reinstates_viewport_drop_flags(self):
        target, other = self.top_faces()
        drops = self.plotter.acceptDrops()
        self.assertTrue(self.view.open_appearance([('face', other)]))
        dialog = self.view.active_operation_dialog
        self.assertTrue(self.plotter.acceptDrops())
        color = self.drag_swatch(dialog, target)
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), {target: color})
        dialog.reject()
        self.assertEqual(self.plotter.acceptDrops(), drops)
        self.assertFalse(self.browser.face_appearance_snapshot())
        self.assertFalse(self.browser.body_appearance_snapshot())

    def test_a_face_hidden_after_multiselect_neither_highlights_nor_blocks_the_visible_drop(self):
        target, other = self.top_faces()
        self.assertTrue(self.view.open_appearance([('face', target), ('face', other)]))
        dialog = self.view.active_operation_dialog
        self.assertEqual(dialog.targets, {target, other})
        self.browser.set_object_visibility({('body', 1): False})
        self.assertIn(1, self.browser.hidden_bodies)
        color = self.drag_swatch(dialog, target)
        self.assertEqual(dialog.targets, {target})
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), {target: color})
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_index().resolve(self.browser.face_appearance_snapshot()),
                         {target: color})

    def test_drag_onto_a_selected_face_keeps_the_whole_visible_selection(self):
        target, other = self.top_faces()
        faces = {target, other}
        self.assertTrue(self.view.open_appearance([('face', face) for face in faces]))
        dialog = self.view.active_operation_dialog
        color = self.drag_swatch(dialog, target, expected=faces)
        self.assertEqual(dialog.targets, faces)
        self.assertEqual(self.browser.face_appearance_index().resolve(dialog.faces), dict.fromkeys(faces, color))
        dialog.accept()
        stored = self.browser.face_appearance_snapshot()
        self.assertEqual(self.browser.face_appearance_index().resolve(stored), dict.fromkeys(faces, color))


    def paired_scope(self):
        from test_native_material_drag import NativePhysicalMaterialDragTest

        return NativePhysicalMaterialDragTest.material_component(self)

    def paired_faces(self):
        return {face for body in (0, 1) for face in self.manager.solid_body_face_ids(body)}

    def resolved_body_colors(self, records):
        names = self.graph.body_names[self.graph.latest_solid_id]
        return resolve_body_appearances(records, self.part.solids(), names)

    def test_native_component_swatch_only_paints_owned_bodies_and_preserves_face_override(self):
        occurrence = self.paired_scope()
        copper = {'name': 'Copper', 'density_kg_m3': 8960.}
        self.graph = self.graph.edit_body_material([0], copper)
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.part = self.graph.latest_solid
        self.plotter.render()
        target, overridden, _ = self.top_faces()
        records = self.browser.face_appearance_index().edit([], {overridden}, '#123456')
        self.browser.finish_appearance_preview(faces=records)
        self.assertTrue(self.view.open_appearance([('component', occurrence)]))
        dialog = self.view.active_operation_dialog
        self.assertEqual(dialog.scope.currentIndex(), 2)
        self.assertEqual(dialog.targets, {occurrence})
        self.assertEqual(dialog.targets_label.text(), 'Paired fixture')
        self.assertFalse(dialog.face_outline.GetPickable())
        color = self.drag_swatch(dialog, target, expected=self.paired_faces())
        expected = {0: color, 1: color}
        self.assertEqual(self.resolved_body_colors(dialog.draft), expected)
        self.assertEqual(dialog.faces, records)
        self.assertFalse(self.browser.body_appearance_snapshot())
        self.assertTrue(dialog.step_preview())
        self.assertFalse(dialog.draft)
        self.assertTrue(dialog.step_preview(redo=True))
        self.assertEqual(self.resolved_body_colors(dialog.draft), expected)
        dialog.accept()
        bodies = self.browser.body_appearance_snapshot()
        self.assertEqual(self.resolved_body_colors(bodies), expected)
        self.assertEqual(self.browser.face_appearance_snapshot(), records)
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual([self.graph.body_material(i) for i in range(3)], [copper, None, None])
        filename = self.folder / 'Paired fixture appearance.fcad'
        save_snapshot(filename, self.part, [], [], feature_graph=self.graph,
                      view={'body_appearances': bodies, 'face_appearances': records})
        archived = load_snapshot(filename, include_view=True)[-1]
        self.assertEqual(archived['body_appearances'], bodies)
        self.assertEqual(archived['face_appearances'], records)

    def test_unowned_and_partly_hidden_hits_never_paint_selected_component(self):
        occurrence = self.paired_scope()
        target, _, outside = self.top_faces()
        self.assertTrue(self.view.open_appearance([('component', occurrence)]))
        dialog = self.view.active_operation_dialog
        self.drag_swatch(dialog, outside, expected=set())
        self.browser.set_object_visibility({('body', 1): False})
        self.assertIsNone(dialog.face_outline)
        self.assertFalse(dialog.apply_button.isEnabled())
        self.drag_swatch(dialog, target, expected=set())
        self.assertEqual(dialog.targets, {occurrence})
        self.assertFalse(dialog.preview_history.can_undo)
        dialog.accept()
        self.assertFalse(self.browser.body_appearance_snapshot())

    def test_late_hidden_member_blocks_done_even_after_switch_to_bodies(self):
        occurrence = self.paired_scope()
        self.assertTrue(self.view.open_appearance([('component', occurrence)]))
        dialog = self.view.active_operation_dialog
        dialog.color.setText('#123456')
        self.assertTrue(dialog.apply_color())
        dialog.scope.setCurrentIndex(0)
        self.browser.set_object_visibility({('body', 1): False})
        dialog.accept()
        self.assertIs(self.view.active_operation_dialog, dialog)
        self.assertIn('Show all bodies', dialog.message.text())
        self.assertFalse(self.browser.body_appearance_snapshot())
        self.assertTrue(dialog.step_preview())
        self.assertFalse(dialog.step_preview(redo=True))
        dialog.accept()
        self.assertFalse(self.browser.body_appearance_snapshot())

    def test_browser_row_context_opens_group_and_native_drop_can_be_cancelled(self):
        occurrence = self.paired_scope()
        row = self.browser.object_rows['component', occurrence]
        menu = self.browser._component_placement_menu(row)
        appearance = next(action for action in menu.actions() if action.text() == 'Appearance…')
        self.assertTrue(appearance.isEnabled())
        appearance.trigger()
        dialog = self.view.active_operation_dialog
        self.assertIsInstance(dialog, AppearanceDialog)
        self.assertEqual(dialog.targets, {occurrence})
        color = self.drag_swatch(dialog, None, expected=self.paired_faces(), browser_item=row)
        self.assertEqual(self.resolved_body_colors(dialog.draft), {0: color, 1: color})
        dialog.reject()
        self.assertFalse(self.browser.body_appearance_snapshot())
        self.assertFalse(self.browser.face_appearance_snapshot())

    def install_linked_pair(self):
        from test_component_appearance_scope import paired_occurrences

        graph, _, _, original, linked = paired_occurrences()
        self.graph, self.part = graph, graph.latest_solid
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.plotter.render()
        return original, linked

    def test_native_component_drag_paints_linked_copies_without_painting_the_shared_source(self):
        original, linked = self.install_linked_pair()
        self.assertTrue(self.view.open_appearance([('component', original)]))
        dialog = self.view.active_operation_dialog
        dialog.color.setText('#153049')
        self.assertTrue(dialog.apply_color())
        linked_faces = {face for index in (3, 4) for face in self.manager.solid_body_face_ids(index)}
        color = self.drag_swatch(dialog, self.top_faces()[3], expected=linked_faces)
        self.assertEqual(dialog.targets, {linked})
        self.assertEqual(self.resolved_body_colors(dialog.draft),
                         {0: '#153049', 1: '#153049', 3: color, 4: color})
        self.assertEqual(len(dialog.preview_history.current.groups), 2)
        dialog.accept()
        self.assertEqual(self.resolved_body_colors(self.browser.body_appearance_snapshot()),
                         {0: '#153049', 1: '#153049', 3: color, 4: color})
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_hidden_link_member_does_not_route_swatch_to_source_or_selected_group(self):
        original, linked = self.install_linked_pair()
        self.assertTrue(self.view.open_appearance([('component', original)]))
        dialog = self.view.active_operation_dialog
        self.browser.set_object_visibility({('body', 4): False})
        self.drag_swatch(dialog, self.top_faces()[3], expected=set())
        self.assertEqual(dialog.targets, {original})
        self.assertFalse(dialog.preview_history.can_undo)
        dialog.reject()
        self.assertFalse(self.browser.body_appearance_snapshot())
        linked_row = self.browser.object_rows['component', linked]
        menu = self.browser._component_placement_menu(linked_row)
        appearance = next(action for action in menu.actions() if action.text() == 'Appearance…')
        self.assertFalse(appearance.isEnabled())

    def override_fixture(self):
        from UI.model.appearance_palette import new_swatch_id
        from UI.model.body_appearance import edit_body_appearances

        target, neighbor = self.top_faces()
        asset = new_swatch_id()
        palette = [{'id': asset, 'name': 'Independent paint', 'color': '#913b21'}]
        index = self.browser.face_appearance_index()
        faces = index.edit([], {target}, '#913b21', swatch=asset)
        faces = index.edit(faces, {neighbor}, '#16767e')
        faces = index.edit_pattern(faces, {target}, {'kind': 'grid', 'pitch_mm': 2.,
                                                   'angle_deg': 12., 'strength': 40})
        names = self.graph.body_names[self.graph.latest_solid_id]
        bodies = edit_body_appearances([], self.part.solids(), names, {0}, '#abc123', opacity=70)
        self.browser.finish_appearance_preview(bodies=bodies, faces=faces, palette=palette)
        self.plotter.render()
        return target, neighbor, faces, bodies, palette

    def face_menu(self, face):
        from UI.main.scene_context_menu import build_scene_context_menu

        self.manager.scene_priority = 'face'
        point = self.plotter.mapFromGlobal(self.screen_face(face))
        context = build_scene_context_menu(self.view, point).context
        self.addCleanup(context.deleteLater)
        return context

    def test_context_remove_full_face_override_previews_then_keeps_inherited_style(self):
        target, neighbor, original, bodies, palette = self.override_fixture()
        context = self.face_menu(target)
        action = next(row for row in context.actions() if row.text() == 'Remove Appearance Override…')
        action.trigger()
        dialog = self.view.active_operation_dialog
        self.assertIsInstance(dialog, AppearanceDialog)
        self.assertEqual(dialog.targets, {target})
        self.assertEqual(set(self.browser.face_appearance_index().resolve_styles(dialog.faces)), {neighbor})
        self.assertEqual(self.browser.face_appearance_snapshot(), original)
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.faces, original)
        self.assertTrue(dialog.step_preview(redo=True))
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_index().resolve(self.browser.face_appearance_snapshot()),
                         {neighbor: '#16767e'})
        self.assertEqual(self.browser.body_appearance_snapshot(), bodies)
        self.assertEqual(self.browser.appearance_palette_snapshot(), palette)
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertNotIn('Remove Appearance Override…', [row.text() for row in self.face_menu(target).actions()])

    def test_context_remove_full_face_override_cancel_and_late_hide_are_non_destructive(self):
        target, _, original, bodies, palette = self.override_fixture()
        action = next(row for row in self.face_menu(target).actions() if row.text() == 'Remove Appearance Override…')
        action.trigger()
        dialog = self.view.active_operation_dialog
        dialog.scope.setCurrentIndex(0)
        self.browser.set_object_visibility({('body', 0): False})
        dialog.accept()
        self.assertIs(self.view.active_operation_dialog, dialog)
        self.assertIn('Show all reviewed faces', dialog.message.text())
        self.assertEqual(self.browser.face_appearance_snapshot(), original)
        dialog.reject()
        self.assertEqual(self.browser.face_appearance_snapshot(), original)
        self.assertEqual(self.browser.body_appearance_snapshot(), bodies)
        self.assertEqual(self.browser.appearance_palette_snapshot(), palette)

    def test_open_context_remove_does_not_delete_an_override_changed_after_the_pick(self):
        target, _, original, _, palette = self.override_fixture()
        action = next(row for row in self.face_menu(target).actions() if row.text() == 'Remove Appearance Override…')
        changed = self.browser.face_appearance_index().edit(original, {target}, '#ddee11')
        self.browser.finish_appearance_preview(faces=changed)
        action.trigger()
        self.assertIsNone(getattr(self.view, 'active_operation_dialog', None))
        self.assertEqual(self.browser.face_appearance_snapshot(), changed)
        self.assertEqual(self.browser.appearance_palette_snapshot(), palette)

    def test_body_browser_override_reset_keeps_opacity_and_all_face_overrides(self):
        _, _, faces, bodies, palette = self.override_fixture()
        browser = self.browser
        menu = browser._object_menu(browser.object_rows['body', 0])
        self.addCleanup(menu.deleteLater)
        action = next(row for row in menu.actions() if row.text() == 'Remove Appearance Override…')
        action.trigger()
        dialog = self.view.active_operation_dialog
        self.assertIsInstance(dialog, AppearanceDialog)
        self.assertEqual(dialog.targets, {0})
        self.assertEqual(dialog.draft, [{'body': dialog.names[0], 'opacity': 70}])
        self.assertEqual(browser.body_appearance_snapshot(), bodies)
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.draft, bodies)
        self.assertTrue(dialog.step_preview(redo=True))
        dialog.accept()
        self.assertEqual(browser.body_appearance_snapshot(), [{'body': dialog.names[0], 'opacity': 70}])
        self.assertEqual(browser.face_appearance_snapshot(), faces)
        self.assertEqual(browser.appearance_palette_snapshot(), palette)

    def test_component_browser_reset_clears_only_linked_members_and_checks_the_entire_group(self):
        from UI.model.body_appearance import edit_body_appearances
        original, linked = self.install_linked_pair()
        graph, part = self.graph, self.part
        names = graph.body_names[graph.latest_solid_id]
        entries = edit_body_appearances([], part.solids(), names, {0, 1}, '#115522')
        entries = edit_body_appearances(entries, part.solids(), names, {3}, '#cc1133')
        self.browser.finish_appearance_preview(bodies=entries)

        def opening():
            menu = self.browser._component_placement_menu(self.browser.object_rows['component', linked])
            self.addCleanup(menu.deleteLater)
            next(row for row in menu.actions() if row.text() == 'Remove Appearance Override…').trigger()
            return self.view.active_operation_dialog

        dialog = opening()
        self.assertEqual(dialog.targets, {linked})
        self.assertEqual(self.resolved_body_colors(dialog.draft), {0: '#115522', 1: '#115522'})
        self.assertEqual(len(dialog.preview_history.current.groups), 1)
        self.browser.set_object_visibility({('body', 4): False})  # unpainted group member
        dialog.accept()
        self.assertIs(self.view.active_operation_dialog, dialog)
        dialog.reject()
        self.assertEqual(self.browser.body_appearance_snapshot(), entries)
        self.browser.set_object_visibility({('body', 4): True})
        dialog = opening()
        dialog.accept()
        self.assertEqual(self.resolved_body_colors(self.browser.body_appearance_snapshot()),
                         {0: '#115522', 1: '#115522'})
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertNotEqual(original, linked)

    def test_body_viewport_remove_menu_refuses_stale_local_color(self):
        from UI.main.scene_context_menu import build_scene_context_menu
        target, _, _, bodies, _ = self.override_fixture()
        self.manager.scene_priority = 'body'
        point = self.plotter.mapFromGlobal(self.screen_face(target))
        menu = build_scene_context_menu(self.view, point).context
        self.addCleanup(menu.deleteLater)
        action = next(row for row in menu.actions() if row.text() == 'Remove Appearance Override…')
        self.browser.finish_appearance_preview(bodies=[{**bodies[0], 'color': '#ddee11'}])
        action.trigger()
        self.assertIsNone(getattr(self.view, 'active_operation_dialog', None))
        self.assertEqual(self.browser.body_appearance_snapshot()[0]['color'], '#ddee11')

    def texture_controls_action(self, face):
        return next(row for row in self.face_menu(face).actions() if row.text() == 'Texture Map Controls…')

    def test_procedural_texture_controls_seed_existing_values_and_keep_geometry_untouched(self):
        target, neighbor, _, bodies, palette = self.override_fixture()
        index = self.browser.face_appearance_index()
        settings = {'kind': 'stripes', 'pitch_mm': 2.731, 'angle_deg': 31., 'strength': 43,
                    'offset_x_mm': .125, 'offset_y_mm': -.4}
        records = index.edit_pattern(self.browser.face_appearance_snapshot(), {target}, settings)
        self.browser.finish_appearance_preview(faces=records)
        self.texture_controls_action(target).trigger()
        dialog = self.view.active_operation_dialog
        self.assertEqual(dialog.targets, {target})
        self.assertTrue(dialog.pattern_editor.isVisible())
        self.assertEqual(dialog.pattern_editor.settings(), settings)
        self.assertFalse(dialog.image_pattern_editor.isVisible())
        dialog.pattern_editor.angle.setValue(48.)
        self.assertTrue(dialog._apply_procedural_pattern(dialog.pattern_editor.settings()))
        self.assertEqual(index.resolve_styles(dialog.faces)[target]['pattern'], {**settings, 'angle_deg': 48.})
        self.assertEqual(index.resolve_styles(dialog.faces)[neighbor], index.resolve_styles(records)[neighbor])
        self.assertEqual(self.browser.face_appearance_snapshot(), records)
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.faces, records)
        self.assertTrue(dialog.step_preview(redo=True))
        dialog.accept()
        self.assertEqual(index.resolve_styles(self.browser.face_appearance_snapshot())[target]['pattern']['angle_deg'], 48.)
        self.assertEqual(self.browser.body_appearance_snapshot(), bodies)
        self.assertEqual(self.browser.appearance_palette_snapshot(), palette)
        self.assertIs(self.manager.current_part, self.part)
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_image_texture_controls_resume_image_and_late_hidden_face_stops_commit(self):
        from test_face_image_texture import _source_image
        from UI.model.planar_image_pattern import image_pattern, import_face_image

        target, _ = self.top_faces()
        source = self.folder / 'texture context fixture.png'
        _source_image(source)
        settings = image_pattern(import_face_image(source), width=2.37, x=.25, y=-.3, angle=15.)
        source.unlink()
        index = self.browser.face_appearance_index()
        records = index.edit_pattern([], {target}, settings)
        self.browser.finish_appearance_preview(faces=records)
        self.texture_controls_action(target).trigger()
        dialog = self.view.active_operation_dialog
        self.assertTrue(dialog.image_pattern_editor.isVisible())
        self.assertFalse(dialog.pattern_editor.isVisible())
        self.assertEqual(dialog.image_pattern_editor.settings(), settings)
        dialog.image_pattern_editor.rotation.setValue(43.)
        self.assertTrue(dialog._apply_image_pattern(dialog.image_pattern_editor.settings()))
        self.assertEqual(index.resolve_styles(dialog.faces)[target]['pattern']['angle_deg'], 43.)
        self.browser.set_object_visibility({('body', 0): False})
        dialog.accept()
        self.assertIs(self.view.active_operation_dialog, dialog)
        self.assertIn('Show all reviewed faces', dialog.message.text())
        self.assertEqual(self.browser.face_appearance_snapshot(), records)
        dialog.reject()
        self.assertEqual(self.browser.face_appearance_snapshot(), records)

    def test_texture_controls_stale_context_action_never_replaces_new_recipe(self):
        target, neighbor, records, _, _ = self.override_fixture()
        self.assertNotIn('Texture Map Controls…', [row.text() for row in self.face_menu(neighbor).actions()])
        action = self.texture_controls_action(target)
        index = self.browser.face_appearance_index()
        updated = index.edit_pattern(records, {target}, {'kind': 'grid', 'pitch_mm': 3.,
                                                         'angle_deg': 8., 'strength': 50})
        self.browser.finish_appearance_preview(faces=updated)
        action.trigger()
        self.assertIsNone(getattr(self.view, 'active_operation_dialog', None))
        self.assertEqual(self.browser.face_appearance_snapshot(), updated)

    def click_texture_world(self, point):
        position = self.screen_world(point)
        self.assertIs(self.app.widgetAt(position), self.plotter)
        QtGui.QCursor.setPos(position)
        QtTest.QTest.qWait(50)
        self.pointer.button(True)
        QtTest.QTest.qWait(60)
        self.pointer.button(False)
        QtTest.QTest.qWait(90)

    def test_native_procedural_repeat_fits_two_points_and_keeps_only_the_reviewed_face(self):
        from UI.model.texture_placement import chart_anchor

        target, neighbor, records, bodies, palette = self.override_fixture()
        self.texture_controls_action(target).trigger()
        dialog = self.view.active_operation_dialog
        editor = dialog.pattern_editor
        self.assertTrue(editor.fit_on_face.isEnabled())
        center = tuple(self.part.faces()[target].center())
        first = (center[0] - .8, center[1] - .65, center[2])
        second = (center[0] + .85, center[1] + .5, center[2])
        frame = self.browser.face_appearance_index().pattern_frame(target)
        a, b = [chart_anchor(frame, point).chart for point in (first, second)]
        editor.fit_on_face.click()
        self.click_texture_world(first)
        marker = dialog.texture_placement.marker
        self.assertIsNotNone(marker)
        self.assertFalse(marker.GetPickable())
        self.assertFalse(marker.GetUseBounds())
        self.assertEqual(dialog.faces, records)
        self.click_texture_world(tuple(self.part.faces()[neighbor].center()))
        self.assertIs(dialog.texture_placement.marker, marker)
        self.assertIn('selected face', editor.message.text())
        self.click_texture_world(second)
        self.assertIsNone(dialog.texture_placement.draft)
        self.assertNotIn('texture_placement_first_point', self.plotter.actors)
        pitch, angle = math.hypot(b[0] - a[0], b[1] - a[1]), math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        settings = editor.settings()
        self.assertAlmostEqual(settings['pitch_mm'], pitch, delta=.12)
        self.assertAlmostEqual(settings['angle_deg'], angle, delta=4.)
        self.assertAlmostEqual(settings['offset_x_mm'], a[0], delta=.08)
        self.assertAlmostEqual(settings['offset_y_mm'], a[1], delta=.08)
        self.assertEqual(dialog.faces, records)
        editor.request_preview()
        index = self.browser.face_appearance_index()
        self.assertEqual(index.resolve_styles(dialog.faces)[target]['pattern'], settings)
        self.assertEqual(index.resolve_styles(dialog.faces)[neighbor], index.resolve_styles(records)[neighbor])
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.faces, records)
        self.assertTrue(dialog.step_preview(redo=True))
        dialog.accept()
        self.assertEqual(index.resolve_styles(self.browser.face_appearance_snapshot())[target]['pattern'], settings)
        self.assertEqual(self.browser.body_appearance_snapshot(), bodies)
        self.assertEqual(self.browser.appearance_palette_snapshot(), palette)
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_native_procedural_repeat_pick_is_cancelled_if_editor_settings_change(self):
        target, _, records, _, _ = self.override_fixture()
        self.texture_controls_action(target).trigger()
        dialog = self.view.active_operation_dialog
        editor = dialog.pattern_editor
        center = tuple(self.part.faces()[target].center())
        editor.fit_on_face.click()
        self.click_texture_world(center)
        self.assertIsNotNone(dialog.texture_placement.marker)
        editor.pitch.setValue(editor.pitch.value() * 1.25)
        self.click_texture_world((center[0] + .7, center[1], center[2]))
        self.assertIsNone(dialog.texture_placement.draft)
        self.assertIsNone(dialog.texture_placement.marker)
        self.assertIn('pattern settings changed', editor.message.text())
        self.assertEqual(dialog.faces, records)
        dialog.reject()
        self.assertEqual(self.browser.face_appearance_snapshot(), records)

    def test_align_and_origin_controls_preserve_preset_procedural_pitch(self):
        from UI.model.texture_placement import chart_anchor

        target, neighbor, records, bodies, _ = self.override_fixture()
        self.texture_controls_action(target).trigger()
        dialog = self.view.active_operation_dialog
        editor = dialog.pattern_editor
        center = tuple(self.part.faces()[target].center())
        a = (center[0] - .55, center[1] - .7, center[2])
        b = (center[0] + .55, center[1] + .7, center[2])
        phase = (center[0] - .6, center[1] + .4, center[2])
        before = editor.settings()
        editor.align_on_face.click()
        self.click_texture_world(a)
        self.assertIsNotNone(dialog.texture_placement.marker)
        self.click_texture_world(b)
        aligned = editor.settings()
        self.assertEqual(aligned['pitch_mm'], before['pitch_mm'])
        self.assertNotEqual(aligned['angle_deg'], before['angle_deg'])
        self.assertIsNone(dialog.texture_placement.marker)
        editor.anchor_on_face.click()
        self.click_texture_world(phase)
        final = editor.settings()
        self.assertIsNone(dialog.texture_placement.draft)
        self.assertEqual(final['pitch_mm'], aligned['pitch_mm'])
        self.assertEqual(final['angle_deg'], aligned['angle_deg'])
        self.assertEqual(final['strength'], before['strength'])
        chart = self.browser.face_appearance_index().pattern_frame(target)
        x, y = chart_anchor(chart, phase).chart
        self.assertAlmostEqual(final['offset_x_mm'], x, delta=.08)
        self.assertAlmostEqual(final['offset_y_mm'], y, delta=.08)
        self.assertEqual(dialog.faces, records)
        editor.request_preview()
        index = self.browser.face_appearance_index()
        self.assertEqual(index.resolve_styles(dialog.faces)[target]['pattern'], final)
        self.assertEqual(index.resolve_styles(dialog.faces)[neighbor], index.resolve_styles(records)[neighbor])
        dialog.accept()
        self.assertEqual(index.resolve_styles(self.browser.face_appearance_snapshot())[target]['pattern'], final)
        self.assertEqual(self.browser.body_appearance_snapshot(), bodies)
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_escape_discards_unfinished_alignment_without_discarding_the_appearance_panel(self):
        target, _, records, _, _ = self.override_fixture()
        self.texture_controls_action(target).trigger()
        dialog = self.view.active_operation_dialog
        editor = dialog.pattern_editor
        initial = editor.settings()
        editor.align_on_face.click()
        self.click_texture_world(tuple(self.part.faces()[target].center()))
        self.assertIsNotNone(dialog.texture_placement.marker)
        self.view.cancel_selection()
        self.assertIs(self.view.active_operation_dialog, dialog)
        self.assertIsNone(dialog.texture_placement.draft)
        self.assertNotIn('texture_placement_first_point', self.plotter.actors)
        self.assertEqual(editor.settings(), initial)
        self.assertEqual(dialog.faces, records)
        dialog.reject()

    def choose_native_aligned_texture(self, dialog, present=True, *, mode='copy_aligned', expected_route=None):
        from UI.main.texture_assignment_review import TextureAssignmentReview

        observed, details = [], []
        timer = QtCore.QTimer(interval=25)
        timeout = QtCore.QTimer(singleShot=True, interval=3500)

        def inspect():
            panel = self.view.panel_inputs.active_dialog
            if not isinstance(panel, TextureAssignmentReview):
                return
            timer.stop()
            panel.table.setCurrentItem(panel.table.topLevelItem(0))
            available = panel.actions[mode].isEnabled()
            observed.append(available)
            details.append(panel.detail.text())
            if available and present:
                panel.actions[mode].click()
            else:
                panel.reject()

        def cancel():
            panel = self.view.panel_inputs.active_dialog
            if isinstance(panel, TextureAssignmentReview):
                panel.reject()

        timer.timeout.connect(inspect)
        timeout.timeout.connect(cancel)
        timer.start()
        timeout.start()
        try:
            self.assertEqual(dialog._review_texture_assignments(), present)
        finally:
            timer.stop()
            timeout.stop()
        self.assertEqual(observed, [present])
        if expected_route is not None:
            self.assertIn(expected_route, details[0])

    def test_aligned_texture_copy_joins_world_phase_on_separate_visible_bodies(self):
        from UI.model.face_appearance import validate_face_appearances

        first, second = self.top_faces()
        graph, part = self.graph, self.part
        index = self.browser.face_appearance_index()
        seeded = index.edit([], {second}, '#336699', finish={'roughness': 47, 'metalness': 12})
        pattern = {'kind': 'grid', 'pitch_mm': 2.314, 'angle_deg': 37., 'strength': 51,
                   'offset_x_mm': .82, 'offset_y_mm': .215}
        initial = index.edit_pattern(seeded, {first}, pattern)
        self.browser.finish_appearance_preview(faces=initial)
        self.assertTrue(self.view.open_appearance([('face', second)]))
        dialog = self.view.active_operation_dialog
        self.choose_native_aligned_texture(dialog)
        current = index.resolve_styles(dialog.faces)
        mapped = current[second]['pattern']
        self.assertEqual(current[first]['pattern'], pattern)
        self.assertEqual(mapped['pitch_mm'], pattern['pitch_mm'])
        self.assertAlmostEqual(mapped['angle_deg'], pattern['angle_deg'], places=12)
        xyz = []

        for face, recipe in ((first, pattern), (second, mapped)):
            frame = index.pattern_frame(face)
            xyz.append(tuple(origin + recipe['offset_x_mm'] * u + recipe['offset_y_mm'] * v
                             for origin, u, v in zip(frame.origin, frame.across, frame.along, strict=True)))
        for original, copied in zip(*xyz, strict=True):
            self.assertAlmostEqual(original, copied, places=9)
        self.assertEqual({name: value for name, value in current[second].items() if name != 'pattern'},
                         index.resolve_styles(seeded)[second])
        self.assertEqual(self.browser.face_appearance_snapshot(), initial)
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.faces, initial)
        self.assertTrue(dialog.step_preview(redo=True))
        expected = validate_face_appearances(dialog.faces)
        self.browser.set_object_visibility({('body', 0): False})
        dialog.accept()
        self.assertIs(self.view.active_operation_dialog, dialog)
        self.assertEqual(self.browser.face_appearance_snapshot(), initial)
        self.browser.set_object_visibility({('body', 0): True})
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_snapshot(), expected)
        self.assertIs(self.manager.current_part, part)
        self.assertIs(self.manager.parametric_graph, graph)

    def test_aligned_texture_copy_declines_hidden_source_even_when_target_is_visible(self):
        first, second = self.top_faces()
        index = self.browser.face_appearance_index()
        initial = index.edit_pattern([], {first}, {'kind': 'stripes', 'pitch_mm': 2.5,
                                                   'angle_deg': 17., 'strength': 31})
        self.browser.finish_appearance_preview(faces=initial)
        self.browser.set_object_visibility({('body', 0): False})
        self.assertTrue(self.view.open_appearance([('face', second)]))
        dialog = self.view.active_operation_dialog
        self.choose_native_aligned_texture(dialog, present=False)
        self.assertEqual(dialog.faces, initial)
        self.assertFalse(dialog.preview_history.can_undo)
        dialog.reject()
        self.assertEqual(self.browser.face_appearance_snapshot(), initial)

    def aligned_texture_batch_fixture(self):
        from UI.model.feature_graph import Feature

        node = Feature.create('Third bracket', 'primitive',
                              {'type': 'box', 'dimensions': [3, 4, 5], 'position': [4, 5, 0]},
                              self.graph.latest_solid_id)
        graph = self.graph.inserting(len(self.graph.features), [node])
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.graph, self.part = graph, graph.latest_solid
        self.plotter.render()
        source, first, second = self.top_faces()
        index = self.browser.face_appearance_index()
        colors = index.edit([], (first, second), '#3976ac')
        entries = index.edit_pattern(colors, (source,), {'kind': 'stripes', 'pitch_mm': 2.713,
                                                         'angle_deg': 29., 'strength': 67})
        self.browser.finish_appearance_preview(faces=entries)
        self.assertTrue(self.view.open_appearance([('face', first), ('face', second)]))
        return self.view.active_operation_dialog, index, entries, source, first, second

    def test_aligned_batch_updates_two_native_targets_in_one_undo(self):
        dialog, index, original, source, first, second = self.aligned_texture_batch_fixture()
        self.choose_native_aligned_texture(dialog)
        states = index.resolve_styles(dialog.faces)
        self.assertTrue(all(states[face]['pattern']['pitch_mm'] == 2.713 for face in (source, first, second)))
        self.assertEqual(index.resolve(dialog.faces), {first: '#3976ac', second: '#3976ac'})
        self.assertEqual(self.browser.face_appearance_snapshot(), original)
        self.assertEqual(len(dialog.preview_history.current.texture_edits), 3)
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.faces, original)
        self.assertFalse(dialog.preview_history.can_undo)
        self.assertTrue(dialog.step_preview(redo=True))
        accepted = dialog.faces
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_snapshot(), accepted)
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_aligned_batch_refuses_hidden_target_without_copying_to_visible_target(self):
        dialog, index, original, source, first, second = self.aligned_texture_batch_fixture()
        self.browser.set_object_visibility({('body', index.owners[second]): False})
        self.choose_native_aligned_texture(dialog, present=False)
        self.assertFalse(dialog.preview_history.can_undo)
        self.assertEqual(dialog.faces, original)
        self.assertNotIn('pattern', index.resolve_styles(dialog.faces)[first])
        self.assertIn('pattern', index.resolve_styles(dialog.faces)[source])
        dialog.reject()
        self.assertEqual(self.browser.face_appearance_snapshot(), original)

    def test_fold_texture_action_keeps_pattern_coordinates_on_a_native_hinge(self):
        import numpy as np
        from UI.model.fold_texture_transfer import straight_fold_edge

        face_top = self.top_faces()[0]
        body = self.part.solids()[0]
        faces = self.part.faces()
        face_side = next(i for i, face in enumerate(faces) if face.normal_at().X > .99
                         and any(face.is_same(side) for side in body.faces()))
        self.plotter.camera_position = [(18., 12., 27.), (0., 0., 1.), (0., 0., 1.)]
        self.plotter.reset_camera_clipping_range()
        index = self.browser.face_appearance_index()
        color = index.edit([], (face_side,), '#5e3412', finish={'roughness': 42, 'metalness': 7})
        seed = {'kind': 'grid', 'pitch_mm': 3.713, 'angle_deg': 29., 'strength': 44}
        original = index.edit_pattern(color, (face_top,), seed)
        self.browser.finish_appearance_preview(faces=original)
        self.assertTrue(self.view.open_appearance([('face', face_side)]))
        dialog = self.view.active_operation_dialog
        self.choose_native_aligned_texture(dialog, mode='copy_fold')
        styles = index.resolve_styles(dialog.faces)
        self.assertEqual(styles[face_top]['pattern'], seed)
        actual = styles[face_side]['pattern']
        self.assertEqual(actual['pitch_mm'], seed['pitch_mm'])
        self.assertEqual(styles[face_side]['color'], '#5e3412')
        self.assertEqual(styles[face_side]['finish'], {'roughness': 42, 'metalness': 7})
        line = straight_fold_edge(faces[face_top], faces[face_side])
        points = np.array([line[0] + (line[1] - line[0]) * sample for sample in (.15, .33, .65, .88)])
        pairs = []
        for face, recipe in ((face_top, seed), (face_side, actual)):
            st = index.pattern_frame(face).project(points)
            st -= (recipe.get('offset_x_mm', 0.), recipe.get('offset_y_mm', 0.))
            angle = math.radians(recipe['angle_deg'])
            pairs.append(st @ np.array(((math.cos(angle), -math.sin(angle)), (math.sin(angle), math.cos(angle)))))
        np.testing.assert_allclose(*pairs, atol=2.e-9, rtol=0.)
        self.assertEqual(self.browser.face_appearance_snapshot(), original)
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.faces, original)
        self.assertTrue(dialog.step_preview(redo=True))
        stored = dialog.faces
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_snapshot(), stored)
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_fold_texture_action_declines_coplanar_faces_on_unconnected_bodies(self):
        first, second = self.top_faces()
        index = self.browser.face_appearance_index()
        original = index.edit_pattern([], (first,), {'kind': 'grid', 'pitch_mm': 2.,
                                                     'angle_deg': 29., 'strength': 64})
        self.browser.finish_appearance_preview(faces=original)
        self.assertTrue(self.view.open_appearance([('face', second)]))
        dialog = self.view.active_operation_dialog
        self.choose_native_aligned_texture(dialog, present=False, mode='copy_fold')
        self.assertEqual(dialog.faces, original)
        self.assertFalse(dialog.preview_history.can_undo)
        dialog.reject()

    def fold_chain_fixture(self):
        def on_first_body(normal):
            solid = self.part.solids()[0]
            return next(i for i, face in enumerate(self.part.faces())
                        if tuple(face.normal_at()) == normal and any(face.is_same(side) for side in solid.faces()))

        source = on_first_body((0., 0., 1.))
        side = on_first_body((1., 0., 0.))
        bottom = on_first_body((0., 0., -1.))
        branch = on_first_body((0., 1., 0.))
        index = self.browser.face_appearance_index()
        seed = index.edit([], (side, bottom), '#2a5977')
        pattern = {'kind': 'grid', 'pitch_mm': 2.371, 'angle_deg': 49., 'strength': 68}
        entries = index.edit_pattern(seed, (source,), pattern)
        self.browser.finish_appearance_preview(faces=entries)
        return index, entries, source, side, bottom, branch

    def test_fold_chain_modal_lists_exact_path_and_commits_two_folds_as_one_undo(self):
        index, entries, source, side, bottom, _ = self.fold_chain_fixture()
        self.assertTrue(self.view.open_appearance([('face', bottom), ('face', side)]))
        dialog = self.view.active_operation_dialog
        route = ' → '.join(dialog._texture_face_label(face) for face in (source, side, bottom))
        self.choose_native_aligned_texture(dialog, mode='copy_fold_chain', expected_route=route)
        self.assertEqual(len(dialog.preview_history.current.texture_edits), 3)
        painted = index.resolve_styles(dialog.faces)
        self.assertEqual(set(painted), {source, side, bottom})
        self.assertEqual([painted[face]['pattern']['pitch_mm'] for face in (side, bottom)], [2.371, 2.371])
        self.assertNotEqual(painted[bottom]['pattern']['angle_deg'], painted[source]['pattern']['angle_deg'])
        self.assertEqual(index.resolve(dialog.faces), {side: '#2a5977', bottom: '#2a5977'})
        self.assertEqual(self.browser.face_appearance_snapshot(), entries)
        self.assertTrue(dialog.step_preview())
        self.assertEqual(dialog.faces, entries)
        self.assertFalse(dialog.preview_history.can_undo)
        self.assertTrue(dialog.step_preview(redo=True))
        self.browser.set_object_visibility({('body', 0): False})
        dialog.accept()
        self.assertIs(self.view.active_operation_dialog, dialog)
        self.assertEqual(self.browser.face_appearance_snapshot(), entries)
        self.browser.set_object_visibility({('body', 0): True})
        result = dialog.faces
        dialog.accept()
        self.assertEqual(self.browser.face_appearance_snapshot(), result)
        self.assertIs(self.manager.parametric_graph, self.graph)

    def test_fold_chain_modal_does_not_copy_any_face_when_selection_branches(self):
        _, entries, _, side, bottom, branch = self.fold_chain_fixture()
        self.assertTrue(self.view.open_appearance([('face', side), ('face', bottom), ('face', branch)]))
        dialog = self.view.active_operation_dialog
        self.choose_native_aligned_texture(dialog, present=False, mode='copy_fold_chain')
        self.assertFalse(dialog.preview_history.can_undo)
        self.assertEqual(dialog.faces, entries)
        dialog.reject()
        self.assertEqual(self.browser.face_appearance_snapshot(), entries)

    def test_fold_chain_preview_overlays_exact_two_hinges_then_clears_on_deselect_and_hide(self):
        import numpy as np
        from UI.main.fold_route_overlay import FoldRouteOverlay
        from UI.main.texture_assignment_review import TextureAssignmentReview
        from UI.model.fold_texture_chain import fold_route_segments

        index, entries, source, side, bottom, _ = self.fold_chain_fixture()
        self.assertTrue(self.view.open_appearance([('face', bottom), ('face', side)]))
        dialog = self.view.active_operation_dialog
        actor_name = FoldRouteOverlay.ACTOR_NAME
        observed, geometry = [], []
        pulse = QtCore.QTimer(interval=20)
        timeout = QtCore.QTimer(singleShot=True, interval=3200)

        def inspect():
            picker = self.view.panel_inputs.active_dialog
            if not isinstance(picker, TextureAssignmentReview):
                return
            pulse.stop()
            item = picker.table.topLevelItem(0)
            observed.append(actor_name in self.plotter.actors)
            picker.table.setCurrentItem(item)
            actor = self.plotter.actors.get(actor_name)
            if actor is not None:
                mesh = actor.mapper.dataset
                observed.extend((mesh.n_lines, bool(actor.GetPickable()), bool(actor.GetUseBounds())))
                geometry.append(np.array(mesh.points, copy=True))
            picker.table.clearSelection()
            observed.append(actor_name in self.plotter.actors)
            item.setSelected(True)
            observed.append(actor_name in self.plotter.actors)
            self.browser.set_object_visibility({('body', 0): False})
            observed.append(actor_name in self.plotter.actors)
            observed.append(picker.actions['copy_fold_chain'].isEnabled())
            self.browser.set_object_visibility({('body', 0): True})
            observed.append(actor_name in self.plotter.actors)
            observed.append(picker.actions['copy_fold_chain'].isEnabled())
            picker.reject()

        def stop():
            picker = self.view.panel_inputs.active_dialog
            if isinstance(picker, TextureAssignmentReview):
                picker.reject()

        pulse.timeout.connect(inspect)
        timeout.timeout.connect(stop)
        pulse.start()
        timeout.start()
        try:
            self.assertFalse(dialog._review_texture_assignments())
        finally:
            pulse.stop()
            timeout.stop()
        self.assertEqual(observed, [False, 2, False, False, False, True, False, False, True, True])
        expected = np.asarray(fold_route_segments(index, (source, side, bottom))).reshape(-1, 3)
        np.testing.assert_allclose(geometry[0], expected, atol=1.e-12, rtol=0.)
        self.assertNotIn(actor_name, self.plotter.actors)
        self.assertEqual(self.browser.face_appearance_snapshot(), entries)
        self.assertFalse(dialog.preview_history.can_undo)
        dialog.reject()
