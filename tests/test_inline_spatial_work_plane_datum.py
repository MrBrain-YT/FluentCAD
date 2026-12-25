"""Use an earlier named construction point as a one-shot 3D plane witness."""
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtTest

import test_inline_spatial_work_grid as fixture
from UI.model.feature_graph import Feature
from UI.model.spatial_datum_point import SpatialDatumPointWitness, earlier_spatial_datum_points


def datum(name, coordinates):
    return Feature.create(name, 'datum_point', {'method': 'point', 'references': [
        {'kind': 'coordinates', 'point': list(coordinates)},
    ]})


class DatumWorkPlaneTest(TestCase):
    setUp = fixture.WorkGridTest.setUp
    grid_points = fixture.WorkGridTest.grid_points
    verify_grid_coordinates = fixture.WorkGridTest.verify_grid_coordinates

    def add_datums(self):
        graph = self.manager.history_edit_graph
        sketch = self.manager.history_edit_id
        a = datum('Equal caption', (1., 4., 7.))
        b = datum('Equal caption', (6., 2., 11.))
        suppressed = datum('Suppressed datum', (0., 0., 12.))
        later = datum('Later datum', (2., 1., 14.))
        insertion = next(index for index, step in enumerate(graph.features) if step.id == sketch)
        graph = graph.inserting(insertion, [a, b, suppressed])
        graph = graph.inserting(len(graph.features), [later])
        graph.edit(suppressed.id, suppressed=True)
        self.manager.history_edit_graph = graph
        self.session.refresh()
        return graph, a, b, suppressed, later

    def apply(self, feature):
        picker = self.session.work_plane_point
        index = picker.findData(feature.id)
        self.assertGreaterEqual(index, 1)
        picker.setCurrentIndex(index)
        self.assertTrue(self.session.apply_work_plane_point.isEnabled())
        QtTest.QTest.mouseClick(self.session.apply_work_plane_point, QtCore.Qt.LeftButton)
        self.assertIsInstance(self.session.work_plane_witness, SpatialDatumPointWitness)
        self.assertEqual(self.session.work_plane_witness.source_id, feature.id)

    def test_only_earlier_live_points_listed_and_duplicate_captions_keep_identity(self):
        graph, first, second, suppressed, later = self.add_datums()
        rows = earlier_spatial_datum_points(graph, self.manager.history_edit_id)
        self.assertEqual([feature for feature, _ in rows], [first.id, second.id])
        self.assertNotEqual(rows[0][1], rows[1][1])
        self.assertTrue(all(caption.endswith('Equal caption') for _, caption in rows))
        picker = self.session.work_plane_point
        self.assertEqual(picker.findData(suppressed.id), -1)
        self.assertEqual(picker.findData(later.id), -1)
        self.assertFalse(self.session.apply_work_plane_point.isEnabled())
        baseline = graph.to_data()
        self.apply(second)
        witness = self.session.work_plane_witness
        np.testing.assert_allclose(witness.resolve(self.session.owner), (6., 2., 11.))
        self.assertEqual(graph.to_data(), baseline)
        for unavailable in (suppressed, later):
            with self.assertRaisesRegex(ValueError, 'no longer available'):
                SpatialDatumPointWitness(self.manager.history_edit_id, unavailable.id).resolve(self.session.owner)

    def test_choosing_earlier_datum_keeps_angle_camera_and_typed_sketch_xyz(self):
        graph, first, *_ = self.add_datums()
        self.fixture.select_stock_top()
        panel = self.session.work_plane_tilt
        panel.angle.setText('32 deg')
        self.assertTrue(self.session.apply_work_frame_rotation())
        original, u, v = self.verify_grid_coordinates()
        draft = graph.to_data()
        camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        self.apply(first)
        shifted, x, y = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        self.assertGreater(abs(np.dot(np.array([1., 4., 7.]) - original, normal)), 1.e-3)
        np.testing.assert_allclose((x, y), (u, v))
        self.assertAlmostEqual(float(np.dot(np.array([1., 4., 7.]) - shifted, normal)), 0., places=9)
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), camera)
        self.assertEqual(graph.to_data(), draft)
        self.assertEqual(self.session.points, [])
        for field, value in zip(self.session.coordinates, (2., 4., 7.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[2., 4., 7.]])
        self.assertIsNone(self.session.work_plane_witness)
        self.assertEqual(graph.to_data(), draft)

    def test_same_datum_tracks_rebuild_stale_does_not_jump_to_peer_and_restore_recovers(self):
        graph, first, second, *_ = self.add_datums()
        self.apply(first)
        witness = self.session.work_plane_witness
        start, u, v = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        updated = (1., 4., 7.) + 5. * normal
        graph.edit(first.id, parameters=datum('Updated', updated).parameters)
        self.session.refresh()
        rebuilt, x, y = self.verify_grid_coordinates()
        np.testing.assert_allclose(rebuilt, start + 5. * normal, atol=1.e-8)
        np.testing.assert_allclose((x, y), (u, v), atol=1.e-8)
        self.assertIs(self.session.work_plane_witness, witness)
        self.assertAlmostEqual(self.session.work_plane_offset, self.session.next_plane_offset.resolve({}))
        graph.edit(first.id, suppressed=True)
        self.session.refresh()
        stale_idx = self.session.work_plane_point.findData(first.id)
        self.assertFalse(self.session.work_plane_point.model().item(stale_idx).isEnabled())
        self.assertTrue(self.session.next_plane_offset.property('invalid'))
        self.assertNotIn('sketch_grid', self.scene.actors)
        self.assertFalse(self.session.click())
        self.assertTrue(self.session.work_plane_point.model().item(self.session.work_plane_point.findData(second.id)).isEnabled())
        self.assertIs(self.session.work_plane_witness, witness)
        graph.edit(first.id, suppressed=False)
        self.session.refresh()
        self.assertIsNotNone(self.session.manipulator)
        self.assertFalse(self.session.next_plane_offset.property('invalid'))
        self.assertIs(self.session.work_plane_witness, witness)
        np.testing.assert_allclose(self.verify_grid_coordinates()[0], rebuilt, atol=1.e-8)

    def test_manual_offset_is_an_explicit_release_and_not_a_datum_retarget(self):
        graph, first, *_ = self.add_datums()
        self.apply(first)
        self.session.next_plane_offset.setText('-2 mm')
        self.assertTrue(self.session.apply_work_plane_offset())
        self.assertIsNone(self.session.work_plane_witness)
        saved = self.verify_grid_coordinates()
        graph.edit(first.id, suppressed=True)
        self.session.refresh()
        self.assertFalse(self.session.next_plane_offset.property('invalid'))
        np.testing.assert_allclose(self.verify_grid_coordinates(), saved, atol=1.e-8)
