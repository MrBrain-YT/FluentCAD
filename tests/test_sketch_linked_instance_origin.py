"""Projected origins of live root-linked copies are distinct, editable points."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import component_occurrence_projection
from UI.model.feature_graph import Feature, RebuildError
from UI.model.linked_occurrence import edit_linked_offset, prepare_linked_instance
from UI.model.sketch_component_origin import (
    LINKED_ORIGIN_ARCHIVE, LINKED_ORIGIN_WITNESS, ORIGIN_WITNESS, make_origin_link, origin_choices,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture, placed
from test_form_plane import host_viewport_forms
from test_linked_component_axis import patterned_stock
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture


def placed_copy():
    graph, original, _ = fixture()
    graph, motion = placed(graph, original, (4., -3., 6.))
    graph, copy = prepare_linked_instance(graph, original.parameters['occurrence_id'], (8., 30., -2.))
    occurrence = graph.feature_step(copy).parameters['occurrence']
    return graph, motion, original, copy, occurrence


def receiver(graph, links=(), *, after=None, tilt=True):
    index = len(graph.features) if after is None else after
    parameters = {'origin': [1., 2., 3.]}
    if tilt:
        parameters.update(normal=[0., 1., 1.], x_dir=[1., 0., 0.])
    plane = Feature.create('Receiver surface', 'datum_plane', parameters)
    sketch = Feature.create('Origin anchors', 'planar_sketch',
                            {'entities': [], 'links': list(links)}, plane.id)
    return graph.inserting(index, [plane, sketch]), plane, sketch


def point_of(graph, sketch_id):
    point, = graph.results[sketch_id].linked_points
    return np.asarray(tuple(point))


def tilted_projection(world):
    # Plane origin (1, 2, 3), normal (0, 1, 1) before normalization.
    world = np.asarray(world)
    unit = np.asarray((0., 1., 1.)) / np.sqrt(2.)
    return world - unit * np.dot(world - np.asarray((1., 2., 3.)), unit)


def link_for(graph, key):
    _, occurrence, witness, _, mode = origin_choices(graph, None, None, detailed=True)[key]
    return make_origin_link(key, occurrence, witness, pose_model=mode)


class LinkedOriginGeometryTest(TestCase):
    def test_world_delta_composes_with_original_placement_and_preserves_exact_point(self):
        graph, motion, original, copy, occurrence = placed_copy()
        name, identity, witness, world, mode = origin_choices(graph, None, None, detailed=True)[copy]
        self.assertEqual((name, identity, witness, mode), ('Fixture', occurrence, copy, LINKED_ORIGIN_WITNESS))
        np.testing.assert_allclose(world, (12., 27., 4.), atol=1.e-8)
        self.assertNotIn(copy, origin_choices(graph, None, occurrence))
        self.assertNotIn(copy, origin_choices(graph, copy, None))
        link = link_for(graph, copy)
        configured, _, sketch = receiver(graph, [link])
        np.testing.assert_allclose(point_of(configured, sketch.id), tilted_projection(world), atol=1.e-8)
        self.assertFalse(configured.results[sketch.id].profiles)
        self.assertIn(sketch.id, [step.id for step in configured.deletion_order(copy)])
        self.assertIn(sketch.id, [step.id for step in configured.deletion_order(motion.id)])
        updated = edit_linked_offset(configured, copy, (-10., 12., 5.))
        np.testing.assert_allclose(point_of(updated, sketch.id), tilted_projection((-6., 9., 11.)), atol=1.e-8)
        updated.edit(motion.id, parameters={**motion.parameters, 'translation': [7., 8., 9.]})
        np.testing.assert_allclose(point_of(updated, sketch.id), tilted_projection((-3., 20., 14.)), atol=1.e-8)
        np.testing.assert_allclose(point_of(configured, sketch.id), tilted_projection(world), atol=1.e-8)
        self.assertNotEqual(identity, original.parameters['occurrence_id'])

    def test_suppressing_one_pattern_slot_does_not_move_a_different_instance_origin(self):
        graph, _, axis, copies = patterned_stock()
        copy = copies[1]
        configured, _, sketch = receiver(graph, [link_for(graph, copy)], tilt=False)
        np.testing.assert_allclose(point_of(configured, sketch.id), (16., 0., 3.), atol=1.e-8)
        removed_neighbor = configured.with_suppression([copies[0]], True)
        self.assertIn(sketch.id, removed_neighbor.results)
        np.testing.assert_allclose(point_of(removed_neighbor, sketch.id), (16., 0., 3.), atol=1.e-8)
        blocked = configured.with_suppression([copy], True)
        self.assertNotIn(sketch.id, blocked.results)
        self.assertIn(copy, blocked.blocked[sketch.id])
        self.assertIn(sketch.id, configured.with_suppression([axis], True).blocked)
        restored = blocked.with_suppression([copy], False)
        np.testing.assert_allclose(point_of(restored, sketch.id), (16., 0., 3.), atol=1.e-8)
        restored.edit(axis, parameters={'method': 'two_points', 'references': [
            {'kind': 'coordinates', 'point': [12., 0., 0.]},
            {'kind': 'coordinates', 'point': [12., 0., 1.]},
        ]})
        np.testing.assert_allclose(point_of(restored, sketch.id), (24., 0., 3.), atol=1.e-8)

    def test_rotation_acts_on_the_previously_moved_original_frame_not_just_offset(self):
        graph, _, original, copy, occurrence = placed_copy()
        params = graph.feature_step(copy).parameters
        graph.edit(copy, parameters={**params, 'rotation': ['Z', 90.]})
        choice = origin_choices(graph, None, None, detailed=True)[copy]
        self.assertEqual(choice[1], occurrence)
        # Rz90 * (4, -3, 6) + (8, 30, -2) == (11, 34, 4).
        np.testing.assert_allclose(choice[3], (11., 34., 4.), atol=1.e-8)
        configured, _, sketch = receiver(graph, [link_for(graph, copy)])
        np.testing.assert_allclose(point_of(configured, sketch.id), tilted_projection(choice[3]), atol=1.e-8)
        records, _, owners = component_occurrence_projection(configured)
        self.assertEqual(records[copy].definition, records[original.id].definition)
        self.assertEqual(list(owners.values()).count(occurrence), 2)

    def test_archives_gate_new_model_and_reject_wrong_occurrence_or_model(self):
        graph, _, _, copy, _ = placed_copy()
        link = link_for(graph, copy)
        configured, _, sketch = receiver(graph, [link])
        with self.assertRaisesRegex(RebuildError, 'removed, shared, or replaced'):
            receiver(graph, [{**link, 'occurrence': 'f' * 32}])
        with self.assertRaisesRegex(RebuildError, 'removed, shared, or replaced'):
            receiver(graph, [{**link, 'pose_model': ORIGIN_WITNESS}])
        with TemporaryDirectory() as root:
            source = Path(root, 'linked-origin.fcad')
            old_version = Path(root, 'downgraded.fcad')
            save_snapshot(source, configured.latest_solid, [], [], feature_graph=configured)
            with ZipFile(source) as archive, ZipFile(old_version, 'w') as old:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], LINKED_ORIGIN_ARCHIVE)
                for name in archive.namelist():
                    old.writestr(name, json.dumps({**manifest, 'version': 319}) if name == 'manifest.json'
                                 else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'linked occurrence origin projection archive version'):
                load_snapshot(old_version, include_feature_graph=True)
            loaded = load_snapshot(source, include_feature_graph=True)[-1]
            np.testing.assert_allclose(point_of(loaded, sketch.id), point_of(configured, sketch.id))
            restored_link, = loaded.feature_step(sketch.id).parameters['links']
            self.assertEqual(restored_link['id'], link['id'])
            self.assertEqual(restored_link['pose_model'], LINKED_ORIGIN_WITNESS)


class LinkedOriginNativePickerTest(TestCase):
    def test_picker_labels_linked_copy_and_creates_a_real_snap_anchor_once(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, copy, occurrence = placed_copy()
        graph, plane, sketch = receiver(graph, tilt=False)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        manager.active_center = np.asarray(tuple(graph.results[plane.id].origin))
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        original = graph.to_data()

        def run(accept):
            errors = []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, QtWidgets.QInputDialog)
                    combo = dialog.findChild(QtWidgets.QComboBox)
                    self.assertIsNotNone(combo)
                    copies = [i for i in range(combo.count()) if 'Linked occurrence' in combo.itemText(i)]
                    selected, = copies
                    combo.setCurrentIndex(selected)
                    self.assertIn('Linked occurrence', dialog.textValue())
                    self.assertIn('12.000, 27.000, 4.000', dialog.textValue())
                    self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                    answer = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(answer).click()
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            answer = owner.project_sketch_component_origin()
            if errors:
                raise errors[0]
            self.assertFalse(manager.interaction_locked)
            return answer

        self.assertFalse(run(False))
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(run(True))
        point = point_of(manager.history_edit_graph, sketch.id)
        np.testing.assert_allclose(point, (12., 27., 3.))
        self.assertTrue(any(np.allclose(pos, point) for pos in manager._history_snap_points()))
        link, = manager.history_edit_graph.feature_step(sketch.id).parameters['links']
        self.assertEqual((link['source_id'], link['occurrence']), (copy, occurrence))
        with self.assertRaisesRegex(ValueError, 'already projected'):
            manager.project_sketch_component_origin(copy, occurrence, copy)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        np.testing.assert_allclose(point_of(manager.history_edit_graph, sketch.id), point)
        manager.break_sketch_link(link['id'])
        detached = manager.history_edit_graph.results[sketch.id]
        self.assertFalse(detached.linked_points)
        np.testing.assert_allclose(tuple(detached.detached_points[0]), point)
