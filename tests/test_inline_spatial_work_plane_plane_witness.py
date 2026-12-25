"""A named earlier plane supplies only the next station along the current drawing normal."""
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtTest

import test_inline_spatial_work_grid as fixture
from UI.model.feature_graph import Feature
from UI.model.spatial_datum_point import SpatialDatumPlaneWitness


def support(name, origin, normal, xdir):
    return Feature.create(name, 'datum_plane', {
        'origin': list(origin), 'normal': list(normal), 'x_dir': list(xdir),
    })


class PlaneWitnessWorkPlaneTest(TestCase):
    setUp = fixture.WorkGridTest.setUp
    grid_points = fixture.WorkGridTest.grid_points
    verify_grid_coordinates = fixture.WorkGridTest.verify_grid_coordinates

    def install(self, *datums):
        graph, sketch = self.manager.history_edit_graph, self.manager.history_edit_id
        ordinal = next(i for i, step in enumerate(graph.features) if step.id == sketch)
        graph = graph.inserting(ordinal, datums)
        self.manager.history_edit_graph = graph
        self.session.refresh()
        return graph

    def choose(self, datum):
        control = self.session.work_plane_point
        index = control.findData(datum.id)
        self.assertGreaterEqual(index, 1)
        control.setCurrentIndex(index)
        button = self.session.apply_work_plane_point
        self.assertTrue(button.isEnabled())
        self.assertEqual(button.text(), 'Meet Plane Along Normal')
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)

    def test_second_station_intersects_support_along_normal_without_replacing_active_frame(self):
        target = support('Machined support', (2., 4., 11.), (.2, .3, 1.), (5., 0., -1.))
        graph = self.install(target)
        self.fixture.select_stock_top()
        self.assertTrue(self.session.add_point([3., 1., 2.]))
        self.session.work_plane_tilt.angle.setText('32 deg')
        self.assertTrue(self.session.apply_work_frame_rotation())
        self.session.axis_lock.setCurrentIndex(self.session.axis_lock.findData(0))
        self.session.coordinates[0].setText('1 in + 3 mm')
        draft = graph.to_data()
        camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        original, u, v = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        basis, axes = self.session.basis()
        last = basis + np.array([3., 1., 2.]) @ axes
        plane = graph.results[target.id]
        point, axis = np.asarray(tuple(plane.origin)), np.asarray(tuple(plane.z_dir))
        expected = float(np.dot(point - last, axis) / np.dot(normal, axis))
        self.choose(target)
        witness = self.session.work_plane_witness
        self.assertIsInstance(witness, SpatialDatumPlaneWitness)
        self.assertAlmostEqual(self.session.work_plane_offset, expected, places=8)
        shifted, x, y = self.verify_grid_coordinates()
        np.testing.assert_allclose(shifted, original + expected * normal, atol=1.e-8)
        np.testing.assert_allclose((x, y), (u, v))
        self.assertAlmostEqual(float(np.dot(last + expected * normal - point, axis)), 0., places=9)
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), camera)
        self.assertEqual(self.session.axis_lock.currentData(), 0)
        self.assertEqual(self.session.work_frame_rotation, (0, 32.))
        self.assertEqual(self.session.coordinates[0].text(), '1 in + 3 mm')
        self.assertEqual(self.session.points, [[3., 1., 2.]])
        self.assertEqual(graph.to_data(), draft)
        for field, value in zip(self.session.coordinates, (4., 5., 6.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points[-1], [4., 5., 6.])
        self.assertIsNone(self.session.work_plane_witness)

    def test_named_plane_rebuild_updates_station_without_losing_identity_or_using_stale_geometry(self):
        target = support('Station plane', (0., 0., 11.), (0., 0., 1.), (1., 0., 0.))
        graph = self.install(target)
        self.fixture.select_stock_top()
        self.choose(target)
        original, u, v = self.verify_grid_coordinates()
        witness = self.session.work_plane_witness
        graph.edit(target.id, parameters={**target.parameters, 'origin': [0., 0., 17.]})
        self.session.refresh()
        np.testing.assert_allclose(self.verify_grid_coordinates()[0], original + 6. * np.cross(u, v), atol=1.e-8)
        self.assertIs(self.session.work_plane_witness, witness)
        graph.edit(target.id, suppressed=True)
        self.session.refresh()
        self.assertTrue(self.session.next_plane_offset.property('invalid'))
        self.assertNotIn('sketch_grid', self.scene.actors)
        self.assertFalse(self.session.click())
        graph.edit(target.id, suppressed=False)
        self.session.refresh()
        self.assertFalse(self.session.next_plane_offset.property('invalid'))
        self.assertIs(self.session.work_plane_witness, witness)

    def test_parallel_refusal_is_atomic_and_does_not_replace_already_pinned_plane(self):
        good = support('Offset plane', (0., 0., 11.), (0., 0., 1.), (1., 0., 0.))
        bad = support('Parallel to drawing ray', (0., 0., 11.), (1., 0., 1.e-8), (0., 1., 0.))
        self.install(good, bad)
        self.fixture.select_stock_top()
        self.choose(good)
        prior = self.session.work_plane_witness
        saved = self.verify_grid_coordinates()
        self.choose(bad)
        self.assertIs(self.session.work_plane_witness, prior)
        self.assertFalse(self.session.next_plane_offset.property('invalid'))
        np.testing.assert_allclose(self.verify_grid_coordinates(), saved, atol=1.e-8)
