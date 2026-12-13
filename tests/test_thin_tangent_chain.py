"""Finite CAD tangency for Thin Extrude, with reviewed directions and history."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import math
import unittest
from zipfile import ZipFile

import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.thin_tangent_chain import resolve_tangent_plan, reviewed_tangent_wires


def path_graph(*, fork=False, construction=False, corner=False):
    datum = Feature.create('Tilted source', 'datum_plane', {'origin': [7., 8., 9.], 'normal': [0., 1., 1.]})
    points = {'A': [-5., 0.], 'B': [0., 0.], 'C': [4., 4.], 'M': [2. * math.sqrt(2.), 4. - 2. * math.sqrt(2.)],
              'C1': [4., 9.], 'J': [8., 4.], 'F': [4., 11.], 'N': [4., 6.],
              'E': [4.0002, 9.], 'G': [4.0002, 13.]}
    line = {'type': 'line', 'points': ['A', 'B']}
    arc = {'type': 'arc', 'points': ['B', 'C', 'M']}
    # The final native edge is authored opposite to the chosen seed.
    tail = {'type': 'line', 'points': ['C1', 'C']}
    missed = {'type': 'line', 'points': ['E', 'G']}
    candidates = [line, arc, tail, missed]
    if fork:
        # Distinct geometry that leaves C on the same outward ray and then
        # curves away: a genuine ambiguous continuation, not a duplicate.
        points.update(P=[4., 7.], Q=[7., 10.], R=[10., 9.])
        candidates.append({'type': 'nurbs', 'points': ['C', 'P', 'Q', 'R'], 'degree': 3,
                           'knots': [0., 0., 0., 0., 1., 1., 1., 1.], 'weights': [1., 1., 1., 1.]})
        if construction:
            candidates[-1]['construction'] = True
    if corner:
        candidates.append({'type': 'line', 'points': ['C', 'J']})
    sketch = Feature.create('Path', 'planar_sketch', {'points': points, 'entities': candidates}, datum.id)
    graph = FeatureGraph([datum, sketch])
    names = [sketch_curve_name(record, 0) for record in candidates]
    return graph, sketch, names


class ThinTangentChainTest(unittest.TestCase):
    def test_exact_oriented_path_ignores_corner_and_nearby_disconnected_curve(self):
        graph, sketch, names = path_graph(corner=True)
        seed = [sketch.id, names[0]]
        plan, _ = resolve_tangent_plan([seed], sketch.id, graph.results)
        self.assertEqual(plan.paths, (((names[0], False), (names[1], False), (names[2], True)),))
        wire, = reviewed_tangent_wires(plan.record(), plan.references, sketch.id, graph.results)
        plane = graph.results[sketch.id].plane
        np.testing.assert_allclose(tuple(plane.to_local_coords(wire.position_at(0))), (-5., 0., 0.), atol=1e-8)
        np.testing.assert_allclose(tuple(plane.to_local_coords(wire.position_at(1))), (4., 9., 0.), atol=1e-8)
        self.assertAlmostEqual(wire.length, 10. + 2. * math.pi)

    def test_forks_fail_closed_but_construction_curve_cannot_steal_a_tangent(self):
        graph, sketch, names = path_graph(fork=True)
        with self.assertRaisesRegex(ValueError, 'branches'):
            resolve_tangent_plan([[sketch.id, names[1]]], sketch.id, graph.results)
        graph, sketch, names = path_graph(fork=True, construction=True)
        plan, _ = resolve_tangent_plan([[sketch.id, names[1]]], sketch.id, graph.results)
        self.assertEqual(len(plan.references), 3)
        with self.assertRaisesRegex(ValueError, 'construction'):
            resolve_tangent_plan([[sketch.id, names[-1]]], sketch.id, graph.results)

    def test_reviewed_exact_extrusion_and_snapshot_keep_identity_and_reject_chain_change(self):
        graph, sketch, names = path_graph(corner=True)
        seed = [sketch.id, names[0]]
        plan, _ = resolve_tangent_plan([seed], sketch.id, graph.results)
        params = {'distance': 5., 'thickness': 1., 'wall': 'symmetric', 'curves': plan.references,
                  'thin_tangent_chain': plan.record()}
        feature = Feature.create('Wall', 'extrude', params, sketch.id)
        final = graph.inserting(len(graph.features), [feature])
        self.assertAlmostEqual(final.latest_solid.volume, 5. * (10. + 2. * math.pi), places=5)
        same = final.replacing(replace(feature, parameters={**params, 'distance': 6.}))
        self.assertEqual(same.body_names[feature.id], final.body_names[feature.id])
        changed_args = sketch.parameters
        changed_args['points']['C1'] = [5., 9.]
        with self.assertRaisesRegex(ValueError, 'review its chain'):
            final.replacing(replace(sketch, parameters=changed_args))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'chain.fcad'
            save_snapshot(filename, final.latest_solid, [], [], feature_graph=final)
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 44)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), final.to_data())
            manifest['version'] = 43
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'tangent-chain data version'):
                load_snapshot(filename, include_feature_graph=True)


class ThinTangentNativeTest(unittest.TestCase):
    def test_native_curve_pick_overlay_cancel_commit_and_timeline_edit(self):
        from unittest.mock import patch

        from PySide6 import QtWidgets

        import test_fusion_fillet_flow as flow
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        baseline, sketch, names = path_graph(corner=True)
        manager.install_parametric_graph(baseline, allow_empty=True, reset_history=True)
        manager.show_browser_sketch(sketch.id)
        plane = baseline.results[sketch.id].plane
        plotter = manager.plotter
        camera = plotter.camera
        camera.focal_point = tuple(plane.origin)
        camera.position = tuple(plane.origin + plane.z_dir * 55.)
        camera.up = tuple(plane.y_dir)
        camera.parallel_projection = True
        camera.parallel_scale = 16.
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        camera_before = plotter.camera_position

        def pick(local):
            renderer = plotter.renderer
            world = plane.from_local_coords((*local, 0.))
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y = renderer.GetDisplayPoint()[:2]
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager.operation_scene_click()

        def run(*, apply):
            owner.open_extrude_command()
            dialog = owner.active_operation_dialog
            self.addCleanup(dispose_viewport_test_widget, dialog)
            dialog.thin.setChecked(True)
            dialog.tangent_chain.setChecked(True)
            dialog.distance.setValue(5.)
            pick((-2.5, 0.))
            dialog.flush_preview()
            self.assertEqual(dialog.curves, [(sketch.id, names[0])])
            self.assertEqual(len(dialog._chain_plan.references), 3)
            self.assertFalse(dialog._chain_actor.GetPickable())
            self.assertEqual(dialog._chain_actor.GetMapper().GetInput().GetNumberOfLines(), 3)
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            self.assertAlmostEqual(dialog.result_shape.volume, 5. * (10. + 2. * math.pi), places=5)
            self.assertIs(manager.parametric_graph, baseline)
            self.assertEqual(plotter.camera_position, camera_before)
            if not apply:
                from UI.main.extrude_drag_preview import ExtrudeDragPreview
                from UI.main.extrude_handle import apply_handle_drag

                handle = dialog.handle
                self.assertIsNotNone(handle)
                self.assertTrue(handle.widgets['primary'].GetEnabled())
                with patch.object(manager, 'build_extrusion', wraps=manager.build_extrusion) as exact:
                    handle.start_drag()
                    for value in (7., 8., 6.):
                        self.assertTrue(apply_handle_drag(handle, dialog.distance, 0., value))
                        handle.sync(render=False)
                        guide = dialog._distance_guide
                        self.assertIsInstance(guide, ExtrudeDragPreview)
                        points = guide.actor.mapper.dataset.points
                        world = np.array([guide.transform.TransformPoint(point) for point in points])
                        along = (world - np.asarray(tuple(plane.origin))) @ np.asarray(tuple(plane.z_dir))
                        np.testing.assert_allclose((along.min(), along.max()), (0., value), atol=1e-5)
                        if value == 7.:
                            first_actor = guide.actor
                        self.assertIs(guide.actor, first_actor)
                        self.assertFalse(guide.actor.GetPickable())
                    exact.assert_not_called()
                    handle.end_drag()
                    exact.assert_called_once()
                self.assertAlmostEqual(dialog.result_shape.volume, 6. * (10. + 2. * math.pi), places=5)
                self.assertNotIn(ExtrudeDragPreview.name, plotter.actors)
            if apply:
                with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
                    dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
                    warning.assert_not_called()
            else:
                dialog.reject()
            self.assertIsNone(dialog._chain_actor)
            self.assertIsNone(owner.active_operation_dialog)

        run(apply=False)
        self.assertIs(manager.parametric_graph, baseline)
        self.assertFalse(manager.graph_undo)
        run(apply=True)
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(len(feature.parameters['curves']), 3)
        self.assertEqual(feature.parameters['thin_tangent_chain']['seeds'], [[sketch.id, names[0]]])
        self.assertEqual(len(manager.graph_undo), 1)
        owner.edit_profile_operation(feature)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertTrue(dialog.tangent_chain.isChecked())
        self.assertEqual(dialog.curves, [(sketch.id, names[0])])
        self.assertAlmostEqual(dialog.result_shape.volume, graph.latest_solid.volume)
        dialog.distance.setValue(6.)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume, 6. * (10. + 2. * math.pi), places=5)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline.to_data())
