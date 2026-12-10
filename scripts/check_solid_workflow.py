"""End-to-end Solid Design verification with Qt input and actual CAD documents.

Run from source with a working desktop OpenGL context. On a headless test
runner --interaction-only exercises the same input/document/geometry paths
without treating the embedded render window as visual evidence.
"""
import argparse
import math
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def run(args, scratch):
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    import vtk
    from UI.main.content import LayoutManager
    from UI.main.marking_menu import EAST, NORTH_EAST, SOUTH
    from UI.main.ribbon_group import RibbonGroup

    QtCore.QSettings.setDefaultFormat(QtCore.QSettings.IniFormat)
    QtCore.QSettings.setPath(QtCore.QSettings.IniFormat, QtCore.QSettings.UserScope, str(scratch / 'settings'))
    if args.interaction_only:
        vtk.vtkObject.GlobalWarningDisplayOff()
    app = QtWidgets.QApplication([])
    app.setStyle('Fusion')
    output = Path(args.output).resolve() if args.output else scratch / 'models'
    output.mkdir(parents=True, exist_ok=True)
    if any((output / name).exists() for name in ('Audit-Bracket.fcad', 'Audit-Second.fcad')):
        raise RuntimeError('Choose an output directory without the two audit projects.')
    window=QtWidgets.QMainWindow()
    central=QtWidgets.QWidget()
    l=LayoutManager(window,central); window.setCentralWidget(central)
    l.set_theme('dark' if args.dark else 'light')
    l.recovery.directory = scratch / "recovery"
    window.resize(args.width, args.height)
    window.show()
    app.processEvents()
    m=l.action_manager
    capture_dir = Path(args.menu_captures).resolve() if args.menu_captures else None
    if capture_dir:
        capture_dir.mkdir(parents=True, exist_ok=True)

    def capture_menu(name, popup):
        if capture_dir:
            assert popup.grab().save(str(capture_dir / f'{name}.png'))

    def capture_shell(name):
        if capture_dir:
            frame = l.workspace_ribbon
            bottom = frame.mapTo(central, frame.rect().bottomLeft()).y() + 1
            assert central.grab(QtCore.QRect(0, 0, central.width(), bottom)).save(str(capture_dir / f'{name}.png'))

    def rmb(*steps, at=None):
        target = at if at is not None else l.plotter.rect().center()
        right = QtCore.Qt.RightButton
        QtTest.QTest.mousePress(l.plotter, right, pos=target)
        for dx, dy in steps[:-1]:
            QtTest.QTest.mouseMove(l.plotter, target + QtCore.QPoint(dx, dy))
        end = target + QtCore.QPoint(*steps[-1]) if steps else target
        QtTest.QTest.mouseRelease(l.plotter, right, pos=end)
        app.processEvents()
        return l.marking_gesture.popup

    def info(*x): print(*x,flush=True)
    def process(): app.processEvents()
    def pos(world):
        ren=l.plotter.renderer
        ren.SetWorldPoint(*world,1.)
        ren.WorldToDisplay()
        x,y=ren.GetDisplayPoint()[:2]
        width,height=l.plotter.ren_win.GetSize()
        return QtCore.QPoint(round(x*l.plotter.width()/width),round((height-1-y)*l.plotter.height()/height))
    def click(world, mods=QtCore.Qt.NoModifier):
        target=pos(world)
        QtTest.QTest.mouseMove(l.plotter,target)
        QtTest.QTest.mouseClick(l.plotter,QtCore.Qt.LeftButton,mods,target)
        process()
    def key(k, mods=QtCore.Qt.NoModifier):
        window.activateWindow()
        l.plotter.setFocus()
        process()
        QtTest.QTest.keyClick(l.plotter,k, mods)
        process()
    def latest():
        return [(e.kind,e.name) for e in m.parametric_graph.features] if m.parametric_graph else None
    def audit_solid_ribbon():
        solid = l.tool_tabs_widgets['solid']
        assert l.tool_tabs.currentWidget() is solid
        groups = solid.findChildren(RibbonGroup)
        assert [group.label.property('groupTitle') for group in groups] == [
            'Create', 'Modify', 'Construct', 'Inspect', 'Select']
        create, modify, *_ = groups
        QtTest.QTest.qWait(15)
        assert all(group.isVisible() for group in groups)
        assert all(any(button.isVisible() for button in group.buttons.values()) for group in groups)
        assert solid.horizontalScrollBar().maximum() == 0
        assert create.buttons['sketch'].isVisible() and modify.buttons['press_pull'].isVisible()

        def hover_pin_command():
            # Native menu via the caption's mouse route, separate from its
            # keyboard route for invoking an operation later in the audit.
            box = create.commands['box']
            dots = create.menu.options_rect(box).center()
            QtTest.QTest.mouseMove(create.menu, dots)
            capture_menu('ribbon-create-menu', create.menu)
            QtTest.QTest.mouseClick(create.menu, QtCore.Qt.LeftButton, pos=dots)
            popup = QtWidgets.QApplication.activePopupWidget()
            assert popup is not create.menu and isinstance(popup, QtWidgets.QMenu)
            capture_menu('ribbon-pin-options', popup)
            option = popup.actions()[0]
            assert option.text() == 'Pin to Toolbar' and not option.isChecked()
            QtTest.QTest.mouseClick(popup, QtCore.Qt.LeftButton, pos=popup.actionGeometry(option).center())
            create.menu.close()
            audit_result.append(True)

        audit_result = []
        QtCore.QTimer.singleShot(50, hover_pin_command)
        QtCore.QTimer.singleShot(800, create.menu.close)
        QtTest.QTest.mouseClick(create.label, QtCore.Qt.LeftButton)
        assert audit_result
        assert m.current_part is None and getattr(l, 'active_operation_dialog', None) is None
        assert l.settings.value('toolbar/solid/create')[-1] == 'box'
        pins = [button.tool_key for button in create.ordered_buttons()]
        wide = max(1420, args.width)
        window.resize(wide, args.height)
        QtTest.QTest.qWait(20)
        assert create.buttons['box'].isVisible()
        window.resize(args.width, args.height)
        QtTest.QTest.qWait(70)
        assert pins == [button.tool_key for button in create.ordered_buttons()]
        assert solid.horizontalScrollBar().maximum() == 0, (solid.viewport().width(), solid.widget().minimumSizeHint(), solid.horizontalScrollBar().maximum())
        info('Solid ribbon visible pins', [[b.tool_key for b in g.ordered_buttons() if b.isVisible()] for g in groups])
        return create

    try:
        info('startup',window.size(),l.plotter.size(),l.plotter.devicePixelRatioF())
        if capture_dir:
            assert l.documents.start.isHidden() and not l.home_button.isChecked()
            l.home_button.click()
            process()
            assert l.documents.start.isVisible() and l.home_button.isChecked()
            l.home_button.click()
            process()
            assert l.documents.start.isHidden() and not l.home_button.isChecked()
            old_document = l.documents.current
            l.new_document_button.click()
            process()
            assert l.document_tabs.count() == 2 and l.documents.current is not old_document
            l.document_tabs.moveTab(1, 0)
            assert l.documents.index == 0 and l.documents.documents[1] is old_document
            capture_shell('shell-design')
            key(QtCore.Qt.Key_W, QtCore.Qt.ControlModifier)
            assert l.document_tabs.count() == 1 and l.documents.current is old_document
            if l.documents.start.isVisible():
                l.home_button.click()
                process()
        solid_create = audit_solid_ribbon() if args.ribbon_audit else None
        design = rmb()
        assert design is not None and design.isVisible() and not design.second
        assert design.radial_buttons[False, NORTH_EAST].isEnabled()
        if capture_dir:
            option = design.radial_buttons[False, NORTH_EAST]
            position = QtCore.QPointF(option.rect().center())
            app.sendEvent(option, QtGui.QEnterEvent(position, position,
                                                    QtCore.QPointF(option.mapToGlobal(position.toPoint()))))
            capture_menu('marking-design', design)
        design.radial_buttons[False, SOUTH].click()
        process()
        l.set_standard_view('top')
        l.plotter.camera.parallel_projection=True
        l.plotter.camera.parallel_scale=14.
        l.plotter.reset_camera_clipping_range()
        assert m.selecting_sketch_plane
        if args.sketch_palette_audit:
            capture_shell('sketch-select-plane')
        click((.35,.35,0.))
        assert m.sketch_editing
        if capture_dir:
            l.refresh_workspace_menu()
            assert l.workspace_switcher.menu().actions()[-1].text() == 'Sketch'
            assert l.finish_sketch_button.isVisible()
            capture_shell('shell-sketch')
        if args.sketch_palette_audit:
            palette = l.sketch_palette
            assert palette.isVisible() and l.viewport.rect().contains(palette.geometry())
            assert palette.finish.isVisible() and l.finish_sketch_button.isVisible()
            palette.title.click()
            process()
            assert not palette.scroll.isVisible() and l.finish_sketch_button.isVisible()
            palette.title.click()
            process()
            capture_menu('sketch-palette', palette)
            if args.height < 650:
                assert palette.scroll.verticalScrollBar().maximum() > 0
            assert palette.grid_spacing.isHidden() or not palette.grid_spacing.isVisible()
            palette.grid_title.click()
            process()
            assert palette.grid_spacing.isVisible()
            old_step = m.grid_step
            field = palette.grid_spacing.lineEdit()
            field.setFocus()
            palette.grid_spacing.selectAll()
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_2)
            assert m.grid_step == old_step
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
            process()
            assert m.sketch_editing and abs(m.grid_step - 2.) < 1.e-8, (m.sketch_editing, m.grid_step, field.text())
            palette.grid_spacing.setValue(old_step)
            palette.grid_title.click()
        l.plotter.camera.parallel_scale=14.
        l.plotter.reset_camera_clipping_range()
        sketch_menu = rmb()
        assert sketch_menu is not None and sketch_menu.commands.sketch is not None
        sketch_menu.radial_buttons[False, SOUTH].click()
        process()
        assert sketch_menu.second and sketch_menu.radial_buttons[True, NORTH_EAST].isEnabled()
        capture_menu('marking-sketch', sketch_menu)
        QtTest.QTest.keyClick(sketch_menu.hub, QtCore.Qt.Key_Escape)
        process()
        rmb((0, 21), (31, -15))
        assert m.active_tool is not None
        click((-9.,-6.,0.))
        click((9.,6.,0.))
        key(QtCore.Qt.Key_C)
        click((0.,0.,0.))
        click((3.,0.,0.))
        key(QtCore.Qt.Key_D)
        modifier = m.sketch_modifier
        assert modifier is not None
        if modifier.pending is None:
            click((2.12,2.12,0.))
        assert modifier.pending is not None
        dimension_panel_layouts = []
        def accept_dimension(value):
            d=l.panel_inputs.active_dialog
            if d is None:
                QtCore.QTimer.singleShot(30,lambda:accept_dimension(value))
                return
            palette_widget = l.sketch_palette
            operation = l.operation_panel
            dimension_panel_layouts.append((
                palette_widget.isHidden(),
                l.viewport.rect().contains(operation.geometry()),
                not palette_widget.isEnabled(),
            ))
            capture_menu('sketch-dimension-editor', operation)
            field=d.findChildren(QtWidgets.QLineEdit)[0]
            field.setText(str(value))
            QtTest.QTest.keyClick(field,QtCore.Qt.Key_Return)
        QtCore.QTimer.singleShot(80,lambda:accept_dimension(6))
        click((5.,4.,0.))
        assert dimension_panel_layouts == [(True, True, True)], dimension_panel_layouts
        assert l.sketch_palette.isVisible() and l.operation_panel.isHidden()
        assert l.sketch_palette.isEnabled()
        assert next(f for f in m.history_edit_graph.features if f.id == m.history_edit_id).parameters.get('constraints')
        key(QtCore.Qt.Key_Escape)
        if args.sketch_palette_audit:
            modify = next(group for group in l.tool_tabs_widgets['sketch'].findChildren(RibbonGroup)
                          if group.label.property('groupTitle') == 'Modify')
            for command, use_escape in (('trim', False), ('offset', True)):
                modify.commands[command].trigger()
                process()
                tool = l.sketch_modifier_panel
                assert m.sketch_modifier and tool is not None
                assert palette.isHidden() and l.operation_panel.isVisible()
                assert l.viewport.rect().contains(l.operation_panel.geometry())
                assert not l.operation_panel.geometry().intersects(l.navigation_cube.geometry())
                assert tool.done_button.isVisible() and l.operation_panel.footer.isAncestorOf(tool.done_button)
                capture_menu(f'sketch-tool-{command}', l.operation_panel)
                if use_escape:
                    key(QtCore.Qt.Key_Escape)
                else:
                    QtTest.QTest.mouseClick(tool.done_button, QtCore.Qt.LeftButton)
                    process()
                assert m.sketch_editing and m.sketch_modifier is None
                assert l.operation_panel.isHidden() and palette.isVisible() and palette.finish.isVisible()
            capture_menu('sketch-palette-restored', palette)
            info('Sketch Palette swaps with Trim and Offset; Done and Esc restore it')
            sketch = next(f for f in m.history_edit_graph.features if f.id == m.history_edit_id)
            assert m.history_dimension_labels
            def click_palette_checkbox(box):
                palette.scroll.ensureWidgetVisible(box)
                option = QtWidgets.QStyleOptionButton()
                box.initStyleOption(option)
                indicator = box.style().subElementRect(QtWidgets.QStyle.SE_CheckBoxIndicator, option, box)
                QtTest.QTest.mouseClick(box, QtCore.Qt.LeftButton, pos=indicator.center())
                process()

            dimensions = palette.flags['dimensions']
            click_palette_checkbox(dimensions)
            assert not m.history_dimension_labels and m.sketch_editing
            click_palette_checkbox(dimensions)
            assert m.history_dimension_labels and m.history_edit_graph.features[-1].parameters == sketch.parameters
            key(QtCore.Qt.Key_L)
            active_line = m.active_tool
            assert active_line is not None and active_line.type == 'line'
            click((-4., 9., 0.))
            click((-1., 9., 0.))
            endpoint = active_line.points[-1].copy()
            combo = palette.linetype
            palette.scroll.ensureWidgetVisible(combo)
            combo.setFocus()
            if combo.currentData() != 'construction':
                QtTest.QTest.keyClick(combo, QtCore.Qt.Key_Down)
            assert combo.currentData() == 'construction' and m.sketch_editing
            assert m.active_tool is not active_line and m.active_tool.is_construction
            assert len(m.active_tool.points) == 1 and tuple(m.active_tool.points[0]) == tuple(endpoint)
            click((2., 9., 0.))
            key(QtCore.Qt.Key_Return)
            assert m.active_tool is None and m.sketch_editing
            feature = next(f for f in m.history_edit_graph.features if f.id == m.history_edit_id)
            assert feature.parameters['entities'][-2]['construction'] is False
            assert feature.parameters['entities'][-1]['construction'] is True
            left, right = feature.parameters['entities'][-2:]
            joint = {left['points'][-1], right['points'][0]}
            assert any(constraint['kind'] == 'coincident' and set(constraint['entities']) == joint
                       for constraint in feature.parameters['constraints'])
            construction = palette.flags['construction']
            click_palette_checkbox(construction)
            visible_before = [(info[0], actor.GetVisibility()) for actor, info in m.history_segment_actors.items()
                              if info[0] >= 0]
            assert (len(feature.parameters['entities']) - 1, False) in visible_before
            assert (len(feature.parameters['entities']) - 2, True) in visible_before
            click_palette_checkbox(construction)
            assert all(actor.GetVisibility() for actor in m.history_entity_actors)
            assert feature.parameters == next(f for f in m.history_edit_graph.features if f.id == m.history_edit_id).parameters
            capture_menu('sketch-palette-dimensioned', palette)
            # Check both finish routes: the palette here and the ribbon after reopening.
            QtTest.QTest.mouseClick(palette.finish, QtCore.Qt.LeftButton)
            process()
            assert not m.sketch_editing and not palette.isVisible()
            capture_shell('sketch-return-solid')
            info('Sketch Palette gestures, two connected linetypes, visibility and finish passed')
        if solid_create is None:
            key(QtCore.Qt.Key_E)
        else:
            if m.sketch_editing:
                QtTest.QTest.mouseClick(l.finish_sketch_button, QtCore.Qt.LeftButton)
                process()
            assert l.tool_tabs.currentWidget() is l.tool_tabs_widgets['solid']
            solid_create.label.setFocus()
            QtTest.QTest.keyClick(solid_create.label, QtCore.Qt.Key_Down)
            assert solid_create.menu.isVisible()
            QtTest.QTest.keyClick(solid_create.menu, QtCore.Qt.Key_Down)
            QtTest.QTest.keyClick(solid_create.menu, QtCore.Qt.Key_Down)
            assert solid_create.menu.activeAction() is solid_create.commands['extrude']
            QtTest.QTest.keyClick(solid_create.menu, QtCore.Qt.Key_Return)
            process()
            assert l.last_ribbon_action is solid_create.commands['extrude']
        d=l.active_operation_dialog
        info('extrude',type(d).__name__,m.sketch_editing,latest())
        assert d is not None and not m.sketch_editing
        if not d.indices:
            click((-5.,-4.,0.))
        info('profiles',d.indices)
        assert len(d.indices)==1
        d.distance.setValue(8.)
        d.flush_preview()
        assert d.result_shape is not None
        if capture_dir:
            d.direction.setCurrentIndex(d.direction.findData('symmetric'))
            d.measurement.setCurrentIndex(d.measurement.findData('whole'))
            d.flush_preview()
            process()
            box = d.result_shape.bounding_box()
            assert abs(box.size.Z - 8.) < .001 and abs(box.min.Z + 4.) < .001
            assert d.form.isRowVisible(d.measurement)
            assert d.profile_input.clear_button.isVisible() and d.profile_input.clear_button.isEnabled()
            assert l.operation_panel.rect().contains(l.operation_panel.footer.geometry())
            capture_menu('operation-extrude-symmetric', l.operation_panel)
            d.direction.setCurrentIndex(d.direction.findData('two'))
            d.second_distance.setValue(3.)
            d.flush_preview()
            process()
            assert d.form.isRowVisible(d.primary_heading) and d.form.isRowVisible(d.second_heading)
            box = d.result_shape.bounding_box()
            assert abs(box.size.Z - 11.) < .001 and abs(box.min.Z + 3.) < .001
            scrollbar = l.operation_scroll.verticalScrollBar()
            if scrollbar.maximum():
                scrollbar.setValue(scrollbar.maximum())
                process()
            capture_menu('operation-extrude-two-sides', l.operation_panel)
            scrollbar.setValue(0)
            d.direction.setCurrentIndex(d.direction.findData('one'))
            d.flush_preview()
            process()
        confirm = rmb()
        assert confirm is not None and confirm.radial_buttons[False, EAST].isEnabled()
        capture_menu('marking-confirm', confirm)
        QtTest.QTest.keyClick(confirm.hub, QtCore.Qt.Key_Escape)
        process()
        assert l.active_operation_dialog is d, 'Esc must close the marking menu before cancelling the operation.'
        rmb((50, 0))
        assert l.active_operation_dialog is None
        if capture_dir:
            def snapshot_timeline(menu, position):
                labels = [action.text() for action in menu.actions() if not action.isSeparator()]
                assert labels[0] == 'Create Selection Set' and 'Find in Browser' in labels, labels
                menu.popup(l.timeline_widget.viewport().mapToGlobal(position))
                process()
                capture_menu('timeline-extrude', menu)
                menu.hide()
                return None
            graph = m.parametric_graph
            index = next(i for i, feature in enumerate(graph.features) if feature.kind == 'extrude')
            with patch.object(l, 'execute_timeline_menu', snapshot_timeline):
                l.parametric_context_menu(index, QtCore.QPoint(30, 0))
        prism=m.current_part.volume
        assert abs(prism - (18.*12.-3.141592653589793*9.)*8.) < 20.0
        info('extruded volume',prism,latest())
        if args.sketch_palette_audit:
            # Complete the focused 2D workflow before the general Solid audit.
            file = output / 'Audit-Bracket.fcad'
            sketch = next(feature for feature in m.parametric_graph.features if feature.kind == 'planar_sketch')
            with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(file), 'FluentCAD')):
                assert l.documents.save()
            l.documents.close(l.documents.index)
            assert l.documents.current.path is None
            assert l.documents.open_file(path=file)
            process()
            assert abs(m.current_part.volume - prism) < 1.e-6
            restored = next(feature for feature in m.parametric_graph.features if feature.id == sketch.id)
            assert restored.parameters == sketch.parameters
            l.edit_project_sketch(restored)
            process()
            assert m.history_dimension_labels and l.finish_sketch_button.isVisible()
            key(QtCore.Qt.Key_D)
            label, = m.history_dimension_labels.values()
            QtCore.QTimer.singleShot(80, lambda: accept_dimension(7))
            click(label[0])
            key(QtCore.Qt.Key_Escape)
            QtTest.QTest.mouseClick(l.finish_sketch_button, QtCore.Qt.LeftButton)
            process()
            assert not m.sketch_editing and m.current_part.volume < prism - 5.
            if solid_create is not None:
                assert l.settings.value('toolbar/solid/create')[-1] == 'box'
                assert l.tool_tabs.currentWidget() is l.tool_tabs_widgets['solid']
                info('PASS Solid ribbon customization, responsive fitting and Extrude from the panel menu')
            info('PASS Sketch Palette audit, reopen, dimension rebuild and ribbon Finish Sketch')
            return
        l.set_standard_view('top')
        top = m.current_part.bounding_box().max.Z
        face_point = (-5., -4., top)
        original_priority = m.scene_priority
        m.scene_priority = 'face'
        click(face_point)
        selected = m.selected_face_id
        assert selected >= 0 and len(m.selected_face_ids) == 1
        l.command_actions['sketch'].trigger()
        process()
        assert m.sketch_editing and not m.selecting_sketch_plane
        assert l.tool_tabs.currentWidget() is l.tool_tabs_widgets['sketch']
        assert m.sketch_plane_support[0] == m.parametric_graph.latest_solid_id
        QtTest.QTest.mouseMove(l.plotter, pos((-6., -3., top)))
        process()
        assert m.hover_target == ('face', selected) and m.hover_actor is not None, m.hover_target
        key(QtCore.Qt.Key_Escape)
        assert not m.sketch_editing
        l.set_standard_view('top')
        popup = rmb(at=pos(face_point))
        assert popup is not None and popup.windowFlags() & QtCore.Qt.NoDropShadowWindowHint
        capture_menu('marking-create-sketch-on-face', popup)
        popup.radial_buttons[False, SOUTH].click()
        process()
        assert m.sketch_editing and not m.selecting_sketch_plane
        key(QtCore.Qt.Key_Escape)
        assert not m.sketch_editing and abs(m.current_part.volume - prism) < 1.e-6
        m.scene_priority = original_priority
        info('Create Sketch preselection from Solid and marking menu; VTK hover in Sketch passed')
        l.set_standard_view('top')
        key(QtCore.Qt.Key_F)
        f=l.active_operation_dialog
        assert f is not None
        edges=m.current_part.edges()
        top=max(m.current_part.bounding_box().max.Z,0.)
        straight=[e for e in edges if e.geom_type.name=='LINE' and abs(e.center().Z-top)<.002]
        edge=max(straight,key=lambda e:e.length)
        click(tuple(edge.center()))
        assert len(f.edge_indices) == 1
        f.controls['value'].setValue(.6)
        if hasattr(f, 'flush_preview'):
            f.flush_preview()
        process()
        ok=f.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        assert ok.isEnabled()
        assert f.edge_input.clear_button.isVisible() and f.radius_type.currentText() == 'Constant'
        original_edge = f.edge_indices[0]
        opposite = max((e for e in straight if abs(e.length - edge.length) < .002),
                       key=lambda e: (e.center() - edge.center()).length)
        assert (opposite.center() - edge.center()).length > 1
        f.fillet_set_list.add_button.click()
        assert not ok.isEnabled()
        click(tuple(opposite.center()))
        assert len(f.edge_indices) == 1 and f.edge_indices != [original_edge]
        f.radius_type.setCurrentIndex(1)
        f.controls['value'].setValue(.85)
        f.controls['end_radius'].setValue(.55)
        f.flush_preview()
        process()
        assert f.form.isRowVisible(f.controls['end_radius'])
        assert ok.isEnabled(), f.message.text()
        volume_with_ends = f.result_shape.volume
        points = f.radius_points
        assert points.add_button.isEnabled()
        points.add_button.click()
        points.position.setValue(35)
        points.radius.setValue(1.15)
        f.flush_preview()
        process()
        assert ok.isEnabled(), f.message.text()
        assert f.result_shape.volume < volume_with_ends
        assert 'fillet_radius_points-labels' in m.plotter.actors
        l.operation_scroll.ensureWidgetVisible(points, 0, 4)
        capture_menu('operation-fillet-radius-points', l.operation_panel)
        f.fillet_set_list.table.setCurrentItem(f.fillet_set_list.table.topLevelItem(0))
        assert ok.isEnabled() and not f.form.isRowVisible(f.controls['end_radius'])
        ok.click();process()
        finished=m.current_part.volume
        assert finished<prism
        key(QtCore.Qt.Key_Z,QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume-prism)<1.e-6
        key(QtCore.Qt.Key_Y,QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume-finished)<1.e-6
        info('fillet undo/redo',finished,latest())
        if capture_dir:
            browser = l.browser_panel
            browser.open_search()
            browser.search.setText('not a real body name')
            assert browser.tree.object_rows[('body', 0)].isHidden()
            browser.title.setChecked(False)
            graph = m.parametric_graph
            edit_index = next(i for i, feature in enumerate(graph.features) if feature.kind == 'extrude')

            def choose_find_in_browser(menu, position):
                return next(action for action in menu.actions() if action.text() == 'Find in Browser')

            with patch.object(l, 'execute_timeline_menu', choose_find_in_browser):
                l.parametric_context_menu(edit_index, QtCore.QPoint())
            process()
            assert browser.title.isChecked() and browser.search.isHidden()
            assert ('body', 0) in m.project_selection.keys()
            assert browser.tree.currentItem() is browser.tree.object_rows[('body', 0)]
            assert not browser.tree.currentItem().isHidden()
            capture_menu('browser-revealed', browser)
            l.set_standard_view('front')
            l.camera_transition.animations_enabled = False
            l.plotter.camera.SetParallelScale(40.)
            old_home = l.camera_transition.snapshot()
            home = l.navigation_cube.home
            anchor = home.rect().center()
            app.sendEvent(home, QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Mouse, anchor, home.mapToGlobal(anchor)))
            process()
            menu = l.view_controls.cube_menu
            assert menu.isVisible()
            assert {action.text() for action in menu.actions()} >= {'Home', 'Orthographic', 'Perspective', 'Set Current View as Home'}
            capture_menu('viewcube-context', menu)
            l.view_controls.cube_home_options[2].trigger()
            menu.hide()
            l.set_standard_view('top')
            home.click()
            process()
            assert l.camera_transition.home_fit and abs(l.plotter.camera.GetDirectionOfProjection()[1]) > .99
            assert l.camera_transition.snapshot()['scale'] < old_home['scale']
            l.camera_transition.animations_enabled = True
        folder = output
        file=folder/'Audit-Bracket.fcad'
        second=folder/'Audit-Second.fcad'
        with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(file),'FluentCAD')):
            assert l.documents.save()
        l.documents.new();process()
        assert m.current_part is None and l.document_tabs.count()==2
        from UI.model.feature_graph import Feature,FeatureGraph
        feature=Feature.create('Audit second test block','primitive',{'type':'box','dimensions':[5,6,7]})
        m.install_parametric_graph(FeatureGraph([feature]),reset_history=True)
        l.set_standard_view('top')
        l.command_actions['chamfer_selected'].trigger()
        chamfer = l.active_operation_dialog
        assert chamfer is not None and chamfer.windowTitle() == 'Chamfer'
        chamfer_ok = chamfer.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        assert not chamfer_ok.isEnabled()
        upper = m.current_part.bounding_box().max.Z
        straight = [edge for edge in m.current_part.edges()
                    if abs(edge.center().Z - upper) < .002 and abs(edge.length - 6.) < .002]
        assert len(straight) == 2
        def click_chamfer_edge(edge):
            # Pick on the face side of the silhouette: Qt rounds to whole
            # logical pixels before VTK's face hit, which can otherwise place
            # the click just outside the body at fractional DPI.
            target = pos(tuple(edge.center()))
            center_x = pos(tuple(m.current_part.center())).x()
            target.setX(target.x() + (2 if target.x() < center_x else -2))
            QtTest.QTest.mouseMove(l.plotter, target)
            QtTest.QTest.mouseClick(l.plotter, QtCore.Qt.LeftButton, pos=target)
            process()

        click_chamfer_edge(min(straight, key=lambda edge: edge.center().X))
        assert len(chamfer.edge_indices) == 1
        chamfer.mode.setCurrentIndex(chamfer.mode.findData('two'))
        chamfer.distance.setValue(.45)
        chamfer.second.setValue(1.1)
        chamfer.flip.setChecked(True)
        chamfer.flush_preview()
        assert chamfer_ok.isEnabled(), chamfer.message.text()
        chamfer.set_list.add_button.click()
        click_chamfer_edge(max(straight, key=lambda edge: edge.center().X))
        assert len(chamfer.edge_indices) == 1
        chamfer.mode.setCurrentIndex(chamfer.mode.findData('angle'))
        chamfer.distance.setValue(.5)
        chamfer.angle.setValue(60)
        chamfer.flush_preview()
        process()
        assert chamfer_ok.isEnabled(), chamfer.message.text()
        capture_menu('operation-chamfer-angle', l.operation_panel)
        chamfer.set_list.table.setCurrentItem(chamfer.set_list.table.topLevelItem(0))
        process()
        capture_menu('operation-chamfer-two-distances', l.operation_panel)
        chamfer_ok.click(); process()
        bevel_volume = m.current_part.volume
        assert abs(bevel_volume - (210 - 3 * (.45 * 1.1 + .5 ** 2 * math.sqrt(3)))) < 1.e-5
        key(QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - 210.) < 1.e-6
        key(QtCore.Qt.Key_Y, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - bevel_volume) < 1.e-6
        info('chamfer groups undo/redo', bevel_volume, latest())
        l.command_actions['hole'].trigger()
        hole = l.active_operation_dialog
        assert hole is not None and hole.windowTitle() == 'Hole'
        assert hole.controls['placement'].currentText() == 'At Point'
        hole_ok = hole.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        assert not hole_ok.isEnabled()
        click((.45, .75, upper))
        assert hole.face_index >= 0, hole.message.text()
        from UI.model.surface_operations import hole_face_offsets
        expected = hole_face_offsets(m.current_part.faces()[hole.face_index], (.45, .75, upper))
        assert abs(hole.controls['offset_u'].value() - expected[0]) < .08
        assert abs(hole.controls['offset_v'].value() - expected[1]) < .08
        hole.controls['diameter'].setValue(.8)
        hole.controls['extent'].setCurrentIndex(hole.controls['extent'].findData('all'))
        hole.flush_preview()
        process()
        assert hole_ok.isEnabled(), hole.message.text()
        assert not hole.form.isRowVisible(hole.controls['drill_point'])
        assert 'drill_point' not in hole.hole_parameters()
        assert 'hole_centers' in m.plotter.actors
        cut_face = m.current_part.faces()[hole.face_index]
        left = min(cut_face.edges(), key=lambda edge: edge.center().X)
        back = max(cut_face.edges(), key=lambda edge: edge.center().Y)
        initial_center = hole.hole_center_points()[0].copy()
        hole.reference_inputs[0].button.click()
        click(tuple(left.center()))
        assert hole.hole_reference_edges[0] is not None, hole.message.text()
        hole.reference_inputs[1].button.click()
        click(tuple(back.center()))
        assert hole.hole_reference_edges[1] is not None, hole.message.text()
        assert not hole.controls['offset_u'].isEnabled()
        first_distance = hole.controls['reference_1']
        first_distance.setValue(first_distance.value() + .12)
        hole.flush_preview()
        process()
        assert hole_ok.isEnabled(), hole.message.text()
        assert abs(hole.hole_center_points()[0][0] - initial_center[0] - .12) < .003
        assert abs(hole.hole_center_points()[0][1] - initial_center[1]) < .003
        capture_menu('operation-hole-reference-edges', l.operation_panel)
        hole_ok.click();process()
        point_volume = m.current_part.volume
        assert abs(point_volume - (bevel_volume - math.pi * .4 ** 2 * 7)) < 1.e-6
        graph = m.parametric_graph
        plane = Feature.create('Hole centers plane', 'datum_plane', {'origin': [0, 0, upper]})
        sketch = Feature.create('Hole centers', 'planar_sketch', {
            'points': {'A': [-.8, 1.4], 'B': [-.8, -1.4]}, 'entities': [],
        }, plane.id)
        m.install_parametric_graph(FeatureGraph([*graph.features, plane, sketch], graph.parameters, previous=graph))
        m.show_browser_sketch(sketch.id)
        animations = l.camera_transition.animations_enabled
        l.camera_transition.animations_enabled = False
        l.set_standard_view('top')
        l.camera_transition.animations_enabled = animations
        process()
        l.command_actions['hole'].trigger()
        hole = l.active_operation_dialog
        hole.controls['placement'].setCurrentIndex(hole.controls['placement'].findData('sketch'))
        click((0., 0., upper))
        assert hole.picking_centers, (hole.face_index, hole.picking_geometry, hole.message.text(),
                                      tuple(l.plotter.camera.GetDirectionOfProjection()), pos((0., 0., upper)))
        click((-.8, 1.4, upper))
        click((-.8, -1.4, upper), QtCore.Qt.ControlModifier)
        assert hole.center_names == ['A', 'B'], hole.center_names
        hole.controls['diameter'].setValue(.65)
        hole.controls['depth'].setValue(2.2)
        drill_point = hole.controls['drill_point']
        assert not hole.form.isRowVisible(hole.controls['tip_angle'])
        drill_point.group.button(1).click()
        hole.flush_preview()
        assert hole.form.isRowVisible(hole.controls['tip_angle'])
        assert hole.controls['tip_angle'].value() == 118.
        hole.controls['tip_angle'].setValue(90.)
        hole.flush_preview()
        assert hole.tip_depth.text() == '2.5250 mm'
        hole.controls['extent'].setCurrentIndex(hole.controls['extent'].findData('all'))
        hole.flush_preview()
        assert not hole.form.isRowVisible(drill_point) and 'drill_point' not in hole.hole_parameters()
        hole.controls['extent'].setCurrentIndex(hole.controls['extent'].findData('distance'))
        hole.flush_preview()
        process()
        assert hole.result_shape is not None, hole.message.text()
        capture_menu('operation-hole-drill-point', l.operation_panel)
        hole.accept();process()
        audited_volume = m.current_part.volume
        bore_area = 2 * math.pi * (.65 / 2) ** 2
        assert abs(audited_volume - (point_volume - bore_area * (2.2 + .325 / 3))) < 1.e-6
        key(QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - point_volume) < 1.e-6
        key(QtCore.Qt.Key_Y, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - audited_volume) < 1.e-6
        info('hole at point / from sketch undo/redo', audited_volume, latest())
        with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(second),'FluentCAD')):
            assert l.documents.save()
        assert second.is_file() and file.is_file()
        if capture_dir:
            original_state = l.documents.current
            l.document_tabs.moveTab(1, 0)
            process()
            assert l.documents.current is original_state and l.documents.index == 0
            assert abs(m.current_part.volume - audited_volume) < 1.e-6
            l.document_tabs.moveTab(0, 1)
            process()
            assert l.documents.current is original_state and l.documents.index == 1
        l.documents.close(1);process()
        assert l.documents.open_file(path=second);process()
        assert abs(m.current_part.volume - audited_volume) < 1.e-6
        graph = m.parametric_graph
        sketch_hole = graph.features[-1]
        assert sketch_hole.parameters['centers']['points'] == ['A', 'B']
        assert sketch_hole.parameters['drill_point'] == 'angle' and sketch_hole.parameters['tip_angle'] == 90.
        l.edit_feature_settings(sketch_hole);process()
        drill_editor = l.active_operation_dialog
        angle_field = drill_editor.fields[('tip_angle',)][0]
        assert drill_editor.form.isRowVisible(angle_field)
        angle_field.setText('120')
        drill_editor.refresh();process()
        tip_height = .325 / math.tan(math.radians(60))
        edited_volume = point_volume - bore_area * (2.2 + tip_height / 3)
        assert abs(drill_editor.result_shape.volume - edited_volume) < 1.e-6
        capture_menu('timeline-edit-hole-drill-point', l.operation_panel)
        drill_editor.accept();process()
        assert abs(m.current_part.volume - edited_volume) < 1.e-6
        key(QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - audited_volume) < 1.e-6
        graph = m.parametric_graph
        reference_hole = next(step for step in graph.features if step.kind == 'hole')
        assert len(reference_hole.parameters['position_references']) == 2
        l.edit_feature_settings(reference_hole);process()
        reference_editor = l.active_operation_dialog
        assert reference_editor.result_shape is not None
        assert ('position_references', 0, 'distance') in reference_editor.fields
        capture_menu('timeline-edit-hole-references', l.operation_panel)
        reference_editor.reject();process()
        saved_chamfer = next(step for step in graph.features if step.kind == 'chamfer')
        assert [group['mode'] for group in saved_chamfer.parameters['edge_groups']] == ['two', 'angle']
        l.edit_feature_settings(saved_chamfer);process()
        chamfer_editor = l.active_operation_dialog
        assert chamfer_editor.result_shape is not None
        assert ('edge_groups', 1, 'angle') in chamfer_editor.fields
        chamfer_editor.reject();process()
        l.document_tabs.setCurrentIndex(0);process()
        assert abs(m.current_part.volume-finished)<1.e-6
        l.documents.close(0);process()
        assert l.documents.open_file(path=file);process()
        assert abs(m.current_part.volume-finished)<1.e-6
        if capture_dir:
            assert l.camera_transition.home_fit and l.camera_transition.home_pose == old_home
        fillet = next(step for step in m.parametric_graph.features if step.kind == 'fillet')
        groups = fillet.parameters['edge_groups']
        assert [group['radius'] for group in groups] == [.6, .85] and groups[1]['end_radius'] == .55
        assert groups[1]['radius_points'] == [{'position_percent': 35., 'radius': 1.15}]
        l.edit_feature_settings(fillet)
        process()
        editor = l.active_operation_dialog
        assert editor.result_shape is not None, editor.message.text()
        assert ('edge_groups', 1, 'end_radius') in editor.fields
        assert ('edge_groups', 1, 'radius_points', 0, 'position_percent') in editor.fields
        capture_menu('timeline-edit-fillet-sets', l.operation_panel)
        editor.reject()
        process()
        assert l.document_tabs.count()==2
        info('save/switch/reopen',file.name,second.name,latest())
        graph_before=m.parametric_graph
        extrude_row=next(i+1 for i, step in enumerate(graph_before.features) if step.kind=='extrude')
        l.move_history_marker(extrude_row);process()
        assert l.timeline_preview is not None
        l.inspect_timeline_entry(l.timeline_widget.item(extrude_row));process()
        assert l.active_operation_dialog is not None
        key(QtCore.Qt.Key_Escape)
        assert l.timeline_preview is not None and l.timeline_widget.marker_row==extrude_row
        l.history_preview_action.setChecked(False);process()
        assert m.parametric_graph is graph_before and abs(m.current_part.volume-finished)<1.e-6
        info('rollback edit canceled',extrude_row)
        sketch_row=next(i+1 for i, step in enumerate(m.parametric_graph.features) if step.kind=='planar_sketch')
        timeline=l.timeline_widget
        item=timeline.item(sketch_row)
        timeline.scrollToItem(item)
        process()
        QtTest.QTest.mouseDClick(timeline.viewport(),QtCore.Qt.LeftButton,QtCore.Qt.NoModifier,timeline.visualItemRect(item).center())
        process()
        if not m.sketch_editing:
            l.inspect_timeline_entry(item)
        assert m.sketch_editing
        key(QtCore.Qt.Key_D)
        labels=list(m.history_dimension_labels.values())
        assert len(labels)==1
        QtCore.QTimer.singleShot(80,lambda:accept_dimension(7))
        click(labels[0][0])
        key(QtCore.Qt.Key_Escape)
        if args.sketch_palette_audit:
            assert l.finish_sketch_button.isVisible()
            QtTest.QTest.mouseClick(l.finish_sketch_button, QtCore.Qt.LeftButton)
        else:
            l.finish_current_sketch()
        process()
        edited=m.current_part.volume
        assert edited<finished-5.
        info('earlier dimension rebuilt',edited,latest())
        row=l.model_browser.object_rows[('body',0)]
        l.model_browser.setCurrentItem(row);row.setSelected(True);process()
        assert ('body',0) in m.project_selection.keys()
        l.model_browser.setFocus();process()
        QtTest.QTest.keyClick(l.model_browser,QtCore.Qt.Key_V);process()
        assert 0 in l.model_browser.hidden_bodies
        l.model_browser.setCurrentItem(row);row.setSelected(True);process()
        l.model_browser.setFocus()
        QtTest.QTest.keyClick(l.model_browser,QtCore.Qt.Key_V);process()
        assert 0 not in l.model_browser.hidden_bodies
        assert l.view_controls.set_viewport_layout('quad');process()
        scene=l.view_controls.viewport_scene
        assert len(scene.secondary)==3
        assert scene.activate('right')
        key(QtCore.Qt.Key_I)
        assert l.active_operation_dialog is not None
        key(QtCore.Qt.Key_Escape)
        assert l.active_operation_dialog is None
        info('browser↔viewport and quad Inspect',scene.active)
        palette_seen = []
        def inspect_palette_query():
            from UI.main.command_palette import CommandPalette
            popup=next((x for x in app.topLevelWidgets() if isinstance(x,CommandPalette) and x.isVisible()),None)
            if popup is None:
                QtCore.QTimer.singleShot(30,inspect_palette_query)
                return
            popup.query.setText('карта кривизны')
            match = popup.results.currentItem()
            palette_seen.append(match is not None and match.data(QtCore.Qt.UserRole) == 'curvature_analysis')
            popup.reject()
        QtCore.QTimer.singleShot(80,inspect_palette_query)
        key(QtCore.Qt.Key_S)
        assert palette_seen == [True], 'The palette did not open or find the Russian query.'
        info('palette and ribbon',l.tool_tabs.currentIndex(),l.timeline_widget.viewport().width())
        assert l.documents.save()
        if not args.interaction_only:
            frame = l.plotter.screenshot()
            assert int(frame.max()) - int(frame.min()) > 35, 'No usable rendered viewport image'
        # A separate rounded solid validates a real Press Pull pick, not just
        # a patched selection callback or geometry that happens to be planar.
        from UI.model.geometry_references import make_reference
        third = scratch / 'Offset-chain.fcad'
        l.new_document_button.click();process()
        rounded_box = Feature.create('Rounded audit block', 'primitive', {'type': 'box', 'dimensions': [12, 8, 6]})
        source_graph = FeatureGraph([rounded_box])
        box_shape = source_graph.results[rounded_box.id]
        refs = [make_reference(rounded_box.id, box_shape, 'edge', i, source_graph.body_names[rounded_box.id])
                for i, edge in enumerate(box_shape.edges()) if abs(edge.tangent_at(.5).Z) > .999]
        rounds = Feature.create('Side rounds', 'fillet', {'edges': refs, 'radius': 2}, rounded_box.id)
        m.install_parametric_graph(FeatureGraph([rounded_box, rounds], previous=source_graph))
        animations = l.camera_transition.animations_enabled
        l.camera_transition.animations_enabled = False
        l.set_standard_view('right')
        l.camera_transition.animations_enabled = animations
        l.plotter.camera.parallel_projection = True
        l.plotter.camera.parallel_scale = 7.
        l.plotter.reset_camera_clipping_range()
        process()
        original_volume = m.current_part.volume

        def expected_volume(d):
            return (12 + 2*d) * (8 + 2*d) * 6 - (4 - math.pi) * (2+d)**2 * 6

        key(QtCore.Qt.Key_Q)
        assert l.active_operation_dialog.windowTitle() == 'Press Pull'
        click((6., 0., 0.))
        offset = l.active_operation_dialog
        assert offset.windowTitle() == 'Offset Face' and len(offset.indices) == 1
        assert offset.controls['tangent_chain'].isChecked()
        assert len(offset.included_faces) == 8 and 'offset_face_chain' in m.plotter.actors
        assert offset.result_shape is not None, offset.message.text()
        assert offset.handle is not None and offset.operation_handle_available()
        center, direction = offset.operation_handle_frame()
        assert abs(center[0] - 6.) < 1.e-6 and direction[0] > .99
        assert abs(offset.result_shape.volume - expected_volume(1.)) < 1.e-6
        offset.controls['tangent_chain'].setChecked(False)
        offset.flush_preview()
        assert len(offset.included_faces) == 1 and offset.result_shape is not None
        assert abs(offset.result_shape.volume - expected_volume(1.)) > 1.
        offset.face_picker.button.click()
        click((6., 0., 0.))
        assert not offset.indices and 'offset_face_chain' not in m.plotter.actors
        click((6., 0., 0.))
        offset.controls['tangent_chain'].setChecked(True)
        offset.controls['distance'].setValue(.75)
        offset.flush_preview();process()
        assert len(offset.included_faces) == 8 and offset.result_shape is not None, offset.message.text()
        assert abs(offset.result_shape.volume - expected_volume(.75)) < 1.e-6
        capture_menu('offset-face-tangent-chain', l.operation_panel)
        offset.accept();process()
        assert 'offset_face_chain' not in m.plotter.actors and not m.interaction_locked
        assert abs(m.current_part.volume - expected_volume(.75)) < 1.e-6
        key(QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - original_volume) < 1.e-6
        key(QtCore.Qt.Key_Y, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - expected_volume(.75)) < 1.e-6

        with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(third),'FluentCAD')):
            assert l.documents.save()
        assert third.is_file()
        l.documents.close(l.documents.index);process()
        assert l.documents.open_file(path=third);process()
        graph = m.parametric_graph
        step = graph.features[-1]
        assert step.kind == 'press_pull' and step.parameters['tangent_chain'] and len(step.parameters['faces']) == 1
        assert abs(m.current_part.volume - expected_volume(.75)) < 1.e-6
        l.edit_feature_settings(step);process()
        editor = l.active_operation_dialog
        assert editor.windowTitle() == 'Edit Offset Face' and len(editor.included_faces) == 8
        editor.controls['distance'].setValue(-.5)
        editor.flush_preview();process()
        assert editor.result_shape is not None, editor.message.text()
        assert abs(editor.result_shape.volume - expected_volume(-.5)) < 1.e-6
        capture_menu('timeline-edit-offset-face', l.operation_panel)
        editor.accept();process()
        assert abs(m.current_part.volume - expected_volume(-.5)) < 1.e-6
        key(QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - expected_volume(.75)) < 1.e-6
        info('press pull tangent chain, Undo and Timeline', m.current_part.volume)
        fourth = scratch / 'Multibody-shell.fcad'
        l.new_document_button.click();process()
        shell_box = Feature.create('Shell audit box', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        neighbor = Feature.create('Untouched box', 'primitive', {
            'type': 'box', 'dimensions': [4, 3, 2], 'position': [16, 0, 0]}, shell_box.id)
        m.install_parametric_graph(FeatureGraph([shell_box, neighbor]))
        old = m.current_part
        original_names = m.parametric_graph.body_names[neighbor.id]
        browser = l.model_browser
        browser.object_rows[('body', 1)].setCheckState(0, QtCore.Qt.Unchecked);process()
        assert 1 in browser.hidden_bodies
        animations = l.camera_transition.animations_enabled
        l.camera_transition.animations_enabled = False
        l.set_standard_view('top')
        l.camera_transition.animations_enabled = animations
        l.plotter.camera.parallel_projection = True
        l.plotter.camera.parallel_scale = 12.
        l.plotter.reset_camera_clipping_range()
        process()

        l.command_actions['shell'].trigger();process()
        shell = l.active_operation_dialog
        assert shell.windowTitle() == 'Shell' and shell.result_shape is None
        click((.35, .40, 3.))
        assert len(shell.openings) == 1 and shell.target == 0, shell.message.text()
        assert shell.result_shape is not None, shell.message.text()
        assert abs(shell.result_shape.volume - 264.) < 1.e-6
        assert shell.result_shape.solids()[1].is_same(old.solids()[1])
        pane = m.plotter.actors['extrude_preview'].GetMapper().GetInput()
        assert pane.GetBounds()[1] < 6., 'The hidden neighbor became visible in preview.'
        capture_menu('shell-open-faces', l.operation_panel)
        # Select the body from the actual Browser to request a sealed cavity.
        row = browser.object_rows[('body', 0)]
        browser.scrollToItem(row);process()
        row_rect = browser.visualItemRect(row)
        QtTest.QTest.mouseClick(browser.viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                               QtCore.QPoint(row_rect.center().x(), row_rect.center().y()))
        process()
        assert shell.target == 0 and not shell.openings, shell.selection.button.text()
        assert len(shell.result_shape.solids()[0].shells()) == 2
        assert not shell.result_shape.solids()[0].is_inside((0, 0, 0))
        shell.direction.setCurrentIndex(shell.direction.findData('both'))
        shell.outside.setValue(.5)
        shell.flush_preview();process()
        assert shell.handle is not None
        assert abs(shell.result_shape.volume - 525.) < 1.e-6, shell.message.text()
        capture_menu('shell-closed-both-directions', l.operation_panel)
        shell.accept();process()
        assert abs(m.current_part.volume - 525.) < 1.e-6
        assert 1 in browser.hidden_bodies
        step = m.parametric_graph.features[-1]
        assert m.parametric_graph.body_names[step.id] == original_names and step.parameters['faces'] == []
        key(QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - 504.) < 1.e-6 and 1 in browser.hidden_bodies
        key(QtCore.Qt.Key_Y, QtCore.Qt.ControlModifier)
        assert abs(m.current_part.volume - 525.) < 1.e-6 and 1 in browser.hidden_bodies
        with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(fourth),'FluentCAD')):
            assert l.documents.save()
        l.documents.close(l.documents.index);process()
        assert l.documents.open_file(path=fourth);process()
        assert abs(m.current_part.volume - 525.) < 1.e-6 and 1 in browser.hidden_bodies
        l.edit_feature_settings(m.parametric_graph.features[-1]);process()
        shell_edit = l.active_operation_dialog
        assert shell_edit.windowTitle() == 'Edit Shell' and not shell_edit.openings
        assert shell_edit.history_preview.actor.bounds[1] < 6.
        shell_edit.rounded.group.button(1).click()
        shell_edit.flush_preview();process()
        assert shell_edit.result_shape is not None, shell_edit.message.text()
        rounded_volume = shell_edit.result_shape.volume
        assert 500. < rounded_volume < 525.
        capture_menu('timeline-edit-shell-rounded', l.operation_panel)
        shell_edit.accept();process()
        assert abs(m.current_part.volume - rounded_volume) < 1.e-6 and 1 in browser.hidden_bodies
        info('multibody Shell, enclosed cavity, visibility, Undo and Timeline', rounded_volume)
        fifth = scratch / 'Draft-two-sides.fcad'
        l.new_document_button.click();process()
        draft_box = Feature.create('Draft block', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        m.install_parametric_graph(FeatureGraph([draft_box]))

        def place_view(view):
            animations = l.camera_transition.animations_enabled
            l.camera_transition.animations_enabled = False
            l.set_standard_view(view)
            l.camera_transition.animations_enabled = animations
            l.plotter.camera.parallel_projection = True
            l.plotter.camera.parallel_scale = 8.
            l.plotter.reset_camera_clipping_range()
            process()

        def measured_draft(shape):
            walls = sorted((f for f in shape.faces() if f.normal_at().X > .8), key=lambda f: f.center().Z)
            return [round(math.degrees(math.asin(face.normal_at().Z)), 6) for face in walls]

        place_view('top')
        l.command_actions['draft'].trigger();process()
        draft = l.active_operation_dialog
        assert draft.windowTitle() == 'Draft' and draft.picking_role == 'pull'
        click((.3, .4, 3.))
        assert draft.pull['kind'] == 'face', draft.message.text()
        assert draft.picking_role == 'faces'
        place_view('right')
        click((5., .4, 0.))
        assert draft.result_shape is not None, draft.message.text()
        assert measured_draft(draft.result_shape) == [5.]
        draft.angle_mode.setCurrentIndex(draft.angle_mode.findData('absolute'))
        draft.flush_preview()
        assert measured_draft(draft.result_shape) == [5.]
        capture_menu('draft-fixed-plane', l.operation_panel)

        draft.type.setCurrentIndex(draft.type.findData('parting'))
        assert draft.picking_role == 'parting_tool'
        choose_plane = draft.parting_row.findChild(QtWidgets.QToolButton, options=QtCore.Qt.FindDirectChildrenOnly)
        next(action for action in choose_plane.menu().actions() if action.text() == 'XY').trigger()
        assert draft.parting_tool['kind'] == 'plane'
        draft.sides.setCurrentIndex(draft.sides.findData('two'))
        draft.angles['angle'][0].setValue(10.)
        draft.angles['second_angle'][0].setValue(6.)
        draft.flush_preview();process()
        assert draft.result_shape is not None, draft.message.text()
        assert measured_draft(draft.result_shape) == [-6., 10.]
        draft.flip.setChecked(True)
        draft.flush_preview()
        assert measured_draft(draft.result_shape) == [-10., 6.]
        draft.flip.setChecked(False)
        draft.flush_preview();process()
        assert draft.handle is not None and draft.operation_handle_available()
        capture_menu('draft-parting-two-sides', l.operation_panel)
        draft.accept();process()
        assert measured_draft(m.current_part) == [-6., 10.]
        key(QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        assert measured_draft(m.current_part) == [0.]
        key(QtCore.Qt.Key_Y, QtCore.Qt.ControlModifier)
        assert measured_draft(m.current_part) == [-6., 10.]

        with patch.object(QtWidgets.QFileDialog,'getSaveFileName',return_value=(str(fifth),'FluentCAD')):
            assert l.documents.save()
        l.documents.close(l.documents.index);process()
        assert l.documents.open_file(path=fifth);process()
        assert measured_draft(m.current_part) == [-6., 10.]
        l.edit_feature_settings(m.parametric_graph.features[-1]);process()
        editor = l.active_operation_dialog
        assert editor.windowTitle() == 'Edit Draft'
        editor.sides.setCurrentIndex(editor.sides.findData('symmetric'))
        editor.flush_preview();process()
        assert measured_draft(editor.result_shape) == [-10., 10.]
        capture_menu('timeline-edit-draft', l.operation_panel)
        editor.accept();process()
        assert measured_draft(m.current_part) == [-10., 10.]
        info('draft angle and pull direction, Undo and Timeline', measured_draft(m.current_part))
        info('PASS', 'interaction only' if args.interaction_only else 'interaction and rendered frame')

    finally:
        window.close()
        l.plotter.close()
        process()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, default=1280)
    parser.add_argument('--height', type=int, default=720)
    parser.add_argument('--scale', type=float, default=1.)
    parser.add_argument('--interaction-only', action='store_true')
    parser.add_argument('--sketch-palette-audit', action='store_true', help='Exercise Sketch Palette, Trim/Offset panel swaps and Finish Sketch')
    parser.add_argument('--ribbon-audit', action='store_true', help='Exercise Solid ribbon pinning and menu input')
    parser.add_argument('--dark', action='store_true', help='Use the dark appearance for interactive checks and captures')
    parser.add_argument('--output', help='Optional directory for two sandbox audit documents')
    parser.add_argument('--menu-captures', help='Optional directory for Qt snapshots of menus and operation panels')
    args = parser.parse_args()
    if not .75 <= args.scale <= 2. or args.width < 600 or args.height < 500:
        parser.error('Choose a window of at least 600×500 and a scale between 0.75 and 2.')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
    with tempfile.TemporaryDirectory(prefix='fluentcad-audit-') as name:
        scratch = Path(name)
        os.environ['XDG_DATA_HOME'] = str(scratch / 'data')
        os.environ['XDG_CONFIG_HOME'] = str(scratch / 'settings')
        os.environ['QT_SCALE_FACTOR'] = str(args.scale)
        run(args, scratch)


if __name__ == '__main__':
    main()
