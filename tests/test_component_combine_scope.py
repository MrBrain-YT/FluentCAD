"""Ownership, exact body accounting, archive replay and real Combine selection."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.combine_dialog import CombineDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_combine_scope import (
    COMPONENT_COMBINE_ARCHIVE, COMPONENT_COMBINE_SCOPE, pack_component_combine,
)
from UI.model.component_graph import (
    COMPONENT_SCOPED_SOLID_TOOLS, component_occurrence_projection, new_component_parameters,
)
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def stock_with_owner(neighbor_x=40):
    bodies = tuple(cad.Solid.make_box(*size, plane=cad.Plane(origin=origin)) for size, origin in (
        ((2, 2, 2), (neighbor_x, 0, 0)),
        ((8, 6, 4), (0, 0, 0)),
        ((6, 6, 4), (4, 0, 0)),
        ((4, 4, 4), (20, 0, 0)),
    ))
    base = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part(bodies))})
    graph = FeatureGraph([base])
    names = graph.body_names[base.id]
    owner = Feature.create('Tooling', 'component_create', new_component_parameters('Tooling'))
    foreign = Feature.create('Other', 'component_create', new_component_parameters('Other'))
    assignments = (
        Feature.create('Owned stock', 'component_assign', {'body_ids': list(names[1:]), 'destination': owner.id}, base.id),
        Feature.create('Neighbor stock', 'component_assign', {'body_ids': [names[0]], 'destination': foreign.id}, base.id),
    )
    return graph.inserting(1, [owner, foreign, *assignments]), owner, foreign, names


def combine_step(graph, owner, names, operation='cut', keep=False, tools=None):
    return Feature.create('Scoped Combine', 'combine', pack_component_combine(
        owner.id, owner.parameters['occurrence_id'], names[1], tools or [names[2]], operation, keep,
    ), graph.latest_solid_id)


class ActiveComponentCombineTest(TestCase):
    def test_exact_join_cut_intersect_keep_and_consume(self):
        graph, owner, foreign, names = stock_with_owner()
        member = owner.parameters['occurrence_id']
        for operation, volume in (('join', 240), ('cut', 96), ('intersect', 96)):
            for keep in (False, True):
                with self.subTest(operation=operation, keep=keep):
                    step = combine_step(graph, owner, names, operation, keep)
                    result = graph.inserting(len(graph.features), [step])
                    solid = result.latest_solid.solids()
                    self.assertIn(owner.id, feature_dependencies(step))
                    self.assertEqual(result.body_names[step.id], names if keep else (names[0], names[1], names[3]))
                    self.assertEqual(result.reviewed_touched[step.id], (names[1],) if keep else names[1:3])
                    self.assertAlmostEqual(solid[1].volume, volume, places=6)
                    self.assertTrue(solid[0].is_same(graph.latest_solid.solids()[0]))
                    self.assertTrue(solid[-1].is_same(graph.latest_solid.solids()[-1]))
                    if keep:
                        self.assertTrue(solid[2].is_same(graph.latest_solid.solids()[2]))
                    ownership = component_occurrence_projection(result)[2]
                    self.assertEqual(ownership[names[1]], member)
                    self.assertEqual(ownership[names[0]], foreign.parameters['occurrence_id'])

    def test_foreign_tool_owner_change_and_no_contact_fail_without_modifying_input(self):
        graph, owner, foreign, names = stock_with_owner()
        before = graph.to_data()
        normal = combine_step(graph, owner, names)
        for step, expected in (
            (combine_step(graph, owner, names, tools=[names[0]]), 'same component'),
            (combine_step(graph, owner, names, tools=[names[2], names[3]]), 'must intersect'),
            (replace(normal, parameters={**normal.parameters, COMPONENT_COMBINE_SCOPE:
                     {**normal.parameters[COMPONENT_COMBINE_SCOPE], 'component': foreign.id}}), 'owner changed'),
            (replace(normal, parameters={**normal.parameters, 'tools': [names[1]]}), 'distinct owned'),
        ):
            with self.subTest(error=expected), self.assertRaisesRegex(ValueError, expected):
                graph.inserting(len(graph.features), [step])
        self.assertEqual(graph.to_data(), before)

    def test_join_refuses_extension_into_foreign_body(self):
        graph, owner, _, names = stock_with_owner(9)
        with self.assertRaisesRegex(ValueError, 'overlap another unreviewed body'):
            graph.inserting(len(graph.features), [combine_step(graph, owner, names, 'join')])

    def test_current_prefix_ownership_not_later_state(self):
        graph, owner, foreign, names = stock_with_owner()
        step = combine_step(graph, owner, names, keep=True)
        assignment = Feature.create('Move tool to another component', 'component_assign', {
            'body_ids': [names[2]], 'destination': foreign.id,
        }, graph.latest_solid_id)
        moved = graph.inserting(len(graph.features), [assignment])
        with self.assertRaisesRegex(ValueError, 'same component'):
            moved.inserting(len(moved.features), [step])
        applied = graph.inserting(len(graph.features), [step])
        moved_later = applied.inserting(len(applied.features), [replace(assignment, input_id=step.id)])
        self.assertEqual(moved_later.body_names[step.id], names)
        self.assertEqual(component_occurrence_projection(moved_later)[2][names[2]], foreign.parameters['occurrence_id'])

    def test_archive_roundtrip_exact_unrelated_geometry_and_owned_recipe(self):
        graph, owner, _, names = stock_with_owner()
        step = combine_step(graph, owner, names)
        output = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            path = Path(folder, 'component-combine.fcad')
            save_snapshot(path, output.latest_solid, [], [], feature_graph=output,
                          graph_history={'undo': [graph.to_data()], 'redo': []})
            self.assertEqual(archive_version(path), COMPONENT_COMBINE_ARCHIVE)
            loaded, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)[-2:]
        self.assertEqual(loaded.feature_step(step.id), step)
        self.assertEqual(loaded.body_names[step.id], output.body_names[step.id])
        self.assertEqual(history['undo'], [graph.to_data()])
        self.assertAlmostEqual(loaded.latest_solid.solids()[1].volume, 96.)


class ActiveComponentCombineViewportTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_real_picker_filters_foreign_stock_and_preview_reopens_from_root(self):
        graph, owner, _, names = stock_with_owner()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = owner.parameters['occurrence_id']
        dialog = CombineDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertIn('combine', COMPONENT_SCOPED_SOLID_TOOLS)
        self.assertEqual(dialog.owned_indices, frozenset((1, 2, 3)))

        def pick(index):
            face = graph.latest_solid.solids()[index].faces()[0]
            face_index = next(i for i, item in enumerate(graph.latest_solid.faces()) if face.is_same(item))
            with patch.object(manager, '_get_face_under_mouse', return_value=(face_index, None)):
                dialog.scene_click()

        dialog.pick_mode = 'target'
        pick(0)
        self.assertIsNone(dialog.target)
        self.assertIn('owned', dialog.message.text())
        pick(1)
        self.assertEqual(dialog.target, 1)
        self.assertEqual(dialog.pick_mode, 'tools')
        pick(0)
        self.assertEqual(dialog.tools, set())
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        pick(2)
        self.assertEqual(dialog.tools, {2})
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertTrue(dialog.new_component.isHidden())
        self.assertIs(manager.parametric_graph, graph)
        result = dialog.candidate
        installed = result.feature_step(result.latest_solid_id)
        self.assertEqual(installed.parameters[COMPONENT_COMBINE_SCOPE]['body'], names[1])
        dialog.reject()
        manager.install_parametric_graph(result, component_new_body=True)
        manager.active_component_occurrence = None
        edit = CombineDialog(manager, feature_id=installed.id)
        self.addCleanup(dispose_viewport_test_widget, edit)
        self.assertIsNotNone(edit.result_shape, edit.message.text())
        self.assertEqual(edit.owned_indices, dialog.owned_indices)
        edit.reject()
        self.assertTrue(manager.undo_solid())
