"""Opt-in native Qt/VTK checks for in-place dimension editing and label dragging."""

import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from test_native_appearance_drag import LocalPointer
from UI.main.content import LayoutManager
from UI.main.sketch_precision_editor import viewport_position
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimension_session import dimension_palette


def dimensional_sketch():
    plane = Feature.create('Dimension test plane','datum_plane',{})
    item = Feature.create('Two independently dimensioned circles','planar_sketch',{
        'points':{'a':[-5.,0.],'b':[4.,2.]},
        'entities':[{'type':'circle','center':'a','radius':2.},{'type':'circle','center':'b','radius':2.5}],
        'constraints':[
            {'kind':'diameter','entities':[['a','@circle:0']],'value':4.,'placement':[-5.,4.]},
            {'kind':'diameter','entities':[['b','@circle:1']],'value':5.,'placement':[4.,6.]},
        ],
    },plane.id)
    return FeatureGraph([plane,item],{'size':3.}),item


class HostEvents(QtCore.QObject):
    def __init__(self,widget):
        super().__init__(widget)
        self.events = []
        widget.installEventFilter(self)

    def eventFilter(self,watched,event):
        if event.type() in (QtCore.QEvent.Show,QtCore.QEvent.Hide,QtCore.QEvent.Move,QtCore.QEvent.Resize):
            self.events.append(event.type())
        return super().eventFilter(watched,event)


class NativeSketchDimensionTest(TestCase):
    def setUp(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native pointer test requires an explicitly isolated display.')
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if self.app.platformName() != 'xcb':
            self.skipTest('Requires native Qt and VTK on X11.')
        folder = Path(self.enterContext(TemporaryDirectory()))
        prefs = QtCore.QSettings(str(folder/'preferences.ini'),QtCore.QSettings.IniFormat)
        self.window = QtWidgets.QMainWindow()
        central = QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings',return_value=prefs):
            self.view = LayoutManager(self.window,central)
        self.window.setCentralWidget(central)
        self.window.resize(1000,630)
        self.window.setLocale(QtCore.QLocale('ru_RU'))
        self.view.shell_language.configure('Russian',True)
        self.view.set_theme('dark')
        self.window.show()
        self.window.activateWindow()
        self.manager = self.view.action_manager
        self.plotter = self.view.plotter
        self.editor = self.view.sketch_dimension_editor
        self.addCleanup(self.plotter.close)
        self.addCleanup(self.window.close)
        self.addCleanup(self.view.recovery.timer.stop)
        self.addCleanup(self.finish_test)
        self.load_sketch(*dimensional_sketch())
        self.assertEqual(len(self.manager.history_dimension_labels),2)
        expected = float(os.getenv('QT_SCALE_FACTOR','1'))
        self.assertAlmostEqual(self.window.devicePixelRatioF(),expected)
        self.pointer = LocalPointer()
        self.addCleanup(self.pointer.close)

    def load_sketch(self,graph,sketch):
        self.sketch = sketch
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.view.edit_project_sketch(sketch)
        self.before = self.manager.history_edit_graph.to_data()
        self.plotter.camera_position = [(0.,1.,35.),(0.,1.,0.),(0.,1.,0.)]
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 10.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)

    def finish_test(self):
        self.editor.cancel()
        if self.manager.sketch_editing and self.manager.history_edit_id:
            self.view.stop_sketch_modifier()
            self.manager.cancel_history_sketch()

    def label_pixel(self,index):
        point = self.manager.history_dimension_labels[index][0]
        x,y = viewport_position(self.plotter,point)
        return QtCore.QPoint(x,y)

    def move_mouse(self,local):
        target = self.plotter.mapToGlobal(local)
        self.assertIs(self.app.widgetAt(target),self.plotter)
        QtGui.QCursor.setPos(target)
        QtTest.QTest.qWait(40)

    def open_value(self,index=0):
        position = self.label_pixel(index)
        # The real viewport widget receives the double-click event. No
        # model-side pick results or editor callbacks are replaced.
        QtTest.QTest.mouseDClick(self.plotter,QtCore.Qt.LeftButton,pos=position)
        # QTest sends the double-click press without the final native release.
        # Finish the gesture so the shared QApplication does not leave
        # shortcuts disabled for subsequent viewport tests.
        QtTest.QTest.mouseRelease(self.plotter,QtCore.Qt.LeftButton,pos=position)
        QtTest.QTest.qWait(70)
        self.assertEqual(self.app.mouseButtons(), QtCore.Qt.NoButton)
        self.assertTrue(self.editor.active)
        self.assertTrue(self.editor.isVisible())
        self.assertTrue(self.editor.field.hasFocus())
        self.assertIsNone(self.app.activeModalWidget())
        self.assertFalse(self.manager.history_dimension_text[index].GetVisibility())
        hidden_pixel = self.view.scene_selection._display_point(QtCore.QPointF(position))
        self.assertIsNone(self.manager._history_dimension_at(hidden_pixel))
        other = 1-index
        other_pixel = self.view.scene_selection._display_point(QtCore.QPointF(self.label_pixel(other)))
        self.assertEqual(self.manager._history_dimension_at(other_pixel),other)

    def current(self):
        return self.manager.history_edit_graph.feature_step(self.sketch.id).parameters['constraints']

    def test_native_exact_value_hit_beats_overlapping_badges_but_nearby_fallback_does_not(self):
        manager = self.manager
        caption = self.label_pixel(0)
        exact = self.view.scene_selection._display_point(QtCore.QPointF(caption))
        self.assertEqual(manager._history_dimension_at(exact, exact=True), 0)
        nearby = None
        for distance in range(3, 35):
            point = QtCore.QPointF(caption.x()+distance, caption.y())
            cursor = self.view.scene_selection._display_point(point)
            if manager._history_dimension_at(cursor) == 0 and manager._history_dimension_at(cursor, exact=True) is None:
                nearby = point
                break
        self.assertIsNotNone(nearby)
        with patch.object(manager, 'history_constraint_at', return_value=91), \
                patch.object(manager, 'history_offset_at', return_value='offset'), \
                patch.object(manager, 'history_pattern_at', return_value='pattern'), \
                patch.object(self.view, 'inspect_sketch_constraint', return_value=True) as inspect:
            self.assertTrue(self.view.edit_dimension_at(nearby))
            inspect.assert_called_once_with(91)
            self.assertFalse(self.editor.active)
            drag = manager.begin_placed_dimension_drag(exact)
            self.assertIsNotNone(drag)
            drag.cancel(render=False)
            self.open_value(0)
            self.assertTrue(self.editor.active)
            self.assertEqual(inspect.call_count, 1)
            QtTest.QTest.keyClick(self.editor.field, QtCore.Qt.Key_Escape)
        self.assertFalse(self.editor.active)
        self.assertEqual(manager.history_edit_graph.to_data(), self.before)

    def test_native_invalid_value_keeps_overlay_steady_then_apply_and_one_undo(self):
        self.open_value()
        watch = HostEvents(self.editor)
        rect = QtCore.QRect(self.editor.geometry())
        other = self.manager.history_dimension_text[1]
        self.assertTrue(other.GetVisibility())
        self.assertEqual(self.editor.field.text(),'4')
        self.assertEqual(self.editor.field.accessibleName(),'Диаметр')
        self.assertIn('Enter — применить, Esc — отменить.',self.editor.field.accessibleDescription())
        QtTest.QTest.keyClicks(self.editor.field,'unknown + 2')
        # Wait for the debounce plus real rendering under parallel test load,
        # not a fixed wall-time assumption about the native Qt timer.
        for _ in range(50):
            if self.editor.feedback.isVisible():
                break
            QtTest.QTest.qWait(40)
        self.assertTrue(self.editor.feedback.isVisible())
        self.assertIn('известные параметры',self.editor.error.text())
        self.assertTrue(self.editor.field.hasFocus())
        self.assertEqual(self.editor.geometry(),rect)
        self.assertFalse(watch.events)
        self.assertFalse(self.editor.feedback.geometry().intersects(rect))
        self.assertTrue(other.GetVisibility())
        self.assertEqual(self.manager.history_edit_graph.to_data(),self.before)
        QtTest.QTest.keyClick(self.editor.field,QtCore.Qt.Key_A,QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(self.editor.field,'2 * size')
        QtTest.QTest.keyClick(self.editor.field,QtCore.Qt.Key_Return)
        self.assertFalse(self.editor.active)
        self.assertEqual(self.current()[0]['value'],'2 * size')
        self.assertEqual(self.current()[1]['value'],5.)
        state = self.manager.history_edit_graph.results[self.sketch.id].constraint_status
        self.assertAlmostEqual(state.radii['@circle:0'],3.)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),self.before)

    def test_camera_changes_anchor_without_closing_or_resetting_the_native_editor(self):
        self.open_value()
        before = QtCore.QRect(self.editor.geometry())
        stationary_text = self.editor.field.text()
        self.editor.field.setCursorPosition(0)
        watch = HostEvents(self.editor)
        self.plotter.camera.azimuth += 13.
        self.plotter.render()
        QtTest.QTest.qWait(120)
        self.assertNotEqual(self.editor.geometry(),before)
        self.assertEqual(self.editor.geometry().size(),before.size())
        self.assertEqual(watch.events,[QtCore.QEvent.Move])
        self.assertEqual(self.editor.field.text(),stationary_text)
        self.assertTrue(self.editor.field.hasFocus())
        self.assertEqual(self.editor.field.cursorPosition(),0)
        QtTest.QTest.keyClick(self.editor.field,QtCore.Qt.Key_Escape)
        self.assertFalse(self.editor.active)
        self.assertTrue(self.manager.history_dimension_text[0].GetVisibility())
        self.assertEqual(self.manager.history_edit_graph.to_data(),self.before)

    def test_native_parallel_pan_follows_inline_field_and_restores_other_labels_contrast(self):
        renderer = self.plotter.renderer
        renderer.SetBackground(.09,.12,.16)
        renderer.SetBackground2(.54,.60,.69)
        renderer.GradientBackgroundOn()
        self.plotter.render()
        self.open_value(0)
        text = self.manager.history_dimension_text[1]
        initial_color = np.asarray(text.GetTextProperty().GetBackgroundColor())
        initial_box = QtCore.QRect(self.editor.geometry())
        watch = HostEvents(self.editor)
        formula = self.editor.field.text()
        camera = self.plotter.camera
        position,focal = np.asarray(camera.position),np.asarray(camera.focal_point)
        shift = np.asarray(camera.up)*2.5
        camera.position = tuple(position+shift)
        camera.focal_point = tuple(focal+shift)
        self.plotter.render()
        QtTest.QTest.qWait(100)
        expected = dimension_palette(self.plotter,text)[1]
        self.assertGreater(np.linalg.norm(expected-initial_color),.03)
        np.testing.assert_allclose(text.GetTextProperty().GetBackgroundColor(),expected,atol=1.e-8)
        self.assertIs(self.manager.history_dimension_text[1],text)
        self.assertFalse(self.manager.history_dimension_text[0].GetVisibility())
        self.assertNotEqual(self.editor.geometry(),initial_box)
        self.assertEqual(self.editor.geometry().size(),initial_box.size())
        self.assertEqual(watch.events,[QtCore.QEvent.Move])
        self.assertEqual(self.editor.field.text(),formula)
        self.assertTrue(self.editor.field.hasFocus())
        QtTest.QTest.keyClick(self.editor.field,QtCore.Qt.Key_Escape)
        self.assertEqual(self.manager.history_edit_graph.to_data(),self.before)

    def verify_placement_shortcuts(self, projection, identity, after, before_anchor):
        # Use the real main-window shortcuts after the physical mouse drag.
        # Neither the VTK label props nor the sketch state may be replaced.
        graph = self.manager.history_edit_graph
        original_props = tuple(self.manager.history_dimension_text.values())
        geometry = graph.results[identity]
        selected = projection.dimensions[0][0]
        moved_anchor = np.array(selected.label[0])
        self.plotter.setFocus()
        with (patch.object(FeatureGraph, '_build', side_effect=AssertionError('placement must not solve geometry')),
              patch.object(self.manager, 'render_history_sketch', side_effect=AssertionError('no blank actor frame'))):
            QtTest.QTest.keySequence(self.plotter, QtGui.QKeySequence('Ctrl+Z'))
            self.assertEqual(self.manager.history_edit_graph.to_data(), self.before)
            self.assertIs(self.manager.history_edit_graph.results[identity], geometry)
            np.testing.assert_array_equal(selected.label[0], before_anchor)
            QtTest.QTest.keySequence(self.plotter, QtGui.QKeySequence('Ctrl+Y'))
            self.assertEqual(self.manager.history_edit_graph.to_data(), after)
            self.assertIs(self.manager.history_edit_graph.results[identity], geometry)
            np.testing.assert_array_equal(selected.label[0], moved_anchor)
        self.assertIs(self.manager.history_dimension_projection, projection)
        self.assertEqual(tuple(self.manager.history_dimension_text.values()), original_props)
        self.assertFalse(self.editor.active)

    def test_native_mouse_drag_moves_label_but_never_drives_a_dimension(self):
        projection = self.manager.history_dimension_projection
        before_anchor = np.array(projection.dimensions[0][0].label[0])
        start = self.label_pixel(0)
        self.move_mouse(start)
        self.pointer.button(True)
        QtTest.QTest.qWait(50)
        self.move_mouse(start+QtCore.QPoint(-43,-47))
        self.move_mouse(start+QtCore.QPoint(-47,-49))
        self.pointer.button(False)
        QtTest.QTest.qWait(90)
        self.assertIsNone(self.view.scene_selection.dimension_drag)
        dimensions = self.current()
        self.assertNotEqual(dimensions[0]['placement'],[-5.,4.])
        self.assertEqual(dimensions[0]['value'],4.)
        self.assertEqual(dimensions[1]['placement'],[4.,6.])
        self.assertFalse(self.editor.active)
        self.verify_placement_shortcuts(projection, self.sketch.id,
                                        self.manager.history_edit_graph.to_data(), before_anchor)

    def test_native_automatic_lower_left_angle_moves_its_inline_editor_hit_target_on_undo_and_redo(self):
        self.finish_test()
        plane = Feature.create('Native angle support', 'datum_plane', {})
        original = {'kind': 'angle', 'entities': [['a', 'b'], ['c', 'd']], 'angle_sector': True,
                    'centered_angle_label': True, 'value': 60.}
        neighbor = {'kind': 'diameter', 'entities': [['e', '@circle:2']], 'value': 3., 'placement': [5., 5.]}
        sketch = Feature.create('Two native dimensions', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [-7., 0.], 'c': [0., 0.], 'd': [-3.5, -3.5*math.sqrt(3.)],
                       'e': [6., 2.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']},
                         {'type': 'circle', 'center': 'e', 'radius': 1.5}],
            'constraints': [original, neighbor],
        }, plane.id)
        self.load_sketch(FeatureGraph([plane, sketch]), sketch)
        projection = self.manager.history_dimension_projection
        angle, original_annotation = projection.dimensions[0]
        other_label = self.manager.history_dimension_text[1]
        curve_props = tuple(self.manager.history_segment_actors)
        ordinary_style = [(prop.GetProperty().GetColor(), prop.GetProperty().GetLineWidth()) for prop in curve_props]
        x, y = original_annotation[0]
        self.assertLess(x, 0.)
        self.assertLess(y, 0.)
        self.assertNotIn('placement', self.current()[0])
        old_pixel = self.label_pixel(0)
        self.move_mouse(old_pixel)
        self.pointer.button(True)
        QtTest.QTest.qWait(50)
        self.move_mouse(old_pixel + QtCore.QPoint(-57, 34))
        self.move_mouse(old_pixel + QtCore.QPoint(-65, 38))
        self.pointer.button(False)
        QtTest.QTest.qWait(90)
        moved_pixel = self.label_pixel(0)
        self.assertGreater((moved_pixel - old_pixel).manhattanLength(), 45)
        data = self.manager.history_edit_graph.to_data()
        self.assertIn('placement', self.current()[0])
        self.assertEqual(self.current()[1], neighbor)

        def activate_at(expected, vacant):
            hit = self.view.scene_selection._display_point
            self.assertEqual(self.manager._history_dimension_at(hit(QtCore.QPointF(expected))), 0)
            self.assertIsNone(self.manager._history_dimension_at(hit(QtCore.QPointF(vacant))))
            QtTest.QTest.mouseDClick(self.plotter, QtCore.Qt.LeftButton, pos=vacant)
            QtTest.QTest.mouseRelease(self.plotter, QtCore.Qt.LeftButton, pos=vacant)
            QtTest.QTest.qWait(45)
            self.assertFalse(self.editor.active)
            self.open_value()
            self.assertEqual(self.editor.field.text(), '60')
            QtTest.QTest.keyClick(self.editor.field, QtCore.Qt.Key_Escape)
            self.assertFalse(self.editor.active)
            self.assertTrue(other_label.GetVisibility())

        self.manager.set_history_selection([('constraint', 0)])
        self.assertNotEqual([(prop.GetProperty().GetColor(), prop.GetProperty().GetLineWidth())
                             for prop in curve_props], ordinary_style)
        self.plotter.setFocus()
        QtTest.QTest.keySequence(self.plotter, QtGui.QKeySequence('Ctrl+Z'))
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.before)
        self.assertEqual(self.current()[0], original)
        self.assertEqual(self.label_pixel(0), old_pixel)
        self.assertFalse(self.manager.history_selection_items)
        self.assertEqual([(prop.GetProperty().GetColor(), prop.GetProperty().GetLineWidth())
                          for prop in curve_props], ordinary_style)
        activate_at(old_pixel, moved_pixel)
        self.plotter.setFocus()
        QtTest.QTest.keySequence(self.plotter, QtGui.QKeySequence('Ctrl+Y'))
        self.assertEqual(self.manager.history_edit_graph.to_data(), data)
        self.assertEqual(self.label_pixel(0), moved_pixel)
        activate_at(moved_pixel, old_pixel)
        self.assertIs(self.manager.history_dimension_projection, projection)
        self.assertIs(projection.dimensions[0][0], angle)
        self.assertIs(self.manager.history_dimension_text[1], other_label)

    def test_native_unplaced_angle_stays_on_screen_during_lower_left_pointer_motion(self):
        self.finish_test()
        plane = Feature.create('Preview plane', 'datum_plane', {})
        sketch = Feature.create('Unplaced angle', 'planar_sketch', {
            'points': {'a': [-7., 0.], 'b': [0., 0.], 'c': [0., -6.], 'e': [5., 3.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']},
                         {'type': 'line', 'points': ['b', 'c']},
                         {'type': 'circle', 'center': 'e', 'radius': 1.5}],
            'constraints': [
                {'kind': 'diameter', 'entities': [['e', '@circle:2']],
                 'value': 3., 'placement': [5., 5.]},
            ],
        }, plane.id)
        self.load_sketch(FeatureGraph([plane, sketch]), sketch)
        self.manager.snap_to_grid = self.manager.snap_to_points = False
        before = self.manager.history_edit_graph.to_data()

        def move(point):
            world = self.manager.get_global_pos_in_sketch(point)
            self.move_mouse(QtCore.QPoint(*map(round, viewport_position(self.plotter, world))))

        def click(point):
            move(point)
            self.pointer.button(True)
            QtTest.QTest.qWait(20)
            self.pointer.button(False)
            QtTest.QTest.qWait(55)
            self.assertEqual(self.app.mouseButtons(), QtCore.Qt.NoButton)

        self.view.command_actions['dimension_angle'].trigger()
        session = self.manager.sketch_modifier
        self.assertIsNotNone(session)
        click((-3.9, 0.))
        click((0., -3.4))
        self.assertEqual(session.pending['kind'], 'angle')
        move((-3.8, -2.))
        preview = session.dimension_actors
        neighbor = self.manager.history_dimension_text[0]
        line, label = preview.actors
        renderer = self.plotter.renderer
        frames = []

        def observe(_renderer, _event):
            frames.append((bool(renderer.HasViewProp(line) and line.GetVisibility()),
                           bool(renderer.HasViewProp(label) and label.GetVisibility()),
                           bool(renderer.HasViewProp(neighbor) and neighbor.GetVisibility())))

        observer = renderer.AddObserver('EndEvent', observe)
        try:
            anchors = []
            for point in ((-2.8, -1.6), (-3.6, -2.4), (-4.2, -2.8),
                          (-5.1, -3.2), (-4.1, -2.7), (-3.5, -2.2)):
                drawn = len(frames)
                move(point)
                self.assertGreater(len(frames), drawn, point)
                self.assertIs(session.dimension_actors, preview)
                self.assertIs(self.manager.history_dimension_text[0], neighbor)
                self.assertEqual(self.manager.history_edit_graph.to_data(), before)
                x, y = self.manager.get_local_pos_in_sketch(preview.label[0])
                self.assertLess(x, 0.)
                self.assertLess(y, 0.)
                self.assertAlmostEqual(x, y, places=7)
                self.assertIn('90', label.GetInput())
                anchors.append((round(x, 4), round(y, 4)))
            self.assertGreaterEqual(len(set(anchors)), 5)
            self.assertTrue(all(frame == (True, True, True) for frame in frames), frames)
        finally:
            renderer.RemoveObserver(observer)

        click((-4., -2.5))
        self.assertTrue(self.editor.active)
        self.assertTrue(self.manager.history_dimension_text[0].GetVisibility())
        QtTest.QTest.keyClick(self.editor.field, QtCore.Qt.Key_Escape)
        self.assertFalse(self.editor.active)
        self.assertTrue(self.manager.history_dimension_text[0].GetVisibility())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_native_angle_drag_keeps_the_readout_on_the_bisector_not_under_the_pointer(self):
        self.finish_test()
        plane = Feature.create('Native angle support','datum_plane',{})
        old = {'kind':'angle','entities':[['a','b'],['c','d']],'angle_sector':True,
               'centered_angle_label':True,'value':60.,'placement':[2.,4.]}
        sketch = Feature.create('Angle test','planar_sketch',{
            'points':{'a':[0.,0.],'b':[6.,0.],'c':[0.,0.],'d':[3.,3.*math.sqrt(3.)]},
            'entities':[{'type':'line','points':['a','b']},{'type':'line','points':['c','d']}],
            'constraints':[old],
        },plane.id)
        self.load_sketch(FeatureGraph([plane,sketch]),sketch)
        projection = self.manager.history_dimension_projection
        before_anchor = np.array(projection.dimensions[0][0].label[0])
        start = self.label_pixel(0)
        self.move_mouse(start)
        self.pointer.button(True)
        QtTest.QTest.qWait(65)
        self.move_mouse(start+QtCore.QPoint(-32,-39))
        self.move_mouse(start+QtCore.QPoint(-38,-44))
        self.pointer.button(False)
        QtTest.QTest.qWait(90)
        (new,) = self.current()
        x,y = new['placement']
        self.assertAlmostEqual(math.atan2(y,x),math.pi/6.,places=8)
        self.assertNotAlmostEqual(math.hypot(x,y),math.hypot(*old['placement']),places=5)
        self.assertEqual(new['value'],old['value'])
        self.assertEqual(new['entities'],old['entities'])
        self.assertIsNone(self.view.scene_selection.dimension_drag)
        self.verify_placement_shortcuts(projection, sketch.id,
                                        self.manager.history_edit_graph.to_data(), before_anchor)

    def test_opposite_sector_context_moves_only_the_angle_actor_and_is_transactional(self):
        self.finish_test()
        plane = Feature.create('Opposite angle support', 'datum_plane', {})
        original = {'kind': 'angle', 'entities': [['a', 'b'], ['c', 'd']],
                    'angle_sector': True, 'centered_angle_label': True, 'value': 60.}
        neighbor = {'kind': 'diameter', 'entities': [['e', '@circle:2']], 'value': 3., 'placement': [5., 5.]}
        sketch = Feature.create('Context angle', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [7., 0.], 'c': [0., 0.],
                       'd': [3.5, 3.5*math.sqrt(3.)], 'e': [6., 2.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']},
                         {'type': 'circle', 'center': 'e', 'radius': 1.5}],
            'constraints': [original, neighbor],
        }, plane.id)
        self.load_sketch(FeatureGraph([plane, sketch]), sketch)
        projection = self.manager.history_dimension_projection
        angle, original_annotation = projection.dimensions[0]
        other_label = self.manager.history_dimension_text[1]
        previous_result = self.manager.history_edit_graph.results[sketch.id]
        old_pixel = self.label_pixel(0)

        def selection_action():
            menu = QtWidgets.QMenu(self.window)
            self.view.add_sketch_context_items(menu)
            action = next((item for item in menu.actions()
                           if item.text() == 'Перенести в противоположный сектор'), None)
            return menu, action

        self.manager.set_history_selection([('constraint', 1)])
        self.assertIsNone(selection_action()[1])
        self.manager.set_history_selection([('constraint', 0)])
        menu, action = selection_action()
        self.assertIsNotNone(action)
        self.manager.set_history_selection([('constraint', 1)])
        action.trigger()
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.before)
        self.manager.set_history_selection([('constraint', 0)])
        action.trigger()
        moved = self.manager.history_edit_graph.to_data()
        moved_pixel = self.label_pixel(0)
        self.assertNotEqual(moved_pixel, old_pixel)
        np.testing.assert_allclose(projection.dimensions[0][1][0], -original_annotation[0], atol=1.e-9)
        self.assertIs(self.manager.history_edit_graph.results[sketch.id], previous_result)
        self.assertEqual(self.current()[1], neighbor)
        action.trigger()  # stale menu captured the old graph
        self.assertEqual(self.manager.history_edit_graph.to_data(), moved)
        self.open_value()
        self.assertEqual(self.editor.field.text(), '60')
        QtTest.QTest.keyClick(self.editor.field, QtCore.Qt.Key_Escape)
        self.plotter.setFocus()
        QtTest.QTest.keySequence(self.plotter, QtGui.QKeySequence('Ctrl+Z'))
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.before)
        self.assertEqual(self.label_pixel(0), old_pixel)
        QtTest.QTest.keySequence(self.plotter, QtGui.QKeySequence('Ctrl+Y'))
        self.assertEqual(self.manager.history_edit_graph.to_data(), moved)
        self.assertEqual(self.label_pixel(0), moved_pixel)
        self.assertIs(projection.dimensions[0][0], angle)
        self.assertIs(self.manager.history_dimension_text[1], other_label)
