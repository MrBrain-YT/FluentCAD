"""Real hosted form tab traversal skips hidden fields and includes footer buttons."""
import unittest
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.operation_panel import OperationPanel
from UI.main.panel_tab_navigation import panel_focus_fields


class PanelTabNavigationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        window=QtWidgets.QWidget()
        self.addCleanup(window.close)
        self.window=window
        layout=QtWidgets.QVBoxLayout(window)
        self.outside=QtWidgets.QLineEdit(window)
        layout.addWidget(self.outside)
        panel=self.panel=OperationPanel(window)
        layout.addWidget(panel)
        outer=QtWidgets.QVBoxLayout(panel)
        panel.title=QtWidgets.QToolButton(panel)
        panel.title.setCheckable(True)
        panel.title.setChecked(True)
        outer.addWidget(panel.title)
        panel.scroll=QtWidgets.QScrollArea(panel)
        panel.scroll.setWidgetResizable(True)
        panel.content=QtWidgets.QWidget()
        panel.content.setLayout(QtWidgets.QVBoxLayout())
        panel.scroll.setWidget(panel.content)
        outer.addWidget(panel.scroll)
        panel.footer=QtWidgets.QWidget(panel)
        panel.footer.setLayout(QtWidgets.QVBoxLayout())
        outer.addWidget(panel.footer)
        dialog=self.dialog=QtWidgets.QDialog(panel.content)
        dialog.setParent(panel.content,QtCore.Qt.Widget)
        body=QtWidgets.QFormLayout(dialog)
        self.first=QtWidgets.QDoubleSpinBox(dialog)
        self.hidden=QtWidgets.QLineEdit(dialog)
        self.choice=QtWidgets.QComboBox(dialog)
        self.choice.addItems(['One','Two'])
        self.disabled=QtWidgets.QLineEdit(dialog)
        self.disabled.setEnabled(False)
        self.last=QtWidgets.QLineEdit(dialog)
        body.addRow('Distance',self.first)
        body.addRow('Conditional',self.hidden)
        body.setRowVisible(self.hidden,False)
        body.addRow('Mode',self.choice)
        body.addRow('Unavailable',self.disabled)
        body.addRow('Name',self.last)
        self.buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel,dialog)
        body.addRow(self.buttons)
        self.form=body
        panel.content.layout().addWidget(dialog)
        window.resize(450,620)
        window.show()
        window.activateWindow()
        dialog.show()
        panel.host_buttons(dialog)
        self.addCleanup(panel.return_buttons,dialog)
        self.app.processEvents()

    def tab(self,widget,back=False):
        QtTest.QTest.keyClick(widget,QtCore.Qt.Key_Tab,QtCore.Qt.ShiftModifier if back else QtCore.Qt.NoModifier)
        self.app.processEvents()
        return QtWidgets.QApplication.focusWidget()

    def test_tab_and_shift_tab_follow_visible_fields_and_reparented_buttons(self):
        self.first.setFocus()
        self.app.processEvents()
        self.assertIs(self.tab(self.first),self.choice)
        self.assertIs(self.tab(self.choice),self.last)
        fields=panel_focus_fields(self.dialog,self.panel.footer)
        self.assertEqual(fields[:3],(self.first,self.choice,self.last))
        self.assertEqual(set(fields[3:]),{self.buttons.button(QtWidgets.QDialogButtonBox.Ok),
                                         self.buttons.button(QtWidgets.QDialogButtonBox.Cancel)})
        self.assertIs(self.tab(self.last),fields[3])
        self.assertIs(self.tab(fields[3]),fields[4])
        self.tab(fields[4])
        self.assertTrue(self.first.hasFocus() or self.first.isAncestorOf(self.app.focusWidget()))
        self.assertIs(self.tab(self.first,True),fields[4])
        self.assertFalse(self.outside.hasFocus())

    def test_dynamic_visibility_and_disabled_ok_change_next_field_without_rehost(self):
        self.form.setRowVisible(self.hidden,True)
        self.disabled.setEnabled(True)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        self.first.setFocus()
        self.assertIs(self.tab(self.first),self.hidden)
        self.assertIs(self.tab(self.hidden),self.choice)
        self.assertIs(self.tab(self.choice),self.disabled)
        self.assertIs(self.tab(self.disabled),self.last)
        self.assertIs(self.tab(self.last),self.buttons.button(QtWidgets.QDialogButtonBox.Cancel))
        self.panel.return_buttons(self.dialog)
        self.assertIsNone(self.panel.tab_navigation.dialog)


    def test_nested_host_returns_focus_to_parent_and_multiline_keeps_literal_tabs(self):
        child=QtWidgets.QDialog(self.panel.content)
        child.setParent(self.panel.content,QtCore.Qt.Widget)
        layout=QtWidgets.QVBoxLayout(child)
        text=QtWidgets.QPlainTextEdit(child)
        text.setTabChangesFocus(False)
        field=QtWidgets.QLineEdit(child)
        layout.addWidget(text)
        layout.addWidget(field)
        box=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok,child)
        layout.addWidget(box)
        self.panel.content.layout().addWidget(child)
        self.dialog.hide()
        child.show()
        self.panel.host_buttons(child)
        self.app.processEvents()
        self.assertIs(self.panel.tab_navigation.dialog,child)
        text.setFocus()
        self.tab(text)
        self.assertTrue(text.hasFocus())
        self.assertEqual(text.toPlainText(),'\t')
        text.setTabChangesFocus(True)
        self.assertIs(self.tab(text),field)
        self.panel.return_buttons(child)
        child.hide()
        self.dialog.show()
        self.panel.host_buttons(self.dialog)
        self.app.processEvents()
        self.first.setFocus()
        self.assertIs(self.tab(self.first),self.choice)
