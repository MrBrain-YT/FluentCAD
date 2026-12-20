"""Native child ownership remains explicit in the graph and in group captures."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from UI.model.component_graph import (
    PARENT_COMPONENT, RIGID_GROUP_KIND, build_component_primitive, component_occurrence_projection,
    descendant_components, new_component_parameters, prepare_child_component,
)
from UI.model.component_placement import prepare_placement
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.linked_occurrence import prepare_linked_instance
from UI.model.joint_origin import live_joint_frame
from UI.model.remove_objects import prepare_removal
from UI.model.parts_list import assembly_parts_list
from UI.model.component_material import component_material_target
from UI.model.rigid_joint import prepare_rigid_group
from UI.model.snapshot import load_snapshot, save_snapshot
from test_rigid_group import fixture


def roots(graph):
    return {record.definition.name: (key, record.occurrence.identity)
            for key, record in component_occurrence_projection(graph)[0].items()
            if record.occurrence.owner_definition_id is None}


def nested_fixture():
    graph, anchor, movers, _, _ = fixture()
    father, parent = roots(graph)['Moving A']
    graph, child = prepare_child_component(graph, parent, 'Payload subassembly')
    records, _, _ = component_occurrence_projection(graph)
    graph, leaf = prepare_child_component(graph, records[child].occurrence.identity, 'Nested payload')
    payload = graph.body_names[graph.latest_solid_id][2]
    transfer = Feature.create('Move payload to nested occurrence', 'component_assign',
                              {'body_ids': [payload], 'destination': leaf}, graph.latest_solid_id)
    graph = graph.inserting(len(graph.features), (transfer,))
    return graph, anchor, movers, father, parent, child, leaf, payload


class NestedRigidGroupTest(unittest.TestCase):
    def test_child_identity_assignment_removal_and_snapshot(self):
        graph, _, _, father, parent, child, leaf, payload = nested_fixture()
        records, _, by_body = component_occurrence_projection(graph)
        self.assertEqual(list(descendant_components(records, records[father].definition.identity)), [child, leaf])
        self.assertEqual(by_body[payload], records[leaf].occurrence.identity)
        flat = {entry.name: entry for entry in assembly_parts_list(graph).rows}
        self.assertEqual((flat['Payload subassembly'].quantity, flat['Payload subassembly'].solid_bodies), (1, 0))
        self.assertEqual((flat['Nested payload'].quantity, flat['Nested payload'].solid_bodies), (1, 1))
        self.assertEqual(component_material_target(graph, records[leaf].occurrence.identity).body_ids, (payload,))
        self.assertIn(father, feature_dependencies(graph.feature_step(child)))
        self.assertNotIn(payload, prepare_placement(graph, father, (1, 0, 0))[1]['members'])
        with self.assertRaisesRegex(ValueError, 'nested'):
            prepare_linked_instance(graph, parent, (1, 0, 0))
        with self.assertRaisesRegex(ValueError, 'child'):
            prepare_removal(graph, occurrence=parent)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'assembly.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 217)
            self.assertIsNotNone(load_snapshot(path, include_feature_graph=True))
        blocked = graph.replacing(replace(graph.feature_step(father), suppressed=True))
        self.assertIn(child, blocked.blocked)
        self.assertIn(leaf, blocked.blocked)

    def test_checkbox_changes_exact_body_set_and_child_follows_capture(self):
        graph, anchor, movers, _, _, child, leaf, payload = nested_fixture()
        created = []
        for include_children in (False, True):
            source, args = prepare_rigid_group(
                graph, anchor.id, [item.id for item in movers], include_children=include_children)
            moving = args['movers'][0]
            self.assertEqual(payload in moving['members'], include_children)
            if include_children:
                self.assertEqual(set(moving['children']), {child, leaf})
            feature = Feature.create('Rigid Group', RIGID_GROUP_KIND, args, source)
            candidate = graph.inserting(len(graph.features), (feature,))
            self.assertIs(candidate.latest_solid, graph.latest_solid)
            self.assertIn(feature.id, candidate.results)
            candidate.set_parameters({'fixed_x': '8', 'spin': '41'})
            created.append(candidate)
        excluded, included = created
        self.assertAlmostEqual(excluded.latest_solid.solids()[2].center().X,
                               graph.latest_solid.solids()[2].center().X)
        origin = live_joint_frame(graph, anchor.id).origin
        moved_origin = live_joint_frame(included, anchor.id).origin
        expected = graph.latest_solid.solids()[2].center() + (moved_origin - origin)
        self.assertAlmostEqual((moved_origin - origin).length, 8.)
        self.assertAlmostEqual((included.latest_solid.solids()[2].center() - expected).length, 0.)
        for candidate in created:
            capture = candidate.features[-1]
            self.assertTrue(candidate.latest_solid.solids()[5].is_same(candidate.results[capture.input_id].solids()[5]))
            self.assertAlmostEqual(
                (candidate.latest_solid.solids()[5].center() - graph.latest_solid.solids()[5].center()).length, 0.)

    def test_dialog_toggles_descendant_capture_without_changing_model(self):
        from PySide6 import QtCore, QtWidgets
        from UI.main.rigid_group_dialog import RigidGroupDialog

        application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.assertIsNotNone(application)
        graph, anchor, movers, _, _, child, leaf, payload = nested_fixture()
        original = graph.to_data()
        dialog = RigidGroupDialog(graph)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.include_children.isEnabled())
        self.assertFalse(dialog.include_children.isChecked())
        dialog.stationary.setCurrentIndex(dialog.stationary.findData(anchor.id))
        mover_ids = {item.id for item in movers}
        for i in range(dialog.moving.count()):
            row = dialog.moving.item(i)
            if row.data(QtCore.Qt.UserRole) in mover_ids:
                row.setCheckState(QtCore.Qt.Checked)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
        self.assertFalse(any(payload in row['members'] for row in dialog.candidate.features[-1].parameters['movers']))
        dialog.include_children.setChecked(True)
        self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
        self.assertIs(dialog.candidate.latest_solid, graph.latest_solid)
        args = dialog.candidate.features[-1].parameters
        self.assertTrue(args['include_children'])
        owners = [row for row in args['movers'] if payload in row['members']]
        self.assertEqual(len(owners), 1)
        self.assertEqual(set(owners[0]['children']), {child, leaf})
        self.assertEqual(graph.to_data(), original)

    def test_forward_or_self_parent_rejected_instead_of_hoisted_to_root(self):
        parent = Feature.create('Outer', 'component_create', new_component_parameters('Outer'))
        child = Feature.create('Inner', 'component_create', new_component_parameters('Inner', parent=parent.id))
        for entries in ([child, parent], [replace(child, parameters={**child.parameters, PARENT_COMPONENT: child.id})]):
            with self.assertRaisesRegex(ValueError, 'earlier native component'):
                FeatureGraph(entries)

    def test_native_primitive_is_owned_by_the_active_child_not_ancestors(self):
        root = Feature.create('Root occurrence', 'component_create', new_component_parameters('Root occurrence'))
        parent_graph = FeatureGraph([root])
        parent = root.parameters['occurrence_id']
        graph, child = prepare_child_component(parent_graph, parent, 'Child')
        nested = graph.feature_step(child).parameters['occurrence_id']
        modeled = build_component_primitive(graph, nested, 'box', [1, 2, 3], [0, 0, 0])
        _, _, owners = component_occurrence_projection(modeled)
        self.assertEqual(set(owners.values()), {nested})
