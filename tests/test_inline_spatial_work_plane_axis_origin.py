"""A named axis origin moves only the next 3D work plane."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

import test_inline_spatial_work_grid as fixture
from test_inline_spatial_axis_orientation import axis_feature
from test_inline_spatial_work_plane_datum import datum
from UI.main.inline_spatial_sketch import WORK_PLANE_DATUM_KIND
from UI.main.shell_language import ShellLanguage
from UI.model.spatial_datum_point import SpatialDatumAxisWitness, SpatialDatumPointWitness, earlier_spatial_plane_datums


class AxisOriginWorkPlaneTest(TestCase):
    setUp = fixture.WorkGridTest.setUp
    grid_points = fixture.WorkGridTest.grid_points
    verify_grid_coordinates = fixture.WorkGridTest.verify_grid_coordinates

    def add_references(self):
        graph = self.manager.history_edit_graph
        sketch = self.manager.history_edit_id
        a = axis_feature('Fixture reference', (1., 4., 7.), (2., 9., 8.))
        p = datum('Fixture reference', (5., 8., 10.))
        b = axis_feature('Fixture reference', (6., 2., 11.), (8., 4., 13.))
        hidden = replace(axis_feature('Suppressed datum', (0., 0., 12.), (5., 1., 13.)), suppressed=True)
        later = axis_feature('Later datum', (2., 1., 14.), (7., 2., 18.))
        insertion = next(index for index, step in enumerate(graph.features) if step.id == sketch)
        graph = graph.inserting(insertion, [a, p, b, hidden])
        graph = graph.inserting(len(graph.features), [later])
        self.manager.history_edit_graph = graph
        self.session.refresh()
        return graph, a, p, b, hidden, later

    def apply(self, feature, witness_type=SpatialDatumAxisWitness):
        picker = self.session.work_plane_point
        index = picker.findData(feature.id)
        self.assertGreaterEqual(index, 1)
        picker.setCurrentIndex(index)
        self.assertTrue(self.session.apply_work_plane_point.isEnabled())
        QtTest.QTest.mouseClick(self.session.apply_work_plane_point, QtCore.Qt.LeftButton)
        self.assertIsInstance(self.session.work_plane_witness, witness_type)
        self.assertEqual(self.session.work_plane_witness.source_id, feature.id)

    def test_points_and_axes_share_timeline_order_but_have_distinct_captions_and_types(self):
        graph, first, point, second, hidden, later = self.add_references()
        rows = earlier_spatial_plane_datums(graph, self.manager.history_edit_id)
        self.assertEqual([row[:2] for row in rows], [(first.id, 'datum_axis'), (point.id, 'datum_point'),
                                                     (second.id, 'datum_axis')])
        self.assertEqual(len({caption for _, _, caption in rows}), 3)
        picker = self.session.work_plane_point
        self.assertEqual(picker.findData(hidden.id), -1)
        self.assertEqual(picker.findData(later.id), -1)
        self.assertIn('Axis origin', picker.itemText(picker.findData(second.id)))
        self.assertNotIn('Axis origin', picker.itemText(picker.findData(point.id)))
        draft = graph.to_data()
        self.apply(second)
        self.assertEqual(self.session.apply_work_plane_point.text(), 'Use Axis Origin')
        np.testing.assert_allclose(self.session.work_plane_witness.resolve(self.session.owner), [6., 2., 11.])
        self.apply(point, SpatialDatumPointWitness)
        self.assertEqual(self.session.apply_work_plane_point.text(), 'Use Point')
        np.testing.assert_allclose(self.session.work_plane_witness.resolve(self.session.owner), [5., 8., 10.])
        self.assertEqual(self.session.points, [])
        self.assertEqual(graph.to_data(), draft)

    def test_mid_stroke_axis_origin_does_not_change_tilt_camera_axis_lock_or_formula(self):
        graph, first, *_ = self.add_references()
        session = self.session
        self.fixture.select_stock_top()
        self.assertTrue(session.add_point([3., 1., 2.]))
        session.work_plane_tilt.angle.setText('35 deg')
        self.assertTrue(session.apply_work_frame_rotation())
        session.axis_lock.setCurrentIndex(session.axis_lock.findData(0))
        session.coordinates[0].setText('1 in + 2 mm')
        coord = session.coordinates[0].text()
        camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        orientation = session.orientation.currentData()
        tilted, u, v = self.verify_grid_coordinates()
        draft = graph.to_data()
        self.apply(first)
        shifted, x, y = self.verify_grid_coordinates()
        axis_origin = np.array([1., 4., 7.])
        normal = np.cross(u, v)
        self.assertGreater(abs(np.dot(axis_origin - tilted, normal)), 1.e-3)
        self.assertAlmostEqual(float(np.dot(axis_origin - shifted, normal)), 0., places=9)
        np.testing.assert_allclose((x, y), (u, v))
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), camera)
        self.assertEqual(session.orientation.currentData(), orientation)
        self.assertEqual(session.work_frame_rotation, (0, 35.))
        self.assertEqual(session.axis_lock.currentData(), 0)
        self.assertEqual(session.coordinates[0].text(), coord)
        self.assertEqual(session.points, [[3., 1., 2.]])
        self.assertEqual(graph.to_data(), draft)
        origin, axes = session.basis()
        first_world = origin + np.asarray(session.points[0]) @ axes
        locked_line = shifted + np.dot(first_world - shifted, v) * v
        self.fixture.point_event(locked_line + 2.13 * 2.3 * u + .06 * v)
        drawn = session._point_at_cursor()
        np.testing.assert_allclose(origin + drawn @ axes, locked_line + 2. * 2.3 * u, atol=1.e-8)
        self.assertTrue(session.add_point(drawn))
        self.assertIsNone(session.work_plane_witness)
        self.assertIsNone(session.work_frame_rotation)
        self.assertEqual(session.points[0], [3., 1., 2.])

    def test_same_axis_tracks_origin_rebuild_and_rejects_replaced_or_suppressed_datum(self):
        graph, first, point, second, *_ = self.add_references()
        self.apply(first)
        picker = self.session.work_plane_point
        witness = self.session.work_plane_witness
        start, u, v = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        manipulator = self.session.manipulator
        graph.edit(first.id, parameters=axis_feature('Changed direction', (1., 4., 7.), (-4., 13., -.5)).parameters)
        self.session.refresh()
        self.assertIs(self.session.manipulator, manipulator)
        np.testing.assert_allclose(self.verify_grid_coordinates()[0], start, atol=1.e-8)
        update = np.array([1., 4., 7.]) + 4. * normal
        graph.edit(first.id, parameters=axis_feature('Updated axis', update, update + (2., 8., 3.)).parameters)
        self.session.refresh()
        rebuilt, x, y = self.verify_grid_coordinates()
        np.testing.assert_allclose(rebuilt, start + 4. * normal, atol=1.e-8)
        np.testing.assert_allclose((x, y), (u, v))
        self.assertIs(self.session.work_plane_witness, witness)
        graph.edit(first.id, suppressed=True)
        self.session.refresh()
        stale_idx = picker.findData(first.id)
        self.assertFalse(picker.model().item(stale_idx).isEnabled())
        self.assertTrue(self.session.next_plane_offset.property('invalid'))
        self.assertNotIn('sketch_grid', self.scene.actors)
        self.assertFalse(self.session.click())
        self.assertTrue(picker.model().item(picker.findData(second.id)).isEnabled())
        graph.edit(first.id, suppressed=False)
        self.session.refresh()
        self.assertIs(self.session.work_plane_witness, witness)
        self.assertFalse(self.session.next_plane_offset.property('invalid'))
        np.testing.assert_allclose(self.verify_grid_coordinates()[0], rebuilt, atol=1.e-8)

        # A graph replacement with the same ID but a different kind is not the selected axis.
        duplicate = replace(point, id=first.id)
        self.manager.history_edit_graph = graph.replacing(duplicate)
        self.session.refresh()
        rows = [(picker.itemData(i, WORK_PLANE_DATUM_KIND), picker.model().item(i).isEnabled())
                for i in range(picker.count()) if picker.itemData(i) == first.id]
        self.assertEqual(rows, [('datum_point', True), ('datum_axis', False)])
        self.assertIs(self.session.work_plane_witness, witness)
        self.assertFalse(self.session.click())
        for field, value in zip(self.session.coordinates, (2., 4., 7.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[2., 4., 7.]])
        self.assertIsNone(self.session.work_plane_witness)

    def test_axis_from_later_timeline_or_different_sketch_never_resolves(self):
        graph, first, _, _, hidden, later = self.add_references()
        original = self.manager.history_edit_id
        for rail in (hidden, later):
            with self.subTest(rail=rail.name), self.assertRaisesRegex(ValueError, 'axis is no longer available'):
                SpatialDatumAxisWitness(original, rail.id).resolve(self.session.owner)
        with self.assertRaisesRegex(ValueError, 'axis is no longer available'):
            SpatialDatumAxisWitness('different sketch', first.id).resolve(self.session.owner)

    def test_russian_selector_reports_pin_and_lost_axis_instead_of_wrong_point_label(self):
        graph, first, *_ = self.add_references()
        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        self.session.owner.shell_language = ShellLanguage(SimpleNamespace(window=window))
        self.session.owner.shell_language.locale = 'Russian'
        self.session.refresh()
        picker = self.session.work_plane_point
        index = picker.findData(first.id)
        self.assertIn('Начало оси:', picker.itemText(index))
        self.apply(first)
        self.assertEqual(self.session.apply_work_plane_point.text(), 'Через начало оси')
        graph.edit(first.id, suppressed=True)
        self.session.refresh()
        stale_idx = picker.findData(first.id)
        self.assertEqual(picker.itemText(stale_idx), 'Начало оси недоступно')
        self.assertFalse(picker.model().item(stale_idx).isEnabled())
