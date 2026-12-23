"""Dimension errors, offers and native rendering no longer move the input host."""
import os
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets
from shiboken6 import isValid

from UI.main.sketch_dimension_editor import SketchDimensionEditor
from UI.model.sketch_dimensions import DimensionReferenceOffer
import test_sketch_dimension_driven_offer as driven_fixture


class _RenderWindow:
    def __init__(self,width,height):
        self.size=width,height
        self.hooks={}
        self.serial=0

    def GetSize(self):
        return self.size

    def AddObserver(self,event,callback):
        self.serial+=1
        self.hooks[self.serial]=event,callback
        return self.serial

    def RemoveObserver(self,key):
        del self.hooks[key]

    def render(self):
        for event, callback in list(self.hooks.values()):
            if event=='EndEvent':
                callback()


class _Renderer:
    def SetWorldPoint(self,x,y,z,w):
        self.request=x,y,z

    def WorldToDisplay(self):
        pass

    def GetDisplayPoint(self):
        return self.request


class InlineDimensionOverlayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self,width=520,height=320):
        view=QtWidgets.QWidget()
        self.addCleanup(view.close)
        view.resize(width,height)
        view.renderer=_Renderer()
        scale=view.devicePixelRatioF()
        view.ren_win=_RenderWindow(round(width*scale),round(height*scale))
        view.setFocusPolicy(QtCore.Qt.StrongFocus)
        view.show()
        view.activateWindow()
        self.app.processEvents()
        if 'FCAD_EXPECT_TEST_DPR' in os.environ:
            self.assertAlmostEqual(scale,float(os.environ['FCAD_EXPECT_TEST_DPR']))
        return view

    def pixels(self,view,at):
        scale=view.devicePixelRatioF()
        return (at[0]*scale,(view.height()-at[1])*scale-1,.5)

    def test_native_host_position_size_focus_and_caret_survive_error_and_offer(self):
        for location in ((500,304),(155,10),(220,160)):
            with self.subTest(location=location):
                view=self.viewport()
                editor=SketchDimensionEditor(view)
                point=self.pixels(view,location)
                changes,done,events=[],[],[]
                class Observe(QtCore.QObject):
                    def eventFilter(self,_obj,event):
                        if event.type() in (QtCore.QEvent.Move,QtCore.QEvent.Resize,
                                             QtCore.QEvent.Hide,QtCore.QEvent.Show):
                            events.append(event.type())
                        return False
                watcher=Observe(editor)
                editor.installEventFilter(watcher)

                def preview(value,**_):
                    changes.append(value)
                    if value=='6':
                        return value
                    if value=='7':
                        raise DimensionReferenceOffer('This size is already determined by the sketch.', '6 mm')
                    raise ValueError('This formula references a missing dimension. ' * 14)

                editor.begin({'kind':'distance','value':6},preview,done.append,lambda:point,restore_focus=True)
                fixed=QtCore.QRect(editor.geometry())
                self.assertEqual(editor.field.geometry().topLeft(),QtCore.QPoint(0,0))
                events.clear()
                for text,offer in (('broken + reference',False),('7',True),('6',False)):
                    editor.field.setText(text)
                    editor.field.setCursorPosition(1)
                    self.assertFalse(editor.commit_reference())
                    editor.timer.timeout.emit()
                    self.app.processEvents()
                    self.assertEqual(editor.geometry(),fixed)
                    self.assertFalse(events)
                    self.assertTrue(editor.field.hasFocus())
                    self.assertEqual(editor.field.cursorPosition(),1)
                    self.assertEqual(editor.reference_button.isVisible(),offer)
                    if text!='6':
                        self.assertTrue(editor.feedback.isVisible())
                        self.assertTrue(view.rect().contains(editor.feedback.geometry()))
                        self.assertFalse(editor.feedback.geometry().intersects(editor.geometry()))
                        self.assertIn(editor.error.text(),editor.field.accessibleDescription())
                    else:
                        self.assertFalse(editor.feedback.isVisible())
                self.assertEqual(changes,['6','broken + reference','7','6'])
                QtTest.QTest.keyClick(editor.field,QtCore.Qt.Key_Escape)
                self.assertEqual(done,[None])
                self.assertFalse(editor.feedback.isVisible())
                self.assertFalse(view.ren_win.hooks)

    def test_keyboard_reference_is_explicit_and_never_uses_stale_measurement(self):
        view=self.viewport()
        editor=SketchDimensionEditor(view)
        done=[]
        checked=[]
        point=self.pixels(view,(280,210))

        def preview(value,*,driven=False):
            checked.append((value,driven))
            if driven:
                return 'measurement'
            raise DimensionReferenceOffer('Already fixed','8 mm')

        editor.begin({'kind':'distance','value':8},preview,done.append,lambda:point)
        self.assertTrue(editor.reference_button.isVisible())
        QtTest.QTest.keyClick(editor.field,QtCore.Qt.Key_Tab)
        self.assertTrue(editor.reference_button.hasFocus())
        editor.field.setText('8 + 1')
        self.assertTrue(editor.field.hasFocus())
        self.assertTrue(editor.reference_button.isHidden())
        self.assertFalse(editor.commit_reference())
        editor.timer.timeout.emit()
        QtTest.QTest.keyClick(editor.field,QtCore.Qt.Key_Tab)
        self.assertTrue(editor.reference_button.hasFocus())
        QtTest.QTest.keyClick(editor.reference_button,QtCore.Qt.Key_Backtab,QtCore.Qt.ShiftModifier)
        self.assertTrue(editor.field.hasFocus())
        QtTest.QTest.keyClick(editor.field,QtCore.Qt.Key_Tab)
        QtTest.QTest.keyClick(editor.reference_button,QtCore.Qt.Key_Return)
        self.assertEqual(checked,[('8',False),('8 + 1',False),('',True)])
        self.assertEqual(done,['measurement'])
        self.assertFalse(editor.feedback.isVisible())

    def test_camera_and_resize_reposition_both_layers_without_revalidation(self):
        view=self.viewport()
        editor=SketchDimensionEditor(view)
        point=list(self.pixels(view,(151,98)))
        attempts=[]
        def preview(text,**_):
            attempts.append(text)
            raise ValueError('Bad input')
        editor.begin({'kind':'angle','value':45},preview,lambda _:None,lambda:point)
        first=QtCore.QRect(editor.geometry())
        point[:]=self.pixels(view,(412,295))
        view.ren_win.render()
        for _ in range(3):
            self.app.processEvents()
        self.assertNotEqual(editor.geometry(),first)
        self.assertEqual(first.size(),editor.geometry().size())
        self.assertTrue(editor.field.hasFocus())
        self.assertFalse(editor.feedback.geometry().intersects(editor.geometry()))
        point[2]=1.01  # transient clip keeps last position without dropping focus
        view.ren_win.render()
        anchored=QtCore.QRect(editor.geometry())
        self.app.processEvents()
        self.assertEqual(editor.geometry(),anchored)
        view.resize(180,110)
        self.app.processEvents()
        self.assertTrue(view.rect().contains(editor.geometry()))
        self.assertTrue(view.rect().contains(editor.feedback.geometry()))
        self.assertEqual(attempts,['45'])
        sibling=editor.feedback
        editor.deleteLater()
        for _ in range(2):
            QtCore.QCoreApplication.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
        self.assertFalse(view.ren_win.hooks)
        self.assertFalse(isValid(sibling))


class UnchangedDimensionPreviewTest(unittest.TestCase):
    setUpClass=classmethod(driven_fixture.DimensionDrivenOfferTest.setUpClass.__func__)
    fixture=driven_fixture.DimensionDrivenOfferTest.fixture
    lines=driven_fixture.DimensionDrivenOfferTest.lines

    def test_open_invalid_cancel_and_same_value_keep_native_actors_and_history(self):
        graph,sketch,_=self.lines(existing=True)
        owner,manager,editor=self.fixture(graph,sketch)
        original=manager.history_edit_graph
        label=manager.history_dimension_text[2]
        stroke=manager.history_dimension_lines[2]
        with patch.object(manager,'render_history_sketch',wraps=manager.render_history_sketch) as redraw:
            self.assertTrue(owner.edit_scene_dimension(index=2))
            self.assertIs(manager.history_dimension_text[2],label)
            self.assertIs(manager.history_dimension_lines[2],stroke)
            self.assertFalse(label.GetVisibility())
            editor.field.setText('missing_parameter')
            editor.timer.timeout.emit()
            self.assertTrue(editor.feedback.isVisible())
            self.assertIs(manager.history_dimension_text[2],label)
            editor.cancel()
            self.assertTrue(label.GetVisibility())
            self.assertIs(manager.history_edit_graph,original)
            self.assertTrue(owner.edit_scene_dimension(index=2))
            QtTest.QTest.keyClick(editor.field,QtCore.Qt.Key_Return)
            self.assertIs(manager.history_edit_graph,original)
            self.assertTrue(label.GetVisibility())
            self.assertFalse(manager._constraint_changes)
            redraw.assert_not_called()
