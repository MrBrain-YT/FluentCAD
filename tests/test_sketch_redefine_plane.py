from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets
import test_sketch_scene_constraints  # Configures the application module path.

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_links import LinkedSketchGeometry, freeze_sketch_geometry, make_sketch_link
from UI.model.sketch_redefine_plane import compatible_redefine_planes, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def model():
    base = Feature.create('First support', 'datum_plane', {})
    moved = Feature.create('Retained offset datum', 'datum_plane', {'origin': [5, -2, 'level']})
    rotated = Feature.create('Rotated axes', 'datum_plane', {'origin': [0, 0, 4], 'x_dir': [0, 1, 0]})
    tilted = Feature.create('Tilted', 'datum_plane', {'origin': [0, 0, 2], 'normal': [0, 1, 0]})
    coincident = Feature.create('Same world plane', 'datum_plane', {'origin': [1, -1, 0]})
    sketch = Feature.create('Closed named sketch', 'planar_sketch', {
        'points': {'a': [0, 0], 'b': ['width', 0], 'c': ['width', 3], 'd': [0, 3]},
        'entities': [{'type': 'line', 'points': list('abcda')}],
        'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [0, 0]},
                        {'kind': 'horizontal', 'entities': [['a', 'b']]},
                        {'kind': 'vertical', 'entities': [['b', 'c']]},
                        {'kind': 'horizontal', 'entities': [['c', 'd']]},
                        {'kind': 'vertical', 'entities': [['d', 'a']]},
                        {'kind': 'distance', 'entities': ['a', 'b'], 'value': 'width'}],
    }, base.id)
    later = Feature.create('Later parallel datum', 'datum_plane', {'origin': [0, 0, 7]})
    steps = [base, moved, rotated, tilted, coincident, sketch, later]
    variables = {'width': 4., 'height': 2., 'level': 4.}
    first = FeatureGraph(steps, variables)
    profile = first.results[sketch.id]
    extrude = Feature.create('Isolated extrusion', 'extrude', {
        'profile_key': profile.profile_keys[0], 'profile_index': 0, 'profile_count': len(profile.profiles),
        'profile_witness': sketch_profile_witness(profile, 0), 'distance': 'height',
    }, sketch.id)
    return base, moved, rotated, tilted, later, sketch, extrude, FeatureGraph([*steps, extrude], variables)


class SketchRedefinePlaneTest(unittest.TestCase):
    def test_same_local_constraints_profile_key_and_true_extrude_with_save_reopen(self):
        base, moved, _, _, _, sketch, extrude, graph = model()
        before = graph.to_data()
        plans = compatible_redefine_planes(graph, sketch.id)
        self.assertEqual([choice.identifier for choice in plans], [moved.id])
        result = redefine_sketch_plane(graph, sketch.id, moved.id)
        self.assertEqual(result.shift, (5., -2., 4.))
        self.assertEqual(result.extrusions, ('Isolated extrusion',))
        self.assertEqual(graph.to_data(), before)
        candidate = result.graph
        old, new = graph.results[sketch.id], candidate.results[sketch.id]
        self.assertEqual(old.profile_keys, new.profile_keys)
        self.assertEqual(old.constraint_status.degrees_of_freedom, new.constraint_status.degrees_of_freedom)
        for point, value in old.constraint_status.points.items():
            np.testing.assert_array_equal(value, new.constraint_status.points[point])
        feature = next(step for step in candidate.features if step.id == sketch.id)
        self.assertEqual(feature.input_id, moved.id)
        self.assertEqual(feature.parameters, sketch.parameters)
        self.assertIn(base.id, candidate.results)
        self.assertEqual([step.id for step in candidate.features], [step.id for step in graph.features])
        self.assertEqual(candidate.body_names[extrude.id], graph.body_names[extrude.id])
        self.assertAlmostEqual(candidate.latest_solid.volume, graph.latest_solid.volume)
        np.testing.assert_allclose(tuple(candidate.latest_solid.center()),
                                   np.asarray(tuple(graph.latest_solid.center())) + result.shift)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Redefined.fcad'
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        reopened.set_parameters({'width': 5., 'height': 3., 'level': 6.})
        self.assertEqual(reopened.results[sketch.id].profile_keys, old.profile_keys)
        self.assertAlmostEqual(reopened.latest_solid.volume, 45.)
        self.assertAlmostEqual(reopened.latest_solid.center().Z, 7.5)

    def test_rejects_later_rotated_tilted_direct_projection_and_shared_solid(self):
        base, moved, rotated, tilted, later, sketch, extrude, graph = model()
        before = graph.to_data()
        for target in (base, rotated, tilted, later):
            with self.subTest(target=target.name), self.assertRaisesRegex(ValueError, 'earlier, different parallel'):
                redefine_sketch_plane(graph, sketch.id, target.id)
            self.assertEqual(graph.to_data(), before)

        moved_body = Feature.create('Consumer of extrusion', 'move', {'translation': [1, 0, 0]}, extrude.id)
        shared = FeatureGraph([*graph.features, moved_body], graph.parameters, previous=graph)
        before = shared.to_data()
        with self.assertRaisesRegex(ValueError, 'shares or references'):
            redefine_sketch_plane(shared, sketch.id, moved.id)
        self.assertEqual(shared.to_data(), before)

        link, _ = make_sketch_link('project', 'sketch_curve', sketch.id, graph.results[sketch.id],
                                   0, None, cad.Plane.XY)
        linked = Feature.create('Projected dependent', 'planar_sketch', {'entities': [], 'links': [link]}, base.id)
        extra = FeatureGraph([*graph.features, linked], graph.parameters, previous=graph)
        before = extra.to_data()
        with self.assertRaisesRegex(ValueError, 'not an isolated'):
            redefine_sketch_plane(extra, sketch.id, moved.id)
        self.assertEqual(extra.to_data(), before)
        linked_sketch = FeatureGraph.from_data(graph.to_data())
        params = {**sketch.parameters, 'detached_links': [
            {'id': 'detached', 'geometry': {'space': 'model', 'points': [[5, 5, 7], [8, 2, 6]], 'edges': []}},
        ]}
        linked_sketch.edit(sketch.id, parameters=params)
        before = linked_sketch.to_data()
        with self.assertRaisesRegex(ValueError, 'spatial, included'):
            redefine_sketch_plane(linked_sketch, sketch.id, moved.id)
        self.assertEqual(linked_sketch.to_data(), before)

    def test_exact_detached_3d_curve_stays_fixed_and_cannot_become_a_profile_boundary(self):
        _, moved, _, _, _, sketch, extrude, baseline = model()
        coplanar = Feature.create('Support through fixed curve', 'datum_plane', {'origin': [0, 0, 7.]})
        insert = next(i for i, step in enumerate(baseline.features) if step.id == sketch.id)
        graph = baseline.inserting(insert, [coplanar])
        expected = cad.Edge.make_line((1, -2, 7), (3, 2, 7))
        curve = ('detached:line', expected)
        snapshot = freeze_sketch_geometry(LinkedSketchGeometry((curve,), (), spatial=True),
                                          graph.results[sketch.id].plane)
        graph.edit(sketch.id, parameters={**sketch.parameters, 'detached_links': [
            {'id': 'detached', 'geometry': snapshot},
        ]})
        original = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'fixed 3D curve into a planar profile boundary'):
            redefine_sketch_plane(graph, sketch.id, coplanar.id)
        self.assertEqual(graph.to_data(), original)

        result = redefine_sketch_plane(graph, sketch.id, moved.id)
        self.assertEqual(result.fixed_curves, ('detached:line',))
        self.assertEqual(result.extrusions, ('Isolated extrusion',))
        restored = FeatureGraph.from_data(result.graph.to_data())
        relocated = restored.results[sketch.id]
        (name, edge), = relocated.detached_edges
        self.assertEqual(name, curve[0])
        self.assertIn(name, relocated.off_plane_edge_names)
        self.assertEqual(graph.results[sketch.id].profile_keys, relocated.profile_keys)
        for station in (0., .5, 1.):
            np.testing.assert_allclose(tuple(edge.position_at(station)),
                                       tuple(expected.position_at(station)), atol=1e-8)
        self.assertEqual(graph.body_names[extrude.id], restored.body_names[extrude.id])
        self.assertAlmostEqual(restored.latest_solid.volume, graph.latest_solid.volume)

    def test_open_named_sketch_redefines_without_a_solid(self):
        old = Feature.create('XY', 'datum_plane', {})
        new = Feature.create('Offset', 'datum_plane', {'origin': [0, 0, 2]})
        sketch = Feature.create('Open line', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [2, 3]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, old.id)
        graph = FeatureGraph([old, new, sketch])
        moved = redefine_sketch_plane(graph, sketch.id, new.id)
        self.assertFalse(moved.extrusions)
        self.assertIsNone(moved.graph.latest_solid)
        _, edge = moved.graph.results[sketch.id].projectable_curves[0]
        np.testing.assert_allclose(tuple(edge.position_at(0)), (0, 0, 2))
        np.testing.assert_allclose(tuple(edge.position_at(1)), (2, 3, 2))

    def test_opt_in_rotates_and_tilts_exact_extrusion_with_local_geometry_unchanged(self):
        _, _, rotated, tilted, _, sketch, solid, graph = model()
        original = graph.results[sketch.id]
        choices = compatible_redefine_planes(graph, sketch.id, allow_reorient=True)
        self.assertIn(rotated.id, [choice.identifier for choice in choices])
        self.assertIn(tilted.id, [choice.identifier for choice in choices])
        for plane in (rotated, tilted):
            with self.subTest(plane=plane.name):
                report = redefine_sketch_plane(graph, sketch.id, plane.id, allow_reorient=True)
                self.assertAlmostEqual(report.rotation, 90. if plane is rotated else 120.)
                self.assertAlmostEqual(report.tilt, 0. if plane is rotated else 90.)
                self.assertEqual(report.graph.body_names[solid.id], graph.body_names[solid.id])
                moved = report.graph.results[sketch.id]
                self.assertEqual(moved.profile_keys, original.profile_keys)
                for name, old_edge in original.projectable_curves:
                    edge = dict(moved.projectable_curves)[name]
                    for t in (0., .3, 1.):
                        predicted = moved.plane.from_local_coords(original.plane.to_local_coords(old_edge.position_at(t)))
                        self.assertLess((predicted - edge.position_at(t)).length, 1e-8)
                expected = moved.plane.from_local_coords(original.plane.to_local_coords(graph.latest_solid.center()))
                self.assertLess((expected - report.graph.latest_solid.center()).length, 1e-8)
                self.assertAlmostEqual(report.graph.latest_solid.volume, graph.latest_solid.volume)
                report.graph.set_parameters({'width': 7., 'height': 2.5, 'level': 6.})
                self.assertAlmostEqual(report.graph.latest_solid.volume, 52.5)
        self.assertEqual(tuple(original.plane.origin), (0., 0., 0.))

    def test_tilt_preserves_offset_mirror_patterns_points_names_and_version(self):
        from UI.model.sketch_pattern import SKETCH_X_DIRECTION
        from UI.model.sketch_projection_curves import sketch_curve_name

        source = Feature.create('Original', 'datum_plane', {})
        dest = Feature.create('New plane', 'datum_plane', {
            'origin': ['lift', -2., 4.], 'x_dir': [1., 0., 0.], 'normal': [0., 1., 1.],
        })
        circle = {'type': 'circle', 'center': 'o', 'radius': .4}
        axis = {'type': 'line', 'points': ['a', 'b'], 'construction': True}
        ref = sketch_curve_name(circle, 0)
        sketch = Feature.create('Associative sketch', 'planar_sketch', {
            'points': {'o': [3., 1.], 'a': [0., -4.], 'b': [0., 4.], 'p': [4., 1.], 'center': [0., 0.]},
            'entities': [circle, axis],
            'offsets': [{'id': 'loop', 'sources': [[ref, False]], 'closed': True, 'distance': 'growth'}],
            'mirrors': [{'id': 'reflect', 'axis': sketch_curve_name(axis, 0), 'curves': [ref], 'points': ['p']}],
            'patterns': [
                {'id': 'row', 'kind': 'rectangular', 'curves': [ref], 'points': ['p'],
                 'direction': SKETCH_X_DIRECTION, 'count_x': 2, 'count_y': 1, 'spacing_x': 8., 'spacing_y': 0.},
                {'id': 'ring', 'kind': 'circular', 'curves': [ref], 'points': ['p'],
                 'count': 3, 'angle': 90., 'center': 'center', 'suppressed_instances': ['1']},
            ],
        }, source.id)
        graph = FeatureGraph([source, dest, sketch], {'growth': .25, 'lift': 3.})
        before = graph.to_data()
        report = redefine_sketch_plane(graph, sketch.id, dest.id, allow_reorient=True)
        original = graph.results[sketch.id]
        moved = report.graph.results[sketch.id]
        self.assertEqual(graph.to_data(), before)
        self.assertAlmostEqual(report.rotation, 45.)
        self.assertEqual(set(original.profile_keys), set(moved.profile_keys))
        for key in ('mirror_edges', 'offset_edges', 'pattern_edges'):
            old_edges, new_edges = getattr(original, key), dict(getattr(moved, key))
            self.assertTrue(old_edges)
            self.assertEqual({name for name, _ in old_edges}, set(new_edges))
            for name, edge in old_edges:
                counterpart = new_edges[name]
                old_local = original.plane.to_local_coords(edge.arc_center)
                new_local = moved.plane.to_local_coords(counterpart.arc_center)
                self.assertLess((old_local - new_local).length, 1e-8)
                self.assertAlmostEqual(edge.radius, counterpart.radius)
        self.assertEqual(len(moved.mirror_points), 1)
        self.assertEqual(len(moved.pattern_points), 2)
        self.assertEqual(moved.suppressed_pattern_instances, frozenset({'pattern:ring:1'}))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'oriented.fcad'
            save_snapshot(filename, None, [], [], feature_graph=report.graph)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
        reopened.set_parameters({'growth': .3, 'lift': 5.})
        self.assertEqual(reopened.results[sketch.id].plane.origin.X, 5.)
        self.assertAlmostEqual(dict(reopened.results[sketch.id].offset_edges)['offset:loop:0:0'].radius, .7, places=7)

    def test_tilt_option_rebuilds_preview_and_never_applies_unconfirmed(self):
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, moved, _, tilted, _, sketch, solid, graph = model()
        dialog = SketchRedefinePlaneDialog(graph, sketch.id)
        self.addCleanup(dialog.deleteLater)
        before = graph.to_data()
        self.assertEqual(dialog.plane.count(), 2)
        self.assertLess(dialog.plane.findData(tilted.id), 0)
        dialog.allow_reorient.setChecked(True)
        self.assertGreaterEqual(dialog.plane.findData(tilted.id), 1)
        dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
        self.assertTrue(dialog.confirm.isEnabled())
        self.assertIn('90°', dialog.review_label.text())
        self.assertEqual(graph.to_data(), before)
        dialog.allow_reorient.setChecked(False)
        self.assertIsNone(dialog.plan)
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertEqual(graph.to_data(), before)
        app.processEvents()

    def test_review_overlay_is_read_only_and_cleans_on_cancel(self):
        from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
        from UI.model.sketch_plane_preview import SketchPlanePreview

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, moved, _, tilted, _, sketch, solid, graph = model()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        plotter.add_mesh(pv.Sphere(), color='gray', reset_camera=True, render=False)
        plotter.view_isometric()
        plotter.show(auto_close=False)
        before_camera = plotter.camera_position
        before_actors = tuple(plotter.actors)
        preview = SketchPlanePreview(plotter, graph, sketch.id)
        self.addCleanup(preview.close)
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, preview=preview.show)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(preview.actors)
        dialog.plane.setCurrentIndex(dialog.plane.findData(moved.id))
        self.assertEqual(preview.pending[0].n_lines, 4)
        self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in preview.actors))
        self.assertTrue(np.allclose(preview.pending[0].points[:, 2], 4.))
        dialog.allow_reorient.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(tilted.id))
        local_normal = np.asarray(tuple(dialog.plan.graph.results[sketch.id].plane.z_dir))
        world_origin = np.asarray(tuple(dialog.plan.graph.results[sketch.id].plane.origin))
        self.assertTrue(np.allclose((preview.pending[0].points - world_origin) @ local_normal, 0.))
        self.assertEqual(plotter.camera_position, before_camera)
        self.assertEqual(graph.results[solid.id].center().Z, 1.)
        dialog.preview_enabled.setChecked(False)
        self.assertFalse(preview.actors)
        self.assertEqual(tuple(plotter.actors), before_actors)
        self.assertTrue(dialog.confirm.isEnabled())
        dialog.preview_enabled.setChecked(True)
        self.assertTrue(preview.actors)
        dialog.reject()
        preview.close()
        self.assertEqual(tuple(plotter.actors), before_actors)
        self.assertFalse(preview.actors)
        app.processEvents()

    def test_native_browser_action_review_cancel_and_one_global_undo_redo(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, moved, _, _, _, sketch, _, graph = model()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        plotter = pv.Plotter(off_screen=True, window_size=(550, 420))
        self.addCleanup(plotter.close)
        self.addCleanup(owner.window.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.model_browser = browser = ModelBrowser(owner.window)
        manager.timeline_callback = lambda: browser.refresh(manager)
        messages = []
        owner.report_status = messages.append
        browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.install_parametric_graph(graph)
        before = manager.parametric_graph.to_data()
        seen = []

        def run(dialog, accept):
            def choose():
                seen.append((dialog.confirm.isEnabled(), dialog.plane.count()))
                dialog.plane.setCurrentIndex(dialog.plane.findData(moved.id))
                seen.append((dialog.confirm.isEnabled(), dialog.review_label.text(), manager.parametric_graph.to_data()))
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                btn = QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel
                QtTest.QTest.mouseClick(buttons.button(btn), QtCore.Qt.LeftButton)
            QtCore.QTimer.singleShot(0, choose)
            return dialog.exec()

        def action():
            menu = browser._object_menu(browser.object_rows[('sketch', sketch.id)])
            self.addCleanup(menu.deleteLater)
            return next(item for item in menu.actions() if item.text() == 'Redefine Sketch Plane…')

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, False))
        self.assertTrue(action().isEnabled())
        action().trigger()
        self.assertEqual(seen[0], (False, 2))
        self.assertTrue(seen[1][0])
        self.assertIn('Isolated extrusion', seen[1][1])
        self.assertEqual(seen[1][2], before)
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.graph_undo)

        owner.panel_inputs = SimpleNamespace(exec_dialog=lambda dialog: run(dialog, True))
        action().trigger()
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(manager.parametric_graph.results[sketch.id].plane.origin.Z, 4.)
        self.assertIn('retained', messages[-1])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.results[sketch.id].plane.origin.Z, 4.)
