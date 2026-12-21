"""Path-normal solid sweeps, exact spherical chains and reviewed tool inputs."""

from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.solid_sweep_linear_dialog import open_linear_solid_sweep
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.plane_along_path import sketch_chain_references, sketch_path_references
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_sweep_extents import axial_cylinder_sweep, axial_frustum_or_tube_sweep, trim_perpendicular_ends
from UI.model.solid_sweep_linear import (
    BALL_TOOL, BOOLEAN, LINEAR_SOLID_SWEEP, PERPENDICULAR_ENDS, SPHERE_PATH_CHAIN,
    linear_sweep_envelope, spherical_chain_envelope,
)
from test_planar_patch_surface import _brep


def _stock(*, cylinder=False, target=False):
    tool = Feature.create('Tool', 'primitive', {'type': 'cylinder' if cylinder else 'box',
                          'dimensions': [2., 4.] if cylinder else [2., 4., 6.]})
    if cylinder:
        plane = Feature.create('Guide Plane', 'datum_plane', {'normal': [0., -1., 0.], 'x_dir': [0., 0., 1.]})
    else:
        plane = Feature.create('Guide Plane', 'datum_plane', {})
    sketch = Feature.create('Guide', 'planar_sketch', {'points': {'p': [0, 0], 'q': ['travel', 0]},
                            'entities': [{'type': 'line', 'points': ['p', 'q']}]}, plane.id)
    other = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [4., 3., 2.],
                           'position': [5., 1., 0.]}, tool.id) if target else None
    graph = FeatureGraph([tool, *([other] if other else []), plane, sketch], {'travel': 6.})
    return graph, tool, sketch


def _sphere_chain_graph():
    plane = Feature.create('XY', 'datum_plane', {})
    point = 6. / math.sqrt(2.)
    guide = Feature.create('Tangent path', 'planar_sketch', {
        'points': {'line-start': [-5., 0.], 'junction': [0., 0.], 'mid': [point, 6. - point],
                   'arc-end': [6., 6.]},
        'entities': [{'type': 'line', 'points': ['line-start', 'junction']},
                     {'type': 'arc', 'points': ['junction', 'arc-end', 'mid']}],
    }, plane.id)
    sphere = Feature.create('Sphere tool', 'primitive', {'type': 'sphere', 'dimensions': [1.5],
                            'position': [-5., 0., 0.]})
    graph = FeatureGraph([plane, guide, sphere])
    names = [name for name, _ in projectable_sketch_curves(graph.results[guide.id])]
    refs = sketch_chain_references(graph.results[guide.id], guide.id, names)
    reverse = refs[-1]['name'] != 'line-start'
    params = {'body': graph.body_names[sphere.id][0], 'references': refs, 'fraction': 1., 'reverse': reverse,
              BALL_TOOL: True, SPHERE_PATH_CHAIN: True}
    return graph, guide, sphere, params


class ExtendedSolidSweepModelTest(unittest.TestCase):
    def test_native_axial_cylinder_and_full_or_perpendicular_solid_limits(self):
        cylinder = cad.Cylinder(2., 4.).solids()[0].moved(cad.Pos(4., -3., 5.))
        original = _brep(cylinder)
        delta = cad.Vector(0, 0, -6)
        swept = axial_cylinder_sweep(cylinder, delta)
        self.assertAlmostEqual(swept.volume, 40. * math.pi)
        self.assertAlmostEqual(swept.bounding_box().min.Z, -3.)
        self.assertAlmostEqual(swept.bounding_box().max.Z, 7.)
        flat = trim_perpendicular_ends(swept, cylinder.center(), delta)
        self.assertAlmostEqual(flat.volume, 24. * math.pi)
        self.assertAlmostEqual(flat.bounding_box().max.Z, 5.)
        self.assertAlmostEqual(flat.bounding_box().min.Z, -1.)
        self.assertEqual(_brep(cylinder), original)
        with self.assertRaisesRegex(ValueError, 'along its cylinder axis'):
            axial_cylinder_sweep(cylinder, cad.Vector(4., 0., 0.))
        hollow = (cad.Cylinder(3., 4.) - cad.Cylinder(1., 5.)).solids()[0]
        self.assertIsNone(axial_cylinder_sweep(hollow, cad.Vector(0., 0., 2.)))

    def test_axial_frustum_and_tube_preserve_source_and_exact_positive_bore(self):
        cone = cad.Solid.make_cone(3., 1., 5., cad.Plane(origin=(2., 4., 1.)))
        tube = (cad.Cylinder(3., 4.) - cad.Cylinder(1., 5.)).solids()[0]
        for body, added_area, faces in (
            (cone, 9. * math.pi, ['CONE', 'CYLINDER', 'PLANE', 'PLANE']),
            (tube, 8. * math.pi, ['CYLINDER', 'CYLINDER', 'PLANE', 'PLANE']),
        ):
            original = _brep(body)
            for direction in (1., -1.):
                with self.subTest(faces=faces, direction=direction):
                    travel = cad.Vector(0., 0., 7. * direction)
                    swept = axial_frustum_or_tube_sweep(body, travel)
                    self.assertIsNotNone(swept)
                    self.assertAlmostEqual(swept.volume, body.volume + 7. * added_area)
                    self.assertEqual(sorted(face.geom_type.name for face in swept.faces()), faces)
                    if body is tube:
                        self.assertFalse(swept.is_inside((0., 0., 3. * direction)))
                        self.assertTrue(swept.is_inside((2., 0., 3. * direction)))
            with self.assertRaisesRegex(ValueError, 'along its own axis'):
                axial_frustum_or_tube_sweep(body, cad.Vector(1., 0., 5.))
            self.assertEqual(_brep(body), original)

    def test_rotated_convex_tool_can_clip_two_perpendicular_end_faces(self):
        tool = cad.Box(3., 4., 5.).solids()[0].rotate(cad.Axis.Z, 15.)
        travel = cad.Vector(5., 2., 0.)
        full = linear_sweep_envelope(tool, travel)
        result = trim_perpendicular_ends(full, cad.Vector(0., 0., 0.), travel)
        self.assertLess(result.volume, full.volume)
        self.assertTrue(result.is_valid)
        normal = travel.normalized()
        caps = [face for face in result.faces() if abs(face.normal_at().dot(normal)) > 1 - 1.e-9]
        self.assertEqual(len(caps), 2)
        stations = sorted(face.center().dot(normal) for face in caps)
        self.assertAlmostEqual(stations[0], 0.)
        self.assertAlmostEqual(stations[1], travel.length)

    def test_tangent_line_arc_sphere_chain_preserves_analytic_caps_and_fraction(self):
        root, guide, ball, data = _sphere_chain_graph()
        step = Feature.create('Chain sweep', LINEAR_SOLID_SWEEP, data, ball.id)
        built = root.inserting(3, [step])
        self.assertEqual(feature_dependencies(step), {guide.id, ball.id})
        source, native = built.latest_solid.solids()
        self.assertTrue(source.is_same(root.latest_solid.solids()[0]))
        expected = math.pi * 1.5**2 * (5. + 3. * math.pi)
        self.assertAlmostEqual(native.volume, expected + 4/3 * math.pi * 1.5**3)
        self.assertEqual(sorted(face.geom_type.name for face in native.faces()), ['CYLINDER', 'SPHERE', 'SPHERE', 'TORUS'])
        changed = built.replacing(replace(step, parameters=data | {'fraction': .75, PERPENDICULAR_ENDS: True}))
        other = changed.latest_solid.solids()[-1]
        self.assertAlmostEqual(other.volume, expected * .75)
        self.assertEqual(sorted(face.geom_type.name for face in other.faces()), ['CYLINDER', 'PLANE', 'PLANE', 'TORUS'])
        self.assertIn(step.id, changed.with_suppression([guide.id], True).blocked)

    def test_tangent_chain_rejects_corner_and_wrong_start(self):
        a = cad.Edge.make_line((0., 0., 0.), (4., 0., 0.))
        b = cad.Edge.make_line((4., 0., 0.), (4., 4., 0.))
        sphere = cad.Sphere(.7).solids()[0]
        with self.assertRaisesRegex(ValueError, 'tangent chain'):
            spherical_chain_envelope(sphere, [a, b], 1.)
        with self.assertRaisesRegex(ValueError, 'sphere center'):
            spherical_chain_envelope(sphere.moved(cad.Pos(0., 0., .1)), [a, b], 1.)

    def test_partial_boolean_intersect_only_changes_reviewed_stationary_body(self):
        graph, tool, path = _stock(target=True)
        guide = graph.results[path.id]
        key = projectable_sketch_curves(guide)[0][0]
        names = graph.body_names[graph.latest_solid_id]
        step = Feature.create('Intersect target', LINEAR_SOLID_SWEEP, {
            'body': names[0], 'references': sketch_path_references(guide, path.id, key),
            'fraction': .5, 'reverse': False, BOOLEAN: {'kind': 'intersect', 'target': names[1]},
        }, graph.latest_solid_id)
        changed = graph.inserting(len(graph.features), [step])
        self.assertEqual(changed.body_names[step.id], names)
        self.assertAlmostEqual(changed.latest_solid.solids()[1].volume, 5.)
        self.assertTrue(changed.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))
        self.assertIn(tool.id, graph.results)

    def test_new_chain_archive_fails_closed_when_labelled_legacy_sphere(self):
        root, _, ball, data = _sphere_chain_graph()
        step = Feature.create('Chain sweep', LINEAR_SOLID_SWEEP, data, ball.id)
        built = root.inserting(3, [step])
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc) / 'chain.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            original = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(original.feature_step(step.id), step)
            with ZipFile(path) as old:
                saved = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(saved['manifest.json'])
            self.assertEqual(manifest['version'], 220)
            manifest['version'] = 123
            with ZipFile(path, 'w') as malformed:
                for name, value in saved.items():
                    malformed.writestr(name, json.dumps(manifest) if name == 'manifest.json' else value)
            with self.assertRaisesRegex(ValueError, 'Solid Sweep data version'):
                load_snapshot(path)


class SolidSweepReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        graph, _tool, self.guide = _stock()
        self.graph = graph
        self.plotter = pv.Plotter(off_screen=True)
        self.addCleanup(self.plotter.close)
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(graph, record=False)
        window = QtWidgets.QMainWindow()
        def close_review_window():
            window.close()
            window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(close_review_window)
        self.owner = SimpleNamespace(action_manager=self.manager, window=window, _direct_model_allowed=lambda: True,
                                     selected_body_targets=lambda: (), report_status=Mock(),
                                     documents=SimpleNamespace(current=object()))
        self.plotter.show(auto_close=False)

    def _select(self, dialog):
        self.assertEqual(dialog.source.body.count(), 2)
        self.assertEqual(dialog.source.paths.currentData(), self.guide.id)
        dialog.update_preview()
        self.assertIsNotNone(dialog.candidate, dialog.note.text())
        actor = self.plotter.actors['linear-solid-sweep-preview']
        self.assertFalse(actor.GetPickable())
        self.assertFalse(actor.GetUseBounds())

    def test_command_first_cancel_restores_scene_and_one_confirmed_edit(self):
        def cancel(_owner, dialog):
            self._select(dialog)
            self.assertIs(self.manager.parametric_graph, self.graph)
            dialog.reject()
            return dialog.result()

        with patch('UI.main.solid_sweep_linear_dialog.run_viewport_tool', cancel):
            self.assertFalse(open_linear_solid_sweep(self.owner))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertNotIn('linear-solid-sweep-preview', self.plotter.actors)
        self.assertTrue(self.plotter.actors['main_part'].GetVisibility())
        self.assertFalse(self.manager.graph_undo)

        def confirm(_owner, dialog):
            self._select(dialog)
            dialog.fraction.setValue(.5)
            dialog.extent.setCurrentIndex(1)
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate, dialog.note.text())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.solid_sweep_linear_dialog.run_viewport_tool', confirm):
            self.assertTrue(open_linear_solid_sweep(self.owner))
        step = self.manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[PERPENDICULAR_ENDS])
        self.assertAlmostEqual(self.manager.current_part.solids()[-1].volume, 72.)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertAlmostEqual(self.manager.current_part.volume, 48.)
        self.assertTrue(self.manager.redo_solid())
        self.assertAlmostEqual(self.manager.current_part.solids()[-1].volume, 72.)

    def test_hidden_overlay_reuses_candidate_then_commits_the_latest_edit(self):
        def confirm(_owner, dialog):
            self._select(dialog)
            candidate = dialog.candidate
            stock = self.plotter.actors['main_part']
            dialog.show_preview.click()
            self.assertIs(dialog.candidate, candidate)
            self.assertNotIn('linear-solid-sweep-preview', self.plotter.actors)
            self.assertTrue(stock.GetVisibility())
            self.assertTrue(dialog.analysis.isHidden())
            dialog.show_preview.click()
            self.assertIs(dialog.candidate, candidate)
            self.assertIn('linear-solid-sweep-preview', self.plotter.actors)
            self.assertFalse(dialog.analysis.isHidden())
            dialog.show_preview.click()
            dialog.fraction.setValue(.25)
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.assertTrue(dialog.timer.isActive())
            dialog.update_preview()
            self.assertFalse(dialog.timer.isActive())
            self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.note.text())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIs(self.manager.parametric_graph, self.graph)
            return dialog.result()

        with patch('UI.main.solid_sweep_linear_dialog.run_viewport_tool', confirm):
            self.assertTrue(open_linear_solid_sweep(self.owner))
        feature = self.manager.parametric_graph.features[-1]
        self.assertAlmostEqual(feature.parameters['fraction'], .25)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertNotIn('linear-solid-sweep-preview', self.plotter.actors)

    def test_clearing_dock_fields_keeps_unrelated_inputs_and_prevents_empty_commit(self):
        def review(_owner, dialog):
            self._select(dialog)
            selected_body = dialog.source.body.currentData()
            path = dialog.source.paths.currentData()
            labels = dialog.source.selected_keys()
            dialog.clear_body.click()
            self.assertIsNone(dialog.source.body.currentData())
            self.assertEqual(dialog.source.paths.currentData(), path)
            self.assertEqual(dialog.source.selected_keys(), labels)
            self.assertIsNone(dialog.candidate)
            self.assertNotIn('linear-solid-sweep-preview', self.plotter.actors)
            dialog.source.body.setCurrentIndex(dialog.source.body.findData(selected_body))
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate, dialog.note.text())
            dialog.clear_curves.click()
            self.assertIsNone(dialog.candidate)
            self.assertEqual(dialog.source.paths.currentData(), path)
            self.assertEqual(dialog.source.body.currentData(), selected_body)
            self.assertTrue(dialog.clear_path.isEnabled())
            self.assertFalse(dialog.clear_curves.isEnabled())
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.clear_path.click()
            self.assertIsNone(dialog.source.paths.currentData())
            self.assertEqual(dialog.source.body.currentData(), selected_body)
            dialog.source.paths.setCurrentIndex(dialog.source.paths.findData(path))
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate, dialog.note.text())
            self.assertEqual(dialog.source.selected_keys(), labels)
            dialog.reject()
            return dialog.result()

        with patch('UI.main.solid_sweep_linear_dialog.run_viewport_tool', review):
            self.assertFalse(open_linear_solid_sweep(self.owner))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertNotIn('linear-solid-sweep-preview', self.plotter.actors)

        def switch(_owner, dialog):
            self._select(dialog)
            self.owner.documents.current = object()
            return QtWidgets.QDialog.Accepted

        with patch('UI.main.solid_sweep_linear_dialog.run_viewport_tool', switch):
            self.assertFalse(open_linear_solid_sweep(self.owner))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)
        self.assertNotIn('linear-solid-sweep-preview', self.plotter.actors)
