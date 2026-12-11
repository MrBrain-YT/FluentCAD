"""Independent rigid joints compose CAD poses without introducing motion graphs."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import RIGID_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.joint_origin import (JOINT_FACE_CENTER, JOINT_ORIGIN, live_joint_frame, prepare_joint_face_center,
                                   prepare_joint_offset, prepare_joint_origin)
from UI.model.rigid_joint import prepare_rigid_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture(*, shared_fixed_owner=False):
    features = []
    for name, position in [('Fixed A', ['offset_a', 0, 0]), ('Moving A', [30, 0, 5]),
                           ('Fixed B', [0, 'offset_b', 0]), ('Moving B', [30, 50, 5])]:
        parent = features[-1].id if features else None
        features.append(Feature.create(name, 'primitive', {'type': 'box', 'dimensions': [6, 8, 10],
                                                           'position': position}, parent))
    base = features[-1].id
    raw = FeatureGraph(features, {'offset_a': '0', 'offset_b': '50'})
    names = raw.body_names[base]
    for label, body_ids in [('A', [names[1]]), ('B', [names[3]]),
                            *([('Shared Base', [names[0], names[2]])] if shared_fixed_owner else [])]:
        comp = Feature.create(label, 'component_create', new_component_parameters(label))
        own = Feature.create('Assign ' + label, 'component_assign',
                             {'body_ids': body_ids, 'destination': comp.id}, base)
        features.extend((comp, own))
    graph = FeatureGraph(features, raw.parameters, previous=raw)
    shape = graph.latest_solid
    solids = shape.solids()

    def point(i):
        vertices = solids[i].vertices()
        vertex = max(vertices, key=lambda item: tuple(item.center()))
        index = next(j for j, candidate in enumerate(shape.vertices()) if candidate.is_same(vertex))
        source, args = prepare_joint_origin(graph, index)
        return Feature.create('Vertex ' + str(i), JOINT_ORIGIN, args, source)

    def face(i, direction):
        side = max(solids[i].faces(), key=lambda f: tuple(f.normal_at())[direction])
        index = next(j for j, candidate in enumerate(shape.faces()) if candidate.is_same(side))
        source, args = prepare_joint_face_center(graph, index)
        return Feature.create('Center ' + str(i), JOINT_FACE_CENTER, args, source)

    # A uses aligned root-frame points; B will rotate its top face onto a side.
    fix_a, move_a, fix_b, move_b = point(0), point(1), face(2, 0), face(3, 2)
    graph = graph.inserting(len(graph.features), (fix_a, move_a, fix_b, move_b))
    graph = prepare_joint_offset(graph, fix_b.id, (0, 0, 0), body_attached=True)
    graph = prepare_joint_offset(graph, move_b.id, (0, 0, 0), body_attached=True)
    return graph, (move_a, fix_a), (move_b, fix_b)


def make_joint(graph, pair, mode):
    source, args = prepare_rigid_joint(graph, pair[0].id, pair[1].id, mode=mode)
    return Feature.create('Joint ' + mode, RIGID_JOINT_KIND, args, source)


def add_joint(graph, pair, mode):
    feature = make_joint(graph, pair, mode)
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results:
        raise AssertionError(candidate.blocked[feature.id])
    return candidate, feature


def assert_joined(case, graph, pair):
    moving, stationary = (live_joint_frame(graph, entry.id) for entry in pair)
    case.assertIsNotNone(moving)
    case.assertIsNotNone(stationary)
    for attr in ('origin', 'x_dir', 'y_dir', 'z_dir'):
        np.testing.assert_allclose(tuple(getattr(moving, attr)), tuple(getattr(stationary, attr)), atol=1.e-8)


def write_archives(directory):
    base, a, b = fixture()
    one, first = add_joint(base, a, 'aligned')
    two, second = add_joint(one, b, 'full')
    for state in ('live', 'undo', 'redo'):
        active = two if state == 'live' else one
        src = directory / f'{state}-v14.fcad'
        save_snapshot(src, active.latest_solid, [], [], feature_graph=active,
                      graph_history={key: [two.to_data()] if state == key else [] for key in ('undo', 'redo')})
        with ZipFile(src) as archive, ZipFile(directory / f'{state}-forced-v13.fcad', 'w') as downgrade:
            for entry in archive.namelist():
                content = archive.read(entry)
                if entry == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 13})
                downgrade.writestr(entry, content)
    return a, b, first, second


class IndependentRigidJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_mixed_exact_constraints_rebuild_and_keep_stationary_and_peer_shapes(self):
        base, a, b = fixture()
        one, first = add_joint(base, a, 'aligned')
        two, second = add_joint(one, b, 'full')
        self.assertEqual(first.input_id, second.input_id)
        self.assertNotIn(first.id, feature_dependencies(second))
        assert_joined(self, two, a)
        assert_joined(self, two, b)
        old, interim, final = base.latest_solid.solids(), one.latest_solid.solids(), two.latest_solid.solids()
        self.assertEqual(two.body_names[two.latest_solid_id], base.body_names[base.latest_solid_id])
        self.assertTrue(all(final[i].is_same(old[i]) for i in (0, 2)))
        self.assertTrue(final[1].is_same(interim[1]))  # second did not even relocate A
        self.assertTrue(final[3].wrapped.IsPartner(old[3].wrapped))
        self.assertFalse(final[3].is_same(old[3]))
        center_b = tuple(final[3].center())
        two.set_parameters({'offset_a': '-12', 'offset_b': '50'})
        assert_joined(self, two, a)
        assert_joined(self, two, b)
        np.testing.assert_allclose(tuple(two.latest_solid.solids()[3].center()), center_b, atol=1.e-8)
        self.assertGreater(np.linalg.norm(np.asarray(tuple(two.latest_solid.solids()[1].center()))
                                          - np.asarray(tuple(final[1].center()))), 1.)

    def test_suppress_delete_restore_and_add_to_suppressed_block(self):
        base, a, b = fixture()
        one, first = add_joint(base, a, 'aligned')
        two, second = add_joint(one, b, 'full')
        suppressed = two.with_suppression([first.id], True)
        self.assertEqual(suppressed.latest_solid_id, second.id)
        assert_joined(self, suppressed, b)
        self.assertTrue(suppressed.latest_solid.solids()[1].is_same(base.latest_solid.solids()[1]))
        restored = suppressed.with_suppression([first.id], False)
        assert_joined(self, restored, a)
        assert_joined(self, restored, b)
        self.assertEqual([entry.id for entry in two.deletion_order(first.id)], [first.id])
        deleted = two.without_features(two.deletion_order(first.id))
        self.assertEqual(deleted.latest_solid_id, second.id)
        assert_joined(self, deleted, b)
        anew, new_second = add_joint(one.with_suppression([first.id], True), b, 'full')
        assert_joined(self, anew.with_suppression([first.id], False), b)
        self.assertEqual(anew.latest_solid_id, new_second.id)

    def test_reject_shared_bases_chains_stale_predecessors_and_foreign_assembly_branch(self):
        base, a, b = fixture()
        one, first = add_joint(base, a, 'aligned')
        # Different mover, same fixed body; then a chain off the first mover.
        for stationary in (a[1], a[0]):
            with self.assertRaisesRegex(ValueError, 'cannot share'):
                prepare_rigid_joint(one, b[0].id, stationary.id, mode='full')
        with self.assertRaisesRegex(ValueError, 'cannot share'):
            prepare_rigid_joint(one, a[0].id, b[1].id, mode='full')
        other_base, other_a, other_b = fixture(shared_fixed_owner=True)
        other, _ = add_joint(other_base, other_a, 'aligned')
        with self.assertRaisesRegex(ValueError, 'component owners'):
            prepare_rigid_joint(other, other_b[0].id, other_b[1].id, mode='full')
        two, second = add_joint(one, b, 'full')
        bad = two.with_suppression([a[1].id], True)
        self.assertIn('earlier active rigid joint', bad.blocked[second.id])
        self.assertEqual(bad.latest_solid_id, base.latest_solid_id)
        self.assertEqual(one.latest_solid_id, first.id)
        after = one.with_suppression([first.id], True)
        unrelated = Feature.create('Different aggregate', 'move', {'translation': [1, 0, 0]}, after.latest_solid_id)
        branch = after.inserting(len(after.features), (unrelated,))
        with self.assertRaisesRegex(ValueError, 'pre-assembly solid branch'):
            prepare_rigid_joint(branch, b[0].id, b[1].id, mode='full')

    def test_late_origins_cannot_be_used_for_parallel_independent_poses(self):
        base, a, b = fixture()
        one, _ = add_joint(base, a, 'aligned')
        # The vertex chosen on an already placed aggregate is usable for
        # ordinary viewing, but not as a dependency of a sibling joint.
        source, args = prepare_joint_origin(one, 0)
        late = Feature.create('Pose-dependent origin', JOINT_ORIGIN, args, source)
        drafted = one.inserting(len(one.features), (late,))
        self.assertIsNotNone(live_joint_frame(drafted, late.id))
        with self.assertRaisesRegex(ValueError, 'before the first rigid joint'):
            prepare_rigid_joint(drafted, b[0].id, late.id, mode='full')
        second, _ = add_joint(drafted, b, 'full')
        self.assertIsNotNone(live_joint_frame(second, late.id))  # true prior aggregate ancestry

    def test_v14_live_undo_redo_and_only_one_stays_v13(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            a, b, first, second = write_archives(directory)
            for state in ('live', 'undo', 'redo'):
                file = directory / f'{state}-v14.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 14)
                _, _, _, loaded, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                graph = loaded if state == 'live' else FeatureGraph.from_data(history[state][-1])
                assert_joined(self, graph, a)
                assert_joined(self, graph, b)
                self.assertEqual(graph.latest_solid_id, second.id)
                with self.assertRaisesRegex(ValueError, 'multiple independent rigid joints data version'):
                    load_snapshot(directory / f'{state}-forced-v13.fcad')
            deleted = graph.without_features(graph.deletion_order(first.id))
            alone = directory / 'single-v13.fcad'
            save_snapshot(alone, deleted.latest_solid, [], [], feature_graph=deleted)
            with ZipFile(alone) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 13)
            assert_joined(self, deleted, b)
            distinct_history = directory / 'separate-single-joints-v13.fcad'
            sibling_alone = graph.without_features(graph.deletion_order(second.id))
            save_snapshot(distinct_history, deleted.latest_solid, [], [], feature_graph=deleted,
                          graph_history={'undo': [sibling_alone.to_data()], 'redo': []})
            with ZipFile(distinct_history) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 13)

    def test_real_second_command_and_undo_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        base, a, b = fixture()
        graph, first = add_joint(base, a, 'aligned')
        manager.install_parametric_graph(graph)

        def select(dialog):
            dialog.moving.setCurrentIndex(dialog.moving.findData(b[0].id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(b[1].id))
            dialog.mode.setCurrentIndex(dialog.mode.findData('full'))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=select):
            self.assertTrue(owner.create_rigid_joint())
        assert_joined(self, manager.parametric_graph, b)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.latest_solid_id, first.id)
        self.assertTrue(manager.redo_solid())
        assert_joined(self, manager.parametric_graph, a)
        assert_joined(self, manager.parametric_graph, b)
