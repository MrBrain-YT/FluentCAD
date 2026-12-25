"""Rebase named sketches without moving their exact extrusion-face intersections."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_redefine_exact_round_pairs as round_checks
from test_exact_composed_extruded_section import live_faces
from test_exact_extruded_face_intersection import face_graph
from test_exact_reduced_extruded_section import registered_faces
from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.exact_affine_sketch_section import (
    EXACT_COMPOSED_EXTRUDED_SECTION, EXACT_EXTRUDED_FACE_SECTION, EXACT_REDUCED_EXTRUDED_SECTION,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import make_face_pair_intersection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import (
    compatible_redefine_later_datums, compatible_redefine_origin_supports, compatible_redefine_planes,
    redefine_sketch_plane, redefine_sketch_plane_from_later_datum,
)
from UI.model.snapshot import load_snapshot, save_snapshot


CASES = ((face_graph, EXACT_EXTRUDED_FACE_SECTION, 1),
         (live_faces, EXACT_COMPOSED_EXTRUDED_SECTION, 2),
         (registered_faces, EXACT_REDUCED_EXTRUDED_SECTION, 1))


def datum(name, origin, normal):
    return Feature.create(name, 'datum_plane', {'origin': origin, 'normal': normal})


def design(fixture, mode):
    graph, a, b, receiver = fixture()
    recipe, exact = make_face_pair_intersection(
        a.id, graph.results[a.id], None, 0, b.id, graph.results[b.id], None, 0,
        exact_extruded=True, preserve_exact_extruded=mode,
    )
    tilt = datum('Наклонная плоскость', [10., 4., 7.], [.2, 0., 1.])
    later = datum('Поздняя плоскость', [-4., 0., 10.], [0., .3, 1.])
    raised = datum('Поднятая плоскость', [0., 0., 16.], [0., 0., 1.])
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(index, [tilt, raised])
    graph = graph.inserting(len(graph.features), [later])
    graph.edit(receiver.id, parameters={
        'points': {'p': [11., 0.]},
        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
        'links': [recipe],
    })
    return graph, (a, b), receiver, tilt, raised, later, recipe, exact


class RedefineExactExtrudedPairTest(TestCase):
    assert_same_directed_edges = round_checks.RedefineExactRoundPairsTest.assert_same_directed_edges

    def test_exact_branches_keep_world_direction_and_never_become_profile_edges(self):
        for fixture, mode, count in CASES:
            with self.subTest(mode=mode):
                graph, supports, receiver, tilt, raised, later, recipe, exact = design(fixture, mode)
                self.assertEqual(recipe['direction_mode'], mode)
                self.assertEqual(len(exact.edges), count)
                before = graph.to_data()
                original = graph.results[receiver.id]
                names = tuple(name for name, _ in exact.edges)
                choices = compatible_redefine_planes(graph, receiver.id, allow_reorient=True)
                self.assertTrue({tilt.id, raised.id} <= {choice.identifier for choice in choices})
                self.assertNotIn(later.id, {choice.identifier for choice in choices})
                for target in (tilt, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    self.assertEqual(plan.fixed_live_curves, names)
                    moved = plan.graph.results[receiver.id]
                    self.assertEqual(moved.reference_section_curves, set(names))
                    self.assertFalse(moved.unresolved_section_curves)
                    self.assertEqual(moved.profile_keys, original.profile_keys)
                    self.assertEqual(len(moved.profiles), 1)
                    self.assertAlmostEqual(moved.profiles[0].area, math.pi * 1.5**2, places=8)
                    self.assertEqual(plan.graph.feature_step(receiver.id).input_id, target.id)
                    self.assertEqual(set(feature_dependencies(plan.graph.feature_step(receiver.id))),
                                     {target.id, *(support.id for support in supports)})
                    self.assertEqual(plan.graph.feature_step(receiver.id).parameters['links'],
                                     graph.feature_step(receiver.id).parameters['links'])
                    self.assert_same_directed_edges(original.linked_edges, moved.linked_edges)
                self.assertEqual(graph.to_data(), before)

    def test_extrusion_length_edit_blocks_stale_reference_after_reopen_then_restores_it(self):
        graph, _, receiver, tilt, raised, _, recipe, exact = design(*CASES[0][:2])
        plan = redefine_sketch_plane(graph, receiver.id, tilt.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact moved receiving sketch.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        previous = opened.results[receiver.id]
        self.assertEqual(opened.to_data(), plan.graph.to_data())
        self.assert_same_directed_edges(plan.graph.results[receiver.id].linked_edges, previous.linked_edges)
        opened.set_parameters({**opened.parameters, 'travel': 8.})
        unresolved = opened.results[receiver.id]
        names = {name for name, _ in exact.edges}
        self.assertEqual(unresolved.unresolved_section_curves, names)
        self.assertEqual(unresolved.profile_keys, previous.profile_keys)
        self.assertFalse(names & dict(named_surface_projection_curves(unresolved)).keys())
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, recipe['id'])
        invalid = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assertEqual(opened.to_data(), invalid)
        opened.set_parameters({**opened.parameters, 'travel': 16.})
        self.assertFalse(opened.results[receiver.id].unresolved_section_curves)
        restored = redefine_sketch_plane(opened, receiver.id, raised.id, allow_reorient=True)
        self.assert_same_directed_edges(previous.linked_edges, restored.graph.results[receiver.id].linked_edges)

    def test_live_sections_do_not_enable_inserted_or_later_support_routes(self):
        graph, _, receiver, tilt, _, later, _, _ = design(*CASES[2][:2])
        initial = graph.to_data()
        self.assertFalse(compatible_redefine_origin_supports(graph, receiver.id))
        self.assertFalse(compatible_redefine_later_datums(graph, receiver.id, allow_reorient=True))
        with self.assertRaisesRegex(ValueError, 'spatial|earlier'):
            redefine_sketch_plane_from_later_datum(graph, receiver.id, later.id, allow_reorient=True)
        with self.assertRaisesRegex(ValueError, 'spatial'):
            redefine_sketch_plane(graph, receiver.id, tilt.id, allow_reorient=True, _direct_earlier_datum=False)
        self.assertEqual(graph.to_data(), initial)

    def test_russian_redefine_preview_cancels_then_applies_with_one_global_undo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, receiver, tilt, _, _, _, exact = design(*CASES[1][:2])
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.report_status = lambda _message: None
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        manager.install_parametric_graph(graph)
        plotter.view_isometric()
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        baseline = graph.to_data()
        seen = []

        def choose(dialog):
            def inspect():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(tilt.id))
                seen.append((dialog.plan, dialog.confirm.isEnabled(), dialog.review_label.text(),
                             manager.parametric_graph.to_data(), plotter.camera_position))
                if len(seen) == 1 or dialog.plan is None:
                    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
                else:
                    dialog.confirm.click()
            QtCore.QTimer.singleShot(0, inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertFalse(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertTrue(owner.redefine_project_sketch_plane(receiver.id))
        self.assertEqual(len(seen), 2)
        for plan, enabled, message, original, view in seen:
            self.assertTrue(enabled, message)
            self.assertIn("Связанные пространственные кривые останутся", message)
            self.assertEqual(plan.fixed_live_curves, tuple(name for name, _ in exact.edges))
            self.assertEqual(original, baseline)
            self.assertEqual(view, camera)
        self.assertEqual(manager.parametric_graph.feature_step(receiver.id).input_id, tilt.id)
        self.assert_same_directed_edges(graph.results[receiver.id].linked_edges,
                                        manager.parametric_graph.results[receiver.id].linked_edges)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
        self.assertFalse(manager.undo_solid())
