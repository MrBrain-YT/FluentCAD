"""Form selection follows the visible control cell, not a rear marker."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.bezier_z_drag import project
from UI.model.form_shared_box import (
    SHARED_EXTENDED_CAGE, SHARED_VOLUME_CAGE, shared_adjacent_face_strip, shared_box_arguments,
    shared_box_chart, shared_box_face_strip, shared_face_chart, shared_face_indices, transform_shared_box_cage,
)
from UI.model.shared_cage_pick import SharedCageFacePicker


def cage_cell(chart, side, row, col):
    values = np.asarray(shared_face_chart(chart, side).control_rows)
    return (values[row,col] + values[row+1,col] + values[row,col+1] + values[row+1,col+1]) / 4.


class SharedFaceRayTest(unittest.TestCase):
    def test_all_sides_hit_front_unique_cell_even_with_aligned_back_wall(self):
        chart = shared_box_chart(shared_box_arguments(origin=(124., -31., 83.), size=(23., 28., 33.),
                                                      spans=(1, 3, 5)))
        picker = SharedCageFacePicker(chart)
        for side in range(6):
            with self.subTest(side=side):
                target = cage_cell(chart,side,1,1)
                normal = np.eye(3)[side//2] * (1 if side%2 else -1)
                result = picker.pick(target + 120. * normal, -9. * normal)
                self.assertEqual((result.side,result.row,result.col),(side,1,1))
                np.testing.assert_allclose(result.position,target,atol=1.e-11,rtol=0.)
                back = picker.pick(target - 120. * normal,normal)
                self.assertEqual(back.side,side^1)
                self.assertGreater(np.linalg.norm(np.asarray(back.position)-target), 20.)

    def test_internal_seam_cycles_visible_comparator_refuses_double_cell(self):
        chart = shared_box_chart(shared_box_arguments())
        rows = np.asarray(shared_face_chart(chart,5).control_rows)
        wall = (rows[1,2]+rows[2,2])/2.
        picker = SharedCageFacePicker(chart)
        self.assertIsNone(picker.pick(wall+(0.,0.,70.),(0.,0.,-1.)))
        self.assertIsNone(picker.pick(rows[0,0]+(0.,0.,70.),(0.,0.,-1.)))
        cells = []
        for shift in (-.1,.1):
            hit = picker.pick(wall+(shift,0.,70.),(0.,0.,-1.))
            self.assertEqual(hit.side,5)
            cells.append((hit.row,hit.col))
        self.assertEqual(cells[0][0],cells[1][0])
        self.assertEqual(abs(cells[0][1] - cells[1][1]),1)

    def test_warped_faces_and_oblique_ray_rebuild_from_actual_authored_cage(self):
        args = shared_box_arguments(origin=(-13.,-18.,2.))
        config = transform_shared_box_cage(args,5,1,1,'vertex',translation=(.2,-.18,.4),
                                            rotation_axis='z',degrees=0.,factor=1.)
        chart = shared_box_chart(config)
        rows = np.asarray(shared_face_chart(chart,5).control_rows)
        target = .26*rows[1,1]+.31*rows[1,2]+.43*rows[2,2]
        ray = np.array([-.31,.28,-1.])
        result = SharedCageFacePicker(chart).pick(target-50.*ray,ray)
        self.assertEqual((result.side,result.row,result.col),(5,1,1))
        np.testing.assert_allclose(result.position,target,atol=1.e-10,rtol=0.)
        self.assertGreater(result.position[2],args['origin'][2]+args['size'][2])

    def test_unprojectable_or_invalid_ray_never_picks_dummy_cell(self):
        picker = SharedCageFacePicker(shared_box_chart(shared_box_arguments()))
        for origin, ray in (((0.,0.,0.),(0.,0.,0.)),((0.,0.,0.),(np.nan,1.,0.)),
                            ((1.,1.),(1.,0.,0.)),((0.,0.,100.),(0.,0.,1.)),
                            ((101.,101.,100.),(0.,0.,-1.)),((np.inf,0.,0.),(0.,0.,-1.))):
            with self.subTest(origin=origin,ray=ray):
                self.assertIsNone(picker.pick(origin,ray))


class SharedStripAcrossSeamTest(unittest.TestCase):
    def test_cells_sharing_real_boundary_edges_connect_on_all_twelve_seams(self):
        chart = shared_box_chart(shared_box_arguments(spans=(1,3,5)))
        cells = {}
        for side in range(6):
            indices = shared_face_indices(chart,side)
            for row in range(len(indices)-1):
                for col in range(len(indices[0])-1):
                    boundary = {indices[j][i] for j in (row,row+1) for i in (col,col+1)}
                    cells[side,row,col] = boundary
        pairs = set()
        for first, a in cells.items():
            for second, b in cells.items():
                if first[0]>=second[0] or len(a & b)!=2:
                    continue
                r = shared_adjacent_face_strip(chart,first,second)
                l = shared_adjacent_face_strip(chart,second,first)
                self.assertIn(r,('faces_u_loop','faces_v_loop'))
                self.assertIn(l,('faces_u_loop','faces_v_loop'))
                left = set(sum(shared_box_face_strip(chart,*first,l),()))
                right = set(sum(shared_box_face_strip(chart,*second,r),()))
                self.assertEqual(left,right)
                self.assertTrue((a|b)<=left)
                pairs.add((first[0],second[0]))
        self.assertEqual(len(pairs),12)

    def test_no_strip_from_corner_only_overlap_or_unrelated_cells(self):
        chart = shared_box_chart(shared_box_arguments())
        for first,second in (((5,1,1),(5,2,2)),((5,1,1),(5,3,1)),((0,0,0),(1,0,0)),
                             ((0,0,0),(0,0,0)),(None,(0,0,0)),((0,0,0),(6,0,0))):
            with self.subTest(first=first,second=second):
                self.assertIsNone(shared_adjacent_face_strip(chart,first,second))


class NativeFrontCageSelectionTest(unittest.TestCase):
    def test_actual_cage_click_beats_hidden_back_side_then_extends_selection_to_closed_strip(self):
        self._native_panel(extension=False)

    def test_alt_drag_can_grab_an_off_center_cell_on_another_visible_side(self):
        self._native_panel(extension=True)

    def test_real_adjacent_cells_on_different_visible_sides_join_the_same_strip(self):
        self._native_panel(extension=False,across_seam=True)

    def _native_panel(self, *, extension, across_seam=False):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager
        from UI.main.form_shared_box_dialog import open_shared_form_box

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if app.platformName() != 'xcb':
            self.skipTest('Native Qt/VTK X11 display required.')
        with TemporaryDirectory() as work:
            prefs = QtCore.QSettings(str(Path(work)/'settings.ini'),QtCore.QSettings.IniFormat)
            window = QtWidgets.QMainWindow()
            central = QtWidgets.QWidget()
            with patch('PySide6.QtCore.QSettings',return_value=prefs):
                owner = LayoutManager(window,central)
            window.setCentralWidget(central)
            window.resize(1150,760)
            window.show()
            window.activateWindow()
            viewport = owner.plotter
            manager = owner.action_manager
            self.addCleanup(viewport.close)
            self.addCleanup(window.close)
            self.addCleanup(owner.recovery.timer.stop)
            chart = shared_box_chart(shared_box_arguments())
            baseline = manager.parametric_graph
            errors = []

            def drive():
                pane = owner.panel_inputs.active_dialog
                try:
                    face = pane.findChild(QtWidgets.QComboBox,'sharedFormFace')
                    mode = pane.findChild(QtWidgets.QComboBox,'sharedFormSelection')
                    auto = pane.findChild(QtWidgets.QCheckBox,'sharedFormAutoFace')
                    row = pane.findChild(QtWidgets.QComboBox,'sharedFormRow')
                    col = pane.findChild(QtWidgets.QComboBox,'sharedFormPoint')
                    self.assertEqual(face.currentIndex(),5)
                    self.assertFalse(auto.isEnabled())
                    mode.setCurrentIndex(mode.findData('face'))
                    self.assertTrue(auto.isEnabled())
                    auto.setChecked(True)
                    camera = (-85.,28.,69.) if across_seam else (-85.,39.,34.) if extension else (-85.,12.5,10.)
                    viewport.camera_position = [camera,(0.,12.5,10.),(0.,0.,1.)]
                    viewport.camera.parallel_projection = True
                    viewport.camera.parallel_scale = 21.
                    viewport.reset_camera_clipping_range()
                    viewport.render()
                    QtTest.QTest.qWait(120)

                    def pixel(side,j,i):
                        x,y,_ = project(viewport,cage_cell(chart,side,j,i))
                        return QtCore.QPoint(round(x),round(y))

                    if extension:
                        rows = np.asarray(shared_face_chart(chart,0).control_rows)
                        chosen = .55*rows[2,1]+.2*rows[2,2]+.25*rows[3,1]
                        px = project(viewport,chosen)
                        moved = project(viewport,chosen-(1.4,0.,0.))
                        dx,dy = moved[:2]-px[:2]
                        start = QtCore.QPoint(round(px[0]),round(px[1]))
                        self.assertGreater((start-pixel(0,2,1)).manhattanLength(),9)
                        end = QtCore.QPointF(start.x()+dx,start.y()+dy)
                        span = pane.findChild(QtWidgets.QSpinBox,'sharedFormSpansX')
                        width = pane.findChild(QtWidgets.QDoubleSpinBox,'sharedFormSizeX')
                        left,none,alt = QtCore.Qt.LeftButton,QtCore.Qt.NoButton,QtCore.Qt.AltModifier
                        def send(kind,button,buttons):
                            native = QtGui.QMouseEvent(kind,end,QtCore.QPointF(viewport.mapToGlobal(end.toPoint())),
                                                       button,buttons,alt)
                            QtCore.QCoreApplication.sendEvent(viewport,native)
                        def pull():
                            QtTest.QTest.mousePress(viewport,left,alt,pos=start)
                            send(QtCore.QEvent.MouseMove,none,left)
                        auto.setChecked(False)
                        pull()
                        send(QtCore.QEvent.MouseButtonRelease,left,none)
                        self.assertEqual((face.currentIndex(),width.value(),span.value()),(5,30.,2))
                        auto.setChecked(True)
                        pull()
                        self.assertEqual((face.currentIndex(),row.currentIndex(),col.currentIndex()),(0,2,1))
                        self.assertAlmostEqual(width.value(),31.4,delta=.03)
                        self.assertEqual(span.value(),5)
                        QtTest.QTest.keyClick(viewport,QtCore.Qt.Key_Escape)
                        send(QtCore.QEvent.MouseButtonRelease,left,none)
                        self.assertEqual((width.value(),span.value()),(30.,2))
                        pull()
                        send(QtCore.QEvent.MouseButtonRelease,left,none)
                        self.assertAlmostEqual(width.value(),31.4,delta=.03)
                    else:
                        if across_seam:
                            top = shared_face_indices(chart,5)
                            band = {top[j][i] for j in (2,3) for i in (0,1)}
                            side = shared_face_indices(chart,0)
                            j,i = next((j,i) for j in range(len(side)-1) for i in range(len(side[0])-1)
                                       if len(band & {side[r][c] for r in (j,j+1) for c in (i,i+1)})==2)
                            first,second = (0,j,i),(5,2,0)
                        else:
                            first,second = (0,2,0),(0,2,1)
                        QtTest.QTest.mouseClick(viewport,QtCore.Qt.LeftButton,pos=pixel(*first))
                        self.assertEqual((face.currentIndex(),row.currentIndex(),col.currentIndex()),first)
                        QtTest.QTest.mouseDClick(viewport,QtCore.Qt.LeftButton,pos=pixel(*second))
                        self.assertEqual((face.currentIndex(),row.currentIndex(),col.currentIndex()),second)
                        self.assertEqual(mode.currentData(),'faces_u_loop')
                        expected = sum(shared_box_face_strip(chart,*second,'faces_u_loop'),())
                        actor = viewport.actors['shared-form-box-selected-strip']
                        self.assertEqual(actor.GetMapper().GetInput().GetNumberOfPoints(),len(expected))
                        self.assertIs(manager.parametric_graph,baseline)
                        pane.findChild(QtWidgets.QDoubleSpinBox,'sharedFormOffsetX').setValue(-.12)
                        pane.findChild(QtWidgets.QPushButton,'sharedFormMove').click()
                    self.assertIs(manager.parametric_graph,baseline)
                    _, _, buttons = owner.operation_panel.hosted_buttons
                    buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                except Exception as exc:
                    errors.append(exc)
                    if pane is not None:
                        pane.reject()

            QtCore.QTimer.singleShot(100,drive)
            try:
                accepted = open_shared_form_box(owner)
                if errors:
                    raise errors[0]
                self.assertTrue(accepted)
                from test_shared_form_atomic_finish import assert_finished_form
                feature = assert_finished_form(self, manager.parametric_graph)
                if extension:
                    self.assertTrue(feature.parameters[SHARED_EXTENDED_CAGE])
                    box = manager.current_part.bounding_box()
                    self.assertAlmostEqual(box.min.X,-1.4,delta=.03)
                    self.assertAlmostEqual(box.max.X,30.,delta=3.e-7)
                    self.assertEqual(tuple(feature.parameters['spans']),(5,2,2))
                    result = shared_box_chart(feature.parameters)
                    original_rim = chart.points[...,-1,:] * chart.size + chart.origin
                    current_rim = result.points[...,-1,:] * result.size + result.origin
                    np.testing.assert_allclose(current_rim,original_rim,atol=1.e-10,rtol=0.)
                else:
                    updated = np.asarray(feature.parameters[SHARED_VOLUME_CAGE]).reshape(chart.points.shape)
                    key = (5,2,0) if across_seam else (0,2,1)
                    expected = set(sum(shared_box_face_strip(chart,*key,'faces_u_loop'),()))
                    changed = {tuple(key) for key in np.argwhere(np.abs(updated[...,0])>1.e-9)}
                    self.assertSetEqual(changed,expected)
                    np.testing.assert_allclose([updated[key][0] for key in expected],-.12)
                self.assertTrue(manager.undo_solid())
                self.assertIsNone(manager.current_part)
            finally:
                window.removeEventFilter(owner.recovery)


if __name__ == '__main__':
    unittest.main()
