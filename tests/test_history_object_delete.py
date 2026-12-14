"""Original-history Delete, distinct from non-destructive Remove."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.delete_objects import delete_object
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_projection, create_components_from_bodies, new_component_parameters
from UI.model.component_paste import duplicate_as_new
from UI.model.delete_objects import review_object_deletion
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.parts_list import assembly_parts_list
from UI.model.remove_objects import prepare_removal
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_definition_properties import stock


class ModelObjectDeleteTest(TestCase):
    def test_terminal_body_batch_erases_births_without_a_new_step(self):
        material = {'name': 'Aluminum', 'density_kg_m3': 2700}
        graph = stock().edit_body_material([0], material)
        box, cylinder, sphere = graph.features
        proof = review_object_deletion(graph, indices=[2, 1])
        self.assertEqual(proof.steps, (cylinder, sphere))
        result = proof.build()
        self.assertEqual(result.features, (box,))
        self.assertIs(result.latest_solid, graph.results[box.id])
        self.assertTrue(result.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assertEqual(result.body_material(0), material)
        self.assertEqual(result.blocked, {})
        removed = prepare_removal(graph, indices=[2, 1])
        self.assertEqual(removed.features[:-2], graph.features)
        self.assertEqual(len(removed.features), len(graph.features) + 2)
        self.assertEqual(removed.latest_solid.volume, result.latest_solid.volume)
        with self.assertRaisesRegex(ValueError, 'another body'):
            review_object_deletion(graph, indices=[0, 2])

    def test_last_independent_extrude_can_be_deleted_without_its_sketch(self):
        graph = stock()
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Circle source', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [60, 0], 'radius': 2}],
        }, plane.id)
        extrude = Feature.create('Standalone Extrusion', 'extrude',
                                 {'distance': 3, 'operation': 'new_body', 'base_id': graph.latest_solid_id}, sketch.id)
        candidate = graph.inserting(len(graph.features), [plane, sketch, extrude])
        proof = review_object_deletion(candidate, indices=[3])
        self.assertEqual(proof.steps, (extrude,))
        after = proof.build()
        self.assertIs(after.latest_solid, graph.latest_solid)
        self.assertIs(after.results[sketch.id], candidate.results[sketch.id])
        self.assertEqual(after.features[-1], sketch)

    def test_no_partial_deletion_of_multi_body_copy_or_affected_geometry(self):
        original = stock()
        copy = Feature.create('Copy all', 'move', {'copy': True, 'translation': [0, 20, 0]},
                              original.latest_solid_id)
        copies = original.inserting(len(original.features), [copy])
        with self.assertRaisesRegex(ValueError, 'another body'):
            review_object_deletion(copies, indices=[3])
        proof = review_object_deletion(copies, indices=[3, 4, 5])
        self.assertEqual(proof.steps, (copy,))
        self.assertIs(proof.build().latest_solid, original.latest_solid)
        move = Feature.create('Actual modification', 'move', {'translation': [0, 7, 0]}, original.latest_solid_id)
        altered = original.inserting(len(original.features), [move])
        with self.assertRaisesRegex(ValueError, 'end of the solid history'):
            review_object_deletion(altered, indices=[2])
        with self.assertRaisesRegex(ValueError, 'still depends'):
            review_object_deletion(altered.with_suppression([move.id], True), indices=[2])

    def test_delete_component_drops_own_creation_transfer_and_birth_only(self):
        original = stock()
        graph, (component,) = create_components_from_bodies(original, [(2, 'Last solid')])
        keep = Feature.create('Later empty component', 'component_create', new_component_parameters('Keep'))
        graph = graph.inserting(len(graph.features), [keep])
        target = component_projection(graph)[0][component].occurrence.identity
        result = review_object_deletion(graph, occurrence=target).build()
        self.assertEqual(result.features[:-1], original.features[:2])
        self.assertEqual(result.features[-1], keep)
        self.assertIs(result.latest_solid, original.results[original.features[1].id])
        self.assertEqual([(row.name, row.solid_bodies) for row in assembly_parts_list(result).rows], [('Keep', 0)])
        self.assertEqual(assembly_parts_list(result).root_bodies, 2)
        with self.assertRaisesRegex(ValueError, 'root bodies only'):
            review_object_deletion(graph, indices=[2])

    def test_empty_component_and_independent_paste_new_delete(self):
        original = stock()
        graph, (component,) = create_components_from_bodies(original, [(0, 'Shape')])
        target = component_projection(graph)[0][component].occurrence.identity
        pasted, new = duplicate_as_new(graph, target, 'Independent', (0, 25, 0))
        copied = component_projection(pasted)[0][new].occurrence.identity
        proof = review_object_deletion(pasted, occurrence=copied)
        self.assertEqual([step.kind for step in proof.steps], ['frozen_body', 'component_create', 'component_assign'])
        self.assertEqual(proof.build().to_data(), graph.to_data())
        empty = Feature.create('Empty', 'component_create', new_component_parameters('Empty'))
        with_empty = graph.inserting(len(graph.features), [empty])
        no_empty = review_object_deletion(with_empty, occurrence=empty.parameters['occurrence_id']).build()
        self.assertEqual(no_empty.to_data(), graph.to_data())
        self.assertIs(no_empty.latest_solid, graph.latest_solid)

    def test_stale_assignment_and_unsupported_suppressed_tail_fail_closed(self):
        original = stock()
        graph, (component,) = create_components_from_bodies(original, [(2, 'Target')])
        occurrence = component_projection(graph)[0][component].occurrence.identity
        body_id = graph.body_names[graph.latest_solid_id][-1]
        transfer = Feature.create('Move to root', 'component_assign',
                                  {'body_ids': [body_id], 'destination': None}, graph.latest_solid_id)
        changed = graph.inserting(len(graph.features), [transfer])
        with self.assertRaisesRegex(ValueError, 'transfer or suppressed'):
            review_object_deletion(changed, occurrence=occurrence)
        with self.assertRaisesRegex(ValueError, 'transfer or suppressed'):
            review_object_deletion(changed.with_suppression([transfer.id], True), occurrence=occurrence)
        isolated_tail = Feature.create('Unrelated construction plane', 'datum_plane', {})
        tailed = original.inserting(len(original.features), [isolated_tail])
        with self.assertRaisesRegex(ValueError, 'outside the supported'):
            review_object_deletion(tailed.with_suppression([isolated_tail.id], True), indices=[2])

    def test_history_delete_uses_existing_snapshot_schema_and_undo_history(self):
        original = stock()
        candidate = review_object_deletion(original, indices=[0, 1, 2]).build()
        self.assertEqual(candidate.features, ())
        self.assertIsNone(candidate.latest_solid)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'deleted.fcad'
            save_snapshot(path, None, [], [], feature_graph=candidate,
                          graph_history={'undo': [original.to_data()], 'redo': []})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 1)
            restored, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
            self.assertEqual(restored.to_data(), candidate.to_data())
            self.assertEqual(history['undo'], [original.to_data()])


class NativeHistoryDeleteTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        self.browser = browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        self.manager = manager = owner.action_manager = ActionManager(scene)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        browser.command_requested.connect(owner.run_browser_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        self.graph = stock()
        manager.install_parametric_graph(self.graph, reset_history=True)

    def action(self, key, label):
        item = self.browser.object_rows[key]
        menu = (self.browser._component_placement_menu(item) if key[0] == 'component' else
                self.browser._object_menu(item))
        self.addCleanup(menu.deleteLater)
        return next(action for action in menu.actions() if action.text() == label)

    def test_native_menu_shows_the_difference_and_cancel_is_default(self):
        browser, manager = self.browser, self.manager
        self.assertFalse(self.action(('body', 0), 'Delete…').isEnabled())
        self.assertTrue(self.action(('body', 0), 'Remove').isEnabled())
        browser.rename_display_object(('body', 0), 'Retained')
        browser.rename_display_object(('body', 2), 'Sphere under review')
        info = []

        def finish(approve):
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, QtWidgets.QDialog):
                info.append(None)
                return
            controls = dialog.findChild(QtWidgets.QDialogButtonBox)
            steps = dialog.findChild(QtWidgets.QListWidget)
            info.append((dialog.windowTitle(),
                         controls.button(QtWidgets.QDialogButtonBox.Cancel).isDefault(), steps.item(0).text()))
            if approve:
                next(button for button in controls.buttons() if button.text() == 'Delete').click()
            else:
                controls.button(QtWidgets.QDialogButtonBox.Cancel).click()

        for approved in (False, True):
            QtCore.QTimer.singleShot(0, lambda value=approved: finish(value))
            self.action(('body', 2), 'Delete…').trigger()
            self.assertEqual(info[-1], ('Delete from project', True, 'Sphere'))
            if not approved:
                self.assertIs(manager.parametric_graph, self.graph)
                self.assertFalse(manager.graph_undo)
        self.assertEqual(manager.parametric_graph.features, self.graph.features[:-1])
        self.assertEqual(browser.object_rows[('body', 0)].text(0), 'Retained')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())
        self.assertEqual(browser.object_rows[('body', 2)].text(0), 'Sphere under review')
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features, self.graph.features[:-1])

    def test_component_menu_and_stale_confirmation(self):
        graph, (component,) = create_components_from_bodies(self.graph, [(2, 'Housing')])
        occurrence = component_projection(graph)[0][component].occurrence.identity
        key = ('component', occurrence)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.confirm_browser_deletion = Mock(return_value=True)
        action = self.action(key, 'Delete…')
        self.assertTrue(action.isEnabled())
        action.trigger()
        args = self.owner.confirm_browser_deletion.call_args.args
        self.assertEqual(args[:2], ('Housing', ['Sphere', 'New Component: Housing', 'Move body into new component']))
        self.assertNotIn(key, self.browser.object_rows)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())

        def changed(*args):
            self.manager.parametric_graph = stock()
            return True

        self.owner.confirm_browser_deletion = changed
        self.assertFalse(delete_object(self.owner, occurrence=occurrence))
        self.owner.report_status.assert_called_with('The model changed. Review Delete again.')
        self.assertEqual(len(self.manager.parametric_graph.features), 3)
