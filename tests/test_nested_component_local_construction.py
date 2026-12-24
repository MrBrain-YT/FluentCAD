"""Local construction axes, planes and points replay the exact nested frame."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from PySide6 import QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.component_datum_scope import (
    FRAME_PARENT_PATH, NESTED_COMPONENT_DATUM_ARCHIVE, authored_local_datum, datum_occurrence_index,
)
from UI.model.component_graph import component_occurrence_projection
from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.joint_origin import live_joint_frame
from UI.model.snapshot import load_snapshot, save_snapshot
from test_as_built_joint import world_basis
from test_component_placement import placed
import test_fusion_fillet_flow as flow_fixture
from test_nested_component_rigid_group import nested_fixture
from test_sketch_nested_component_origin import capture_group, ground
from test_sketch_scene_constraints import dispose_viewport_test_widget


def child_coordinates(graph, child):
    return component_occurrence_projection(graph)[0][child].occurrence.identity


def translated_fixture():
    graph, _, _, father, _, child, leaf, _ = nested_fixture()
    ready = ground(ground(graph, child), leaf)
    graph, motion = placed(ready, ready.feature_step(father), (7., 3., 11.))
    return graph, motion, father, child, leaf, child_coordinates(graph, leaf)


def three_datums(graph, occurrence, coords):
    specs = (('datum_point', None), ('datum_axis', 'Y'), ('datum_plane', 'YZ'))
    return [Feature.create(kind, kind, authored_local_datum(graph, occurrence, kind, coords, direction))
            for kind, direction in specs]


class NestedLocalConstructionTest(TestCase):
    def test_grounded_leaf_keeps_exact_parameterized_local_datum_placement_and_ownership(self):
        graph, motion, father, child, leaf, occurrence = translated_fixture()
        graph.set_parameters({**graph.parameters, 'localLength': '5 mm'})
        point, axis, plane = three_datums(graph, occurrence, ['localLength', 2., 3.])
        built = graph.inserting(len(graph.features), [point, axis, plane])
        self.assertIs(built.latest_solid, graph.latest_solid)
        self.assertEqual(datum_occurrence_index(built), {item.id: occurrence for item in (point, axis, plane)})
        for feature in (point, axis, plane):
            self.assertEqual(feature_dependencies(feature), {father, child, leaf, motion.id})
            self.assertEqual([item[0] for item in feature.parameters[FRAME_PARENT_PATH]], [child, father])
        world = (12., 5., 14.)
        np.testing.assert_allclose(tuple(built.results[point.id]), world)
        np.testing.assert_allclose(tuple(built.results[axis.id].position), world)
        np.testing.assert_allclose(tuple(built.results[axis.id].direction), (0., 1., 0.))
        np.testing.assert_allclose(tuple(built.results[plane.id].origin), world)
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir), (1., 0., 0.))
        blocked = built.with_suppression([motion.id], True)
        self.assertTrue({point.id, axis.id, plane.id} <= blocked.blocked.keys())
        reopened = blocked.with_suppression([motion.id], False)
        reopened.edit(motion.id, parameters={**motion.parameters, 'translation': [-2., 1., 9.]})
        reopened.set_parameters({**reopened.parameters, 'localLength': '8 mm'})
        np.testing.assert_allclose(tuple(reopened.results[point.id]), (6., 3., 12.))

    def test_rigid_rotation_transforms_a_nested_datum_by_the_captured_local_frame(self):
        graph, anchor, movers, _, _, _, leaf, _ = nested_fixture()
        occurrence = child_coordinates(graph, leaf)
        graph, _ = capture_group(graph, anchor, movers, True)
        point, axis, plane = three_datums(graph, occurrence, [1., 2., 3.])
        built = graph.inserting(len(graph.features), [point, axis, plane])
        built.set_parameters({**built.parameters, 'fixed_x': '8', 'spin': '-27'})
        start, end = (live_joint_frame(state, anchor.id) for state in (graph, built))
        rotation = world_basis(end) @ world_basis(start).T
        expected = np.asarray(tuple(end.origin)) + rotation @ (np.asarray([1., 2., 3.]) - np.asarray(tuple(start.origin)))
        np.testing.assert_allclose(tuple(built.results[point.id]), expected, atol=1.e-8)
        np.testing.assert_allclose(tuple(built.results[axis.id].position), expected, atol=1.e-8)
        np.testing.assert_allclose(tuple(built.results[axis.id].direction), rotation[:, 1], atol=1.e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].origin), expected, atol=1.e-8)
        np.testing.assert_allclose(tuple(built.results[plane.id].z_dir), rotation[:, 0], atol=1.e-8)

    def test_nested_archive_gates_path_and_rejects_forged_parent(self):
        graph, _, _, _, leaf, occurrence = translated_fixture()
        point, *_ = three_datums(graph, occurrence, [1., 2., 3.])
        built = graph.inserting(len(graph.features), [point])
        path = point.parameters[FRAME_PARENT_PATH]
        forged = {**point.parameters, FRAME_PARENT_PATH: [path[0], [path[1][0], 'f' * 32]]}
        with self.assertRaisesRegex(RebuildError, 'construction frame has changed'):
            built.edit(point.id, parameters=forged)
        self.assertEqual(built.feature_step(point.id).parameters[FRAME_PARENT_PATH], path)
        with TemporaryDirectory() as folder:
            file = Path(folder, 'Nested datum.fcad')
            downgrade = Path(folder, 'Old datum.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with ZipFile(file) as archive, ZipFile(downgrade, 'w') as old:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], NESTED_COMPONENT_DATUM_ARCHIVE)
                for name in archive.namelist():
                    old.writestr(name, json.dumps({**manifest, 'version': 377}) if name == 'manifest.json'
                                 else archive.read(name))
            with self.assertRaisesRegex(ValueError, 'nested component construction archive version'):
                load_snapshot(downgrade, include_feature_graph=True)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        np.testing.assert_allclose(tuple(reopened.results[point.id]), (8., 5., 14.))
        self.assertIn(point.id, [step.id for step in reopened.deletion_order(leaf)])


class NestedConstructionBrowserTest(TestCase):
    def test_from_nested_browser_row_preview_apply_undo(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        fixture = flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner, manager = fixture.owner, fixture.owner.action_manager
        graph, _, _, _, leaf, occurrence = translated_fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        browser = owner.model_browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        manager.timeline_callback = lambda: browser.refresh(manager)
        self.assertTrue(owner.activate_component_context(occurrence))
        browser.command_requested.connect(owner.run_browser_command)
        row = browser.object_rows['component', occurrence]
        menu = browser._component_placement_menu(row)
        self.addCleanup(menu.deleteLater)
        action = next(item for item in menu.actions() if item.text() == 'New Component Construction…')
        self.assertTrue(action.isEnabled())
        action.trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.type_field.setCurrentIndex(dialog.type_field.findData('datum_point'))
        for field, val in zip(dialog.coordinates, (1., 2., 3.), strict=True):
            field.setValue(val)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIsNotNone(dialog.preview)
        feature = dialog.feature
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        np.testing.assert_allclose(tuple(manager.parametric_graph.results[feature.id]), (8., 5., 14.))
        self.assertEqual(datum_occurrence_index(manager.parametric_graph)[feature.id], occurrence)
        self.assertIn(leaf, feature_dependencies(feature))
        datum = browser.object_rows['datum', feature.id]
        self.assertEqual(datum.parent().parent(), browser.object_rows['component', occurrence])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
