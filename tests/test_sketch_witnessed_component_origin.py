"""Sketch origin links replay exact assembly placement witnesses."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.component_origin_frame import ComponentOriginFrames
from UI.model.component_sketch_scope import sketch_scope_for
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.sketch_component_origin import ORIGIN_WITNESS, make_origin_link, origin_choices
from UI.model.snapshot import load_snapshot, save_snapshot
from test_rigid_joint import fixture as rigid_fixture, joined


def scoped_sketch(graph, origin, occurrence=None, *, label='Sketch'):
    plane = Feature.create('Tilted offset plane', 'datum_plane', {
        'origin': [7., 8., 9.], 'normal': [0., 1., 1.], 'x_dir': [1., 0., 0.],
    })
    sketch = Feature.create(label, 'planar_sketch', {
        **sketch_scope_for(graph, occurrence), 'entities': [], 'links': [origin],
    }, plane.id)
    return graph.inserting(len(graph.features), [plane, sketch]), plane, sketch


def projected(graph, plane, point):
    support = graph.results[plane.id]
    local = support.to_local_coords(tuple(point))
    return tuple(support.from_local_coords((local.X, local.Y, 0.)))


class WitnessedOriginLinkTest(TestCase):
    def test_rigid_joint_projection_into_another_component_follows_timeline_replay(self):
        base, moving, fixed, source, _ = rigid_fixture()
        target = Feature.create('Target component', 'component_create', new_component_parameters('Target'))
        base = base.inserting(len(base.features), [target])
        graph, joint = joined(base, moving, fixed)
        source_occ = source.parameters['occurrence_id']
        target_occ = target.parameters['occurrence_id']
        self.assertEqual(origin_choices(base, None, target_occ)[source.id][3], (0., 0., 0.))
        self.assertNotIn(source.id, origin_choices(graph, None, source_occ))
        choice = origin_choices(graph, None, target_occ, detailed=True)[source.id]
        label, occurrence, pose, xyz, mode = choice
        self.assertEqual((label, occurrence, pose, mode), ('Moving Holder', source_occ, joint.id, ORIGIN_WITNESS))
        link = make_origin_link(source.id, source_occ, pose, pose_model=mode)
        configured, plane, sketch = scoped_sketch(graph, link, target_occ)
        self.assertEqual(configured.feature_step(sketch.id).parameters['component_scope']['component'], target.id)
        self.assertIn(sketch.id, [step.id for step in configured.deletion_order(joint.id)])
        np.testing.assert_allclose(tuple(configured.results[sketch.id].linked_points[0]),
                                   projected(configured, plane, xyz), atol=1e-8)
        self.assertFalse(configured.results[sketch.id].profiles)
        suppressed = configured.with_suppression([joint.id], True)
        self.assertNotIn(sketch.id, suppressed.results)
        self.assertIn(joint.id, suppressed.blocked[sketch.id])
        recovered = suppressed.with_suppression([joint.id], False)
        np.testing.assert_allclose(tuple(recovered.results[sketch.id].linked_points[0]),
                                   projected(recovered, plane, xyz), atol=1e-8)
        original = np.asarray(tuple(configured.results[sketch.id].linked_points[0]))
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'joint-origin.fcad'
            save_snapshot(path, configured.latest_solid, [], [], feature_graph=configured)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 319)
                downgraded = Path(loc) / 'old-version.fcad'
                with ZipFile(downgraded, 'w') as archive2:
                    for name in archive.namelist():
                        data = archive.read(name)
                        if name == 'manifest.json':
                            data = json.dumps({**json.loads(data), 'version': 318})
                        archive2.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'occurrence frame projection archive version'):
                load_snapshot(downgraded, include_feature_graph=True)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        loaded.set_parameters({**loaded.parameters, 'fixed_x': '11'})
        projected_again = np.asarray(tuple(loaded.results[sketch.id].linked_points[0]))
        np.testing.assert_allclose(projected_again - original, [11., 0., 0.], atol=1e-8)

    def test_external_origin_uses_saved_instance_frame_and_never_uses_imported_centroid(self):
        shape = Feature.create('Box', 'primitive', {
            'type': 'box', 'dimensions': [6, 8, 10], 'position': [40, 50, 60],
        })
        source = FeatureGraph([shape])
        with TemporaryDirectory() as loc:
            path = Path(loc) / 'library-part.fcad'
            save_snapshot(path, source.latest_solid, [], [], feature_graph=source)
            inserted, _ = prepare_external_insert(FeatureGraph(), read_external_revision(path),
                                                  (11., -7., 3.), (0, 0, 30))
        source_key, = origin_choices(inserted, None, None)
        _, occurrence, pose, xyz, mode = origin_choices(inserted, None, None, detailed=True)[source_key]
        self.assertEqual(pose, source_key)
        self.assertEqual(mode, ORIGIN_WITNESS)
        np.testing.assert_allclose(xyz, (11., -7., 3.))
        link = make_origin_link(source_key, occurrence, pose, pose_model=mode)
        graph, plane, sketch = scoped_sketch(inserted, link)
        np.testing.assert_allclose(tuple(graph.results[sketch.id].linked_points[0]), projected(graph, plane, xyz))
        self.assertIn(sketch.id, [step.id for step in graph.deletion_order(source_key)])
        with self.assertRaisesRegex(ValueError, 'Invalid component origin'):
            make_origin_link(source_key, occurrence, pose)
        self.assertIsNone(ComponentOriginFrames(graph).frame('0' * 32))

    def test_sketch_command_captures_witness_once_and_is_undoable(self):
        base, moving, fixed, source, _ = rigid_fixture()
        graph, joint = joined(base, moving, fixed)
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {'entities': []}, plane.id)
        draft = graph.inserting(len(graph.features), [plane, sketch])
        occurrence = source.parameters['occurrence_id']
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph, manager.history_edit_id = draft, sketch.id
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.flush_history_tools = Mock()
        manager.render_history_sketch = Mock()
        with self.assertRaisesRegex(ValueError, 'origin has changed'):
            manager.project_sketch_component_origin(source.id, occurrence, fixed.id)
        self.assertIs(manager.history_edit_graph, draft)
        self.assertTrue(manager.project_sketch_component_origin(source.id, occurrence, joint.id))
        link, = manager.history_edit_graph.feature_step(sketch.id).parameters['links']
        self.assertEqual((link['pose_model'], link['pose_source']), (ORIGIN_WITNESS, joint.id))
        self.assertEqual(len(manager._constraint_changes), 1)
        with self.assertRaisesRegex(ValueError, 'already projected'):
            manager.project_sketch_component_origin(source.id, occurrence, joint.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), draft.to_data())

    def test_cannot_redirect_a_saved_origin_to_the_active_owner_or_another_occurrence(self):
        base, moving, fixed, source, _ = rigid_fixture()
        graph, joint = joined(base, moving, fixed)
        source_occ = source.parameters['occurrence_id']
        link = make_origin_link(source.id, source_occ, joint.id, pose_model=ORIGIN_WITNESS)
        with self.assertRaisesRegex(RebuildError, 'removed, shared, or replaced'):
            scoped_sketch(graph, link, source_occ)
        with self.assertRaisesRegex(RebuildError, 'removed, shared, or replaced'):
            scoped_sketch(graph, {**link, 'occurrence': 'f' * 32})
        with self.assertRaisesRegex(ValueError, 'Invalid component origin'):
            make_origin_link(source.id, source_occ, joint.id, pose_model='unsupported')
