"""Cross-component origins use placed occurrence frames, not world zero or centroids."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
import zipfile

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature
from UI.model.sketch_component_origin import origin_choices
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_placement import fixture, placed
import test_independent_sketch_projection as owner_fixture
from test_form_plane import host_viewport_forms
import test_sketch_scene_constraints as viewport_fixture


class SketchComponentOriginTest(unittest.TestCase):
    def test_native_origin_picker_cancel_apply_undo_and_rebuild_from_placement(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, other, _ = fixture()
        graph, motion = placed(graph, other, (4., -3., 6.))
        active = Feature.create('Active component', 'component_create', new_component_parameters('Housing'))
        plane = Feature.create('Target plane', 'datum_plane', {'origin': [0, 0, 2]})
        sketch = Feature.create('Target sketch', 'planar_sketch', {'entities': []}, plane.id)
        graph = graph.inserting(len(graph.features), [active, plane, sketch])
        occurrence = active.parameters['occurrence_id']
        self.assertEqual(list(origin_choices(graph, sketch.id, other.parameters['occurrence_id'])), [active.id])
        self.assertEqual(list(origin_choices(graph, sketch.id, occurrence)), [other.id])
        self.assertEqual(origin_choices(graph, motion.id, occurrence)[other.id][3], (0., 0., 0.))
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        host_viewport_forms(owner)
        manager.active_center = np.asarray((0., 0., 2.))
        original = graph.to_data()

        def run(*, accepted, stale=False):
            errors = []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, QtWidgets.QInputDialog)
                    self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                    self.assertIn('Fixture', dialog.textValue())
                    self.assertIn('4.000, -3.000, 6.000', dialog.textValue())
                    if stale:
                        manager.active_component_occurrence = occurrence
                    which = QtWidgets.QDialogButtonBox.Ok if accepted else QtWidgets.QDialogButtonBox.Cancel
                    owner.operation_panel.hosted_buttons[2].button(which).click()
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            result = owner.project_sketch_component_origin()
            if errors:
                raise errors[0]
            self.assertTrue(owner.operation_panel.isHidden())
            self.assertFalse(manager.interaction_locked)
            return result

        self.assertFalse(run(accepted=False))
        self.assertFalse(run(accepted=True, stale=True))
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        manager.active_component_occurrence = None
        self.assertTrue(run(accepted=True))
        made = manager.history_edit_graph
        link, = made.features[-1].parameters['links']
        self.assertEqual(link['pose_source'], motion.id)
        self.assertEqual(link['occurrence'], other.parameters['occurrence_id'])
        result = made.results[sketch.id]
        point, = result.linked_points
        np.testing.assert_allclose(tuple(point), (4, -3, 2))
        self.assertFalse(result.profiles)
        self.assertTrue(any(np.allclose(p, (4, -3, 2)) for p in manager._history_snap_points()))
        self.assertEqual(made.deletion_order(motion.id)[-1].id, sketch.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), original)
        self.assertTrue(manager.redo_solid())
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'Origin.fcad'
            save_snapshot(path, made.latest_solid, [], [], feature_graph=made)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 96)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        args = motion.parameters
        args['translation'] = [7., 8., 9.]
        restored.edit(motion.id, parameters=args)
        np.testing.assert_allclose(tuple(restored.results[sketch.id].linked_points[0]), (7., 8., 2.))
        manager.break_sketch_link(link['id'])
        detached = manager.history_edit_graph.results[sketch.id]
        self.assertFalse(detached.linked_points)
        np.testing.assert_allclose(tuple(detached.detached_points[0]), (4, -3, 2))

    def test_exact_origin_link_archive_and_motion_without_a_viewport(self):
        from UI.model.sketch_component_origin import make_origin_link

        graph, source, _ = fixture()
        draft, placement = placed(graph, source, (4., -3., 6.))
        occurrence = source.parameters['occurrence_id']
        plane = Feature.create('Target plane', 'datum_plane', {'origin': [0, 0, 2]})
        link = make_origin_link(source.id, occurrence, placement.id)
        sketch = Feature.create('Target sketch', 'planar_sketch', {'entities': [], 'links': [link]}, plane.id)
        configured = draft.inserting(len(draft.features), [plane, sketch])
        self.assertIn(sketch.id, [step.id for step in configured.deletion_order(placement.id)])
        np.testing.assert_allclose(tuple(configured.results[sketch.id].linked_points[0]), (4., -3., 2.))
        with TemporaryDirectory() as loc:
            path = Path(loc, 'projection.fcad')
            save_snapshot(path, configured.latest_solid, [], [], feature_graph=configured)
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 96)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        loaded.edit(placement.id, parameters={**placement.parameters, 'translation': [7., 8., 9.]})
        np.testing.assert_allclose(tuple(loaded.results[sketch.id].linked_points[0]), (7., 8., 2.))
        self.assertFalse(loaded.results[sketch.id].profiles)
