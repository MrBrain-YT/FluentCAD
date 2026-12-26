"""Reviewed saved versions, terminal replacement and a real local Break Link."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.external_component_commands import ExternalRevisionDialog, SavedExternalRevisionsDialog
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.external_source_location import (external_source_location_key, remembered_external_source,
                                               review_remembered_source)
from UI.model.component_graph import (
    DETACHED_KIND, EXTERNAL_KIND, active_component_creation, component_occurrence_projection,
    edit_component_properties,
)
from UI.model.external_component import (
    prepare_chosen_external_revision, prepare_external_break_link, prepare_external_insert,
    prepare_external_replacement, prepare_external_update, read_external_revision,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parts_list import assembly_parts_list
from UI.model.snapshot import load_snapshot, save_snapshot
from test_external_component_reference import box, save


class ExternalEditModelTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.source = self.directory / 'Part.fcad'
        self.new = self.directory / 'Version from last week.fcad'
        self.replacement = self.directory / 'Independent design.fcad'
        self.step = box('Source box', (2, 4, 6))
        self.source_graph = FeatureGraph([self.step]).edit_body_material(
            [0], {'name': 'Aluminum', 'density_kg_m3': 2700})
        alternate = self.source_graph.replacing(replace(self.step, parameters={**self.step.parameters,
                                                                                'dimensions': [7, 4, 6]}))
        save(self.source, self.source_graph)
        save(self.new, alternate)
        save(self.replacement, FeatureGraph([box('Replacement', (5, 4, 2))]))
        self.parent = FeatureGraph([box('Parent neighbor', (3, 4, 5), (70, 0, 0))])
        self.linked, self.key = prepare_external_insert(self.parent, read_external_revision(self.source),
                                                        (0., 30., 0.), (0., 0., 90.))
        self.saved = self.linked.feature_step(self.key)
        self.occurrence = self.saved.parameters['occurrence']

    def test_choose_explicit_saved_copy_keeps_association_and_source_body_ids(self):
        chosen = prepare_chosen_external_revision(self.linked, self.key, read_external_revision(self.new))
        self.assertEqual(chosen.feature_step(self.key).parameters['basename'], self.source.name)
        self.assertEqual(chosen.feature_step(self.key).parameters['revision'], read_external_revision(self.new).revision)
        self.assertEqual(chosen.body_names[self.key], self.linked.body_names[self.key])
        self.assertAlmostEqual(chosen.latest_solid.solids()[1].volume, 168.)
        self.assertAlmostEqual(chosen.latest_solid.solids()[1].center().Y, 30.)
        self.assertTrue(chosen.latest_solid.solids()[0].is_same(self.parent.latest_solid.solids()[0]))
        with self.assertRaisesRegex(ValueError, 'does not match'):
            prepare_chosen_external_revision(self.linked, self.key, read_external_revision(self.replacement))
        original = prepare_external_update(chosen, self.key, read_external_revision(self.source))
        self.assertAlmostEqual(original.latest_solid.solids()[1].volume, 48.)

    def test_terminal_replace_preserves_pose_occurrence_exact_upstream_but_drops_old_slots(self):
        chosen = prepare_external_replacement(self.linked, self.key, read_external_revision(self.replacement))
        new = chosen.feature_step(self.key)
        self.assertEqual(new.id, self.key)
        for field in ('definition', 'occurrence', 'offset', 'angles'):
            self.assertEqual(new.parameters[field], self.saved.parameters[field])
        self.assertEqual(new.parameters['basename'], self.replacement.name)
        self.assertNotEqual(chosen.body_names[self.key][1], self.linked.body_names[self.key][1])
        self.assertEqual(chosen.body_names[self.key][0], self.linked.body_names[self.key][0])
        self.assertTrue(chosen.latest_solid.solids()[0].is_same(self.parent.latest_solid.solids()[0]))
        self.assertAlmostEqual(chosen.latest_solid.solids()[1].center().Y, 30.)
        self.assertAlmostEqual(chosen.latest_solid.solids()[1].volume, 40.)
        with self.assertRaisesRegex(ValueError, 'same source'):
            prepare_external_replacement(self.linked, self.key, read_external_revision(self.new))
        unrelated = Feature.create('Existing later feature', 'datum_plane', {})
        next_graph = self.linked.inserting(len(self.linked.features), [unrelated])
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(next_graph.with_suppression([unrelated.id], True),
                                         self.key, read_external_revision(self.replacement))

    def test_break_preserves_native_geometry_material_ids_and_unlocks_local_edit(self):
        step = Feature.create('Preserved downstream neighbor edit', 'move',
                              {'body_targets': [self.linked.body_names[self.key][0]], 'translation': [2, 0, 0]}, self.key)
        graph = self.linked.inserting(len(self.linked.features), [step])
        with patch('UI.model.external_component.read_external_revision', side_effect=AssertionError('unexpected source I/O')):
            broken = prepare_external_break_link(graph, self.key)
        local = broken.feature_step(self.key)
        self.assertEqual(local.kind, DETACHED_KIND)
        self.assertNotIn('basename', local.parameters)
        self.assertNotIn('source', local.parameters)
        self.assertNotIn('revision', local.parameters)
        self.assertEqual(local.parameters['occurrence'], self.occurrence)
        self.assertIs(broken.latest_solid, graph.latest_solid)
        self.assertIs(broken.results[self.key], graph.results[self.key])
        self.assertEqual(broken.body_names[self.key], graph.body_names[self.key])
        self.assertEqual(broken.body_material(1), self.source_graph.body_material(0))
        self.assertEqual(assembly_parts_list(broken), assembly_parts_list(graph))
        self.assertIsNotNone(active_component_creation(broken, self.occurrence))
        new = edit_component_properties(broken, self.occurrence, 'L-02', 'Locally edited')
        self.assertEqual(assembly_parts_list(new).rows[0].part_number, 'L-02')
        self.assertIs(new.latest_solid, broken.latest_solid)
        moved = Feature.create('Independent edit', 'move',
                               {'body_targets': [broken.body_names[self.key][1]], 'translation': [0, 5, 0]},
                               broken.latest_solid_id)
        with self.assertRaisesRegex(ValueError, 'external source design'):
            graph.inserting(len(graph.features), [moved])
        local_edit = new.inserting(len(new.features), [moved])
        self.assertAlmostEqual(local_edit.latest_solid.solids()[1].center().Y, 35.)
        self.assertTrue(local_edit.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        with self.assertRaisesRegex(ValueError, 'active external'):
            prepare_external_update(local_edit, self.key, read_external_revision(self.source))
        assignment = Feature.create('Set local ownership', 'component_assign',
                                    {'body_ids': [broken.body_names[self.key][0]], 'destination': self.key},
                                    local_edit.latest_solid_id)
        populated = local_edit.inserting(len(local_edit.features), [assignment])
        self.assertEqual(assembly_parts_list(populated).rows[0].solid_bodies, 2)
        self.assertEqual(component_occurrence_projection(populated)[2][broken.body_names[self.key][0]], self.occurrence)

    def test_detached_snapshot_v66_and_undo_retains_external_revision(self):
        detached = prepare_external_break_link(self.linked, self.key)
        saved = self.directory / 'Parent.fcad'
        save_snapshot(saved, detached.latest_solid, [], [], feature_graph=detached,
                      graph_history={'undo': [self.linked.to_data()], 'redo': []})
        with ZipFile(saved) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(entries['manifest.json'])
        self.assertEqual(manifest['version'], 66)
        self.assertEqual(manifest['feature_graph']['features'][-1]['kind'], DETACHED_KIND)
        self.assertEqual(manifest['graph_history']['undo'][0]['features'][-1]['kind'], EXTERNAL_KIND)
        self.source.unlink()
        restored, history = load_snapshot(saved, include_feature_graph=True, include_graph_history=True)[-2:]
        self.assertEqual(restored.to_data(), detached.to_data())
        self.assertEqual(history['undo'], [self.linked.to_data()])
        self.assertAlmostEqual(restored.latest_solid.solids()[1].volume, 48.)
        self.assertEqual(restored.body_material(1), self.source_graph.body_material(0))
        manifest['version'] = 65
        entries['manifest.json'] = json.dumps(manifest)
        with ZipFile(saved, 'w') as archive:
            for name, value in entries.items():
                archive.writestr(name, value)
        with self.assertRaisesRegex(ValueError, 'detached local component version'):
            load_snapshot(saved, include_feature_graph=True)


def install_viewport_review_host(owner):
    """Use the production hosted-dialog bridge with the lightweight Browser fixture."""
    from UI.main.operation_panel import OperationPanel
    from UI.main.panel_inputs import PanelInputs

    owner.window.resize(900, 600)
    owner.sync_cube_navigation = Mock()
    owner.panel_inputs = PanelInputs(owner)
    panel = owner.operation_panel = OperationPanel(owner.window.centralWidget())
    panel.navigation_size = lambda: (96, 96)
    layout = QtWidgets.QVBoxLayout(panel)
    owner.operation_title = panel.title = QtWidgets.QToolButton(panel)
    panel.title.setCheckable(True)
    panel.title.setChecked(True)
    layout.addWidget(panel.title)
    owner.operation_scroll = panel.scroll = QtWidgets.QScrollArea(panel)
    panel.scroll.setWidgetResizable(True)
    owner.operation_content = panel.content = QtWidgets.QWidget()
    QtWidgets.QVBoxLayout(panel.content)
    panel.scroll.setWidget(panel.content)
    layout.addWidget(panel.scroll)
    panel.footer = QtWidgets.QFrame(panel)
    QtWidgets.QVBoxLayout(panel.footer)
    layout.addWidget(panel.footer)
    panel.footer.hide()
    panel.hide()
    owner.window.show()


def close_external_review_fixture(window, scene):
    # The hosted and modal review paths detach dialogs before deleting them
    # later. Drain that real Qt cleanup before finalizing VTK or starting a
    # different fixture's nested event loop on the shared QApplication.
    try:
        window.close()
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    finally:
        scene.close()


class NativeExternalEditTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Use the same canonical directory as the reviewed file picker on Windows.
        folder = Path(tmp.name).resolve(strict=True)
        self.source = folder / 'Local.fcad'
        self.version = folder / 'Chosen version.fcad'
        self.replacement = folder / 'Replacement.fcad'
        original = box('Source box', (2, 4, 6))
        save(self.source, FeatureGraph([original]))
        save(self.version, FeatureGraph([replace(original, parameters={**original.parameters,
                                                                       'dimensions': [8, 4, 6]})]))
        save(self.replacement, FeatureGraph([box('Different source', (2, 3, 7))]))
        baseline = FeatureGraph([box('Parent neighbor', (3, 4, 5), (70, 0, 0))])
        self.graph, self.key = prepare_external_insert(baseline, read_external_revision(self.source),
                                                       (0., 30., 0.), (0., 0., 0.))
        self.occurrence = self.graph.feature_step(self.key).parameters['occurrence']
        scene = pv.Plotter(off_screen=True)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(close_external_review_fixture, owner.window, scene)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.documents = Mock(current=Mock(path=None))
        self.browser = browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        self.manager = manager = owner.action_manager = ActionManager(scene)
        browser.command_requested.connect(owner.run_browser_command)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        manager.install_parametric_graph(self.graph, reset_history=True)

    def action_names(self):
        row = self.browser.object_rows[('component', self.occurrence)]
        menu = self.browser._component_placement_menu(row)
        self.addCleanup(menu.deleteLater)
        return {action.text() for action in menu.actions()}

    def modal(self, command, cls, approve=True, row=None):
        seen = []

        def finish():
            dlg = self.app.activeModalWidget()
            seen.append(type(dlg))
            if not isinstance(dlg, cls):
                if dlg is not None:
                    dlg.reject()
                return
            if isinstance(dlg, QtWidgets.QMessageBox):
                dlg.button(QtWidgets.QMessageBox.Ok if approve else QtWidgets.QMessageBox.Cancel).click()
            else:
                if row is not None:
                    dlg.table.selectRow(row)
                dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok if approve else
                                   QtWidgets.QDialogButtonBox.Cancel).click()

        QtCore.QTimer.singleShot(0, finish)
        result = self.owner.run_browser_command(f'external_component:{command}:{self.occurrence}')
        self.assertEqual(seen, [cls])
        return result

    def test_get_latest_uses_only_the_opt_in_local_source_and_reviews_the_exact_revision(self):
        install_viewport_review_host(self.owner)
        settings_path = self.source.with_suffix('.settings.ini')
        self.owner.settings = QtCore.QSettings(str(settings_path), QtCore.QSettings.IniFormat)
        self.browser.external_source_settings = self.owner.settings
        key = self.key
        args = self.graph.feature_step(key).parameters
        scene = self.manager.plotter
        version = self.source.read_bytes()
        choices = self.action_names()
        self.assertIn('Remember Local Source…', choices)
        self.assertNotIn('Get Latest from Remembered Source…', choices)

        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
            self.assertTrue(self.owner.run_browser_command(f'external_component:remember_source:{self.occurrence}'))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertEqual(self.source.read_bytes(), version)
        self.assertNotIn(str(self.source), json.dumps(self.graph.to_data()))
        self.owner.settings = QtCore.QSettings(str(settings_path), QtCore.QSettings.IniFormat)
        self.browser.external_source_settings = self.owner.settings
        self.assertEqual(remembered_external_source(self.owner.settings, args), self.source)
        self.assertIn('Get Latest from Remembered Source…', self.action_names())

        command = f'external_component:get_latest:{self.occurrence}'
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', side_effect=AssertionError('unexpected chooser')):
            self.assertTrue(self.owner.run_browser_command(command))
        self.assertIn('already pinned', self.owner.report_status.call_args.args[0])
        self.assertFalse(self.manager.graph_undo)
        self.source.write_bytes(self.version.read_bytes())
        updated_bytes = self.source.read_bytes()
        seen = []

        def run(approve, *, replace_with=None):
            timer = QtCore.QTimer(singleShot=True)
            def drive():
                dialog = self.owner.panel_inputs.active_dialog
                if not isinstance(dialog, ExternalRevisionDialog):
                    if dialog is not None:
                        dialog.reject()
                    return
                dialog.preview_button.click()
                actor = scene.actors.get('external-component-revision-preview')
                location = any(str(self.source) in label.text() for label in dialog.findChildren(QtWidgets.QLabel))
                seen.append((location, actor is not None and not actor.GetPickable(), dialog.isWindow()))
                if approve:
                    if replace_with is not None:
                        self.source.write_bytes(replace_with)
                    dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                else:
                    dialog.reject()
            timer.timeout.connect(drive)
            timer.start(0)
            try:
                with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', side_effect=AssertionError('unexpected chooser')):
                    return self.owner.run_browser_command(command)
            finally:
                timer.stop()

        self.assertFalse(run(False))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertEqual(self.source.read_bytes(), updated_bytes)
        self.assertFalse(run(True, replace_with=version))
        self.assertIn('changed during review', self.owner.report_status.call_args.args[0])
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)
        self.source.write_bytes(updated_bytes)
        self.assertTrue(run(True))
        self.assertEqual(seen, [(True, True, False)] * 3)
        self.assertNotIn('external-component-revision-preview', scene.actors)
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 192.)
        self.assertEqual(self.source.read_bytes(), updated_bytes)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 48.)
        self.assertTrue(self.owner.run_browser_command(f'external_component:forget_source:{self.occurrence}'))
        self.assertIsNone(remembered_external_source(self.owner.settings, args))
        self.assertNotIn('Get Latest from Remembered Source…', self.action_names())
        self.assertIn('Get Latest from File…', self.action_names())

    def test_remembered_source_refuses_stale_location_and_unrelated_revision(self):
        self.owner.settings = QtCore.QSettings(str(self.source.with_suffix('.settings.ini')), QtCore.QSettings.IniFormat)
        args = self.graph.feature_step(self.key).parameters
        self.owner.settings.setValue(external_source_location_key(args), str(self.source))
        anchor = self.source
        other = self.source.parent / 'other' / self.source.name
        with patch('UI.model.external_source_location.validated_selection', return_value=other):
            with self.assertRaisesRegex(ValueError, 'location changed'):
                review_remembered_source(self.owner.settings, args)
        command = f'external_component:get_latest:{self.occurrence}'
        anchor.unlink()
        with patch('UI.main.external_component_commands.read_external_revision') as read:
            self.assertFalse(self.owner.run_browser_command(command))
            read.assert_not_called()
        self.assertIn('unavailable', self.owner.report_status.call_args.args[0])
        anchor.write_bytes(self.replacement.read_bytes())
        self.assertFalse(self.owner.run_browser_command(command))
        self.assertIn('does not match', self.owner.report_status.call_args.args[0])
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)

    def test_saved_revision_preview_docks_and_clears_on_selection_without_touching_files(self):
        install_viewport_review_host(self.owner)
        manager = self.manager
        scene = manager.plotter
        before = self.source.read_bytes(), self.version.read_bytes()
        seen = []

        def run(approve):
            def drive():
                dialog = self.owner.panel_inputs.active_dialog
                if not isinstance(dialog, SavedExternalRevisionsDialog):
                    if dialog is not None:
                        dialog.reject()
                    return
                try:
                    dialog.table.selectRow(0)
                    dialog.preview_button.click()
                    actor = scene.actors.get('external-component-revision-preview')
                    bounds = actor.GetBounds() if actor is not None else None
                    first = dialog.candidate
                    dialog.table.selectRow(1)
                    cleared = ('external-component-revision-preview' not in scene.actors and dialog.candidate is None)
                    dialog.table.selectRow(0)
                    dialog.preview_button.click()
                    seen.append((dialog.parentWidget() is self.owner.operation_content, cleared, first is not None,
                                 None if bounds is None else bounds[1] - bounds[0],
                                 dialog.candidate, manager.parametric_graph is self.graph))
                    if approve:
                        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                finally:
                    if dialog.result() != QtWidgets.QDialog.Accepted:
                        dialog.reject()

            timer = QtCore.QTimer(singleShot=True)
            timer.timeout.connect(drive)
            timer.start(0)
            try:
                with patch('PySide6.QtWidgets.QFileDialog.getOpenFileNames',
                           return_value=([str(self.version), str(self.source)], '')):
                    return self.owner.run_browser_command(f'external_component:choose_revision:{self.occurrence}')
            finally:
                timer.stop()

        self.assertFalse(run(False))
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertTrue(run(True))
        self.assertEqual(len(seen), 2)
        for hosted, cleared, staged, width, candidate, unchanged in seen:
            self.assertTrue(hosted and cleared and staged and unchanged)
            self.assertAlmostEqual(width, 8.)
            self.assertIsNotNone(candidate)
        self.assertIs(manager.parametric_graph, seen[1][4])
        self.assertEqual((self.source.read_bytes(), self.version.read_bytes()), before)
        self.assertNotIn('external-component-revision-preview', scene.actors)

    def test_exact_terminal_replacement_reports_retained_body_in_the_russian_review(self):
        from UI.main.shell_language import ShellLanguage

        install_viewport_review_host(self.owner)
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        save(self.replacement, FeatureGraph([box('Different definition with identical geometry', (2,4,6))]))
        source_bytes, replacement_bytes = self.source.read_bytes(), self.replacement.read_bytes()
        original_ids = self.graph.body_names[self.key]
        self.assertNotEqual(read_external_revision(self.source).source,
                            read_external_revision(self.replacement).source)
        seen = []

        def run(approve):
            errors = []

            def drive():
                dialog = self.owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(dialog, ExternalRevisionDialog)
                    label = dialog.findChild(QtWidgets.QLabel, 'externalReplacementPreservedIdentities')
                    self.assertIsNotNone(label)
                    self.assertEqual(label.text(), 'Сохранено точных идентификаторов тел: 1')
                    dialog.preview_button.click()
                    staged = dialog.candidate
                    self.assertIsNotNone(staged)
                    self.assertEqual(staged.body_names[self.key], original_ids)
                    actor = self.manager.plotter.actors['external-component-revision-preview']
                    self.assertFalse(actor.GetPickable())
                    self.assertIs(self.manager.parametric_graph, self.graph)
                    seen.append(staged)
                    if approve:
                        dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    else:
                        dialog.reject()
                except Exception as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.replacement), '')):
                applied = self.owner.run_browser_command(f'external_component:replace:{self.occurrence}')
            if errors:
                raise errors[0]
            return applied

        self.assertFalse(run(False))
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(run(True))
        self.assertIs(self.manager.parametric_graph, seen[1])
        self.assertEqual(self.manager.parametric_graph.body_names[self.key], original_ids)
        self.assertEqual((self.source.read_bytes(), self.replacement.read_bytes()), (source_bytes, replacement_bytes))
        self.assertNotIn('external-component-revision-preview', self.manager.plotter.actors)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def test_select_saved_file_then_replace_then_break_and_undo(self):
        names = self.action_names()
        self.assertIn('Choose Saved Revision…', names)
        self.assertIn('Replace External Component…', names)
        self.assertIn('Break Link…', names)
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileNames',
                   return_value=([str(self.replacement), str(self.version)], '')):
            self.assertTrue(self.modal('choose_revision', SavedExternalRevisionsDialog, row=0))
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 192.)
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.replacement), '')):
            self.assertFalse(self.modal('replace', ExternalRevisionDialog, approve=False))
            self.assertTrue(self.modal('replace', ExternalRevisionDialog))
        self.assertAlmostEqual(self.manager.current_part.solids()[1].volume, 42.)
        before_break = self.manager.current_part
        self.assertFalse(self.modal('break_link', QtWidgets.QMessageBox, approve=False))
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', side_effect=AssertionError('unexpected source pick')):
            self.assertTrue(self.modal('break_link', QtWidgets.QMessageBox))
        self.assertIs(self.manager.current_part, before_break)
        self.assertNotIn('Get Latest from File…', self.action_names())
        self.assertNotIn('Open External Source…', self.action_names())
        self.assertEqual(len(self.manager.graph_undo), 3)
        self.assertTrue(self.manager.undo_solid())
        self.assertIn('Get Latest from File…', self.action_names())
        self.assertTrue(self.manager.redo_solid())
        self.assertNotIn('Get Latest from File…', self.action_names())
