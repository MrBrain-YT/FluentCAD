"""The same persisted reference drives native source geometry after explicit refresh."""

from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from PySide6 import QtCore

import test_external_component_edit as fixture
from test_external_component_reference import box, save
from UI.main.assembly_context import AssemblyPointContextDialog
from UI.model.assembly_context import begin_context, eligible_assembly_planes, eligible_assembly_points, eligible_assembly_references
from UI.model.external_component import (
    edit_external_position, external_pose, prepare_external_insert, prepare_external_update, read_external_revision,
)
from UI.model.external_edit_in_place import SourceChanged, save_reviewed_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot


def point(position):
    return Feature.create('Parent witness', 'datum_point', {
        'method': 'point', 'references': [{'kind': 'coordinates', 'point': list(position)}],
    })


def source_graph(path):
    return load_snapshot(path, include_feature_graph=True)[-1]


class AssemblyContextModelTest(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'Source.fcad'
        self.part = FeatureGraph([box('Source stock', (2., 4., 6.))]).edit_body_material(
            [0], {'name': 'Steel', 'density_kg_m3': 7850})
        save(self.path, self.part)
        self.witness = point((31., -11., 25.))
        self.root = FeatureGraph([box('Parent stock', (3., 5., 7.), (60., 15., 9.)), self.witness])
        self.parent, self.key = prepare_external_insert(self.root, read_external_revision(self.path),
                                                        (13., -7., 24.), (21., 32., -57.))

    def expected_local(self, point, parent=None):
        saved = (parent or self.parent).feature_step(self.key)
        frame = np.asarray(external_pose(saved.parameters)).reshape(3, 4)
        return np.linalg.solve(frame[:, :3], np.asarray(point) - frame[:, 3])

    def context(self, parent=None, refresh=False):
        return begin_context(parent or self.parent, self.key, self.path, refresh=refresh)

    def test_position_cache_reopens_offline_and_updates_native_plane_and_sketch(self):
        original = self.path.read_bytes()
        session = self.context()
        staged = session.stage(self.witness.id)
        self.assertEqual(self.path.read_bytes(), original)
        expected = self.expected_local((31., -11., 25.))
        np.testing.assert_allclose(staged.local_point, expected, atol=1e-10)
        self.assertTrue(staged.graph.latest_solid.solids()[0].is_same(self.parent.latest_solid.solids()[0]))
        save_reviewed_source(session, staged)
        with ZipFile(self.path) as archive:
            manifest = json.loads(archive.read('manifest.json'))
        self.assertEqual(manifest['version'], 69)
        self.assertEqual(manifest['graph_history']['undo'], [self.part.to_data()])
        self.assertNotIn(str(self.path.parent), repr(manifest))
        self.assertIsNone(self.context(staged.graph, refresh=True).stage(self.witness.id))

        source = source_graph(self.path)
        with patch('UI.model.external_component.read_source_bytes', side_effect=AssertionError('implicit read')):
            offline = FeatureGraph.from_data(source.to_data())
        np.testing.assert_allclose(tuple(offline.results[staged.point_id]), expected, atol=1e-10)
        solid = source.latest_solid
        seed = source.latest_solid_id
        top = next(i for i, face in enumerate(solid.faces()) if face.normal_at().Z > .9)
        ref = {'kind': 'face', 'reference': make_reference(seed, solid, 'face', top, source.body_names[seed],
                                                         body_frame=True)}
        datum = Feature.create('Referenced support', 'datum_plane', {
            'method': 'offset_to_object', 'references': [ref, {'kind': 'datum_point', 'feature_id': staged.point_id}],
        })
        sketch = Feature.create('Native rectangle', 'rectangle_sketch', {'width': 4., 'height': 3.}, datum.id)
        designed = source.inserting(len(source.features), [datum, sketch])
        self.assertAlmostEqual(designed.results[sketch.id].center().Z, expected[2])
        save(self.path, designed, {'undo': [source.to_data()], 'redo': []})
        position = (28., 4., 41.)
        changed_point = replace(self.witness, parameters=point(position).parameters)
        parent_changed = staged.graph.replacing(changed_point)
        with self.assertRaises(SourceChanged):
            self.context(parent_changed, refresh=True)
        pinned = prepare_external_update(parent_changed, self.key, read_external_revision(self.path))
        session = self.context(pinned, refresh=True)
        refreshed = session.stage(self.witness.id)
        self.assertEqual(refreshed.point_id, staged.point_id)
        save_reviewed_source(session, refreshed)
        reloaded = source_graph(self.path)
        expected_new = self.expected_local(position, pinned)
        self.assertNotAlmostEqual(expected[2], expected_new[2])
        np.testing.assert_allclose(tuple(reloaded.results[staged.point_id]), expected_new, atol=1e-10)
        self.assertAlmostEqual(reloaded.results[sketch.id].center().Z, expected_new[2])
        self.assertEqual(reloaded.latest_solid_id, seed)
        self.assertEqual(reloaded.body_material(0), self.part.body_material(0))
        self.assertTrue(refreshed.graph.latest_solid.solids()[0].is_same(pinned.latest_solid.solids()[0]))
        self.assertEqual(refreshed.graph.body_names[self.key], pinned.body_names[self.key])
        self.assertAlmostEqual(refreshed.graph.latest_solid.volume, pinned.latest_solid.volume)

    def test_foreign_occurrence_missing_or_changed_anchor_and_stale_review_do_not_write(self):
        session = self.context()
        staged = session.stage(self.witness.id)
        save_reviewed_source(session, staged)
        before = self.path.read_bytes()
        foreign, key = prepare_external_insert(self.root, read_external_revision(self.path), (0, 0, 0), (0, 0, 0))
        with self.assertRaisesRegex(ValueError, 'different assembly occurrence'):
            begin_context(foreign, key, self.path, refresh=True)
        with self.assertRaisesRegex(ValueError, 'already has a context'):
            self.context(staged.graph)
        missing = staged.graph.with_suppression([self.witness.id], True)
        with self.assertRaisesRegex(ValueError, 'original assembly reference'):
            self.context(missing, refresh=True).stage(self.witness.id)
        self.assertEqual(self.path.read_bytes(), before)
        with self.assertRaises(SourceChanged):
            save_reviewed_source(session, staged)
        self.assertEqual(self.path.read_bytes(), before)

    def test_many_points_stage_and_refresh_as_one_source_revision(self):
        second = replace(point((-3., 11., 27.)), name='Other anchor')
        parent = self.parent.inserting(2, [second])
        session = self.context(parent)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'distinct'):
            session.stage_many((self.witness.id, self.witness.id))
        staged = session.stage_many((self.witness.id, second.id))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(set(staged.point_ids)), 2)
        np.testing.assert_allclose(staged.local_points, [
            self.expected_local((31., -11., 25.), parent),
            self.expected_local((-3., 11., 27.), parent),
        ], atol=1e-10)
        save_reviewed_source(session, staged)
        with ZipFile(self.path) as archive:
            manifest = json.loads(archive.read('manifest.json'))
        self.assertEqual(manifest['version'], 184)
        self.assertEqual(manifest['graph_history']['undo'], [self.part.to_data()])
        offline = source_graph(self.path)
        self.assertEqual([offline.feature_step(identity).parameters['anchor'] for identity in staged.point_ids],
                         [self.witness.id, second.id])
        self.assertIsNone(self.context(staged.graph, refresh=True).stage_many((self.witness.id, second.id)))

        next_point = (-9., 7., 43.)
        changed = staged.graph.replacing(replace(second, parameters=point(next_point).parameters))
        ready = self.context(changed, refresh=True)
        with self.assertRaisesRegex(ValueError, 'original assembly reference'):
            ready.stage_many((second.id,))
        refreshed = ready.stage_many((second.id, self.witness.id))
        self.assertEqual(refreshed.point_ids, staged.point_ids)
        np.testing.assert_allclose(refreshed.local_points[0], staged.local_points[0], atol=1e-10)
        np.testing.assert_allclose(refreshed.local_points[1], self.expected_local(next_point, changed), atol=1e-10)
        self.assertTrue(refreshed.graph.latest_solid.solids()[0].is_same(changed.latest_solid.solids()[0]))
        save_reviewed_source(ready, refreshed)
        reloaded = source_graph(self.path)
        for identity, local in zip(refreshed.point_ids, refreshed.local_points, strict=True):
            np.testing.assert_allclose(tuple(reloaded.results[identity]), local, atol=1e-10)
        missing = refreshed.graph.with_suppression([self.witness.id], True)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'original assembly reference'):
            self.context(missing, refresh=True).stage_many((self.witness.id, second.id))
        self.assertEqual(self.path.read_bytes(), before)

    def test_mixed_point_and_plane_reopen_and_refresh_preserves_dependent_sketch(self):
        support = Feature.create('Stock work plane', 'datum_plane',
                                 {'origin': [21., 14., 22.], 'normal': [1., 1., 2.], 'x_dir': [1., -1., 0.]})
        parent = self.parent.inserting(2, [support])
        self.assertIn(support.id, eligible_assembly_planes(parent, self.key))
        original = self.path.read_bytes()
        session = self.context(parent)
        staged = session.stage_many((self.witness.id, support.id))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(staged.kinds, ('datum_point', 'datum_plane'))
        self.assertEqual(staged.point_ids, staged.reference_ids[:1])
        save_reviewed_source(session, staged)
        with ZipFile(self.path) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 206)

        source = source_graph(self.path)
        identity = staged.reference_ids[1]
        stored = source.results[identity]
        expected = parent.results[support.id]
        frame = np.array(external_pose(parent.feature_step(self.key).parameters)).reshape(3, 4)
        np.testing.assert_allclose(tuple(stored.origin), self.expected_local(tuple(expected.origin), parent), atol=1e-8)
        np.testing.assert_allclose(tuple(stored.x_dir), frame[:, :3].T @ np.asarray(tuple(expected.x_dir)), atol=1e-8)
        np.testing.assert_allclose(tuple(stored.z_dir), frame[:, :3].T @ np.asarray(tuple(expected.z_dir)), atol=1e-8)
        sketch = Feature.create('Context sketch', 'rectangle_sketch', {'width': 4., 'height': 3.}, identity)
        modeled = source.inserting(len(source.features), [sketch])
        save(self.path, modeled, {'undo': [source.to_data()], 'redo': []})

        moved = staged.graph.replacing(replace(support, parameters={**support.parameters, 'origin': [30., 5., 27.]}))
        pinned = prepare_external_update(moved, self.key, read_external_revision(self.path))
        refresh = self.context(pinned, refresh=True)
        candidate = refresh.stage_many((support.id, self.witness.id))
        self.assertEqual(candidate.reference_ids, staged.reference_ids)
        save_reviewed_source(refresh, candidate)
        new_source = source_graph(self.path)
        expected_origin = self.expected_local((30., 5., 27.), pinned)
        np.testing.assert_allclose(tuple(new_source.results[sketch.id].center()), expected_origin, atol=1e-8)
        self.assertEqual(new_source.body_material(0), self.part.body_material(0))
        tampered = new_source.feature_step(identity)
        wrong_plane = [[0., 0., 0.], *tampered.parameters['local_plane'][1:]]
        with self.assertRaisesRegex(ValueError, 'occurrence frame'):
            new_source.replacing(replace(tampered, parameters={**tampered.parameters, 'local_plane': wrong_plane}))

    def test_references_from_root_box_face_and_edge_reopen_and_refresh(self):
        stock = self.root.features[0]
        part = self.root.results[stock.id]
        names = self.root.body_names[stock.id]
        face_index = next(i for i, face in enumerate(part.faces()) if face.normal_at().Z > .9)
        edge_index = next(i for i, edge in enumerate(part.edges()) if abs(edge.tangent_at(.5).X) > .9)
        face = make_reference(stock.id, part, 'face', face_index, names, body_frame=True)
        edge = make_reference(stock.id, part, 'edge', edge_index, names, body_frame=True)
        plane = Feature.create('Stock plane', 'datum_plane', {'face': face}, stock.id)
        axis = Feature.create('Stock rail', 'datum_axis', {'method': 'axis_from_geometry',
                              'references': [{'kind': 'edge', 'reference': edge}]})
        parent = self.parent.inserting(2, [plane, axis])
        self.assertIn(plane.id, eligible_assembly_references(parent, self.key))
        self.assertIn(axis.id, eligible_assembly_references(parent, self.key))
        session = self.context(parent)
        staged = session.stage_many((plane.id, axis.id))
        self.assertEqual(staged.kinds, ('datum_plane', 'datum_axis'))
        save_reviewed_source(session, staged)
        with ZipFile(self.path) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 207)
        source = source_graph(self.path)
        identity = staged.reference_ids[1]
        stored = source.results[identity]
        expected = parent.results[axis.id]
        frame = np.array(external_pose(parent.feature_step(self.key).parameters)).reshape(3, 4)
        np.testing.assert_allclose(tuple(stored.position), self.expected_local(tuple(expected.position), parent), atol=1e-8)
        np.testing.assert_allclose(tuple(stored.direction), frame[:, :3].T @ np.asarray(tuple(expected.direction)), atol=1e-8)
        moved = edit_external_position(staged.graph, self.key, (0., 4., 8.), (4., 17., -39.))
        refresh = self.context(moved, refresh=True)
        pending = refresh.stage_many((plane.id, axis.id))
        self.assertEqual(pending.reference_ids, staged.reference_ids)
        save_reviewed_source(refresh, pending)
        updated = source_graph(self.path)
        self.assertGreater((updated.results[identity].direction - stored.direction).length, .01)
        guard = updated.feature_step(identity)
        wrong = [[0., 0., 0.], guard.parameters['local_axis'][1]]
        with self.assertRaisesRegex(ValueError, 'occurrence frame'):
            updated.replacing(replace(guard, parameters={**guard.parameters, 'local_axis': wrong}))

    def test_more_than_eight_context_points_are_rejected_before_staging(self):
        witnesses = [point((float(index), 0., 0.)) for index in range(8)]
        parent = self.parent.inserting(2, witnesses)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'one and eight'):
            self.context(parent).stage_many((self.witness.id, *(witness.id for witness in witnesses)))
        self.assertEqual(self.path.read_bytes(), before)

    def test_native_vertex_point_is_eligible_but_not_transitive_or_post_insertion(self):
        primitive = self.root.features[0]
        shape = self.root.results[primitive.id]
        ref = make_reference(primitive.id, shape, 'vertex', 0, self.root.body_names[primitive.id])
        from_vertex = replace(self.witness, parameters={'method': 'point', 'references': [ref]})
        linked = self.parent.replacing(from_vertex)
        name, position = eligible_assembly_points(linked, self.key)[self.witness.id]
        self.assertEqual(name, self.witness.name)
        self.assertEqual(position, tuple(shape.vertices()[0].center()))
        chained = Feature.create('Second point', 'datum_point', {
            'method': 'point', 'references': [{'kind': 'datum_point', 'feature_id': self.witness.id}],
        })
        graph = linked.inserting(2, [chained]).inserting(len(linked.features) + 1, [point((0, 0, 0))])
        self.assertEqual(set(eligible_assembly_points(graph, self.key)), {self.witness.id})
        with self.assertRaisesRegex(ValueError, 'no later Timeline'):
            self.context(graph)

    def test_schema_v69_is_preserved_in_undo_and_rejects_old_header(self):
        session = self.context()
        staged = session.stage(self.witness.id)
        save_reviewed_source(session, staged)
        live = source_graph(self.path)
        save(self.path, self.part, {'undo': [], 'redo': [live.to_data()]})
        with ZipFile(self.path) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(entries['manifest.json'])
        self.assertEqual(manifest['version'], 69)
        history = load_snapshot(self.path, include_graph_history=True)[-1]
        self.assertEqual(history['redo'], [live.to_data()])
        manifest['version'] = 68
        entries['manifest.json'] = json.dumps(manifest)
        with ZipFile(self.path, 'w') as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        with self.assertRaisesRegex(ValueError, 'assembly context version'):
            source_graph(self.path)

    def test_tampered_local_frame_rejected(self):
        staged = self.context().stage(self.witness.id)
        save_reviewed_source(self.context(), staged)
        graph = source_graph(self.path)
        saved = graph.feature_step(staged.point_id)
        with self.assertRaisesRegex(ValueError, 'occurrence frame'):
            graph.replacing(replace(saved, parameters={**saved.parameters, 'local_point': [0., 0., 0.]}))


class AssemblyContextNativeTest(TestCase):
    setUpClass = classmethod(fixture.NativeExternalEditTest.setUpClass.__func__)
    setUp = fixture.NativeExternalEditTest.setUp
    action_names = fixture.NativeExternalEditTest.action_names

    def test_multi_point_review_is_hosted_and_cancel_clears_all_markers(self):
        fixture.install_viewport_review_host(self.owner)
        self.owner.documents.documents = []
        anchors = [point((70., 1., 3.)), point((71., 2., 4.))]
        revised = self.graph.inserting(1, anchors)
        self.manager.install_parametric_graph(revised, reset_history=True)
        before = self.source.read_bytes()
        seen = []

        def observe():
            dialog = self.owner.panel_inputs.active_dialog
            if not isinstance(dialog, AssemblyPointContextDialog):
                if dialog is not None:
                    dialog.reject()
                return
            try:
                dialog.multi.setChecked(True)
                dialog.point_list.item(1).setCheckState(QtCore.Qt.Checked)
                marker = self.manager.plotter.actors.get(dialog.marker)
                count = marker.GetMapper().GetInput().GetNumberOfPoints() if marker is not None else 0
                seen.append((dialog.parentWidget() is self.owner.operation_content, dialog.isWindow(),
                             count, dialog.save.isEnabled()))
            finally:
                dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(observe)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
                self.assertFalse(self.owner.run_browser_command(f'external_component:create_context:{self.occurrence}'))
        finally:
            timer.stop()
        self.assertEqual(seen, [(True, False, 2, True)])
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertNotIn('assembly-context-reviewed-point', self.manager.plotter.actors)
        self.assertEqual(self.source.read_bytes(), before)

    def test_browser_preview_cancel_and_source_write_then_parent_undo(self):
        self.owner.documents.documents = []
        anchor = point((70., 1., 3.))
        self.graph = self.graph.inserting(1, [anchor])
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.assertIn('Create Assembly Context Point…', self.action_names())
        self.assertIn('Refresh Assembly Context…', self.action_names())
        command = 'create_context'
        scene = self.manager.plotter
        before = self.source.read_bytes()
        seen = []

        def invoke(approve, action=command):
            timer = QtCore.QTimer(singleShot=True)
            def finish():
                dialog = self.app.activeModalWidget()
                if isinstance(dialog, AssemblyPointContextDialog):
                    seen.append((dialog.save.isEnabled(), dialog.pick.currentData(),
                                 dialog.marker in scene.actors, bool(scene.actors['main_part'].GetVisibility())))
                    if approve and dialog.save.isEnabled():
                        dialog.save.click()
                        return
                if dialog is not None:
                    dialog.reject()
            timer.timeout.connect(finish)
            timer.start(0)
            try:
                with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
                    return self.owner.run_browser_command(f'external_component:{action}:{self.occurrence}')
            finally:
                timer.stop()

        self.assertFalse(invoke(False))
        self.assertEqual(self.source.read_bytes(), before)
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertTrue(invoke(True), self.owner.report_status.call_args_list)
        self.assertNotIn('assembly-context-reviewed-point', scene.actors)
        newer = self.source.read_bytes()
        self.assertNotEqual(before, newer)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertEqual(self.source.read_bytes(), newer)
        self.assertTrue(self.manager.redo_solid())
        before_refresh = source_graph(self.source)
        moved = edit_external_position(self.manager.parametric_graph, self.key, (5., 10., 15.), (20., 30., 40.))
        self.manager.install_parametric_graph(moved, preserve_camera=True)
        self.assertTrue(invoke(True, 'refresh_context'), self.owner.report_status.call_args_list)
        self.assertEqual(seen, [(True, anchor.id, True, True)] * 3)
        refreshed = source_graph(self.source)
        identity = before_refresh.features[-1].id
        self.assertEqual(refreshed.features[-1].id, identity)
        self.assertGreater((refreshed.results[identity] - before_refresh.results[identity]).length, 1.)
