"""Use the Russian Form editor to create and later edit one ordinary solid."""
from unittest import TestCase

from PySide6 import QtCore, QtTest, QtWidgets

from UI.model.form_box_solid_output import _native_record
from test_shared_form_atomic_finish import assert_finished_form, inputs
import test_native_spherical_patch_pair_pick as native


class NativeSharedFormAtomicFinishTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def drive(self, action, callback):
        errors = []
        timer = QtCore.QTimer()
        timer.setSingleShot(True)

        def run():
            panel = self.owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(panel, QtWidgets.QDialog)
                self.assertEqual(panel.objectName(), 'sharedFormBoxTool')
                callback(panel, self.owner.operation_panel.hosted_buttons[2])
            except BaseException as error:
                errors.append(error)
                if panel is not None:
                    panel.reject()

        timer.timeout.connect(run)
        timer.start(0)
        try:
            result = action()
        finally:
            timer.stop()
        if errors:
            raise errors[0]
        return result

    def choose_edit_from_finished_timeline_menu(self, graph, output, edit):
        timeline = self.owner.timeline_widget
        index = tuple(feature.id for feature in graph.features).index(output.id)
        item = timeline.item(index + 1)
        timeline.scrollToItem(item)
        position = timeline.visualItemRect(item).center()
        self.assertIs(timeline.itemAt(position), item)
        errors, opened = [], []

        def drive_editor():
            panel = self.owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(panel, QtWidgets.QDialog)
                self.assertEqual(panel.objectName(), 'sharedFormBoxTool')
                opened.append(True)
                edit(panel, self.owner.operation_panel.hosted_buttons[2])
            except BaseException as error:
                errors.append(error)
                if panel is not None:
                    panel.reject()

        def drive_menu():
            menu = QtWidgets.QApplication.activePopupWidget()
            try:
                self.assertIsInstance(menu, QtWidgets.QMenu)
                edit_action, = [a for a in menu.actions() if a.objectName() == 'timelineEditOriginalForm']
                self.assertEqual(edit_action.text().replace('&', ''), 'Редактировать исходную форму…')
                actions = [item.text() for item in menu.actions()]
                self.assertFalse(any('JSON' in text for text in actions), actions)
                self.assertTrue(edit_action.isEnabled())
                QtCore.QTimer.singleShot(0, drive_editor)
                QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, pos=menu.actionGeometry(edit_action).center())
            except BaseException as error:
                errors.append(error)
                if menu is not None:
                    menu.close()

        QtCore.QTimer.singleShot(0, drive_menu)
        self.owner.timeline_context_menu(position)
        if errors:
            raise errors[0]
        self.assertEqual(opened, [True])

    def test_finish_cancel_atomic_create_reedit_original_and_undo(self):
        prefix, stock, _ = inputs()
        self.manager.install_parametric_graph(prefix, reset_history=True)
        design_tab = self.owner.tool_tabs.currentWidget()
        self.assertTrue(self.owner.enter_form_workspace())
        form_tab = self.owner.tool_tabs_widgets['form']
        self.assertIs(self.owner.tool_tabs.currentWidget(), form_tab)
        baseline = prefix.to_data()

        def change(panel, buttons, accept):
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            note = [label.text() for label in panel.findChildren(QtWidgets.QLabel)]
            self.assertTrue(any('редактируемый каркас одним изменением истории' in text for text in note))
            offset = panel.findChild(QtWidgets.QDoubleSpinBox, 'sharedFormOffsetZ')
            offset.setValue(.5)
            panel.findChild(QtWidgets.QPushButton, 'sharedFormMove').click()
            ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(ok.isEnabled())
            self.assertEqual(ok.text().replace('&', ''), 'Завершить форму')
            self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
            QtTest.QTest.mouseClick(ok if accept else buttons.button(QtWidgets.QDialogButtonBox.Cancel),
                                    QtCore.Qt.LeftButton)

        self.assertFalse(self.drive(self.owner.open_shared_form_box, lambda p,b: change(p,b,False)))
        self.assertIs(self.manager.parametric_graph, prefix)
        self.assertIs(self.owner.tool_tabs.currentWidget(), form_tab)
        self.assertEqual(len(self.manager.graph_undo), 0)
        self.assertFalse(any(name.startswith('shared-form-box-') for name in self.plotter.actors))
        self.assertTrue(self.drive(self.owner.open_shared_form_box, lambda p,b: change(p,b,True)))
        self.assertIs(self.owner.tool_tabs.currentWidget(), design_tab)
        self.assertFalse(self.owner.tool_tabs.isTabVisible(self.owner.tool_tabs.indexOf(form_tab)))
        created = self.manager.parametric_graph
        form = assert_finished_form(self, created)
        output = created.features[-1]
        earlier, active = self.manager.current_part.solids()
        self.assertTrue(earlier.is_same(prefix.results[stock.id].solids()[0]))
        self.assertFalse(active.wrapped.IsPartner(created.results[form.id].solids()[-1].wrapped))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertFalse(any(name.startswith('shared-form-box-') for name in self.plotter.actors))

        def edit(panel, buttons):
            self.assertIs(self.manager.parametric_graph, created)
            origin = panel.findChild(QtWidgets.QDoubleSpinBox, 'sharedFormOriginZ')
            origin.setValue(origin.value() + 1.)
            accept = buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(accept.isEnabled())
            QtTest.QTest.mouseClick(accept, QtCore.Qt.LeftButton)

        self.assertTrue(self.owner.can_edit_feature(output))
        self.assertIsNone(self.owner.timeline_feature_editor(output, created, from_preview=True))
        self.choose_edit_from_finished_timeline_menu(created, output, edit)
        self.assertIs(self.owner.tool_tabs.currentWidget(), design_tab)
        edited = self.manager.parametric_graph
        self.assertEqual(tuple(step.id for step in edited.features), (stock.id, form.id, output.id))
        self.assertEqual(edited.feature_step(output.id), output)
        self.assertEqual(len(edited.latest_solid.solids()), 2)
        self.assertNotEqual(_native_record(edited.latest_solid.solids()[-1]), _native_record(active))
        self.assertEqual(len(self.manager.graph_undo), 2)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), created.to_data())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), baseline)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), created.to_data())
