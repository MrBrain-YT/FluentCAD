"""External .fcad occurrences are pinned and can only update from a reviewed source."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.external_component_commands import ExternalPositionDialog, ExternalRevisionDialog
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import EXTERNAL_KIND, component_occurrence_projection, create_components_from_bodies
from UI.model.external_component import (
    edit_external_position, external_member_ids, prepare_external_insert, prepare_external_update,
    read_external_revision, validated_selection,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parts_list import assembly_parts_list
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.timeline_component_scope import timeline_components


def box(name, size, position=(0, 0, 0)):
    return Feature.create(name, 'primitive', {'type': 'box', 'dimensions': list(size), 'position': list(position)})


def save(path, graph, history=None):
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, graph_history=history)


class ModelExternalReferenceTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.source = folder / 'Local Part.fcad'
        self.parent = folder / 'Parent.fcad'
        self.source_step = box('Source prism', (2, 4, 6))
        self.part = FeatureGraph([self.source_step]).edit_body_material(
            [0], {'name': 'Aluminum', 'density_kg_m3': 2700})
        save(self.source, self.part)
        self.base = FeatureGraph([box('Assembly block', (4, 4, 4), (60, 0, 0))])

    def inserted(self, vector=(10., 20., 30.), angles=(0., 0., 90.)):
        revision = read_external_revision(self.source, self.parent)
        return prepare_external_insert(self.base, revision, vector, angles)

    def new_revision(self, sizes=(8, 4, 6)):
        step = replace(self.source_step, parameters={**self.source_step.parameters, 'dimensions': list(sizes)})
        revised = self.part.replacing(step)
        save(self.source, revised)
        return read_external_revision(self.source, self.parent)

    def test_insert_exact_placement_and_projection_then_load_with_source_missing(self):
        model, key = self.inserted()
        item = model.feature_step(key)
        self.assertEqual(item.kind, EXTERNAL_KIND)
        self.assertTrue(model.latest_solid.solids()[0].is_same(self.base.latest_solid.solids()[0]))
        inserted = model.latest_solid.solids()[1]
        self.assertAlmostEqual(inserted.volume, 48.)
        bounds = inserted.bounding_box()
        self.assertAlmostEqual(bounds.size.X, 4.)
        self.assertAlmostEqual(bounds.size.Y, 2.)
        self.assertAlmostEqual(bounds.size.Z, 6.)
        for actual, expected in zip(inserted.center(), (10, 20, 30), strict=True):
            self.assertAlmostEqual(actual, expected)
        occurrence = component_occurrence_projection(model)[0][key].occurrence.identity
        self.assertEqual(component_occurrence_projection(model)[2], {external_member_ids(item)[0]: occurrence})
        self.assertEqual(timeline_components(model).affiliations[key].occurrences, (occurrence,))
        self.assertEqual(assembly_parts_list(model).rows[0].name, 'Local Part')
        self.assertEqual(assembly_parts_list(model).rows[0].solid_bodies, 1)
        self.assertEqual(model.body_material(1), {'name': 'Aluminum', 'density_kg_m3': 2700})
        self.assertNotIn(str(self.source.parent), json.dumps(model.to_data()))
        save(self.parent, model)
        self.source.unlink()
        with patch('UI.model.external_component.validated_selection', side_effect=AssertionError('unexpected file read')):
            reopened = load_snapshot(self.parent, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), model.to_data())
            self.assertAlmostEqual(reopened.latest_solid.solids()[1].volume, 48.)
            self.assertIn(key, reopened.results)

    def test_update_only_reviewed_same_source_and_replay_same_slot(self):
        model, key = self.inserted()
        old = model.feature_step(key)
        self.assertIs(prepare_external_update(model, key, read_external_revision(self.source)), model)
        new = self.new_revision()
        self.assertAlmostEqual(model.latest_solid.solids()[1].volume, 48.)  # no automatic change
        updated = prepare_external_update(model, key, new)
        self.assertNotEqual(updated.feature_step(key).parameters['revision'], old.parameters['revision'])
        self.assertEqual(updated.body_names[key], model.body_names[key])
        self.assertAlmostEqual(updated.latest_solid.solids()[1].volume, 192.)
        self.assertAlmostEqual(updated.latest_solid.solids()[1].center().Y, 20.)
        self.assertTrue(updated.latest_solid.solids()[0].is_same(self.base.latest_solid.solids()[0]))
        shifted = edit_external_position(updated, key, (5., 8., 11.), (0., 90., 0.))
        self.assertEqual(shifted.body_names[key], model.body_names[key])
        self.assertAlmostEqual(shifted.latest_solid.solids()[1].center().Y, 8.)
        self.assertAlmostEqual(shifted.latest_solid.solids()[1].bounding_box().size.X, 6.)
        unrelated = FeatureGraph([box('Different origin', (2, 4, 6))])
        save(self.source, unrelated)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            prepare_external_update(model, key, read_external_revision(self.source))
        altered = self.part.inserting(len(self.part.features), [
            replace(box('Added body', (2, 2, 2), (70, 0, 0)), input_id=self.part.latest_solid_id),
        ])
        save(self.source, altered)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            prepare_external_update(model, key, read_external_revision(self.source))

    def test_protected_members_and_corrupt_version_rejected(self):
        model, key = self.inserted()
        body_id = model.body_names[key][-1]
        operation = Feature.create('Independent edit', 'move',
                                   {'body_targets': [body_id], 'translation': [1., 2., 3.]}, key)
        with self.assertRaisesRegex(ValueError, 'external source design'):
            model.inserting(len(model.features), [operation])
        with self.assertRaisesRegex(ValueError, 'external source design'):
            model.edit_body_material([1], None)
        independent = Feature.create('Move local solid', 'move',
                                     {'body_targets': [model.body_names[key][0]], 'translation': [1., 0., 0.]}, key)
        modified = model.inserting(len(model.features), [independent])
        self.assertTrue(modified.latest_solid.solids()[1].is_same(model.latest_solid.solids()[1]))
        save(self.parent, self.base, {'undo': [], 'redo': [model.to_data()]})
        with ZipFile(self.parent) as packed:
            entries = {name: packed.read(name) for name in packed.namelist()}
        manifest = json.loads(entries['manifest.json'])
        self.assertEqual(manifest['version'], 65)
        restored, history = load_snapshot(self.parent, include_feature_graph=True, include_graph_history=True)[-2:]
        self.assertEqual(restored.to_data(), self.base.to_data())
        self.assertEqual(history['redo'], [model.to_data()])
        manifest['version'] = 64
        entries['manifest.json'] = json.dumps(manifest)
        with ZipFile(self.parent, 'w') as packed:
            for name, data in entries.items():
                packed.writestr(name, data)
        with self.assertRaisesRegex(ValueError, 'external component version'):
            load_snapshot(self.parent, include_feature_graph=True)

    def test_no_implicit_remote_or_self_source_and_no_nested_references(self):
        with self.assertRaisesRegex(ValueError, 'reference itself'):
            validated_selection(self.source, self.source)
        for path in ('//server/share/Part.fcad', 'relative.fcad', 'http://example.test/Part.fcad'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'local .fcad source'):
                validated_selection(path)
        model, key = self.inserted()
        save(self.parent, model)
        with self.assertRaisesRegex(ValueError, 'simple source designs'):
            read_external_revision(self.parent)
        owned, _ = create_components_from_bodies(self.part, [(0, 'Nested design')])
        save(self.source, owned)
        with self.assertRaisesRegex(ValueError, 'simple source designs'):
            read_external_revision(self.source)
        step = model.feature_step(key)
        with self.assertRaisesRegex(ValueError, 'external component identity'):
            model.replacing(replace(step, parameters={**step.parameters, 'basename': '../unsafe.fcad'}))


class NativeExternalReferenceTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / 'External.fcad'
        self.source_step = box('File root solid', (3, 4, 5))
        self.src = FeatureGraph([self.source_step])
        save(self.source, self.src)
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.documents = Mock(current=Mock(path=None))
        self.browser = browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        self.manager = manager = owner.action_manager = ActionManager(scene)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        browser.command_requested.connect(owner.run_browser_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        self.base = FeatureGraph([box('Parent solid', (4, 4, 4), (60, 0, 0))])
        manager.install_parametric_graph(self.base, reset_history=True)

    def modal(self, command, cls, *, accept=True, position=None):
        seen = []

        def finish():
            dlg = self.app.activeModalWidget()
            seen.append(type(dlg))
            if dlg is None:
                return
            if not isinstance(dlg, cls):
                dlg.reject()
                return
            if position is not None:
                dlg.findChild(QtWidgets.QDoubleSpinBox, 'externalOffsetY').setValue(position)
            if accept:
                dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            else:
                dlg.reject()

        QtCore.QTimer.singleShot(0, finish)
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
            answer = command()
        self.assertEqual(seen, [cls])
        return answer

    def test_initial_position_uses_viewcube_preview_without_applying_until_confirmed(self):
        from test_external_component_edit import install_viewport_review_host

        install_viewport_review_host(self.owner)
        manager = self.manager
        scene = manager.plotter
        before = self.source.read_bytes()
        seen = []

        def run(approve):
            def drive():
                dlg = self.owner.panel_inputs.active_dialog
                if not isinstance(dlg, ExternalPositionDialog):
                    if dlg is not None:
                        dlg.reject()
                    return
                try:
                    dlg.findChild(QtWidgets.QDoubleSpinBox, 'externalOffsetY').setValue(45.)
                    dlg.preview_button.click()
                    candidate = dlg.candidate
                    actor = scene.actors.get('external-component-position-preview')
                    center = ((actor.GetBounds()[2] + actor.GetBounds()[3]) / 2.) if actor is not None else None
                    seen.append((dlg.parentWidget() is self.owner.operation_content, candidate, center,
                                 bool(actor.GetPickable()) if actor is not None else None,
                                 manager.parametric_graph is self.base))
                    if approve:
                        dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                finally:
                    if dlg.result() != QtWidgets.QDialog.Accepted:
                        dlg.reject()

            timer = QtCore.QTimer(singleShot=True)
            timer.timeout.connect(drive)
            timer.start(0)
            try:
                with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
                    return self.owner.run_browser_command('insert_external_component')
            finally:
                timer.stop()

        self.assertFalse(run(False))
        self.assertIs(manager.parametric_graph, self.base)
        self.assertNotIn('external-component-position-preview', scene.actors)
        self.assertTrue(run(True))
        self.assertEqual(len(seen), 2)
        for hosted, candidate, center, pickable, baseline in seen:
            self.assertTrue(hosted)
            self.assertIsNotNone(candidate)
            self.assertAlmostEqual(center, 45.)
            self.assertFalse(pickable)
            self.assertTrue(baseline)
        self.assertIs(manager.parametric_graph, seen[1][1])
        self.assertNotIn('external-component-position-preview', scene.actors)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(len(manager.graph_undo), 1)

    def test_initial_position_uses_both_axes_of_a_reviewed_datum_without_a_persistent_link(self):
        from test_external_component_edit import install_viewport_review_host
        install_viewport_review_host(self.owner)
        manager = self.manager
        scene = manager.plotter
        target = cad.Plane(cad.Pos(4.123456789, 41.234567891, -7.987654321)
                           * cad.Rotation(-21., 90., 61.))
        fixture = Feature.create('Machined fixture frame', 'datum_plane', {
            'origin': list(target.origin), 'normal': list(target.z_dir), 'x_dir': list(target.x_dir),
        })
        other = Feature.create('Other datum', 'datum_plane', {})
        self.base = self.base.inserting(len(self.base.features), [other, fixture])
        manager.install_parametric_graph(self.base, reset_history=True)
        manager.document_units = 'cm'
        source_bytes = self.source.read_bytes()
        seen = []

        def run(approve):
            timer = QtCore.QTimer(singleShot=True)

            def drive():
                dlg = self.owner.panel_inputs.active_dialog
                if not isinstance(dlg, ExternalPositionDialog):
                    if dlg is not None:
                        dlg.reject()
                    return
                try:
                    self.assertFalse(dlg.apply_datum_pose.isEnabled())
                    pick = next(i for i in range(dlg.datum_choice.count())
                                if dlg.datum_choice.itemText(i).startswith(fixture.name))
                    dlg.datum_choice.setCurrentIndex(pick)
                    dlg.apply_datum_pose.click()
                    self.assertEqual(dlg.values()[0], tuple(target.origin))
                    self.assertIsNone(dlg.candidate)
                    dlg.preview_button.click()
                    self.assertIsNotNone(dlg.candidate, dlg.message.text())
                    actor = scene.actors['external-component-position-preview']
                    self.assertFalse(actor.GetPickable())
                    seen.append(dlg.candidate)
                    self.assertIs(manager.parametric_graph, self.base)
                    if approve:
                        dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                finally:
                    if dlg.result() != QtWidgets.QDialog.Accepted:
                        dlg.reject()

            timer.timeout.connect(drive)
            timer.start(0)
            try:
                with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
                    return self.owner.run_browser_command('insert_external_component')
            finally:
                timer.stop()

        self.assertFalse(run(False))
        self.assertIs(manager.parametric_graph, self.base)
        self.assertFalse(manager.graph_undo)
        self.assertNotIn('external-component-position-preview', scene.actors)
        self.assertTrue(run(True))
        self.assertEqual(len(seen), 2)
        inserted = manager.parametric_graph
        self.assertIs(inserted, seen[-1])
        step = inserted.features[-1]
        args = step.parameters
        result = cad.Plane(cad.Pos(*args['offset']) * cad.Rotation(*args['angles']))
        self.assertLess((result.origin - target.origin).length, 1.e-9)
        self.assertLess((result.x_dir - target.x_dir).length, 1.e-9)
        self.assertLess((result.z_dir - target.z_dir).length, 1.e-9)
        moved = inserted.replacing(replace(fixture, parameters=fixture.parameters | {'origin': [7., 8., 9.]}))
        self.assertEqual(moved.feature_step(step.id), step)
        before_body, after_body = inserted.latest_solid.solids()[-1], moved.latest_solid.solids()[-1]
        before_vertices = sorted(tuple(vertex.center()) for vertex in before_body.vertices())
        after_vertices = sorted(tuple(vertex.center()) for vertex in after_body.vertices())
        for old, new in zip(before_vertices, after_vertices, strict=True):
            self.assertLess((cad.Vector(old) - cad.Vector(new)).length, 1.e-9)
        self.assertAlmostEqual(after_body.volume, before_body.volume)
        self.assertEqual(self.source.read_bytes(), source_bytes)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.base.to_data())

    def test_opening_placement_controls_does_not_round_untouched_values(self):
        offsets, angles = (1.123456789, 0., -3.987654321), (10.0123456789, 0., -20.0123456789)
        dlg = ExternalPositionDialog('Part.fcad', 'cm', offsets, angles, editing=True)
        self.addCleanup(dlg.close)
        self.assertEqual(dlg.values(), (offsets, angles))
        dlg.offset_fields[1].setValue(4.5)
        self.assertEqual(dlg.values(), ((offsets[0], 45., offsets[2]), angles))

    def test_browser_link_marker_explicit_open_update_cancel_undo_and_redo(self):
        manager = self.manager
        start = lambda: self.owner.run_browser_command('insert_external_component')
        self.assertFalse(self.modal(start, ExternalPositionDialog, accept=False))
        self.assertIs(manager.parametric_graph, self.base)
        self.assertTrue(self.modal(start, ExternalPositionDialog, position=45))
        inserted = manager.parametric_graph
        step = inserted.features[-1]
        occurrence = step.parameters['occurrence']
        row = self.browser.object_rows[('component', occurrence)]
        self.assertIn('External source:', row.toolTip(0))
        self.assertIn('External.fcad', row.toolTip(0))
        self.assertNotIn(str(self.source.parent), row.toolTip(0))
        self.assertFalse(row.icon(0).isNull())
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertAlmostEqual(manager.current_part.solids()[1].center().Y, 45.)
        menu = self.browser._component_placement_menu(row)
        actions = {entry.text(): entry for entry in menu.actions()}
        self.assertFalse(actions['Activate Component'].isEnabled())
        self.assertTrue(actions['Get Latest from File…'].isEnabled())
        self.assertIn('Open External Source…', actions)
        self.owner.documents.open_file.return_value = True
        with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(self.source), '')):
            actions['Open External Source…'].trigger()
        # Windows temp paths may start with an 8.3 alias, while Open
        # Source deliberately passes the resolved local path.
        self.owner.documents.open_file.assert_called_once_with(path=str(self.source.resolve(strict=True)))
        self.assertIs(manager.parametric_graph, inserted)
        changed = self.src.replacing(replace(self.source_step, parameters={**self.source_step.parameters,
                                                                          'dimensions': [9, 4, 5]}))
        save(self.source, changed)
        update = lambda: self.owner.run_browser_command(f'external_component:update:{occurrence}')
        self.assertFalse(self.modal(update, ExternalRevisionDialog, accept=False))
        self.assertIs(manager.parametric_graph, inserted)
        self.assertTrue(self.modal(update, ExternalRevisionDialog))
        self.assertEqual(len(manager.graph_undo), 2)
        self.assertAlmostEqual(manager.current_part.solids()[1].volume, 180.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[1].volume, 60.)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[1].volume, 180.)
        self.assertEqual(read_external_revision(self.source).volume, 180.)
