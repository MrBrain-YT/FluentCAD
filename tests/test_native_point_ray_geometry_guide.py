"""Exercise the actual viewport guide and surface actors, not their selection callbacks."""
from math import sqrt
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import FeatureGraph
from test_axial_ray_links import face_index
from test_directed_point_geometry_guide import direction, fixture
import test_native_spherical_patch_pair_pick as native
from test_planar_point_geometry_guide import design as planar_design
from test_sketch_planar_datum_projection import point_params
from UI.model.sketch_planar_point_projection import PLANAR_POINT_GEOMETRY_VECTOR
from UI.model.sketch_projection_direction import resolve_projection_direction


class NativePointRayGeometryGuideTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch
    click_world = native.NativeSphericalPatchPairPickTest.click_world

    def start_projection(self):
        with patch.object(self.owner.panel_inputs, 'getItem',
                          side_effect=lambda _host, _title, _label, entries, *_: (entries[1], True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        return self.owner.sketch_modifier_panel

    def test_real_guide_face_and_target_keep_the_direction_until_undo(self):
        graph, datum, receiver, target, guide, slot = fixture()
        retained = {datum.id, receiver.id, receiver.input_id, target.id, guide.id, guide.input_id}
        graph = FeatureGraph([step for step in graph.features if step.id in retained])
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(33., 10., 26.), (6., 3., 3.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 12.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()

        panel = self.start_projection()
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('guide'))
        selector = panel.direction.geometry_source
        selector.feature.setCurrentIndex(selector.feature.findData(guide.id))
        selector.axis.setCurrentIndex(next(i for i in range(selector.axis.count())
                                           if tuple(selector.axis.itemData(i))[0] == 'model_face'))
        selector.pick.click()
        self.assertTrue(selector.pick_active, panel.message.text())
        self.assertFalse(panel.apply_button.isEnabled())
        selector.pick_cancel.click()
        self.assertFalse(selector.pick_active)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

        selector.pick.click()
        face = graph.results[guide.id].faces()[slot]
        self.click_world(tuple(face.center()))
        self.assertFalse(selector.pick_active, self.window.statusBar().currentMessage())
        reference = direction(graph, guide, slot)
        self.assertEqual(selector.reference(), reference)

        QtTest.QTest.mouseClick(panel.pick_face, QtCore.Qt.LeftButton)
        expected = cad.Vector(sqrt(21.), 2., 4.)
        self.click_world(tuple(expected))
        self.assertEqual(panel.face.currentData(), face_index(graph, target, cad.GeomType.CYLINDER))
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3]) - expected).length, 2.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        link, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_reference'], reference)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

    def test_real_edge_pick_drives_an_opened_planar_support_without_replacing_its_boundary(self):
        graph, support, _, receiver, datum, guide = planar_design()
        graph.edit(datum.id, parameters=point_params(2., 5.))
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(21., 14., -37.), (8., 5., 1.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 13.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()

        panel = self.start_projection()
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(support.id))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('guide'))
        selector = panel.direction.geometry_source
        selector.feature.setCurrentIndex(selector.feature.findData(guide.id))
        selector.axis.setCurrentIndex(next(i for i in range(selector.axis.count())
                                           if tuple(selector.axis.itemData(i))[0] == 'model_edge'))
        selector.pick.click()
        self.assertTrue(selector.pick_active, panel.message.text())
        shape = graph.results[guide.id]
        index, edge = max(((i, item) for i, item in enumerate(shape.edges())
                           if abs((item.position_at(1.) - item.position_at(0.)).Z) > 3.9),
                          key=lambda pair: pair[1].center().X + pair[1].center().Y)
        self.click_world(tuple(edge.position_at(.42)))
        self.assertFalse(selector.pick_active, self.window.statusBar().currentMessage())
        self.assertEqual(tuple(selector.axis.currentData()), ('model_edge', index))
        reference = selector.reference()
        world = resolve_projection_direction(reference, graph.results, graph.body_names)
        selector.reverse.setChecked(world[2] > 0.)
        referenced_edge = selector.reference()

        panel.pick_face.click()
        self.click_world((6., 5., 0.))
        self.assertIsNone(panel.face.currentData())
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world((2., 5., 0.))
        self.assertEqual(panel.face.currentData(), 0)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertIn('Точка по геометрии модели', panel.message.text())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        panel.apply_button.click()
        saved, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'], PLANAR_POINT_GEOMETRY_VECTOR)
        self.assertEqual(saved['direction_reference'], referenced_edge)
        self.assertEqual(saved['target_face']['feature_id'], support.id)
        panel.done_button.click()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
