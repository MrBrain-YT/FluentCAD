"""Native pointer clicks miss all four holes but pick surviving web on the knot seam."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_rational_bspline_point_projection import MULTI_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST
import test_native_spherical_patch_pair_pick as native
from test_multi_opened_rational_bspline_point_links import project,setup_links
from test_multi_opened_rational_bspline_point_projection import HOLES
from test_rational_bspline_point_links import top


class NativeMultiOpenedRationalBSplinePointPickTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    click_world=native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_four_holes_never_pick_support_but_native_knot_web_can_commit_and_undo(self):
        complete,surface,datum,receiver,_,target,_=setup_links()
        retained={datum.id,receiver.id,receiver.input_id,target.id}
        graph=FeatureGraph([step for step in complete.features if step.id in retained])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        plotter=self.plotter
        plotter.camera_position=[(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale=7.5
        plotter.reset_camera_clipping_range()
        plotter.render()
        QtTest.QTest.qWait(120)
        baseline=self.manager.history_edit_graph.to_data()
        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel=self.owner.sketch_modifier_panel
        session=panel.session
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        for low,high,bottom,upper in HOLES:
            self.click_world(surface.Value((low+high)*.5,(bottom+upper)*.5).Coord())
            self.assertIsNone(panel.face.currentData())
            self.assertIsNotNone(session.face_pick.actor)
            self.assertFalse(panel.apply_button.isEnabled())
            self.assertFalse(session.markers)

        self.click_world(surface.Value(3.3,-.7).Coord())
        self.assertEqual(panel.face.currentData(),top(graph,target),panel.message.text())
        self.assertIn('тремя или четырьмя отверстиями',panel.face.currentText())
        expected=project(graph,datum,target)[1].points[0]
        self.assertLess((cad.Vector(session.review[3])-expected).length,2.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        saved,=self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'],MULTI_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertFalse(self.manager.undo_solid())
