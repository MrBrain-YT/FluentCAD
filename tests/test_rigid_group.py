"""A multi-occurrence, no-snap rigid group is a real atomic BRep operation."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from test_as_built_joint import world_basis
from test_ball_joint import joined as ball_joined
from test_revolute_joint import fixture as ball_fixture
from UI.main.content import LayoutManager
from UI.main.rigid_group_dialog import RigidGroupDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import RIGID_GROUP_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.joint_origin import (JOINT_CIRCLE_CENTER, JOINT_FACE_CENTER, JOINT_PLANE_METHOD,
                                   live_joint_frame, prepare_joint_circle_center, prepare_joint_face_center,
                                   prepare_joint_offset)
from UI.model.rigid_joint import prepare_rigid_group, prepare_as_built_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    features = []
    for name, kind, size, point in [
        ('Fixed base', 'box', [6, 8, 10], ['fixed_x', 0, 0]),
        ('Shaft A', 'cylinder', [3, 9], [30, 5, 2]),
        ('Payload A', 'box', [3, 5, 7], [27, 14, 5]),
        ('Plate B', 'box', [7, 6, 5], [-10, 20, 4]),
        ('Payload B', 'cylinder', [2, 7], [-25, 22, 3]),
        ('Unrelated', 'box', [4, 4, 4], [40, 42, 3]),
    ]:
        features.append(Feature.create(name, 'primitive', {'type': kind, 'dimensions': size, 'position': point},
                                       features[-1].id if features else None))
    source = features[-1].id
    base = FeatureGraph(features, {'fixed_x': '0', 'spin': '41'})
    names = base.body_names[source]
    for owner, bodies in [('Station', names[:1]), ('Moving A', names[1:3]), ('Moving B', names[3:5])]:
        component = Feature.create(owner, 'component_create', new_component_parameters(owner))
        features.extend((component, Feature.create('Assign '+owner, 'component_assign',
                        {'body_ids': list(bodies), 'destination': component.id}, source)))
    features.append(Feature.create('Adjust station', 'move', {'body_targets': [names[0]],
                                   'rotation': [17, -26, 'spin']}, source))
    graph = FeatureGraph(features, base.parameters, previous=base)
    current = graph.latest_solid
    fixed, first, _, second, _, outsider = current.solids()

    def face(solid, label, axis):
        chosen = max(solid.faces(), key=lambda face: face.normal_at().dot(axis))
        index = next(i for i, candidate in enumerate(current.faces()) if candidate.is_same(chosen))
        key, args = prepare_joint_face_center(graph, index)
        return Feature.create(label, JOINT_FACE_CENTER, args, key)

    def circle(solid):
        upper = max((edge for edge in solid.edges() if edge.geom_type == cad.GeomType.CIRCLE),
                    key=lambda edge: edge.arc_center.Z)
        index = next(i for i, edge in enumerate(current.edges()) if edge.is_same(upper))
        key, args = prepare_joint_circle_center(graph, index)
        return Feature.create('Shaft axis', JOINT_CIRCLE_CENTER, args, key)

    anchor = face(fixed, 'Station frame', cad.Vector(1, 0, 0))
    arm = circle(first)
    plate = face(second, 'Plate frame', cad.Vector(0, 1, 0))
    duplicate = face(second, 'Alternate Plate frame', cad.Vector(0, 0, -1))
    root = face(outsider, 'Root frame', cad.Vector(0, 0, 1))
    graph = graph.inserting(len(features), (anchor, arm, plate, duplicate, root))
    for item, twist in zip((anchor, arm, plate, duplicate, root), (16., -28., 42., -33., 37.), strict=True):
        graph = prepare_joint_offset(graph, item.id, (1, -2, 3), angle=twist, body_attached=True)
    return graph, anchor, (arm, plate), duplicate, root


def joined(base, anchor, movers):
    source, args = prepare_rigid_group(base, anchor.id, [item.id for item in movers])
    feature = Feature.create('Rigid Group', RIGID_GROUP_KIND, args, source)
    candidate = base.inserting(len(base.features), (feature,))
    if feature.id not in candidate.results:
        raise AssertionError(candidate.blocked[feature.id])
    return candidate, feature


def assert_follow(case, base, changed, anchor, movers):
    fixed_start, fixed_end = (live_joint_frame(graph, anchor.id) for graph in (base, changed))
    before = np.array(tuple(fixed_start.origin))
    after = np.array(tuple(fixed_end.origin))
    motion = world_basis(fixed_end) @ world_basis(fixed_start).T
    for item in movers:
        old, new = (live_joint_frame(graph, item.id) for graph in (base, changed))
        np.testing.assert_allclose(tuple(new.origin), after + motion @ (np.array(tuple(old.origin)) - before), atol=1.e-8)
        np.testing.assert_allclose(world_basis(new), motion @ world_basis(old), atol=1.e-8)
    for i in range(1, 5):
        old, new = (graph.latest_solid.solids()[i] for graph in (base, changed))
        np.testing.assert_allclose(tuple(new.center()), after + motion @ (np.array(tuple(old.center())) - before),
                                   atol=1.e-8)
        case.assertAlmostEqual(old.volume, new.volume)


def archives(directory):
    base, anchor, movers, _, _ = fixture()
    group, feature = joined(base, anchor, movers)
    group.set_parameters({'fixed_x': '12', 'spin': '-32'})
    ball, moving, fixed, _ = ball_fixture()
    old, _ = ball_joined(ball, moving, fixed, (27., -10., 67.))
    plane = Feature.create('Draft plane', 'datum_plane',
                           {'method': JOINT_PLANE_METHOD, 'origin_id': movers[0].id}, feature.id)
    sketch = Feature.create('Draft sketch', 'planar_sketch', {'entities': []}, plane.id)
    expanded = group.inserting(len(group.features), (plane, sketch))
    for state in ('live', 'undo', 'redo', 'draft'):
        selected = group if state == 'live' else base
        file = directory / f'{state}-v25.fcad'
        save_snapshot(file, selected.latest_solid, [], [], feature_graph=selected,
                      graph_history={'undo': [old.to_data(), *([group.to_data()] if state == 'undo' else [])],
                                     'redo': [group.to_data()] if state == 'redo' else []},
                      sketch_draft={'graph': expanded.to_data(), 'sketch_id': sketch.id, 'is_new': True}
                      if state == 'draft' else None)
        with ZipFile(file) as archive, ZipFile(directory / f'{state}-forced-v24.fcad', 'w') as out:
            for name in archive.namelist():
                data = archive.read(name)
                if name == 'manifest.json':
                    data = json.dumps({**json.loads(data), 'version': 24})
                out.writestr(name, data)
    return base, anchor, movers, feature


class RigidGroupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_no_snap_assembly_follows_translated_and_rotated_station_with_all_payloads(self):
        base, anchor, movers, _, _ = fixture()
        group, feature = joined(base, anchor, movers)
        self.assertIs(group.latest_solid, base.latest_solid)
        self.assertEqual(group.latest_solid_id, feature.id)
        self.assertEqual(group.body_names[feature.id], base.body_names[base.latest_solid_id])
        datum = Feature.create('Driven plane', 'datum_plane',
                               {'method': JOINT_PLANE_METHOD, 'origin_id': movers[1].id}, feature.id)
        child = group.inserting(len(group.features), (datum,))
        child.set_parameters({'fixed_x': '12', 'spin': '-58'})
        self.assertIn(datum.id, child.results)
        assert_follow(self, base, child, anchor, movers)
        np.testing.assert_allclose(world_basis(child.results[datum.id]),
                                   world_basis(live_joint_frame(child, movers[1].id)), atol=1.e-8)
        ungrouped = child.without_features(child.deletion_order(feature.id))
        self.assertTrue(all(ungrouped.latest_solid.solids()[i].is_same(child.latest_solid.solids()[i]) for i in (0, 5)))
        self.assertTrue(all(ungrouped.latest_solid.solids()[i].wrapped.IsPartner(child.latest_solid.solids()[i].wrapped)
                            for i in range(1, 5)))

    def test_reject_overlap_unowned_duplicate_competing_joint_and_stale_members(self):
        base, anchor, movers, duplicate, root = fixture()
        for frames in ([movers[0]], [movers[0], movers[0]], [movers[1], duplicate], [anchor, movers[1]], [root, movers[0]]):
            with self.subTest(frames=frames), self.assertRaises(ValueError):
                prepare_rigid_group(base, anchor.id, [frame.id for frame in frames])
        with self.assertRaisesRegex(ValueError, 'explicit independent component'):
            prepare_rigid_group(base, root.id, [item.id for item in movers])
        source, args = prepare_as_built_joint(base, movers[0].id, anchor.id)
        peer = Feature.create('Peer', 'rigid_joint_as_built', args, source)
        with_peer = base.inserting(len(base.features), (peer,))
        with self.assertRaisesRegex(ValueError, 'cannot share a Timeline'):
            prepare_rigid_group(with_peer, anchor.id, [item.id for item in movers])
        grouped, group = joined(base, anchor, movers)
        with self.assertRaisesRegex(ValueError, 'cannot share a Timeline'):
            prepare_as_built_joint(grouped, movers[0].id, anchor.id)
        with self.assertRaisesRegex(RebuildError, 'cannot share a Timeline'):
            grouped.inserting(len(grouped.features), (replace(peer, suppressed=True),))
        ownership = next(item for item in grouped.features if item.name == 'Assign Moving B')
        altered = grouped.replacing(replace(ownership, parameters={**ownership.parameters,
                                                                   'body_ids': ownership.parameters['body_ids'][:1]}))
        self.assertIn('ownership changed', altered.blocked[group.id])
        self.assertNotIn(group.id, altered.results)
        # Broken witness must not install a partially moved set of bodies.
        self.assertEqual(altered.latest_solid_id, base.latest_solid_id)

    def test_v25_and_required_group_archive_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            base, anchor, movers, feature = archives(directory)
            for state in ('live', 'undo', 'redo', 'draft'):
                path = directory / f'{state}-v25.fcad'
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 25)
                _, _, _, graph, history, draft = load_snapshot(
                    path, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                selected = (graph if state == 'live' else draft[0] if state == 'draft'
                            else FeatureGraph.from_data(history[state][-1]))
                self.assertEqual(selected.latest_solid_id, feature.id)
                assert_follow(self, base, selected, anchor, movers)
                with self.assertRaisesRegex(ValueError, 'Rigid Group data version'):
                    load_snapshot(directory / f'{state}-forced-v24.fcad')
            forged = directory / 'forged-v25.fcad'
            with ZipFile(directory / 'live-v25.fcad') as archive, ZipFile(forged, 'w') as output:
                for name in archive.namelist():
                    content = archive.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(content)
                        entry = next(item for item in manifest['feature_graph']['features'] if item['id'] == feature.id)
                        members = entry['parameters']['movers']
                        members[1]['occurrence'] = members[0]['occurrence']
                        content = json.dumps(manifest)
                    output.writestr(name, content)
            with self.assertRaisesRegex(ValueError, 'must be distinct'):
                load_snapshot(forged)

    def test_qt_create_cancel_confirm_and_single_undo_redo(self):
        base, anchor, movers, _, root = fixture()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        manager.install_parametric_graph(base)

        def interact(dialog, result):
            self.assertEqual(dialog.stationary.findData(root.id), -1)
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(anchor.id))
            for index in range(dialog.moving.count()):
                row = dialog.moving.item(index)
                if row.data(QtCore.Qt.UserRole) in {item.id for item in movers}:
                    row.setCheckState(QtCore.Qt.Checked)
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            self.assertIs(dialog.candidate.latest_solid, base.latest_solid)
            self.assertIs(manager.parametric_graph, base)
            return result

        with patch.object(RigidGroupDialog, 'exec', new=lambda dialog: interact(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(owner.create_rigid_group())
        with patch.object(RigidGroupDialog, 'exec', new=lambda dialog: interact(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(owner.create_rigid_group())
        self.assertIs(manager.current_part, base.latest_solid)
        self.assertEqual(manager.parametric_graph.features[-1].kind, RIGID_GROUP_KIND)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), base.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].kind, RIGID_GROUP_KIND)
