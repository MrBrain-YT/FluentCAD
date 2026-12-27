"""Real face picker honors the outer trim and both inner holes simultaneously."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_rational_bspline_point_projection import OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST
import test_native_spherical_patch_pair_pick as native
from test_opened_rectangular_rational_bspline_links import fixture,project
from test_opened_rectangular_rational_bspline_projection import HOLES
from test_rational_bspline_point_links import top


class NativeOpenedRectangularRationalBSplinePickTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    click_world=native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_actual_cut_face_rejects_holes_and_outside_trim_then_applies_at_live_web(self):
        complete,surface,datum,receiver,_,target,_=fixture()
        selected={datum.id,receiver.id,receiver.input_id,target.id}
        graph=FeatureGraph([step for step in complete.features if step.id in selected])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=7.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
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
        # These second two misses lie on the underlying untrimmed surface,
        # unlike a miss outside any conceivable native face.
        holes=tuple(((a+b)*.5,(c+d)*.5) for a,b,c,d in HOLES)
        for coords in (*holes,(2.12,.3),(5.84,1.1)):
            self.click_world(surface.Value(*coords).Coord())
            self.assertIsNone(panel.face.currentData())
            self.assertFalse(panel.apply_button.isEnabled())
            self.assertFalse(session.markers)
        self.click_world(surface.Value(3.3,.1).Coord())
        self.assertEqual(panel.face.currentData(),top(graph,target),panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('Обрезанная рациональная грань',panel.face.currentText())
        expected=project(graph,datum,target)[1].points[0]
        self.assertLess((cad.Vector(session.review[3])-expected).length,2.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        saved,=self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'],OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
