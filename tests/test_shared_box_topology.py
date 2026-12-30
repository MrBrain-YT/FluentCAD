"""Exact shared-cage cell insertion, reversible station removal and real cage sliding."""
from copy import deepcopy
import unittest
from unittest.mock import Mock,patch

import numpy as np
from UI.model.form_shared_box import (
    SHARED_VOLUME_CAGE,shared_box_arguments,shared_box_chart,shared_box_volume,
    transform_shared_box_cage,insert_shared_volume_knot,native_shared_box_face,build_shared_form_box,
)
from UI.model.form_box import FORM_BOX_AXIS_KNOTS
from UI.model.shared_box_topology import (
    refine_shared_face_cell,remove_shared_station_exact,simple_shared_station,slide_shared_volume_slice,
)
from test_form_shared_box import compare_faces


def shape():
    args=shared_box_arguments(size=(20.,25.,30.),spans=(2,2,2))
    return transform_shared_box_cage(args,5,1,1,'vertex',translation=(.1,.2,.7),
                                     rotation_axis='z',degrees=0.,factor=1.)


class SharedTopologyTest(unittest.TestCase):
    def assert_faces(self,before,after):
        a,b=shared_box_chart(before),shared_box_chart(after)
        for i in range(6):
            compare_faces(self,native_shared_box_face(a,i),native_shared_box_face(b,i))
        self.assertAlmostEqual(shared_box_volume(a),shared_box_volume(b),places=6)
        self.assertTrue(build_shared_form_box(after).is_valid)

    def test_exact_insert_and_remove_in_all_directions_without_changing_faces(self):
        for axis in (0,1,2):
            with self.subTest(axis=axis):
                args=shape();original=deepcopy(args)
                inserted=insert_shared_volume_knot(args,axis,.37)
                self.assert_faces(args,inserted)
                removed=remove_shared_station_exact(inserted,axis,.37)
                self.assert_faces(args,removed)
                self.assertEqual(removed['spans'],args['spans'])
                np.testing.assert_allclose(removed[SHARED_VOLUME_CAGE],args[SHARED_VOLUME_CAGE],atol=1.e-10)
                self.assertEqual(args,original)
                changed=transform_shared_box_cage(inserted,5,1,1,'vertex',translation=(.1,.15,.25),
                                                 rotation_axis='z',degrees=0.,factor=1.)
                snapshot=deepcopy(changed)
                if axis!=2:
                    with self.assertRaisesRegex(ValueError,'change the solid'):
                        remove_shared_station_exact(changed,axis,.37)
                self.assertEqual(changed,snapshot)

    def test_exact_cell_refinement_all_faces_and_selected_new_shared_pole(self):
        for side in range(6):
            with self.subTest(side=side):
                args=shape()
                refined,anchor=refine_shared_face_cell(args,side,1,1)
                self.assert_faces(args,refined)
                self.assertEqual(sum(refined['spans']),sum(args['spans'])+2)
                self.assertTrue(all(i>0 for i in anchor))
                edited=transform_shared_box_cage(refined,side,*anchor,'vertex',translation=(.05,.05,.05),
                                                 rotation_axis='z',degrees=0.,factor=1.)
                self.assertTrue(build_shared_form_box(edited).is_valid)
                self.assertNotEqual(edited[SHARED_VOLUME_CAGE],refined[SHARED_VOLUME_CAGE])

    def test_simple_topology_changes_shaped_faces_but_preserves_straight_reference(self):
        plain=shared_box_arguments()
        self.assert_faces(plain,simple_shared_station(plain,0,.37))
        args=shape()
        before=shared_box_chart(args)
        result=simple_shared_station(args,0,.37)
        after=shared_box_chart(result)
        face_before=native_shared_box_face(before,5)
        face_after=native_shared_box_face(after,5)
        self.assertTrue(build_shared_form_box(result).is_valid)
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        a,b=BRepAdaptor_Surface(face_before.wrapped),BRepAdaptor_Surface(face_after.wrapped)
        change=max(a.Value(u,v).Distance(b.Value(u,v)) for u in (.11,.23,.37,.51,.73) for v in (.23,.47,.71))
        self.assertGreater(change,1.e-5)
        self.assertEqual(result['spans'],[3,2,2])
        # Simple insertion can land in a different coarse representable
        # subspace. If exact removal is possible, it must preserve the
        # changed simple shape, rather than restore the original draft.
        try:
            removed=remove_shared_station_exact(result,0,.37)
        except ValueError as error:
            self.assertIn('change the solid',str(error))
        else:
            self.assert_faces(result,removed)
            changed=BRepAdaptor_Surface(native_shared_box_face(shared_box_chart(removed),5).wrapped)
            self.assertAlmostEqual(max(a.Value(u,v).Distance(changed.Value(u,v))
                                     for u in (.11,.23,.37,.51,.73) for v in (.23,.47,.71)),change,places=7)

    def test_slice_moves_only_selected_shared_volume_controls_along_adjacent_section(self):
        args=shape()
        chart=shared_box_chart(args)
        for axis in (0,1,2):
            for fraction in (-.1,.1):
                with self.subTest(axis=axis,fraction=fraction):
                    moved=slide_shared_volume_slice(args,axis,2,fraction)
                    points=np.moveaxis(shared_box_chart(moved).points,2-axis,0)
                    before=np.moveaxis(chart.points,2-axis,0)
                    expected=before.copy()
                    expected[2]=(1-abs(fraction))*before[2]+abs(fraction)*before[2+(1 if fraction>0 else -1)]
                    np.testing.assert_allclose(points,expected,atol=1.e-12)
                    self.assertTrue(build_shared_form_box(moved).is_valid)
        with self.assertRaisesRegex(ValueError,'not a boundary'):
            slide_shared_volume_slice(args,0,0,.1)
        with self.assertRaisesRegex(ValueError,'45%'):
            slide_shared_volume_slice(args,0,2,.5)


class SharedTopologyDialogTest(unittest.TestCase):
    def test_real_panel_inserts_removes_and_refines_cell_then_commits(self):
        from PySide6 import QtCore,QtWidgets
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.form_shared_box_dialog import open_shared_form_box
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        def drive(_,dialog):
            span=dialog.findChild(QtWidgets.QSpinBox,'sharedFormSpansX')
            station=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormStation')
            insert=dialog.findChild(QtWidgets.QPushButton,'sharedFormInsert')
            remove=dialog.findChild(QtWidgets.QPushButton,'sharedFormRemove')
            existing=dialog.findChild(QtWidgets.QComboBox,'sharedFormRemoveStation')
            cell=dialog.findChild(QtWidgets.QPushButton,'sharedFormCell')
            mode=dialog.findChild(QtWidgets.QComboBox,'sharedFormSelection')
            slider=dialog.findChild(QtWidgets.QPushButton,'sharedFormSlide')
            section=dialog.findChild(QtWidgets.QSpinBox,'sharedFormSlice')
            buttons=dialog.findChild(QtWidgets.QDialogButtonBox)
            station.setValue(.37)
            insert.click()
            self.assertEqual(span.value(),3)
            existing.setCurrentIndex(next(i for i in range(existing.count()) if abs(existing.itemData(i)-.37)<1.e-8))
            remove.click()
            self.assertEqual(span.value(),2)
            mode.setCurrentIndex(mode.findData('face'))
            self.assertTrue(cell.isEnabled())
            cell.click()
            self.assertEqual(span.value(),3)
            self.assertEqual(mode.currentData(),'vertex')
            section.setValue(2)
            slider.click()
            self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.assertIn('shared-form-box-preview',plotter.actors)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()
        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=drive):
            self.assertTrue(open_shared_form_box(owner))
        from test_shared_form_atomic_finish import assert_finished_form
        step = assert_finished_form(self, manager.parametric_graph)
        self.assertEqual(step.parameters['spans'],[3,3,2])
        self.assertTrue(any(v for row in step.parameters[SHARED_VOLUME_CAGE] for v in row))
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
