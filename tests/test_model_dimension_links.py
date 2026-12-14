"""Driving model links retain the source field, not the current Timeline index."""
import json
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import Mock
from zipfile import ZipFile

from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.parameter_table import ParametersDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.model_dimension_links import ALIASES, BINDINGS, add_aliases, bind_edited_fields
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.timeline_dependencies import describe_timeline_dependencies


BOX = 'source-box'
OTHER = 'independent-box'
TARGET = 'dependent-box'


def box(identity, width, *, name=None):
    return Feature(identity, name or identity, 'primitive', {'type': 'box', 'dimensions': [width, 2, 3]})


def linked():
    steps = add_aliases((box(BOX, 'width'), box(OTHER, 2), box(TARGET, 'd0 / 2')),
                        {'width': '1 in'}, {(BOX, 'dimensions:0')})
    return FeatureGraph(bind_edited_fields(steps, {'width': '1 in'}, {TARGET}), {'width': '1 in'})


class ModelDimensionLinksTest(unittest.TestCase):
    def test_real_geometry_rebuilds_and_dependency_is_explicit(self):
        graph = linked()
        self.assertNotIn('d0', graph.parameters)
        self.assertNotIn('d0', graph.values_for(TARGET))
        self.assertEqual(graph.model_dimension_values[BOX]['d0'].dimension, (1, 0))
        self.assertEqual(graph.feature_step(TARGET).parameters[BINDINGS], {'d0': [BOX, 'primitive/box/dimensions:0']})
        self.assertEqual(feature_dependencies(graph.feature_step(TARGET)), {BOX})
        self.assertEqual([item.id for item in graph.deletion_order(BOX)], [BOX, TARGET])
        with self.assertRaisesRegex(ValueError, 'must remain after its source'):
            graph.reordered_range(2, 2, 0)
        summary = describe_timeline_dependencies(graph, BOX)
        self.assertEqual([item.identity for item in summary.consumers], [TARGET])
        self.assertAlmostEqual(graph.results[TARGET].volume, 12.7 * 6)
        self.assertIs(graph.before(TARGET).results[BOX], graph.results[BOX])
        self.assertNotIn(TARGET, graph.before(TARGET).model_dimension_values)

        old_body_names = graph.body_names.copy()
        graph.set_parameters({'width': '2 in'})
        self.assertAlmostEqual(graph.results[TARGET].volume, 25.4 * 6)
        self.assertEqual(graph.body_names, old_body_names)
        bumped = graph.inserting(0, [box('another', 3.)])
        self.assertEqual(bumped.feature_step(BOX).parameters[ALIASES], {'dimensions:0': 'd0'})
        self.assertAlmostEqual(bumped.results[TARGET].volume, 25.4 * 6)
        cached = graph.inserting(len(graph.features), [box('suffix', 3.)])
        self.assertIs(cached.results[BOX], graph.results[BOX])
        self.assertEqual(cached.model_dimension_values, graph.model_dimension_values)

    def test_suppression_and_removal_never_bind_to_another_step(self):
        graph = linked()
        suppressed = graph.with_suppression([BOX], True)
        self.assertIn('d0', suppressed.blocked[TARGET])
        self.assertNotIn(TARGET, suppressed.results)
        self.assertNotIn(BOX, suppressed.model_dimension_values)
        self.assertIsNotNone(suppressed.results[OTHER])
        restored = suppressed.with_suppression([BOX], False)
        self.assertAlmostEqual(restored.results[TARGET].volume, graph.results[TARGET].volume)
        with self.assertRaisesRegex(ValueError, 'model dimension reference'):
            graph.without_features([graph.feature_step(BOX)])
        safe = graph.without_features(graph.deletion_order(BOX))
        self.assertEqual([step.id for step in safe.features], [OTHER])

        source, other, use = graph.features
        replacement = replace(other, parameters={**other.parameters, ALIASES: {'dimensions:0': 'd0'}})
        with self.assertRaisesRegex(ValueError, 'saved earlier operation and field'):
            FeatureGraph([replacement, use], graph.parameters)
        moved_slot = replace(source, parameters={**source.parameters, ALIASES: {'dimensions:1': 'd0'}})
        with self.assertRaisesRegex(ValueError, 'saved earlier operation and field'):
            FeatureGraph([moved_slot, use], graph.parameters)
        with self.assertRaisesRegex(ValueError, 'saved earlier operation and field'):
            FeatureGraph([use, source], graph.parameters)
        with self.assertRaisesRegex(ValueError, 'already in use'):
            suppressed.set_parameters({'width': 20, 'd0': 8})
        with self.assertRaisesRegex(ValueError, 'already in use'):
            graph.set_parameters({'width': 20, 'd0': {'text': 'reserved'}})

    def test_backward_compatibility_collision_and_forward_reference(self):
        legacy = FeatureGraph([box(BOX, 'd0')], {'d0': 7})
        self.assertAlmostEqual(legacy.results[BOX].volume, 42.)
        named = add_aliases(legacy.features, legacy.parameters, {(BOX, 'dimensions:0')})
        self.assertEqual(named[0].parameters[ALIASES], {'dimensions:0': 'd1'})
        before = box(TARGET, 'd1 + 1 mm')
        with self.assertRaisesRegex(ValueError, 'earlier operation'):
            bind_edited_fields([before, *named], legacy.parameters, {TARGET})
        with self.assertRaisesRegex(ValueError, 'does not match'):
            FeatureGraph([*named, before], legacy.parameters)
        revised = bind_edited_fields([*named, before], legacy.parameters, {TARGET})
        self.assertAlmostEqual(FeatureGraph(revised, legacy.parameters).results[TARGET].volume, 48.)
        unit_error = replace(revised[-1], parameters={**revised[-1].parameters, 'dimensions': ['d1 + 2 deg', 2, 3]})
        with self.assertRaisesRegex(ValueError, 'incompatible units'):
            FeatureGraph([*revised[:-1], unit_error], legacy.parameters)

    def test_extrude_distance_uses_linked_value_for_exact_profiles(self):
        from test_multisketch_extrude import design, params

        prefix, first, second, *_ = design()
        operation = Feature.create('Two profile protrusions', 'extrude',
                                   {'profiles': params(prefix, first, second), 'distance': 'd0 / 2'}, first.id)
        steps = add_aliases((box(BOX, 10), *prefix.features, operation), {}, {(BOX, 'dimensions:0')})
        graph = FeatureGraph(bind_edited_fields(steps, {}, {operation.id}))
        self.assertTrue({BOX, first.id, second.id}.issubset(feature_dependencies(graph.feature_step(operation.id))))
        self.assertEqual(sorted(round(body.volume) for body in graph.results[operation.id].solids()), [20, 40])

    def test_direct_conversion_reports_boundary_dimension_consumers_before_freezing(self):
        from UI.model.direct_model_cut import analyze_direct_model_cut, convert_to_direct_model

        graph = linked()
        plan = analyze_direct_model_cut(graph, BOX)
        self.assertFalse(plan.can_convert)
        self.assertEqual([(item.owner_id, item.required_ids) for item in plan.blockers], [(TARGET, (BOX,))])
        with self.assertRaisesRegex(ValueError, TARGET):
            convert_to_direct_model(graph, BOX)
        latent = graph.with_suppression([TARGET], True)
        self.assertFalse(analyze_direct_model_cut(latent, BOX).can_convert)

    def test_snapshot_roundtrips_and_version_covers_history(self):
        graph = linked()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'links.fcad'
            for linked_current in (True, False):
                current = graph if linked_current else FeatureGraph()
                history = None if linked_current else {'undo': [], 'redo': [graph.to_data()]}
                save_snapshot(path, current.latest_solid, [], [], feature_graph=current, graph_history=history)
                with ZipFile(path) as archive:
                    files = {name: archive.read(name) for name in archive.namelist()}
                manifest = json.loads(files['manifest.json'])
                self.assertEqual(manifest['version'], 60)
                self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].to_data(), current.to_data())
                manifest['version'] = 58
                files['manifest.json'] = json.dumps(manifest)
                with ZipFile(path, 'w') as archive:
                    for name, data in files.items():
                        archive.writestr(name, data)
                with self.assertRaisesRegex(ValueError, 'model dimension link version'):
                    load_snapshot(path, include_feature_graph=True)

    def test_native_table_alias_flow_rebuilds_undoes_redoes_and_preserves_on_cancel(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        manager = owner.action_manager = ActionManager(Mock(actors={}))
        manager.display_result = Mock(side_effect=lambda shape, **_: setattr(manager, 'current_part', shape))
        original = FeatureGraph([box(BOX, 10), box(TARGET, 2)])
        manager.install_parametric_graph(original)
        cancelled = ParametersDialog(owner, original)
        cancelled.tabs.setCurrentWidget(cancelled.model_parameters)
        cancelled.model_parameters.table.setCurrentCell(0, 2)
        cancelled.model_parameters.reference_button.click()
        self.assertEqual(cancelled.model_parameters.table.item(0, 6).text(), 'd0')
        cancelled.reject()
        self.assertIs(manager.parametric_graph, original)

        errors = []

        def edit():
            dialog = app.activeModalWidget()
            try:
                panel = dialog.model_parameters
                dialog.tabs.setCurrentWidget(panel)
                table = panel.table
                table.setCurrentCell(0, 2)
                panel.reference_button.click()
                self.assertFalse(panel.reference_button.isEnabled())
                table.item(0, 3).setText('2 cm')
                table.item(3, 3).setText('d0 / 2')
                self.assertEqual(table.item(3, 4).text(), '10')
                self.assertIs(manager.parametric_graph, original)
                dialog.accept()
                self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        QtCore.QTimer.singleShot(0, edit)
        owner.edit_graph_parameters()
        if errors:
            raise errors[0]
        changed = manager.parametric_graph
        self.assertAlmostEqual(changed.results[TARGET].volume, 60.)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), changed.to_data())
