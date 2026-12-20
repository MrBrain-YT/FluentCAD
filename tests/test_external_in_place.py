"""Native in-place preview and explicit same-file writeback for an external primitive."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PySide6 import QtCore, QtWidgets

import test_external_component_edit as fixture
from test_external_component_reference import box, save
from UI.main.external_edit_in_place import ExternalInPlaceDialog
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.external_edit_in_place import SourceChanged, begin_external_edit, save_reviewed_source
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class ExternalInPlaceModelTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'Source.fcad'
        self.step = box('Root stock', (3., 5., 7.), (1., 2., 3.))
        self.source = FeatureGraph([self.step]).edit_body_material([0], {'name': 'Steel', 'density_kg_m3': 7850})
        save_snapshot(self.path, self.source.latest_solid, [], [],
                      planes=[{'base': 'XZ', 'offset': 4.}], units='in', feature_graph=self.source,
                      visibility={'hidden_bodies': [], 'visible_planes': [0], 'visible_sketch': None})
        self.original = self.path.read_bytes()
        root = FeatureGraph([box('Unrelated body', (2., 3., 4.), (100, 0, 0))])
        self.parent, self.key = prepare_external_insert(root, read_external_revision(self.path),
                                                         (10., 20., 30.), (20., 30., 60.))

    def test_stage_then_save_updates_only_exact_source_and_keeps_pose(self):
        session = begin_external_edit(self.parent, self.key, self.path)
        self.assertEqual(session.units, 'in')
        self.assertEqual(session.fields, ('Length', 'Width', 'Height'))
        self.assertIsNone(session.stage((3., 5., 7.)))
        candidate = session.stage((9., 5., 7.))
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertAlmostEqual(candidate.graph.latest_solid.solids()[1].volume, 315.)
        original_assembly = self.parent.latest_solid.solids()
        edited = candidate.graph.latest_solid.solids()
        self.assertTrue(original_assembly[0].is_same(edited[0]))
        self.assertLess((edited[1].center() - original_assembly[1].center()).length, 1.e-9)
        self.assertEqual(candidate.graph.body_names[self.key], self.parent.body_names[self.key])
        save_reviewed_source(session, candidate)
        reloaded, _, _, planes, graph, history, visibility, units = load_snapshot(
            self.path, include_planes=True, include_feature_graph=True, include_graph_history=True,
            include_visibility=True, include_units=True)
        self.assertAlmostEqual(reloaded.volume, 315.)
        self.assertEqual(graph.body_names[self.step.id], self.source.body_names[self.step.id])
        self.assertEqual(graph.body_material(0), self.source.body_material(0))
        self.assertEqual(history['undo'], [self.source.to_data()])
        self.assertEqual(planes, [{'base': 'XZ', 'offset': 4.}])
        self.assertEqual(visibility['visible_planes'], [0])
        self.assertEqual(units, 'in')
        self.assertEqual(read_external_revision(self.path).revision, candidate.revision.revision)
        self.assertAlmostEqual(self.parent.latest_solid.solids()[1].volume, 105.)

    def test_rejects_stale_bytes_write_failure_and_invalid_dimensions(self):
        session = begin_external_edit(self.parent, self.key, self.path)
        with self.assertRaisesRegex(ValueError, 'finite'):
            session.stage((1., float('nan'), 4.))
        candidate = session.stage((9., 5., 7.))
        with patch('UI.model.external_edit_in_place.os.replace', side_effect=PermissionError('not writable')):
            with self.assertRaises(PermissionError):
                save_reviewed_source(session, candidate)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertEqual(list(self.path.parent.glob('*.tmp')), [])
        other = self.source.replacing(replace(self.step, parameters={**self.step.parameters,
                                                                    'dimensions': [8., 5., 7.]}))
        save(self.path, other)
        newest = self.path.read_bytes()
        with self.assertRaises(SourceChanged):
            save_reviewed_source(session, candidate)
        self.assertEqual(self.path.read_bytes(), newest)
        with self.assertRaisesRegex(SourceChanged, 'exact pinned'):
            begin_external_edit(self.parent, self.key, self.path)

    def test_other_supported_primitives_keep_local_origin_and_volume(self):
        for primitive, old, new, expected in (
            ('cylinder', [2., 4.], [3., 4.], 36. * 3.141592653589793),
            ('sphere', [2.], [3.], 36. * 3.141592653589793),
        ):
            with self.subTest(primitive=primitive):
                step = Feature.create(primitive, 'primitive', {
                    'type': primitive, 'dimensions': old, 'position': [0., 0., 4.], 'operation': 'new_body',
                })
                save(self.path, FeatureGraph([step]))
                parent, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path),
                                                       (1., 0., 0.), (90., 0., 0.))
                session = begin_external_edit(parent, key, self.path)
                result = session.stage(new)
                self.assertAlmostEqual(result.revision.volume, expected)
                self.assertLess((result.graph.latest_solid.center() - parent.latest_solid.center()).length, 1.e-8)

    def test_mismatched_saved_geometry_and_expression_workflow_fail_closed(self):
        alternate = FeatureGraph([box('Wrong placement', (3., 5., 7.), (20., 0., 0.))])
        save_snapshot(self.path, alternate.latest_solid, [], [], feature_graph=self.source)
        parent, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path),
                                               (0., 0., 0.), (0., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'does not agree'):
            begin_external_edit(parent, key, self.path)
        expressed = self.source.replacing(replace(self.step, parameters={**self.step.parameters,
                                                                        'dimensions': ['3 mm', 5., 7.]}))
        save(self.path, expressed)
        parent, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path),
                                               (0., 0., 0.), (0., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'literal dimensions'):
            begin_external_edit(parent, key, self.path)

    def test_unsupported_attachment_and_later_assembly_step_fail_closed(self):
        tail = Feature.create('Later marker', 'datum_plane', {})
        parent = self.parent.inserting(len(self.parent.features), [tail])
        with self.assertRaisesRegex(ValueError, 'no later Timeline'):
            begin_external_edit(parent, self.key, self.path)
        with ZipFile(self.path, 'a') as archive:
            archive.writestr('unknown.bin', b'preserve me')
        revised, key = prepare_external_insert(FeatureGraph(), read_external_revision(self.path), (0, 0, 0), (0, 0, 0))
        with self.assertRaisesRegex(ValueError, 'unsupported snapshot attachments'):
            begin_external_edit(revised, key, self.path)


class NativeExternalInPlaceTest(TestCase):
    setUpClass = classmethod(fixture.NativeExternalEditTest.setUpClass.__func__)
    def setUp(self):
        fixture.NativeExternalEditTest.setUp(self)
        fixture.install_viewport_review_host(self.owner)
    action_names = fixture.NativeExternalEditTest.action_names

    def run_dialog(self, *, accept, replace_before_apply=False):
        self.owner.documents.documents = []
        command = f'external_component:edit_in_place:{self.occurrence}'
        scene = self.manager.plotter
        seen = []

        def finish():
            dialog = self.owner.panel_inputs.active_dialog
            if not isinstance(dialog, ExternalInPlaceDialog):
                seen.append(('missing', type(dialog)))
                if dialog is not None:
                    dialog.reject()
                return
            dialog.inputs[0].setValue(9.)
            dialog._preview()
            seen.append((dialog.save.isEnabled(), 'external-in-place-preview' in scene.actors,
                         'external-in-place-context' in scene.actors, scene.actors['main_part'].GetVisibility()))
            ghost = scene.actors['external-in-place-context']
            dialog.show_context.setChecked(False)
            seen.append((dialog.isWindow(), bool(ghost.GetVisibility()), self.manager.parametric_graph is self.graph))
            dialog.show_context.setChecked(True)
            if replace_before_apply:
                self.source.write_bytes(self.version.read_bytes())
            if accept and dialog.save.isEnabled():
                dialog.save.click()
            else:
                dialog.reject()

        # If preflight fails before the nested event loop, no timer remains
        # queued for another test's unrelated modal dialog.
        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(finish)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
                result = self.owner.run_browser_command(command)
        finally:
            timer.stop()
        self.assertEqual(seen, [(True, True, True, 0), (False, False, True)], self.owner.report_status.call_args_list)
        self.assertNotIn('external-in-place-preview', scene.actors)
        self.assertNotIn('external-in-place-context', scene.actors)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        return result

    def test_preview_cancel_then_accept_and_undo_only_parent(self):
        self.assertIn('Edit in Place…', self.action_names())
        original = self.source.read_bytes()
        part = self.manager.current_part
        self.assertFalse(self.run_dialog(accept=False))
        self.assertEqual(self.source.read_bytes(), original)
        self.assertIs(self.manager.current_part, part)
        self.assertEqual(len(self.manager.graph_undo), 0)
        self.assertTrue(self.run_dialog(accept=True))
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 216.)
        self.assertAlmostEqual(read_external_revision(self.source).volume, 216.)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 48.)
        self.assertAlmostEqual(read_external_revision(self.source).volume, 216.)

    def test_protects_source_changed_during_preview(self):
        self.assertFalse(self.run_dialog(accept=True, replace_before_apply=True))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertEqual(self.source.read_bytes(), self.version.read_bytes())
        self.assertIn('source changed', self.owner.report_status.call_args.args[0].lower())

    def test_nonfinal_install_after_a_good_source_write_is_reported(self):
        with patch.object(self.manager, 'install_parametric_graph', side_effect=RuntimeError('scene unavailable')):
            self.assertFalse(self.run_dialog(accept=True))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 48.)
        self.assertAlmostEqual(read_external_revision(self.source).volume, 216.)
        self.assertIn('source was saved', self.owner.report_status.call_args.args[0])

    def test_rejects_already_open_source_tab(self):
        self.owner.documents.documents = [Mock(path=str(self.source))]
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
            self.assertFalse(self.owner.run_browser_command(f'external_component:edit_in_place:{self.occurrence}'))
        self.assertIn('Close the source document tab', self.owner.report_status.call_args.args[0])
