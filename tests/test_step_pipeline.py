"""Parallel local STEP startup and exact transfer of changed assembly bodies."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
from OCP.BRep import BRep_Tool

from UI.main import geometry_jobs
from UI.model.assembly_transfer import restore_edit, split_edit
from UI.model.body_visibility import BodyDescriptions, describe_body
from UI.model.display_topology import index_topology
from UI.model.geometry_exchange import assembly_labels, read_part, receive, receive_part, write_part
from UI.model.geometry_worker import Session
from UI.model.step_source import read_source


class StepPipelineTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.root = Path(folder)

    def test_native_source_matches_default_assembly_colors_names_and_transforms(self):
        bracket = cad.Box(1, 2, 3)
        bracket.label = 'Mounting plate'
        bracket.color = cad.Color(.19, .62, .31, .75)
        collar = cad.Pos(20, 1, 7) * cad.Cylinder(2, 6)
        collar.label = 'Collar'
        sub = cad.Compound(children=[bracket, collar], label='Group A')
        sub.move(cad.Location((5, 6, 8), (0, 0, 45)))
        model = cad.Compound(children=[sub, cad.Pos(-8, -9, 0) * cad.Sphere(1)], label='Example')
        path = self.root / 'assembly.step'
        cad.export_step(model, path)
        expected = cad.import_step(path)
        raw, labels = read_source(path)
        self.assertEqual(labels, json.loads(json.dumps(assembly_labels(expected))))
        self.assertEqual(len(expected.children), 2)
        write_part(self.root / 'default.bin', expected)
        write_part(self.root / 'native.bin', cad.Compound.cast(raw))
        self.assertEqual((self.root / 'default.bin').read_bytes(), (self.root / 'native.bin').read_bytes())

    def test_parallel_source_is_validated_and_not_reread(self):
        path = self.root / 'кронштейн.step'
        cad.export_step(cad.Box(3, 4, 5), path)
        worker = geometry_jobs.GeometryProcess()
        worker.process = Mock()
        worker.process.poll.return_value = None
        self.assertTrue(worker._stage_source(self.root, path, None))
        session = Session()
        task = dict(kind='step', path=str(path), title='Import', has_part=False, mesh=False, staged_source=True)
        with patch('UI.model.geometry_worker.import_step_body', side_effect=AssertionError('read twice')):
            result = receive(self.root, session.run(self.root, task), None)
        self.assertAlmostEqual(result.part.volume, 60.)
        write_part(self.root / 'result.bin', cad.Rectangle(1, 2))
        with self.assertRaisesRegex(ValueError, 'valid solid geometry'):
            session.run(self.root, task)

    def test_stream_cannot_enable_local_xcaf_source(self):
        task = dict(kind='stream', path=str(self.root / 'model.step'), has_part=False, mesh=False, staged_source=True)
        with patch('UI.model.fusion_geometry._solid', side_effect=ValueError('isolated reader')):
            with self.assertRaisesRegex(ValueError, 'isolated reader'):
                Session().run(self.root, task)

    def test_isolated_stream_preserves_frozen_feature_and_rechecks_source(self):
        from io import BytesIO
        from OCP.STEPControl import STEPControl_Reader
        from UI.model.fusion_geometry import _solid
        from UI.model.legacy_conversion import encode_body
        from UI.model.shared_step_import import confirm_step
        source = self.root / 'review.step'
        model = cad.Compound([cad.Box(2, 3, 5), cad.Pos(12, 0, 0) * cad.Rot(20, 45, 70) * cad.Cylinder(2, 4)])
        cad.export_step(model, source)
        expected = _solid(source)
        worker = geometry_jobs.GeometryProcess()
        worker.process = Mock()
        worker.process.poll.return_value = None
        folder = self.root / 'job'
        folder.mkdir()
        with patch.object(worker, '_spawn', wraps=worker._spawn) as spawn:
            revision = worker._stage_stream(folder, source, None)
            self.assertIsNotNone(revision)
            self.assertEqual(spawn.call_args.args[0], '--step-stream')
        task = dict(kind='stream', path=str(source), has_part=False, mesh=False, staged_stream=True)
        with patch('UI.model.fusion_geometry._solid', side_effect=AssertionError('read twice')):
            result = receive(folder, Session().run(folder, task), None)
        confirm_step(revision)
        self.assertEqual(result.graph.features[0].parameters, expected.features[0].parameters)
        reader = STEPControl_Reader()
        reader.ReadStream('reviewed.step', BytesIO(source.read_bytes()))
        reader.TransferRoots()
        self.assertEqual(result.graph.features[0].parameters['brep'],
                         encode_body(cad.Compound.cast(reader.OneShape())))
        self.assertEqual(len(result.part.solids()), 2)
        source.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            confirm_step(revision)
        (folder / 'stream.bin').write_bytes(b'\x00')
        with self.assertRaisesRegex(ValueError, 'valid solid bodies'):
            Session().run(folder, task)

    def test_cancel_during_staging_stops_reader_and_never_uses_partial_result(self):
        worker = geometry_jobs.GeometryProcess()
        worker.process = Mock()
        worker.process.poll.return_value = None
        cancel = Event()
        helper = Mock()
        helper.poll.return_value = None
        helper.stdin.write.side_effect = lambda _: cancel.set()
        path = self.root / 'file.step'
        path.write_bytes(b'ISO-10303-21;')
        with patch.object(geometry_jobs, 'LARGE_STEP', 1), patch.object(worker, '_spawn', return_value=helper):
            self.assertIsNone(worker.evaluate(dict(kind='step', path=path), cancel=cancel))
        helper.kill.assert_called_once()
        helper.wait.assert_called_once()
        worker.process.stdin.write.assert_not_called()

    def test_dense_draws_are_coalesced_and_outer_suppression_is_preserved(self):
        plot = SimpleNamespace(suppress_rendering=False, render=Mock())
        display = SimpleNamespace(topology=())
        with self.assertRaises(RuntimeError):
            with geometry_jobs.install_display(plot, display):
                with geometry_jobs.install_display(plot, display):
                    self.assertTrue(plot.suppress_rendering)
                plot.render.assert_not_called()
                raise RuntimeError('interrupted')
        plot.render.assert_called_once()
        self.assertFalse(plot.suppress_rendering)
        plot.suppress_rendering = True
        with geometry_jobs.install_display(plot, display):
            self.assertTrue(plot.suppress_rendering)
        plot.render.assert_called_once()
        self.assertTrue(plot.suppress_rendering)

    def test_lazy_topology_matches_build123d_for_placed_shapes_and_surface_poles(self):
        part = cad.Compound([cad.Sphere(3), cad.Pos(10, 5, 2) * cad.Cylinder(1, 3)])
        faces, edges, ids = index_topology(part)
        self.assertEqual(len(faces.items), 0)
        self.assertEqual(len(edges.items), 0)
        self.assertEqual(faces[-1], part.faces()[-1])
        self.assertIs(faces[-1], faces[len(faces)-1])
        self.assertIs(faces[-1].topo_parent, part)
        self.assertEqual(list(faces), list(part.faces()))
        self.assertEqual(list(edges), list(part.edges()))
        for i, edge in enumerate(part.edges()):
            self.assertEqual(ids[edge], i)
            self.assertFalse(BRep_Tool.Degenerated_s(edge.wrapped))
        self.assertEqual(edges[::-2], list(part.edges())[::-2])
        self.assertIsNone(ids.get(cad.Edge.make_line((0, 0, 0), (1, 0, 0))))

    def test_transfer_keeps_order_and_shares_unmodified_solids(self):
        solids = [cad.Pos(5*i, 0, 0) * cad.Box(1, 2, 3).solids()[0] for i in range(10)]
        part = cad.Compound(solids)
        new = cad.Compound([solids[8], cad.Sphere(1).solids()[0], *solids[1:8]])
        changed, layout = split_edit(part, new)
        self.assertEqual(len(changed.solids()), 1)
        write_part(self.root / 'delta.bin', changed)
        actual = restore_edit(part, read_part(self.root / 'delta.bin'), layout)
        self.assertTrue(actual.solids()[0].wrapped.IsEqual(solids[8].wrapped))
        self.assertAlmostEqual(actual.volume, new.volume)
        self.assertEqual([tuple(f.center()) for f in actual.faces()], [tuple(f.center()) for f in new.faces()])
        self.assertIsNone(split_edit(part, cad.Compound([part, cad.Sphere(1)])))
        self.assertIsNone(split_edit(part, cad.Compound([solids[2], solids[2], cad.Sphere(1)])))
        with self.assertRaises(ValueError):
            restore_edit(new, changed, layout)

    def test_edit_reuses_visibility_descriptions_only_for_unchanged_placements(self):
        box = cad.Box(1, 2, 3).solids()[0]
        second = box.moved(cad.Pos(4, 0, 0))
        shapes = [box, second]
        measured = Mock(wraps=describe_body)
        source = BodyDescriptions(shapes, measured)
        self.assertNotEqual(source[0], source[1])
        measured.reset_mock()
        updated = source.for_edit(cad.Compound([second, box.moved(cad.Pos(8, 0, 0))]))
        self.assertIs(updated[0], source[1])
        measured.assert_not_called()
        self.assertNotEqual(updated[1], source[0])
        measured.assert_called_once()

    def test_graph_restore_keeps_full_validation_for_dense_stock(self):
        from UI.model import snapshot, solid_topology
        group = cad.Compound([cad.Pos(5*i, 0, 0) * cad.Box(1, 2, 3) for i in range(10)])
        packet = snapshot._write_shape(group)
        with patch.object(solid_topology, 'valid_assembly', wraps=solid_topology.valid_assembly) as check:
            restored = snapshot._read_shape(packet)
            check.assert_called_once_with(restored, 10)
        self.assertAlmostEqual(restored.volume, group.volume)
        with patch.object(solid_topology, 'valid_assembly', return_value=False):
            with self.assertRaisesRegex(ValueError, 'invalid or empty'):
                snapshot._read_shape(packet)

    def test_native_and_display_deltas_both_follow_the_exact_extrusion(self):
        path = self.root / 'parts.step'
        group = cad.Compound([cad.Pos(5*i, 0, 0) * cad.Box(1, 2, 3).solids()[0] for i in range(10)])
        cad.export_step(group, path)
        session = Session()
        load = dict(kind='step', path=str(path), title='STEP', has_part=False, mesh=False)
        previous = receive(self.root, session.run(self.root, load), None)
        top = next(i for i, face in enumerate(previous.part.faces()) if face.normal_at().Z > .999)
        # A new body leaves the native stock solids intact. A fuse may
        # re-wrap all the solids even when the faces are unchanged.
        task = dict(kind='extrude', args=[1., 'new_body', 0., 0., False, None, 'distance', None, False],
                    picks=[[top, None]], options={}, reuse='candidate', patch=True, part_delta=True)
        display = previous.display.mesh
        from UI.model.display_patch import patch_source
        info = session.run(self.root, task)
        self.assertIn('patch', info)
        self.assertTrue((self.root / 'assembly.json').exists())
        with self.assertRaisesRegex(ValueError, 'Missing source assembly'):
            receive_part(self.root)
        staged = receive_part(self.root, previous.part)
        source = patch_source(previous.part, display)
        cancel = Event()
        with patch('UI.model.display_patch.attach_patch', side_effect=AssertionError('stale preview')):
            self.assertIsNone(receive(self.root, info, None, staged, source,
                                      preview=lambda _: cancel.set(), cancel=cancel))
        preview = receive(self.root, info, None, staged, source)
        self.assertEqual(len(preview.part.solids()), 11)
        self.assertAlmostEqual(preview.part.volume, previous.part.volume + 2.)
        self.assertEqual(list(preview.display.mesh.cell_data['face_id']), sorted(preview.display.mesh.cell_data['face_id']))
        self.assertTrue(preview.display.matches(preview.part, .05))
