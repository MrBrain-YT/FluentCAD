"""Selected derived numeric/text parameters alongside exact geometry and offline replay."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
import json

from PySide6 import QtCore, QtWidgets

from test_external_component_reference import box, save
from test_derive_sketch import SketchSourceFixture
from UI.main.derive_commands import DeriveBodySelectionDialog, DeriveUpdateDialog
from UI.main.derive_sketch_commands import DerivedSketchChoice
from UI.main.parameter_table import ParametersDialog, NAME, EXPRESSION, COMMENT, LINKED_PARAMETER
from UI.model.derive_parameters import (
    DERIVE_PARAMETER_ARCHIVE, PARAMETER_LINKS, constant_expression, linked_parameter_owners,
    parameter_review_rows, source_parameters, value_signature,
)
from UI.model.derive_solid import (
    prepare_derive_insert, prepare_derive_update, prepare_derive_break, read_derive_source,
)
from UI.model.derive_sketch import (
    prepare_derive_sketch_insert, prepare_derive_sketch_update, prepare_derive_sketch_break, read_derive_sketch_source,
)
from UI.model.expressions import evaluate_quantity
from UI.model.feature_graph import FeatureGraph, Feature
from UI.model.parameter_annotations import ParameterExpressions
from UI.model.snapshot import load_snapshot, save_snapshot


def source_values(width='1 in', label='A-12'):
    return ParameterExpressions({
        'base': width, 'clearance': '2 mm', 'diameter': 'base + clearance',
        'slope': '0.5 rad', 'ratio': 'base / clearance', 'area': 'base ** 2',
        'inv': '1 / base', 'scalar': '4 + 5', 'caption': {'text': label},
    }, {'diameter': {'comment': 'Reviewed design dimension', 'favorite': True}})


class SharedParameterFixture:
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / 'source.fcad'
        self.revision = self.folder / 'new' / self.path.name
        self.revision.parent.mkdir()
        self.seed = box('Source', (2., 3., 4.), (20., 0., 0.))
        self.source = FeatureGraph([self.seed], source_values())
        save(self.path, self.source)
        self.new = FeatureGraph([self.seed], source_values('2 in', 'B-34'))
        save(self.revision, self.new)
        self.root = FeatureGraph([], {'diameter': '7 mm', 'existing': 3})
        self.source_record = read_derive_source(self.path)
        self.body = self.source_record.bodies[0].identity

    def insert(self, selections=(('diameter', 'stock_diameter'), ('caption', 'stock_caption'))):
        return prepare_derive_insert(self.root, self.source_record, [self.body], selections)


class SharedParameterModelTest(SharedParameterFixture, TestCase):
    def test_exact_typed_quantity_round_trip(self):
        source = self.source.parameters
        from UI.model.feature_graph import resolve_parameters
        quantities = resolve_parameters(source, quantities=True)
        for parameter in self.source_record.user_parameters:
            if parameter.name == 'caption':
                self.assertEqual(value_signature(parameter.value), ('text',))
                continue
            with self.subTest(parameter=parameter.name):
                quantity = quantities[parameter.name]
                self.assertEqual(evaluate_quantity(parameter.value), quantity)
                self.assertEqual(constant_expression(quantity), parameter.value)
        self.assertEqual(quantities['diameter'].dimension, (1, 0))
        self.assertEqual(quantities['ratio'].dimension, (0, 0))
        self.assertFalse(quantities['ratio'].implicit)
        self.assertEqual(quantities['area'].dimension, (2, 0))
        self.assertEqual(quantities['inv'].dimension, (-1, 0))
        self.assertTrue(quantities['scalar'].implicit)

    def test_aliases_selected_only_with_formula_consumers_and_atomic_update(self):
        graph, identity = self.insert()
        self.assertEqual(set(graph.parameters), {'diameter', 'existing', 'stock_diameter', 'stock_caption'})
        self.assertAlmostEqual(graph.values_for()['stock_diameter'], 27.4)
        self.assertAlmostEqual(graph.values_for()['diameter'], 7.)
        self.assertEqual(graph.text_parameters()['stock_caption'], 'A-12')
        self.assertEqual(graph.parameters.annotations['stock_diameter'], {'comment': 'Reviewed design dimension'})
        self.assertNotIn(str(self.path.parent), json.dumps(graph.to_data()))
        self.assertNotIn('base + clearance', json.dumps(graph.to_data()))
        downstream = replace(box('Dependent local body', ('stock_diameter', 2., 1.), (100., 0., 0.)),
                             input_id=identity)
        model = graph.inserting(len(graph.features), [downstream])
        self.assertAlmostEqual(model.latest_solid.solids()[-1].volume, 54.8)
        updated = prepare_derive_update(model, identity, read_derive_source(self.revision))
        self.assertEqual(updated.body_names[downstream.id], model.body_names[downstream.id])
        self.assertAlmostEqual(updated.latest_solid.solids()[-1].volume, 105.6)
        self.assertEqual(updated.text_parameters()['stock_caption'], 'B-34')
        self.assertAlmostEqual(model.values_for()['stock_diameter'], 27.4)
        rows = parameter_review_rows(model.feature_step(identity).parameters, updated.feature_step(identity).parameters)
        self.assertEqual([row[:2] for row in rows], [('diameter', 'stock_diameter'), ('caption', 'stock_caption')])
        self.assertEqual(rows[1][2:], ({'text': 'A-12'}, {'text': 'B-34'}))
        # Revision bytes, source files and original model are unchanged by local replay.
        self.assertEqual(read_derive_source(self.path).revision, self.source_record.revision)
        self.assertIs(prepare_derive_update(updated, identity, read_derive_source(self.revision)), updated)

    def test_no_overwrite_duplicate_or_invalid_identifier(self):
        baseline = self.root.to_data()
        for choices in ((('diameter', 'diameter'),), (('base', 'same'), ('area', 'same')),
                        (('base', 'x'), ('base', 'y')), (('missing', 'x'),),
                        (('base', 'sin'),), (('base', 'bad name'),), (('base', '_hidden'),)):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                self.insert(choices)
            self.assertEqual(self.root.to_data(), baseline)

    def test_immutable_linked_values_and_exact_detachment(self):
        graph, identity = self.insert()
        baseline = graph.to_data()
        for edit in ({'stock_diameter': '9 mm'}, {'stock_caption': {'text': 'tampered'}}):
            params = graph.parameters
            params.update(edit)
            with self.assertRaisesRegex(ValueError, 'read-only'):
                graph.set_parameters(params)
            self.assertEqual(graph.to_data(), baseline)
        params = graph.parameters
        del params['stock_diameter']
        with self.assertRaisesRegex(ValueError, 'read-only'):
            graph.set_parameters(params)
        detached = prepare_derive_break(graph, identity)
        self.assertFalse(linked_parameter_owners(detached.features))
        self.assertIs(detached.latest_solid, graph.latest_solid)
        self.assertEqual(detached.parameters, graph.parameters)
        local = detached.parameters
        local['stock_diameter'] = '8 mm'
        detached.set_parameters(local)
        self.assertEqual(detached.values_for()['stock_diameter'], 8.)
        self.assertEqual(graph.to_data(), baseline)

    def test_bad_revision_missing_name_or_changed_type_has_no_partial_update(self):
        graph, identity = self.insert()
        baseline = graph.to_data()
        for bad in ({'base': '3 mm'}, {'diameter': '45 deg', 'caption': {'text': 'B'}},
                    {'diameter': '4 mm', 'caption': '5'}):
            save(self.revision, FeatureGraph([self.seed], bad))
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                prepare_derive_update(graph, identity, read_derive_source(self.revision))
            self.assertEqual(graph.to_data(), baseline)

    def test_archive_version_history_and_offline_load(self):
        graph, identity = self.insert()
        detached = prepare_derive_break(graph, identity)
        target = self.folder / 'receiver.fcad'
        save(target, detached, {'undo': [graph.to_data()], 'redo': []})
        with ZipFile(target) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], DERIVE_PARAMETER_ARCHIVE)
        self.path.unlink()
        self.revision.unlink()
        with patch('UI.model.derive_solid.read_source_bytes', side_effect=AssertionError('unexpected source read')):
            _, _, _, restored, history = load_snapshot(target, include_feature_graph=True, include_graph_history=True)
        self.assertEqual(restored.parameters, graph.parameters)
        restored_link = FeatureGraph.from_data(history['undo'][0])
        self.assertIn('stock_diameter', linked_parameter_owners(restored_link.features))
        self.assertEqual(restored_link.feature_step(identity).parameters, graph.feature_step(identity).parameters)
        save(target, detached)
        with ZipFile(target) as archive:
            self.assertLess(json.loads(archive.read('manifest.json'))['version'], DERIVE_PARAMETER_ARCHIVE)

    def test_tampered_link_record_rejected_before_kernel_build(self):
        graph, _ = self.insert()
        for mutate in (
            lambda rows: rows[0].update(value='unknown + 1'),
            lambda rows: rows[0].update(alias='diameter'),
            lambda rows: rows.append(dict(rows[0])),
            lambda rows: rows.clear(),
        ):
            data = graph.to_data()
            mutate(data['features'][0]['parameters'][PARAMETER_LINKS])
            with self.assertRaises(ValueError):
                FeatureGraph.from_data(data)

    def test_suppressed_link_reserves_global_parameter(self):
        graph, identity = self.insert()
        suppressed = graph.with_suppression([identity], True)
        self.assertIn('stock_diameter', linked_parameter_owners(suppressed.features))
        with self.assertRaises(ValueError):
            prepare_derive_insert(suppressed, self.source_record, [self.body], [('base', 'stock_diameter')])
        self.assertEqual(suppressed.values_for()['stock_diameter'], graph.values_for()['stock_diameter'])


class SharedSketchParameterTest(SketchSourceFixture, TestCase):
    def setUp(self):
        self.make_source()
        updated = FeatureGraph(self.source_graph.features, source_values())
        save_snapshot(self.source_path, None, [], [], feature_graph=updated)
        revised = FeatureGraph(self.source_graph.features, source_values('3 in', 'C-56'))
        save_snapshot(self.revised_path, None, [], [], feature_graph=revised)

    def test_sketch_derivation_with_parameter_driven_extrusion_and_detachment(self):
        source = read_derive_sketch_source(self.source_path)
        graph, identity = prepare_derive_sketch_insert(self.destination, source, self.profile_step.id,
                                                      [('diameter', 'height')])
        sketch = graph.results[identity]
        from UI.model.ActionManager import ActionManager
        region = self.annulus(sketch)
        extrusion = Feature.create('Dependent solid', 'extrude', {
            'distance': 'height', 'operation': 'new_body', 'along_sketch_normal': True,
            'base_id': graph.latest_solid_id, **ActionManager.profile_selection_parameters(sketch, region),
        }, identity)
        receiver = graph.inserting(len(graph.features), [extrusion])
        area = sketch.profiles[region].area
        self.assertAlmostEqual(receiver.latest_solid.solids()[-1].volume, area * 27.4, places=5)
        updated = prepare_derive_sketch_update(receiver, identity, read_derive_sketch_source(self.revised_path))
        self.assertAlmostEqual(updated.latest_solid.solids()[-1].volume, area * 78.2, places=5)
        self.assertEqual(updated.body_names[extrusion.id], receiver.body_names[extrusion.id])
        local = prepare_derive_sketch_break(updated, identity)
        self.assertEqual(local.feature_step(identity).kind, 'planar_sketch')
        self.assertFalse(linked_parameter_owners(local.features))
        self.assertEqual(local.parameters, updated.parameters)
        self.assertAlmostEqual(local.latest_solid.solids()[-1].volume, area * 78.2, places=5)


class SharedParameterWidgetTest(SharedParameterFixture, TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_select_and_rename_conflicting_destination_with_native_widgets(self):
        dialog = DeriveBodySelectionDialog(self.source_record, 'mm', graph=self.root)
        self.addCleanup(dialog.deleteLater)
        dialog.table.item(0, 0).setCheckState(QtCore.Qt.Checked)
        selection = dialog.parameter_selection
        row = next(i for i, record in enumerate(self.source_record.user_parameters) if record.name == 'diameter')
        selection.table.item(row, 0).setCheckState(QtCore.Qt.Checked)
        self.assertFalse(dialog.insert.isEnabled())
        selection.table.item(row, 2).setText('alias_width')
        self.assertTrue(dialog.insert.isEnabled())
        self.assertEqual(selection.selections(), (('diameter', 'alias_width'),))
        self.assertEqual(dialog.selected(), (self.body,))
        graph, step = prepare_derive_insert(self.root, self.source_record, dialog.selected(), selection.selections())
        newer_source = read_derive_source(self.revision)
        new = prepare_derive_update(graph, step, newer_source)
        review = DeriveUpdateDialog(newer_source, self.source_record.revision,
            [(newer_source.bodies[0], graph.latest_solid.volume)], 'mm',
            parameter_before=graph.feature_step(step).parameters, parameter_after=new.feature_step(step).parameters)
        self.addCleanup(review.deleteLater)
        self.assertEqual(review.parameter_review.item(0, 1).text(), 'alias_width')
        self.assertEqual(review.parameter_review.item(0, 2).text(), '27.4 mm')
        self.assertEqual(review.parameter_review.item(0, 3).text(), '52.8 mm')

    def test_parameter_table_read_only_name_expression_but_local_comments_and_dependencies_editable(self):
        graph, identity = self.insert()
        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        dialog = ParametersDialog(SimpleNamespace(window=window), graph)
        self.addCleanup(dialog.deleteLater)
        row_for = lambda name: next(i for i in range(dialog.table.rowCount()) if dialog.table.item(i, NAME).text() == name)
        row = row_for('stock_diameter')
        self.assertEqual(dialog.table.item(row, NAME).data(LINKED_PARAMETER), 'stock_diameter')
        self.assertFalse(dialog.table.item(row, NAME).flags() & QtCore.Qt.ItemIsEditable)
        self.assertFalse(dialog.table.item(row, EXPRESSION).flags() & QtCore.Qt.ItemIsEditable)
        self.assertTrue(dialog.table.item(row, COMMENT).flags() & QtCore.Qt.ItemIsEditable)
        dialog.table.selectRow(row)
        dialog.remove_selected()
        self.assertEqual(dialog.table.item(row_for('stock_diameter'), NAME).text(), 'stock_diameter')
        self.assertEqual(dialog.parameters, graph.parameters)
        dialog.table.item(row_for('stock_diameter'), COMMENT).setText('Local annotation')
        self.assertEqual(dialog.parameters.annotations['stock_diameter']['comment'], 'Local annotation')
        dialog.table.item(row_for('stock_diameter'), EXPRESSION).setText('10')
        self.assertFalse(dialog.property('parametersValid'))
        dialog.table.item(row_for('stock_diameter'), EXPRESSION).setText(graph.parameters['stock_diameter'])
        self.assertTrue(dialog.property('parametersValid'))


class MaterializedSketchParameterTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / 'source.fcad'
        plane = Feature.create('World', 'datum_plane', {})
        self.sketch = Feature.create('Parametric plate', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': ['width', 0.], 'c': ['width', 'height'],
                       'd': [0., 'height'], 'center': ['width/2', 'height/2']},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']},
                         {'type': 'circle', 'center': 'center', 'radius': 'bore/2'}],
            'constraints': [{'kind': 'horizontal', 'entities': [['a', 'b']]}],
        }, plane.id)
        self.base = FeatureGraph([plane, self.sketch], {'width': '30 mm', 'height': '20 mm', 'bore': '6 mm'})
        save_snapshot(self.path, None, [], [], feature_graph=self.base)

    def test_exact_native_profiles_and_source_radius_constraint_preserved(self):
        import math
        source = read_derive_sketch_source(self.path)
        entry = source.selected(self.sketch.id)
        definition = entry.definition
        self.assertEqual(definition['points']['b'], [30., 0.])
        self.assertEqual(definition['entities'][1]['radius'], 3.)
        self.assertEqual(definition['constraints'][0]['kind'], 'radius')
        self.assertEqual(definition['constraints'][0]['value'], 3.)
        self.assertEqual(entry.profile_keys, self.base.results[self.sketch.id].profile_keys)
        receiver, key = prepare_derive_sketch_insert(FeatureGraph(), source, self.sketch.id, [('bore', 'source_bore')])
        self.assertAlmostEqual(max(f.area for f in receiver.results[key].profiles), 600. - math.pi * 9)
        self.assertEqual(receiver.values_for()['source_bore'], 6.)
        self.assertEqual(receiver.results[key].constraint_status.degrees_of_freedom,
                         self.base.results[self.sketch.id].constraint_status.degrees_of_freedom)
        changed = FeatureGraph(self.base.features, {'width': '40 mm', 'height': '25 mm', 'bore': '10 mm'})
        save_snapshot(self.path, None, [], [], feature_graph=changed)
        advanced = prepare_derive_sketch_update(receiver, key, read_derive_sketch_source(self.path))
        self.assertAlmostEqual(max(f.area for f in advanced.results[key].profiles), 1000. - math.pi * 25)
        self.assertEqual(advanced.results[key].profile_keys, receiver.results[key].profile_keys)
        self.assertEqual(advanced.values_for()['source_bore'], 10.)
        detached = prepare_derive_sketch_break(advanced, key)
        self.assertEqual(detached.feature_step(key).kind, 'planar_sketch')
        self.assertEqual(detached.values_for()['source_bore'], 10.)

    def test_no_guessing_unknown_geometry_or_non_document_reference(self):
        from UI.model.derive_sketch import materialize_derive_definition
        bad = self.sketch.parameters.copy()
        bad['points'] = {**bad['points'], 'b': ['reference_dimension', 0.]}
        with self.assertRaisesRegex(ValueError, 'source user parameters'):
            materialize_derive_definition(bad, self.base.values_for())
        bad = {**self.sketch.parameters, 'links': []}
        with self.assertRaisesRegex(ValueError, 'projected'):
            materialize_derive_definition(bad, self.base.values_for())


class DeriveRevisionLinkGuardTest(TestCase):
    def test_revision_cannot_introduce_a_lost_projection_while_solid_still_rebuilds(self):
        from UI.model.derive_parameters import validate_revision_dependencies

        previous = SimpleNamespace(blocked={}, latest_solid_id='solid',
                                   body_names={'solid': ('body-A',)},
                                   link_issues={'sketch': {'existing': 'Already unresolved'}})
        candidate = SimpleNamespace(blocked={}, latest_solid_id='solid',
                                    body_names={'solid': ('body-A',)},
                                    link_issues={'sketch': {'existing': 'Already unresolved',
                                                            'new': 'Projection target was lost'}})
        with self.assertRaisesRegex(ValueError, 'invalidate linked sketch geometry'):
            validate_revision_dependencies(previous, candidate)
        candidate.link_issues = {'sketch': {'existing': 'Still unresolved'}}
        validate_revision_dependencies(previous, candidate)
        candidate.link_issues = {}
        validate_revision_dependencies(previous, candidate)
        candidate.body_names = {'solid': ('different-body',)}
        with self.assertRaisesRegex(ValueError, 'invalidate a dependent Timeline'):
            validate_revision_dependencies(previous, candidate)
