"""One reviewed owned-plane split retains both local pieces and exact stock."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.split_body_dialog import SplitBodyDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_datum_scope import datum_scope_for
from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.component_graph import component_occurrence_projection, root_component_solids
from UI.model.component_split_scope import (
    COMPONENT_SPLIT_ARCHIVE, COMPONENT_SPLIT_SCOPE, component_split_arguments, install_component_split,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.timeline_component_scope import timeline_components
from test_component_combine_scope import stock_with_owner
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def split_fixture():
    graph, owner, foreign, names = stock_with_owner()
    occurrence = owner.parameters['occurrence_id']
    select = next(record for _, record in active_extrude_targets(graph, occurrence) if record['body'] == names[1])
    local = Feature.create('Owned midplane', 'datum_plane', {
        'method': 'offset', 'references': [{'kind': 'plane', 'origin': [0, 0, 0], 'normal': [1, 0, 0]}],
        'offset': 3., **datum_scope_for(graph, occurrence),
    })
    foreign_plane = Feature.create('Unowned midplane', 'datum_plane', local.parameters | {
        'component_datum_scope': {'component': foreign.id, 'occurrence': foreign.parameters['occurrence_id']},
    })
    built = graph.inserting(len(graph.features), [local, foreign_plane])
    return built, owner, foreign, names, select, local, foreign_plane


def make_split(graph, select, plane, offset=0., normal=(1, 0, 0)):
    return Feature.create('Owned Split', 'split_body', component_split_arguments(select, plane, offset, normal),
                          graph.latest_solid_id)


class ActiveComponentSplitTest(TestCase):
    def test_exact_plane_pieces_both_owned_original_lineage_neighbors_and_material(self):
        graph, owner, foreign, names, select, local, _ = split_fixture()
        graph = graph.edit_body_material([1], {'name': 'Tool steel', 'density_kg_m3': 7850})
        step = make_split(graph, select, {'kind': 'plane', 'feature_id': local.id})
        output = install_component_split(graph, step, select)
        piece = f'body:{step.id}:cell:p'
        self.assertEqual(feature_dependencies(step), {graph.latest_solid_id, owner.id, local.id})
        self.assertEqual(output.body_names[step.id], (*names[:2], piece, *names[2:]))
        self.assertEqual(output.reviewed_touched[step.id], (names[1],))
        self.assertEqual([round(s.volume) for s in output.latest_solid.solids()], [8, 72, 120, 144, 64])
        self.assertTrue(output.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assertTrue(output.latest_solid.solids()[3].is_same(graph.latest_solid.solids()[2]))
        self.assertEqual(output.body_material(1), output.body_material(2))
        ownership = component_occurrence_projection(output)[2]
        self.assertEqual(ownership[names[1]], select['occurrence'])
        self.assertEqual(ownership[piece], select['occurrence'])
        self.assertEqual(ownership[names[0]], foreign.parameters['occurrence_id'])
        _, listed = root_component_solids(output, select['occurrence'])
        self.assertEqual({name for _, name in listed}, {*names[1:], piece})
        self.assertEqual(timeline_components(output).affiliations[step.id].occurrences, (select['occurrence'],))

    def test_foreign_tool_and_target_invalid_or_reversed_plane_are_rejected(self):
        graph, _, _, names, record, local, foreign_plane = split_fixture()
        before = graph.to_data()
        for candidate, selection, offset, normal, reason in (
            (record, {'kind': 'plane', 'feature_id': foreign_plane.id}, 0, (1, 0, 0), 'construction plane owned'),
            ({**record, 'body': names[0]}, {'kind': 'plane', 'feature_id': local.id}, 0, (1, 0, 0), 'belongs'),
            (record, {'kind': 'plane', 'feature_id': local.id}, 0, (-1, 0, 0), 'reversed'),
            (record, {'kind': 'plane', 'feature_id': local.id}, 8, (1, 0, 0), 'interior'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                install_component_split(graph, make_split(graph, candidate, selection, offset, normal), candidate)
        self.assertEqual(graph.to_data(), before)

    def test_archive_roundtrip_and_tool_suppression_propagate(self):
        graph, _, _, names, record, local, _ = split_fixture()
        step = make_split(graph, record, {'kind': 'plane', 'feature_id': local.id}, 1)
        result = install_component_split(graph, step, record)
        with TemporaryDirectory() as folder:
            path = Path(folder, 'owned-split.fcad')
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), COMPONENT_SPLIT_ARCHIVE)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(step.id), step)
        self.assertEqual(loaded.body_names[step.id], result.body_names[step.id])
        self.assertAlmostEqual(loaded.latest_solid.solids()[1].volume, 96.)
        suppressed = loaded.with_suppression([local.id], True)
        self.assertIn(step.id, suppressed.blocked)
        self.assertIn(loaded.features[-1].id, suppressed.blocked)
        self.assertEqual(suppressed.body_names[suppressed.latest_solid_id], names)


class ActiveComponentSplitViewportTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_owned_planes_are_the_only_saved_tools_and_root_editor_preserves_both_slots(self):
        graph, _, _, _, record, owned, foreign = split_fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = record['occurrence']
        dialog = SplitBodyDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        labels = [dialog.plane.itemData(i) for i in range(dialog.plane.count())]
        self.assertIn({'kind': 'plane', 'feature_id': owned.id}, labels)
        self.assertNotIn({'kind': 'plane', 'feature_id': foreign.id}, labels)
        self.assertNotIn('face', labels)
        dialog.target = 1
        dialog.pick_mode = None
        index = labels.index({'kind': 'plane', 'feature_id': owned.id})
        dialog.plane.setCurrentIndex(index)
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        result, split = dialog.candidate, dialog.candidate.features[-2]
        self.assertEqual(split.parameters[COMPONENT_SPLIT_SCOPE], record)
        dialog.reject()
        manager.install_parametric_graph(result, component_new_body=True)
        manager.active_component_occurrence = None
        editor = SplitBodyDialog(manager, editing=split)
        self.addCleanup(dispose_viewport_test_widget, editor)
        self.assertIsNotNone(editor.result_shape, editor.message.text())
        self.assertFalse(editor.body_button.isEnabled())
        editor.offset.setValue(1.)
        editor.update_preview()
        self.assertEqual(editor.candidate.body_names[split.id], result.body_names[split.id])
        self.assertAlmostEqual(editor.result_shape.solids()[1].volume, 96.)
        editor.reject()
