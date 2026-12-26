"""Periodic intersection references survive native sketch-plane redefinition."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PySide6 import QtCore

import test_native_sketch_dimension_edit as native_fixture
from test_exact_closed_conic_sketch_section import linked_recipe
from test_exact_periodic_spline_line_section import sketch_fixture
from test_exact_periodic_spline_rail_section import rail_fixture
from UI.model.exact_periodic_spline_line_section import (
    EXACT_PERIODIC_SPLINE_LINE_SECTION, EXACT_PERIODIC_SPLINE_RAIL_SECTION,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import section_pipe_paths
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(kind, *, with_pad=True):
    if kind == 'rails':
        graph, spline, segment, receiver, x = rail_fixture()
        args = {'origin': [x, 0., 0.], 'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]}
    else:
        span = 14. if kind == 'whole' else .5
        graph, spline, segment, receiver = sketch_fixture(-span, span)
        args = {'origin': [0., 0., 8.], 'normal': [-.5, 0., 1.], 'x_dir': [1., 0., .5]}
    datum = Feature.create('Independent plane containing the exact section', 'datum_plane', args)
    index = next(i for i, step in enumerate(graph.features) if step.id == receiver.id)
    graph = graph.inserting(index, [datum])
    link, _ = linked_recipe(graph, spline, segment)
    graph.edit(receiver.id, parameters={
        'points': {'p': [28., 0.]},
        'entities': [{'type': 'circle', 'center': 'p', 'radius': 1.5}],
        'links': [link],
    })
    pad = None
    if with_pad:
        profile, = graph.results[receiver.id].profile_keys
        pad = Feature.create('New body from independent circle', 'extrude', {
            'distance': 2., 'profile_index': 0, 'profile_key': profile, 'operation': 'new_body',
        }, receiver.id)
        graph = graph.inserting(len(graph.features), [pad])
    return graph, spline, segment, receiver, datum, link, pad


def with_stationary_pipe(graph, receiver, branch, *, reverse=False):
    section = graph.results[receiver.id]
    available = {(receiver.id, 'derived:' + name) for name, _ in section.linked_edges}
    path = section_pipe_paths(receiver.id, section, available)[branch]
    pipe = Feature.create('Stationary rail Pipe', 'pipe', {
        'path': [list(ref) for ref in path], 'size': .4, 'percent': 60.,
        'reverse': reverse, 'thickness': .05,
    }, receiver.id)
    return graph.inserting(len(graph.features), [pipe]), pipe


class RedefinePeriodicSectionsTest(TestCase):
    def assertDirectedCurves(self, original, changed):
        self.assertEqual(len(original), len(changed))
        for (old_name, before), (new_name, after) in zip(original, changed, strict=True):
            self.assertEqual(new_name, old_name)
            self.assertEqual(after.geom_type, before.geom_type)
            self.assertEqual(after.is_forward, before.is_forward)
            self.assertEqual(after.is_closed, before.is_closed)
            self.assertAlmostEqual(after.length, before.length, places=8)
            for fraction in (0., .11, .26, .53, .84, 1.):
                self.assertLess((after.position_at(fraction) - before.position_at(fraction)).length, 2.e-8)

    def test_exact_period_and_both_open_modes_keep_reference_only_curves_and_rebuild_pad(self):
        for kind, mode, closed, count in (
            ('whole', EXACT_PERIODIC_SPLINE_LINE_SECTION, True, 1),
            ('trimmed', EXACT_PERIODIC_SPLINE_LINE_SECTION, False, 2),
            ('rails', EXACT_PERIODIC_SPLINE_RAIL_SECTION, False, 2),
        ):
            with self.subTest(kind=kind):
                graph, spline, segment, receiver, datum, link, pad = design(kind)
                old = graph.results[receiver.id]
                self.assertEqual(link['direction_mode'], mode)
                self.assertEqual(len(old.linked_edges), count)
                self.assertTrue(all(edge.is_closed == closed for _, edge in old.linked_edges))
                original = graph.to_data()
                self.assertIn(datum.id, {choice.identifier for choice in compatible_redefine_planes(
                    graph, receiver.id, allow_reorient=True,
                )})
                plan = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True)
                self.assertEqual(graph.to_data(), original)
                changed = plan.graph.results[receiver.id]
                names = tuple(name for name, _ in old.linked_edges)
                self.assertEqual(plan.fixed_live_curves, names)
                self.assertFalse(plan.reprojected_links)
                self.assertEqual(changed.reference_section_curves, set(names))
                self.assertFalse(changed.off_plane_edge_names)
                self.assertFalse(lost_projections(plan.graph, receiver.id))
                self.assertDirectedCurves(old.linked_edges, changed.linked_edges)
                self.assertEqual(changed.profile_keys, old.profile_keys)
                profile, = changed.profiles
                self.assertAlmostEqual(profile.area, math.pi * 2.25)
                for source in (spline, segment):
                    self.assertIs(plan.graph.results[source.id], graph.results[source.id])
                step = plan.graph.feature_step(receiver.id)
                self.assertEqual(feature_dependencies(step), {datum.id, spline.id, segment.id})
                self.assertEqual(step.parameters['links'], graph.feature_step(receiver.id).parameters['links'])
                old_pad, moved_pad = graph.results[pad.id], plan.graph.results[pad.id]
                self.assertAlmostEqual(old_pad.volume, moved_pad.volume)
                self.assertAlmostEqual(moved_pad.volume, math.pi * 4.5)
                self.assertGreater((moved_pad.center() - old_pad.center()).length, 2.)
                self.assertEqual(graph.body_names[pad.id], plan.graph.body_names[pad.id])

    def test_reopened_redefined_sketch_keeps_live_branches_when_source_moves_off_new_plane(self):
        graph, _, segment, receiver, datum, link, pad = design('trimmed')
        plan = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True)
        before = plan.graph.results[receiver.id].linked_edges
        with TemporaryDirectory() as folder:
            path = Path(folder, 'periodic-after-redefine.fcad')
            save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertDirectedCurves(before, reopened.results[receiver.id].linked_edges)
        step = reopened.feature_step(segment.id)
        reopened.edit(step.id, parameters={**step.parameters, 'points': {'a': [-.5, 8.75], 'b': [.5, 9.25]}})
        self.assertFalse(lost_projections(reopened, receiver.id))
        rebuilt = reopened.results[receiver.id]
        self.assertEqual(reopened.feature_step(receiver.id).parameters['links'][0]['id'], link['id'])
        self.assertEqual(rebuilt.off_plane_edge_names, set(plan.fixed_live_curves))
        self.assertEqual(rebuilt.reference_section_curves, set(plan.fixed_live_curves))
        for (old_name, old), (name, edge) in zip(before, rebuilt.linked_edges, strict=True):
            self.assertEqual(name, old_name)
            x, _, z = edge.position_at(.43)
            self.assertAlmostEqual(z, 9. + .5 * x, places=8)
            self.assertAlmostEqual(edge.position_at(.43).Z - old.position_at(.43).Z, 1., places=8)
        self.assertEqual(reopened.body_names[pad.id], plan.graph.body_names[pad.id])
        self.assertAlmostEqual(reopened.results[pad.id].volume, math.pi * 4.5, places=8)

    def test_stale_trim_cannot_masquerade_as_current_closed_period(self):
        graph, _, segment, receiver, datum, link, _ = design('trimmed', with_pad=False)
        old = graph.feature_step(segment.id)
        graph.edit(segment.id, parameters={**old.parameters, 'points': {'a': [-14., 1.], 'b': [14., 15.]}})
        stale, = lost_projections(graph, receiver.id)
        self.assertEqual(stale.identifier, link['id'])
        self.assertEqual(len(graph.results[receiver.id].unresolved_section_curves), 2)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            compatible_redefine_planes(graph, receiver.id, allow_reorient=True)
        with self.assertRaisesRegex(ValueError, 'Restore the live spatial reference'):
            redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True)
        self.assertEqual(graph.to_data(), baseline)

    def test_separate_native_rail_branches_keep_world_pipe_after_redefine_and_archive(self):
        for branch, reverse in ((0, False), (1, True)):
            with self.subTest(branch=branch, reverse=reverse):
                base, _, _, receiver, datum, _, pad = design('rails')
                original, pipe = with_stationary_pipe(base, receiver, branch, reverse=reverse)
                preexisting = original.to_data()
                plan = redefine_sketch_plane(original, receiver.id, datum.id, allow_reorient=True)
                self.assertEqual(original.to_data(), preexisting)
                self.assertEqual(plan.fixed_pipes, (pipe.name,))
                self.assertFalse(plan.pipes)
                self.assertEqual(plan.graph.feature_step(pipe.id), original.feature_step(pipe.id))
                previous = original.results[pipe.id]
                current = plan.graph.results[pipe.id]
                self.assertTrue(current.is_valid)
                self.assertAlmostEqual(current.volume, math.pi * (.2**2 - .15**2) * 6., places=8)
                self.assertLess((current.center() - previous.center()).length, 1.e-8)
                self.assertEqual(original.body_names[pipe.id], plan.graph.body_names[pipe.id])
                name = pipe.parameters['path'][0][1].removeprefix('derived:')
                rail = dict(plan.graph.results[receiver.id].linked_edges)[name]
                expected_center = rail.position_at(.7 if reverse else .3)
                self.assertLess((expected_center - current.center()).length, 1.e-8)
                alternate, = [edge for key, edge in plan.graph.results[receiver.id].linked_edges if key != name]
                self.assertGreater((alternate.position_at(.5) - current.center()).length, 1.)
                self.assertGreater((base.results[pad.id].center() - plan.graph.results[pad.id].center()).length, 2.)
                self.assertAlmostEqual(plan.graph.results[pad.id].volume, math.pi * 4.5, places=8)
                with TemporaryDirectory() as folder:
                    path = Path(folder, 'world-fixed-rail-pipe.fcad')
                    save_snapshot(path, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
                    reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), plan.graph.to_data())
                self.assertFalse(reopened.link_issues)
                self.assertEqual(reopened.feature_step(pipe.id).parameters['path'], pipe.parameters['path'])
                self.assertAlmostEqual(reopened.results[pipe.id].volume, current.volume, places=8)
                self.assertLess((reopened.results[pipe.id].center() - current.center()).length, 1.e-8)

    def test_russian_native_review_for_periodic_rails_cancels_then_commits_one_undo(self):
        fixture = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.finish_test()
        graph, _, _, receiver, datum, _, pad = design('rails')
        graph, pipe = with_stationary_pipe(graph, receiver, 1, reverse=True)
        manager, view = fixture.manager, fixture.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        original = graph.to_data()
        for accept in (False, True):
            errors = []

            def drive():
                dialog = view.panel_inputs.active_dialog
                try:
                    dialog.allow_reorient.setChecked(True)
                    dialog.plane.setCurrentIndex(dialog.plane.findData(datum.id))
                    self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
                    self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
                    self.assertEqual(len(dialog.plan.fixed_live_curves), 2)
                    self.assertEqual(dialog.plan.fixed_pipes, (pipe.name,))
                    self.assertIn(pipe.name, dialog.review_label.text())
                    self.assertIn('Трубы останутся на прежнем месте', dialog.review_label.text())
                    self.assertLess((dialog.plan.graph.results[pipe.id].center() - graph.results[pipe.id].center()).length, 1.e-8)
                    self.assertEqual(manager.parametric_graph.to_data(), original)
                    if accept:
                        dialog.confirm.click()
                    else:
                        dialog.reject()
                except Exception as exc:
                    errors.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            applied = view.redefine_project_sketch_plane(receiver.id)
            if errors:
                raise errors[0]
            self.assertEqual(applied, accept)
            self.assertEqual(len(manager.graph_undo), int(accept))
        self.assertEqual(manager.parametric_graph.feature_step(receiver.id).input_id, datum.id)
        self.assertAlmostEqual(manager.parametric_graph.results[pad.id].volume, math.pi * 4.5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)
