"""One exact independently editable component, without copying its assembly."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtWidgets

from UI.main.component_project_copy_dialog import save_component_copy_as
from UI.main.document_tabs import Document
from UI.model.component_graph import component_occurrence_projection, new_component_parameters
from UI.model.component_project_copy import component_project_graph, write_component_project
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def assembly():
    first = Feature.create('Bracket', 'primitive', {
        'type': 'box', 'dimensions': [2., 4., 5.], 'position': [-10., 2., 0.]})
    sibling = Feature.create('Root', 'primitive', {
        'type': 'box', 'dimensions': [3., 6., 4.], 'position': [10., 1., 0.]}, first.id)
    third = Feature.create('Rib', 'primitive', {
        'type': 'box', 'dimensions': [4., 3., 2.], 'position': [0., 8., 1.]}, sibling.id)
    base = FeatureGraph([first, sibling, third])
    names = base.body_names[base.latest_solid_id]
    component = Feature.create('Create', 'component_create', new_component_parameters(
        'Fixture', part_number='FX-04', description='Drill guide'))
    assign = Feature.create('Ownership', 'component_assign', {
        'body_ids': [names[0], names[2]], 'destination': component.id}, base.latest_solid_id)
    graph = base.inserting(len(base.features), (component, assign))
    graph = graph.edit_body_material([2], {'name': 'Steel', 'density_kg_m3': 7850.0})
    record = component_occurrence_projection(graph)[0][component.id]
    return graph, record


class ComponentProjectCopyTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.target = self.root / 'component.fcad'
        self.graph, self.record = assembly()
        self.occurrence = self.record.occurrence.identity
        self.original = self.graph.to_data()

    def test_roundtrip_keeps_geometry_pose_metadata_units_and_material(self):
        source = self.root / 'source-assembly.fcad'
        save_snapshot(source, self.graph.latest_solid, [], [], feature_graph=self.graph)
        original = source.read_bytes()
        output = write_component_project(self.target, self.graph, self.occurrence, 'in')
        self.assertEqual(self.target, output)
        part, undo, redo, copy, units = load_snapshot(output, include_feature_graph=True, include_units=True)
        self.assertEqual((undo, redo, units), ([], [], 'in'))
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(self.graph.to_data(), self.original)
        records, _, owners = component_occurrence_projection(copy)
        self.assertEqual(len(copy.features), 1)
        self.assertEqual(copy.features[0].kind, 'local_component_from_external')
        item, = records.values()
        self.assertNotEqual(item.definition.identity, self.record.definition.identity)
        self.assertNotEqual(item.occurrence.identity, self.occurrence)
        self.assertEqual(set(owners.values()), {item.occurrence.identity})
        self.assertEqual((item.definition.name, item.definition.part_number, item.definition.description),
                         ('Fixture', 'FX-04', 'Drill guide'))
        expected = tuple(self.graph.latest_solid.solids()[i] for i in (0, 2))
        self.assertEqual(len(part.solids()), 2)
        for actual, old in zip(part.solids(), expected, strict=True):
            self.assertAlmostEqual(actual.volume, old.volume)
            self.assertAlmostEqual((actual.center() - old.center()).length, 0)
        self.assertIsNone(copy.body_material(0))
        self.assertEqual(copy.body_material(1), self.graph.body_material(2))
        source.unlink()
        self.assertEqual(load_snapshot(output, include_feature_graph=True)[-1].to_data(), copy.to_data())

    def test_unknown_or_stale_component_never_writes_or_replaces(self):
        with self.assertRaisesRegex(ValueError, 'root component'):
            component_project_graph(self.graph, 'unknown')
        with self.assertRaisesRegex(ValueError, 'changed'):
            write_component_project(self.target, self.graph, self.occurrence, 'mm', lambda: False)
        self.assertFalse(self.target.exists())
        self.target.write_bytes(b'original')
        with self.assertRaises(FileExistsError):
            write_component_project(self.target, self.graph, self.occurrence, 'mm')
        self.assertEqual(self.target.read_bytes(), b'original')

    def test_confirmation_cancel_and_tab_switch_do_not_write(self):
        doc = Document(path=str(self.root / 'assembly.fcad'))
        documents = SimpleNamespace(current=doc, can_switch=lambda: True, document_at_path=lambda _: None,
                                    remember=Mock())
        owner = SimpleNamespace(
            documents=documents, window=None, report_status=Mock(),
            action_manager=SimpleNamespace(parametric_graph=self.graph, current_part=self.graph.latest_solid,
                                           document_units='mm', active_component_occurrence=None),
            _direct_model_allowed=lambda: True, document_fingerprint=lambda: (1,),
        )
        with patch.object(QtWidgets.QFileDialog, 'getSaveFileName', return_value=(str(self.target), '')):
            with patch('UI.main.component_project_copy_dialog.review_hosted_model_change', return_value=False):
                self.assertFalse(save_component_copy_as(owner, self.occurrence))
            self.assertFalse(self.target.exists())

            def switch_before_accept(*_, **__):
                documents.current = Document()
                return True

            with patch('UI.main.component_project_copy_dialog.review_hosted_model_change',
                       side_effect=switch_before_accept):
                self.assertFalse(save_component_copy_as(owner, self.occurrence))
            self.assertFalse(self.target.exists())
            documents.remember.assert_not_called()

            documents.current = doc
            with patch('UI.main.component_project_copy_dialog.review_hosted_model_change', return_value=True) as review:
                self.assertTrue(save_component_copy_as(owner, self.occurrence))
                self.assertTrue(review.call_args.kwargs['project_review'])
            documents.remember.assert_called_once_with(str(self.target))
            self.assertIs(documents.current, doc)
            self.assertEqual(self.graph.to_data(), self.original)
