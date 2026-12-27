"""Offline keeps cached linked geometry usable without touching provider files."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from UI.main import external_component_commands as commands
from UI.main.assembly_context import review_assembly_context
from UI.main.derive_commands import derive_to_new_design, insert_derive
from UI.main.derive_parameter_pin_commands import insert_parameter_pin
from UI.main.derive_sketch_commands import insert_derived_sketch
from UI.main.drawing_flat_pattern import new_flat_pattern_drawing
from UI.main.drawing_from_design import drawing_from_design
from UI.main.external_edit_in_place import edit_in_place
from UI.main.shell_language import ShellLanguage
from UI.model.external_component import prepare_external_insert, read_external_revision
from UI.model.feature_graph import FeatureGraph
from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin
from UI.model.snapshot import load_snapshot, save_snapshot
from test_portable_project import save_box
import test_external_component_edit as native_fixture
import test_project_offline_mode as project_fixture


class OfflineLinkedProjectRoutesTest(TestCase):
    def setUp(self):
        fixture = project_fixture.ExplicitProjectOfflineTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.owner, self.panel = fixture.owner, fixture.panel
        self.owner._direct_model_allowed = lambda: True
        save_box(fixture.remote)
        revision = read_external_revision(fixture.remote)
        graph, key = prepare_external_insert(FeatureGraph(), revision, (1., 2., 3.), (0., 0., 0.))
        assembly = fixture.root / 'Linked assembly.fcad'
        save_snapshot(assembly, graph.latest_solid, [], [], feature_graph=graph)
        archive = fixture.offline / 'Linked assembly.fcadpack'
        review = review_export(assembly)
        pin, = review.pins
        export_package(review, {pin: (fixture.remote, validate_pin(fixture.remote, pin))}, archive)
        self.bundle = unpack_package(review_import(archive), fixture.offline)
        self.pin = self.bundle.parent / 'Sources' / pin.digest / pin.name
        self.graph, self.step = graph, graph.feature_step(key)
        self.occurrence = self.step.parameters['occurrence']
        self.manager = self.owner.action_manager
        self.manager.parametric_graph = graph
        self.manager.current_part = graph.latest_solid

    def turn_offline(self):
        self.fixture.fixture.wait_for_thumbnails(self.panel.projects.thumbnails)
        self.assertTrue(self.panel.set_project_offline(True))
        self.assertTrue(self.panel.project_offline)

    def test_existing_offline_pinned_assembly_blocks_file_pulls_before_any_external_path_access(self):
        source_before, pin_before = self.fixture.remote.read_bytes(), self.pin.read_bytes()
        self.turn_offline()
        self.assertTrue(self.owner.documents.open_file(path=self.bundle))
        self.manager.parametric_graph = self.graph  # The lightweight project-panel fixture restores shapes only.
        self.assertAlmostEqual(self.manager.current_part.volume, 720.)
        exact = self.manager.parametric_graph.to_data()
        commands_to_check = ('update', 'replace', 'get_latest', 'remember_source', 'choose_revision',
                             'named_revision', 'edit_in_place', 'create_context', 'refresh_context')
        with (project_fixture.no_foreign_access(self.fixture.shared),
              patch.object(QtWidgets.QFileDialog, 'getOpenFileName', side_effect=AssertionError('unexpected pick')),
              patch.object(QtWidgets.QFileDialog, 'getOpenFileNames', side_effect=AssertionError('unexpected pick')),
              patch.object(commands, 'review_remembered_source', side_effect=AssertionError('remembered source touched')),
              patch.object(commands, 'read_external_revision', side_effect=AssertionError('external file read'))):
            for command in commands_to_check:
                with self.subTest(command=command):
                    self.assertFalse(commands.external_command(self.owner, self.occurrence, command))
            self.assertFalse(commands.insert_external_component(self.owner))
            context = commands._source_review(self.owner)
            self.assertFalse(edit_in_place(self.owner, self.step, context, exact))
            self.assertFalse(review_assembly_context(self.owner, self.step, context, exact, refresh=True))
            self.assertFalse(review_assembly_context(self.owner, self.step, context, exact, refresh=False))
            self.assertIn('офлайн-режиме', self.owner.report_status.call_args.args[0])
        self.assertEqual(self.manager.parametric_graph.to_data(), exact)
        self.assertEqual(self.fixture.remote.read_bytes(), source_before)
        self.assertEqual(self.pin.read_bytes(), pin_before)

    def test_source_links_cannot_be_authored_from_an_existing_outside_design_in_offline_mode(self):
        outside = self.fixture.root / 'Saved design outside the offline folder.fcad'
        save_box(outside)
        self.assertTrue(self.owner.documents.open_file(path=outside))
        self.manager.parametric_graph = load_snapshot(outside, include_feature_graph=True)[-1]
        self.turn_offline()
        with (project_fixture.no_foreign_access(self.fixture.shared, outside),
              patch.object(QtWidgets.QFileDialog, 'getOpenFileName', side_effect=AssertionError('source picker opened'))):
            for command in (insert_derive, insert_derived_sketch, insert_parameter_pin, derive_to_new_design,
                            drawing_from_design, new_flat_pattern_drawing):
                with self.subTest(command=command.__name__):
                    self.assertFalse(command(self.owner))
                    self.assertIn('офлайн-режиме', self.owner.report_status.call_args.args[0])
        self.assertEqual(Path(self.owner.documents.current.path), outside)

    def test_online_multi_revision_picker_is_invalid_after_an_offline_round_trip(self):
        before = self.graph.to_data()

        def choose(*_, **__):
            self.turn_offline()
            self.assertTrue(self.panel.set_project_offline(False))
            return [str(self.fixture.remote)], ''

        with (patch.object(QtWidgets.QFileDialog, 'getOpenFileNames', side_effect=choose) as picker,
              patch.object(commands, 'read_external_revision') as read):
            self.assertFalse(commands.external_command(self.owner, self.occurrence, 'choose_revision'))
            picker.assert_called_once()
            read.assert_not_called()
        self.assertFalse(self.panel.project_offline)
        self.assertEqual(self.manager.parametric_graph.to_data(), before)

    def test_stale_get_latest_cannot_resolve_remembered_source_again_after_review(self):
        source = self.fixture.remote
        baseline = read_external_revision(source)
        graph = load_snapshot(source, include_feature_graph=True)[-1]
        first, = graph.features
        changed = graph.replacing(replace(first, parameters={**first.parameters, 'dimensions': [9., 10., 12.]}))
        save_snapshot(source, changed.latest_solid, [], [], feature_graph=changed)
        other = read_external_revision(source)
        self.assertEqual(other.source, baseline.source)
        self.assertNotEqual(other.revision, baseline.revision)

        def review(*args, **kwargs):
            proposal = args[-1]()
            self.assertAlmostEqual(proposal.latest_solid.volume, 1080.)
            self.turn_offline()
            self.assertTrue(self.panel.set_project_offline(False))
            return proposal

        with (patch.object(commands, 'review_remembered_source', return_value=source) as lookup,
              patch.object(commands, '_review_external_revision', side_effect=review) as review_dialog):
            self.assertFalse(commands.external_command(self.owner, self.occurrence, 'get_latest'))
            lookup.assert_called_once()
            review_dialog.assert_called_once()
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertFalse(self.panel.project_offline)



class OfflineCachedExternalPlacementTest(TestCase):
    def test_native_preview_and_undo_still_move_cached_component_in_offline_mode(self):
        fixture = native_fixture.NativeExternalEditTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUpClass()
        fixture.setUp()
        owner, manager = fixture.owner, fixture.manager
        native_fixture.install_viewport_review_host(owner)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.data_panel = SimpleNamespace(project_offline=True, workspace_epoch=4, offline_context=lambda: (4, '', ''))
        before = fixture.source.read_bytes()
        original = fixture.graph
        errors = []

        def drive():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, commands.ExternalPositionDialog)
                dialog.offset_fields[0].setValue(12.5)
                dialog.preview_button.click()
                self.assertIn('external-component-position-preview', manager.plotter.actors)
                self.assertIs(manager.parametric_graph, original)
                owner.operation_panel.hosted_buttons[2].button(QtWidgets.QDialogButtonBox.Ok).click()
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        with (patch.object(commands, '_pick_source', side_effect=AssertionError('cached move read a source')),
              patch.object(commands, 'read_external_revision', side_effect=AssertionError('cached move read a source'))):
            QtCore.QTimer.singleShot(0, drive)
            self.assertTrue(commands.external_command(owner, fixture.occurrence, 'position'))
        if errors:
            raise errors[0]
        self.assertNotIn('external-component-position-preview', manager.plotter.actors)
        self.assertAlmostEqual(manager.current_part.solids()[-1].center().X, 12.5)
        self.assertAlmostEqual(manager.current_part.solids()[-1].center().Y, 30.)
        self.assertEqual(manager.parametric_graph.feature_step(fixture.key).parameters['revision'],
                         original.feature_step(fixture.key).parameters['revision'])
        self.assertEqual(fixture.source.read_bytes(), before)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
