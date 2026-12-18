"""Component ownership is a checked model transaction, not a display grouping."""

import json
import struct
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PIL import Image
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.component_graph import component_projection, new_component_parameters
from UI.model.canvas_image import CanvasImage
from UI.model.document_mesh import MeshBody, TriangleGeometry
from UI.model.direct_model_cut import analyze_direct_model_cut
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.snapshot import _write_shape, load_snapshot, save_snapshot
from UI.model.timeline_move import insert_timeline_move


def two_bodies():
    first = Feature.create('First', 'primitive', {'type': 'box', 'dimensions': [2, 4, 5], 'position': [-10, 0, 0]})
    last = Feature.create('Second', 'primitive', {'type': 'box', 'dimensions': [3, 6, 4], 'position': [10, 0, 0]}, first.id)
    return FeatureGraph([first, last])


class ComponentWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_move_copy_rebase_and_ambiguous_body_behavior(self):
        baseline = two_bodies()
        source = baseline.latest_solid_id
        owned, unassigned = baseline.body_names[source]
        component = Feature.create('Create', 'component_create', new_component_parameters('Fixture'))
        assignment = Feature.create('Ownership', 'component_assign',
                                    {'body_ids': [owned], 'destination': component.id}, source)
        graph = baseline.inserting(len(baseline.features), (component, assignment))
        definitions, owners = component_projection(graph)
        item = definitions[component.id]
        self.assertNotEqual(item.definition.identity, item.occurrence.identity)
        self.assertEqual(item.occurrence.definition_id, item.definition.identity)
        self.assertEqual(owners, {owned: item.definition.identity})
        self.assertIs(graph.latest_solid, baseline.latest_solid)
        self.assertEqual(_write_shape(graph.latest_solid), _write_shape(baseline.latest_solid))

        names = graph.body_names[source]
        targets = [solid_body_reference(list(graph.latest_solid.solids()), names, 0)]
        copied = Feature.create('Copy', 'move', {'translation': [0, 10, 0], 'copy': True, 'body_targets': targets}, source)
        copied_graph = graph.inserting(len(graph.features), (copied,))
        self.assertEqual(copied_graph.body_names[copied.id][:2], (owned, unassigned))
        self.assertNotIn(copied_graph.body_names[copied.id][2], component_projection(copied_graph)[1])
        moved_at_marker = insert_timeline_move(graph, 2, (0, 1, 0))
        self.assertEqual(component_projection(moved_at_marker)[1], owners)
        self.assertEqual(component_projection(graph.with_suppression([component.id], True)), ({}, {}))

        suppressed = graph.with_suppression([baseline.features[1].id], True)
        self.assertIn(assignment.id, suppressed.blocked)
        self.assertEqual(component_projection(suppressed)[1], {})
        with self.assertRaises(RebuildError):
            graph.reorder(assignment.id, 2)  # before the component creation
        self.assertEqual(component_projection(graph)[1], owners)
        with self.assertRaisesRegex(ValueError, 'contains components'):
            analyze_direct_model_cut(graph, source)

    def test_component_archive_guard_survives_history_only_and_roundtrip(self):
        baseline = two_bodies()
        component = Feature.create('Create', 'component_create', new_component_parameters('Fixture'))
        source = baseline.latest_solid_id
        owned = baseline.body_names[source][0]
        assignment = Feature.create('Ownership', 'component_assign',
                                    {'body_ids': [owned], 'destination': component.id}, source)
        graph = baseline.inserting(len(baseline.features), (component, assignment))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Parts.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 4)
            _, _, _, loaded = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(component_projection(loaded), component_projection(graph))
            self.assertEqual(loaded.body_names[source], baseline.body_names[source])
            save_snapshot(path, baseline.latest_solid, [], [], feature_graph=baseline,
                          graph_history={'undo': [], 'redo': [graph.to_data()]})
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 4)
            _, _, _, loaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(component_projection(loaded), ({}, {}))
            self.assertEqual(component_projection(FeatureGraph.from_data(history['redo'][0])), component_projection(graph))
            reference = Path(directory) / 'underlay.png'
            Image.new('RGB', (10, 8), (220, 140, 40)).save(reference)
            canvas = CanvasImage.from_path(reference)
            points = struct.pack('<9d', 0, 0, 0, 3, 0, 0, 0, 3, 0)
            faces = struct.pack('<3I', 0, 1, 2)
            mesh = MeshBody('a' * 32, 'Scan', TriangleGeometry(points, faces))
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, meshes=(mesh,), canvas_image=canvas)
            solid, _, _, loaded, meshes, canvas_back = load_snapshot(
                path, include_feature_graph=True, include_meshes=True, include_canvas_image=True)
            self.assertEqual(meshes, (mesh,))
            self.assertEqual(canvas_back, canvas)
            self.assertAlmostEqual(solid.volume, graph.latest_solid.volume)
            self.assertEqual(component_projection(loaded), component_projection(graph))
            downgraded = Path(directory) / 'Bad marker.fcad'
            with ZipFile(path) as source, ZipFile(downgraded, 'w') as output:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'manifest.json':
                        data = json.dumps({**json.loads(data), 'version': 3})
                    output.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'component data version'):
                load_snapshot(downgraded, include_meshes=True, include_canvas_image=True)

    def test_create_assign_and_root_from_real_browser_action(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        baseline = two_bodies()
        manager.install_parametric_graph(baseline)
        browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        browser.command_requested.connect(owner.run_browser_command)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.refresh(manager)
        owner.panel_inputs.getText.return_value = ('Bracket', True)
        owner.panel_inputs.getItem.return_value = ('1. Bracket', True)

        with patch.object(manager, 'display_result', wraps=manager.display_result) as display:
            self.assertTrue(owner.new_component())
            comp = browser.groups['Components'].child(0)
            self.assertEqual(comp.text(0), 'Bracket')
            self.assertEqual(comp.childCount(), 0)
            with QtCore.QSignalBlocker(browser):
                for index in (0, 1):
                    browser.object_rows[('body', index)].setSelected(True)
            menu = browser._object_menu(browser.object_rows[('body', 0)])
            next(action for action in menu.actions() if action.text() == 'Move to Component…').trigger()
            comp = browser.groups['Components'].child(0)
            self.assertEqual(comp.childCount(), 1)
            self.assertEqual(comp.child(0).text(0), 'Bodies')
            self.assertEqual(comp.child(0).childCount(), 2)
            self.assertEqual(browser.groups['Bodies'].childCount(), 0)
            self.assertIs(manager.current_part, baseline.latest_solid)
            self.assertEqual(len(manager.graph_undo), 2)
            self.assertTrue(manager.undo_solid())
            self.assertEqual(browser.groups['Bodies'].childCount(), 2)
            self.assertTrue(manager.redo_solid())
            self.assertEqual(browser.groups['Components'].child(0).child(0).childCount(), 2)
            display.assert_not_called()

        comp = browser.groups['Components'].child(0)
        comp.setCheckState(0, QtCore.Qt.Unchecked)
        self.assertTrue(browser.hidden_bodies.issuperset({0, 1}))
        browser.filter_objects('body 1')
        self.assertFalse(comp.isHidden())
        self.assertFalse(browser.object_rows[('body', 0)].isHidden())
        self.assertTrue(browser.object_rows[('body', 1)].isHidden())
        browser.filter_objects('')
        comp.setCheckState(0, QtCore.Qt.Checked)
        owner.panel_inputs.getItem.return_value = ('Root (unassigned bodies)', True)
        self.assertTrue(owner.transfer_component_bodies(('body', 0)))
        self.assertEqual(browser.object_rows[('body', 0)].parent(), browser.groups['Bodies'])


    def test_browser_nests_occurrences_and_parent_visibility_preserves_leaf_eye(self):
        from UI.model.component_graph import prepare_child_component

        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        graph = two_bodies()
        parent = Feature.create('Housing', 'component_create', new_component_parameters('Housing'))
        sibling = Feature.create('Independent', 'component_create', new_component_parameters('Independent'))
        graph = graph.inserting(len(graph.features), [parent, sibling])
        root = graph.results[parent.id].occurrence.identity
        graph, child = prepare_child_component(graph, root, 'Carrier')
        child_id = graph.results[child].occurrence.identity
        graph, leaf = prepare_child_component(graph, child_id, 'Insert')
        leaf_id = graph.results[leaf].occurrence.identity
        body_a, body_b = graph.body_names[graph.latest_solid_id]
        assignments = [Feature.create('Assign', 'component_assign', {'destination': identity, 'body_ids': [body]},
                                      graph.latest_solid_id)
                       for identity, body in ((leaf, body_a), (sibling.id, body_b))]
        graph = graph.inserting(len(graph.features), assignments)
        manager.install_parametric_graph(graph)
        browser.refresh(manager)
        housing, carrier, insert = (browser.object_rows[('component', key)] for key in (root, child_id, leaf_id))
        self.assertIs(carrier.parent(), housing)
        self.assertIs(insert.parent(), carrier)
        self.assertIsNone(browser._component_body_folder(housing))
        self.assertIsNone(browser._component_body_folder(carrier))
        self.assertIs(browser.object_rows[('body', 0)].parent(), browser._component_body_folder(insert))
        self.assertEqual(len(tuple(browser.component_rows())), 4)

        carrier.setExpanded(False)
        browser.filter_objects('housing insert body')
        self.assertFalse(housing.isHidden())
        self.assertFalse(insert.isHidden())
        self.assertTrue(carrier.isExpanded())
        self.assertTrue(browser.object_rows[('component', graph.results[sibling.id].occurrence.identity)].isHidden())
        browser.filter_objects('')
        self.assertFalse(carrier.isExpanded())
        self.assertFalse(browser.object_rows[('body', 1)].isHidden())

        browser._set_component_visibility(housing, False)
        self.assertEqual(browser.hidden_bodies, {0})
        self.assertEqual(insert.checkState(0), QtCore.Qt.Checked)
        browser._set_component_visibility(insert, False)
        browser._set_component_visibility(housing, True)
        self.assertEqual(browser.hidden_bodies, {0})
        browser._set_component_visibility(insert, True)
        self.assertEqual(browser.hidden_bodies, set())
