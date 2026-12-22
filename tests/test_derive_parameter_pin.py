"""Non-geometric parameter-only native Derive, revision proof and UI."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
import json

from PySide6 import QtCore, QtWidgets

from UI.main.derive_parameter_pin_commands import ParameterPinRevisionDialog, ParameterPinSelectionDialog
from UI.model.derive_parameter_pin import (
    ParameterPin, prepare_parameter_pin, prepare_parameter_pin_break, prepare_parameter_pin_revision,
    read_parameter_source,
)
from UI.model.derive_parameters import PARAMETER_PIN_KIND, linked_parameter_owners
from UI.model.derive_solid import read_derive_source
from UI.model.derive_sketch import read_derive_sketch_source
from UI.model.external_component import read_external_revision
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin
from UI.model.snapshot import load_snapshot, save_snapshot


def save(path, graph, history=None):
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph, graph_history=history)


class ParameterPinFixture:
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.source = self.folder / 'source.fcad'
        self.revision = self.folder / 'revision' / self.source.name
        self.revision.parent.mkdir()
        self.datum = Feature.create('Source witness', 'datum_plane', {})
        self.source_graph = FeatureGraph([self.datum], {
            'base': '1 in', 'width': 'base + 2 mm', 'label': {'text': 'A'}
        })
        save(self.source, self.source_graph)
        self.revision_graph = FeatureGraph([self.datum], {
            'base': '2 in', 'width': 'base + 2 mm', 'label': {'text': 'B'}
        })
        save(self.revision, self.revision_graph)

    def pin(self, destination=None):
        return prepare_parameter_pin(destination if destination is not None else FeatureGraph(),
                                     read_parameter_source(self.source),
                                     [('width', 'stock_width'), ('label', 'stock_label')])


class ParameterPinModelTest(ParameterPinFixture, TestCase):
    def test_native_non_geometric_link_then_local_geometry_and_update(self):
        graph, identity = self.pin()
        self.assertIsNone(graph.latest_solid)
        self.assertIsInstance(graph.results[identity], ParameterPin)
        self.assertEqual(graph.results[identity].aliases, ('stock_width', 'stock_label'))
        self.assertEqual(graph.features[0].kind, PARAMETER_PIN_KIND)
        self.assertEqual(set(graph.parameters), {'stock_width', 'stock_label'})
        self.assertAlmostEqual(graph.values_for()['stock_width'], 27.4)
        self.assertNotIn(str(self.source), json.dumps(graph.to_data()))
        solid = Feature.create('Local plate', 'primitive', {
            'type': 'box', 'dimensions': ['stock_width', 2, 1],
        })
        destination = graph.inserting(len(graph.features), [solid])
        self.assertAlmostEqual(destination.latest_solid.volume, 54.8)
        updated = prepare_parameter_pin_revision(destination, identity, read_parameter_source(self.revision))
        self.assertAlmostEqual(updated.latest_solid.volume, 105.6)
        self.assertEqual(updated.text_parameters()['stock_label'], 'B')
        self.assertEqual(updated.body_names[solid.id], destination.body_names[solid.id])
        self.assertEqual(destination.text_parameters()['stock_label'], 'A')
        local = prepare_parameter_pin_break(updated, identity)
        self.assertNotIn(identity, local.results)
        self.assertIsNone(local.feature_step(identity))
        self.assertFalse(linked_parameter_owners(local.features))
        self.assertAlmostEqual(local.latest_solid.volume, updated.latest_solid.volume)
        parameters = local.parameters
        parameters['stock_width'] = '8 mm'
        local.set_parameters(parameters)
        self.assertAlmostEqual(local.latest_solid.volume, 16)

    def test_unrelated_file_with_the_same_basename_and_parameters_rejected(self):
        graph, identity = self.pin()
        before = graph.to_data()
        unrelated = FeatureGraph([Feature.create('Unrelated witness', 'datum_plane', {})],
                                 self.revision_graph.parameters)
        save(self.revision, unrelated)
        with self.assertRaisesRegex(ValueError, 'original native source feature'):
            prepare_parameter_pin_revision(graph, identity, read_parameter_source(self.revision))
        self.assertEqual(graph.to_data(), before)

    def test_invalid_source_and_nested_links_not_followed(self):
        graph, identity = self.pin()
        path = self.folder / 'nested.fcad'
        solid = Feature.create('Local solid', 'primitive', {'type': 'box', 'dimensions': [1, 2, 3]})
        graph = graph.inserting(len(graph.features), [solid])
        save(path, graph)
        for reader in (read_parameter_source, read_derive_source, read_derive_sketch_source, read_external_revision):
            with self.subTest(reader=reader), self.assertRaises(ValueError):
                reader(path)
        with self.assertRaises(ValueError):
            read_parameter_source(self.source, self.source)
        save(self.revision, FeatureGraph([], self.revision_graph.parameters))
        with self.assertRaisesRegex(ValueError, 'active native feature'):
            read_parameter_source(self.revision)

    def test_reject_invalid_geometry_rebuild_on_revision(self):
        graph, identity = self.pin()
        solid = Feature.create('Local plate', 'primitive', {
            'type': 'box', 'dimensions': ['stock_width - 20 mm', 2, 1],
        })
        destination = graph.inserting(len(graph.features), [solid])
        before = destination.to_data()
        bad = FeatureGraph([self.datum], {'width': '10 mm', 'label': {'text': 'bad'}})
        save(self.revision, bad)
        with self.assertRaises(ValueError):
            prepare_parameter_pin_revision(destination, identity, read_parameter_source(self.revision))
        self.assertEqual(destination.to_data(), before)

    def test_version_offline_and_portable_pin_even_with_no_solids(self):
        graph, identity = self.pin()
        path = self.folder / 'destination.fcad'
        save(path, graph)
        with ZipFile(path) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 332)
        review = review_export(path)
        pin, = review.pins
        self.assertEqual(pin.name, self.source.name)
        package = export_package(review, {pin: (self.source, validate_pin(self.source, pin))},
                                 self.folder / 'destination.fcadpack')
        dest = unpack_package(review_import(package), self.folder)
        self.source.unlink()
        with patch('UI.model.derive_parameter_pin.read_source_bytes', side_effect=AssertionError('unexpected source')):
            _, _, _, loaded = load_snapshot(dest, include_feature_graph=True)
        self.assertEqual(loaded.feature_step(identity), graph.feature_step(identity))
        self.assertIsNone(loaded.latest_solid)
        self.assertEqual(loaded.parameters, graph.parameters)
        local = prepare_parameter_pin_break(graph, identity)
        save(path, local, {'undo': [graph.to_data()], 'redo': []})
        with ZipFile(path) as archive:
            self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 332)

    def test_invalid_serialized_witness_and_missing_parameter_metadata(self):
        graph, identity = self.pin()
        for mutator in (lambda args: args.update(witness=['missing']),
                        lambda args: args.pop('parameter_links'),
                        lambda args: args.update(revision='invalid')):
            data = graph.to_data()
            mutator(data['features'][0]['parameters'])
            with self.assertRaises(ValueError):
                FeatureGraph.from_data(data)

    def test_suppression_keeps_global_parameter_link_readonly(self):
        graph, identity = self.pin()
        hidden = graph.with_suppression([identity], True)
        self.assertNotIn(identity, hidden.results)
        self.assertEqual(hidden.parameters, graph.parameters)
        edited = hidden.parameters
        edited['stock_width'] = '12 mm'
        with self.assertRaisesRegex(ValueError, 'read-only'):
            hidden.set_parameters(edited)


class ParameterPinWidgetTest(ParameterPinFixture, TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_selection_validation_and_revision_review(self):
        source = read_parameter_source(self.source)
        local = FeatureGraph([], {'width': '3 mm'})
        dialog = ParameterPinSelectionDialog(source, local)
        self.addCleanup(dialog.deleteLater)
        button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(button.isEnabled())
        row = next(i for i, record in enumerate(source.user_parameters) if record.name == 'width')
        dialog.selection.table.item(row, 0).setCheckState(QtCore.Qt.Checked)
        self.assertFalse(button.isEnabled())
        dialog.selection.table.item(row, 2).setText('derived_width')
        self.assertTrue(button.isEnabled())
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        graph, identity = prepare_parameter_pin(local, source, dialog.selection.selections())
        newer = prepare_parameter_pin_revision(graph, identity, read_parameter_source(self.revision))
        review = ParameterPinRevisionDialog(graph.feature_step(identity).parameters, newer.feature_step(identity).parameters)
        self.addCleanup(review.deleteLater)
        self.assertEqual(review.table.item(0, 1).text(), 'derived_width')
        self.assertEqual(review.table.item(0, 2).text(), '27.4 mm')
        self.assertEqual(review.table.item(0, 3).text(), '52.8 mm')
        review.reject()
        self.assertEqual(graph.values_for()['derived_width'], 27.4)


class ParameterPinCommandTest(ParameterPinFixture, TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        super().setUp()
        from unittest.mock import Mock
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.model_browser import ModelBrowser
        from UI.model.ActionManager import ActionManager

        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.documents = Mock(current=Mock(path=None))
        self.browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(self.browser)
        self.manager = owner.action_manager = ActionManager(scene)
        self.manager.timeline_callback = lambda: self.browser.refresh(self.manager)

    def invoke(self, command, dialog_type, *, path=None, accept=True, mutate_source=False):
        seen = []

        def respond():
            dialog = self.app.activeModalWidget()
            seen.append(type(dialog))
            if not isinstance(dialog, dialog_type):
                if dialog is not None:
                    dialog.reject()
                return
            if isinstance(dialog, ParameterPinSelectionDialog):
                row = next(i for i, record in enumerate(dialog.selection.source.user_parameters)
                           if record.name == 'width')
                dialog.selection.table.item(row,0).setCheckState(QtCore.Qt.Checked)
                dialog.selection.table.item(row,2).setText('local_width')
            if mutate_source:
                save(path or self.source, self.revision_graph)
            selected = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
            if isinstance(dialog, QtWidgets.QMessageBox):
                dialog.button(QtWidgets.QMessageBox.Ok if accept else QtWidgets.QMessageBox.Cancel).click()
            elif dialog.buttons.button(selected).isEnabled():
                dialog.buttons.button(selected).click()
            else:
                dialog.reject()

        timer = QtCore.QTimer(singleShot=True)
        timer.timeout.connect(respond)
        timer.start(0)
        try:
            with patch('PySide6.QtWidgets.QFileDialog.getOpenFileName', return_value=(str(path or self.source), '')):
                result = self.owner.run_browser_command(command)
        finally:
            timer.stop()
        self.assertEqual(seen, [dialog_type], self.owner.report_status.call_args_list)
        return result

    def test_insert_cancel_update_break_undo_and_stale_file(self):
        self.assertFalse(self.invoke('insert_derived_parameters', ParameterPinSelectionDialog, accept=False))
        self.assertIsNone(self.manager.parametric_graph)
        self.assertFalse(self.invoke('insert_derived_parameters', ParameterPinSelectionDialog, mutate_source=True))
        self.assertIsNone(self.manager.parametric_graph)
        save(self.source, self.source_graph)
        self.assertTrue(self.invoke('insert_derived_parameters', ParameterPinSelectionDialog))
        graph = self.manager.parametric_graph
        identity = graph.features[0].id
        self.assertEqual(graph.values_for()['local_width'], 27.4)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.owner.can_edit_feature(graph.features[0]))
        self.assertFalse(self.invoke(f'derive_parameters:update:{identity}', ParameterPinRevisionDialog,
                                     path=self.revision, accept=False))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertTrue(self.invoke(f'derive_parameters:update:{identity}', ParameterPinRevisionDialog,
                                    path=self.revision))
        self.assertEqual(self.manager.parametric_graph.values_for()['local_width'], 52.8)
        self.assertTrue(self.invoke(f'derive_parameters:detach:{identity}', QtWidgets.QMessageBox))
        self.assertFalse(linked_parameter_owners(self.manager.parametric_graph.features))
        self.assertTrue(self.manager.undo_solid())
        self.assertIn('local_width', linked_parameter_owners(self.manager.parametric_graph.features))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.values_for()['local_width'], 27.4)


class ParameterPinDirectConversionTest(ParameterPinFixture, TestCase):
    def stock(self):
        return Feature.create('Original stock','primitive',{
            'type':'box','dimensions':[2.,3.,4.],'position':[100.,0.,0.],
        })

    def test_prefix_conversion_does_not_silently_detach_pinned_parameter_owner(self):
        from UI.model.direct_model_cut import analyze_direct_model_cut,convert_to_direct_model

        graph,identity=self.pin()
        seed=self.stock()
        dependent=replace(seed,parameters={**seed.parameters,'dimensions':['stock_width',3.,4.]})
        model=graph.inserting(len(graph.features),[dependent])
        baseline=model.to_data()
        self.assertAlmostEqual(model.latest_solid.volume,27.4*3*4)
        for action in (analyze_direct_model_cut,convert_to_direct_model):
            with self.assertRaisesRegex(ValueError,'Break the reviewed Derive parameter links'):
                action(model,dependent.id)
            self.assertEqual(model.to_data(),baseline)
        detached=prepare_parameter_pin_break(model,identity)
        direct=convert_to_direct_model(detached,dependent.id)
        self.assertEqual(direct.feature_step(dependent.id).kind,'frozen_body')
        self.assertAlmostEqual(direct.latest_solid.volume,model.latest_solid.volume)
        self.assertEqual(direct.values_for()['stock_width'],27.4)
        self.assertFalse(linked_parameter_owners(direct.features))

    def test_later_pin_survives_prefix_conversion_and_remains_updatable(self):
        from UI.model.direct_model_cut import convert_to_direct_model
        from UI.model.design_intent import PART_DESIGN

        seed=self.stock()
        baseline=FeatureGraph([seed],design_intent=PART_DESIGN)
        model,identity=self.pin(baseline)
        after=convert_to_direct_model(model,seed.id)
        self.assertEqual(after.design_intent,PART_DESIGN)
        self.assertEqual(after.feature_step(seed.id).kind,'frozen_body')
        self.assertEqual(after.feature_step(identity),model.feature_step(identity))
        self.assertEqual(after.results[identity],model.results[identity])
        self.assertIn('stock_width',linked_parameter_owners(after.features))
        refreshed=prepare_parameter_pin_revision(after,identity,read_parameter_source(self.revision))
        self.assertEqual(refreshed.values_for()['stock_width'],52.8)
        self.assertAlmostEqual(refreshed.latest_solid.volume,baseline.latest_solid.volume)
