"""Rebase only the receiving frame of exact support-relative spline crossings."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.model.exact_spline_spline_section import (
    EXACT_SPLINE_SPLINE_MIXED, EXACT_SPLINE_SPLINE_SECTION, EXACT_SPLINE_SPLINE_U_SEAM,
    EXACT_SPLINE_SPLINE_V_SEAM, EXACT_SPLINE_SPLINE_V_SECTION, EXACT_WEIGHTED_SPLINE_SPLINE_U,
    EXACT_WEIGHTED_SPLINE_SPLINE_V, SPLINE_SPLINE_SECTION_MODES,
    DISTINCT_WEIGHT_SPLINE_MODES, EXACT_DISTINCT_WEIGHT_SPLINE_V, MIXED_WEIGHT_SPLINE_RECIPES,
    WEIGHTED_SPLINE_AXIS_SWITCH, WEIGHTED_SPLINE_SEAM_MODES, WEIGHTED_SPLINE_V_SEAM,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.project_to_surface import make_face_pair_intersection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_spline_spline_mixed_axis import model_fixture as mixed_fixture
from test_exact_spline_spline_native_seam import workflow as seam_fixture
from test_exact_spline_spline_transverse_v import fixture as transverse_fixture
from test_exact_spline_spline_workflow import fixture as split_fixture
from test_exact_weighted_spline_spline import model_fixture as weighted_fixture
from test_distinct_weight_spline_intersection import model_fixture as distinct_fixture
from test_weighted_spline_axis_switch import model_fixture as weighted_switch_fixture
from test_weighted_spline_native_seam import model_fixture as weighted_seam_fixture
import test_sketch_redefine_exact_round_pairs as round_checks


def flat_fixture(factory):
    graph, bodies, shapes, indices, sketch = factory()
    args = tuple(value for body, shape, index in zip(bodies, shapes, indices, strict=True)
                 for value in (body.id, shape, graph.body_names[body.id], index))
    return graph, sketch, args


def case(mode):
    if mode in (EXACT_WEIGHTED_SPLINE_SPLINE_U, EXACT_WEIGHTED_SPLINE_SPLINE_V):
        graph, receiving, args = weighted_fixture(mode == EXACT_WEIGHTED_SPLINE_SPLINE_V)
    elif mode in WEIGHTED_SPLINE_SEAM_MODES:
        graph, receiving, _, args = weighted_seam_fixture(mode == WEIGHTED_SPLINE_V_SEAM)
    elif mode == WEIGHTED_SPLINE_AXIS_SWITCH:
        graph, receiving, _, args = weighted_switch_fixture()
    elif mode in DISTINCT_WEIGHT_SPLINE_MODES:
        graph, receiving, _, args = distinct_fixture(vertical=mode==EXACT_DISTINCT_WEIGHT_SPLINE_V)
    elif mode in MIXED_WEIGHT_SPLINE_RECIPES:
        axis,side=MIXED_WEIGHT_SPLINE_RECIPES[mode]
        graph, receiving, _, args = distinct_fixture(vertical=axis=='v',polynomial=True,reverse=side=='target',align=True)
    elif mode in (EXACT_SPLINE_SPLINE_U_SEAM, EXACT_SPLINE_SPLINE_V_SEAM):
        graph, receiving, args = seam_fixture(mode == EXACT_SPLINE_SPLINE_V_SEAM)
    elif mode == EXACT_SPLINE_SPLINE_MIXED:
        graph, receiving, args = mixed_fixture()
    else:
        factory = transverse_fixture if mode == EXACT_SPLINE_SPLINE_V_SECTION else split_fixture
        graph, receiving, args = flat_fixture(factory)
    support = Feature.create('Плоскость контроля', 'datum_plane', {
        'origin': [0., 0., 3.], 'normal': [.2, 0., 1.],
    })
    graph = graph.inserting(len(graph.features) - 1, [support])
    link, geometry = make_face_pair_intersection(*args, exact_spline_spline=True)
    if link['direction_mode'] != mode:
        raise AssertionError(f'Fixture chose {link["direction_mode"]}, expected {mode}.')
    graph.edit(receiving.id, parameters={'points': {'p': [11., 0.]},
                                        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
                                        'links': [link]})
    return graph, receiving, support, (args[0], args[4]), link, geometry


class RedefineNativeSplinePairsTest(TestCase):
    assert_same_directed_edges = round_checks.RedefineExactRoundPairsTest.assert_same_directed_edges

    def test_exact_section_chart_and_native_directed_branches_are_receiver_independent(self):
        for mode in SPLINE_SPLINE_SECTION_MODES:
            with self.subTest(mode=mode):
                graph, sketch, support, sources, recipe, geometry = case(mode)
                before = graph.to_data()
                old = graph.results[sketch.id]
                self.assertIn(support.id, {choice.identifier for choice in compatible_redefine_planes(
                    graph, sketch.id, allow_reorient=True)})
                plan = redefine_sketch_plane(graph, sketch.id, support.id, allow_reorient=True)
                retained = plan.graph.results[sketch.id]
                names = tuple(name for name, _ in geometry.edges)
                self.assertEqual(plan.fixed_live_curves, names)
                self.assertEqual(retained.reference_section_curves, set(names))
                self.assertFalse(retained.unresolved_section_curves)
                self.assertEqual(retained.profile_keys, old.profile_keys)
                self.assertEqual(len(retained.profiles), 1)
                self.assertAlmostEqual(retained.profiles[0].area, math.pi * 1.5**2, places=8)
                feature = plan.graph.feature_step(sketch.id)
                self.assertEqual(feature.input_id, support.id)
                self.assertEqual(set(feature_dependencies(feature)), {*sources, support.id})
                saved, = feature.parameters['links']
                self.assertEqual({key: value for key, value in saved.items() if key != 'fallback'}, recipe)
                self.assertEqual(saved, graph.feature_step(sketch.id).parameters['links'][0])
                self.assert_same_directed_edges(old.linked_edges, retained.linked_edges)
                for source in sources:
                    self.assertEqual(plan.graph.feature_step(source), graph.feature_step(source))
                self.assertEqual(graph.to_data(), before)

    def test_saved_mixed_crossing_recovers_same_native_roles_after_source_restored(self):
        graph, sketch, support, sources, _, _ = case(EXACT_SPLINE_SPLINE_MIXED)
        plan = redefine_sketch_plane(graph, sketch.id, support.id, allow_reorient=True)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Native spline pair moved receiver.fcad')
            save_snapshot(snapshot, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        prior = opened.results[sketch.id]
        self.assert_same_directed_edges(plan.graph.results[sketch.id].linked_edges, prior.linked_edges)
        opened.edit(sources[0], suppressed=True)
        lost = opened.results[sketch.id]
        names = set(plan.fixed_live_curves)
        self.assertEqual(lost.unresolved_section_curves, names)
        self.assertFalse({f'derived:{name}' for name in names} & dict(named_surface_projection_curves(lost)).keys())
        self.assertEqual(lost_projections(opened, sketch.id), ())
        original_datum = graph.feature_step(sketch.id).input_id
        blocked = opened.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(opened, sketch.id, original_datum, allow_reorient=True)
        self.assertEqual(opened.to_data(), blocked)
        opened.edit(sources[0], suppressed=False)
        repaired = opened.results[sketch.id]
        self.assertFalse(repaired.unresolved_section_curves)
        self.assertEqual(repaired.reference_section_curves, names)
        self.assert_same_directed_edges(prior.linked_edges, repaired.linked_edges)
        restored = redefine_sketch_plane(opened, sketch.id, original_datum, allow_reorient=True)
        self.assertEqual(restored.fixed_live_curves, plan.fixed_live_curves)

    def test_weighted_section_browser_review_cancel_apply_and_single_undo(self):
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, support, _, _, geometry = case(EXACT_WEIGHTED_SPLINE_SPLINE_V)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        errors = []
        owner.report_status = errors.append
        manager.install_parametric_graph(graph, reset_history=True)
        plotter.view_isometric()
        plotter.show(auto_close=False)
        camera = plotter.camera_position
        before = graph.to_data()
        seen = []

        def execute(dialog):
            def inspect():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(support.id))
                seen.append((dialog.plan.fixed_live_curves if dialog.plan else (),
                             dialog.confirm.isEnabled(), dialog.use_face.isHidden(), dialog.use_later.isHidden(),
                             dialog.review_label.text(), manager.parametric_graph.to_data(), plotter.camera_position))
                if len(seen) == 1 or not dialog.confirm.isEnabled():
                    dialog.reject()
                else:
                    QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=execute)
        self.assertFalse(owner.redefine_project_sketch_plane(sketch.id))
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
        self.assertTrue(owner.redefine_project_sketch_plane(sketch.id), errors)
        self.assertEqual(len(seen), 2)
        names = tuple(name for name, _ in geometry.edges)
        for fixed, enabled, face_hidden, later_hidden, caption, state, view in seen:
            self.assertEqual(fixed, names)
            self.assertTrue(enabled and face_hidden and later_hidden)
            self.assertIn('Связанные пространственные кривые останутся', caption)
            self.assertEqual(state, before)
            self.assertEqual(view, camera)
        applied = manager.parametric_graph
        self.assertEqual(applied.feature_step(sketch.id).input_id, support.id)
        self.assert_same_directed_edges(graph.results[sketch.id].linked_edges, applied.results[sketch.id].linked_edges)
        self.assertEqual(plotter.camera_position, camera)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.undo_solid())
