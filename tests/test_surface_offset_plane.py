"""Native planar patches are associative Offset Plane supports, not copied axes."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.offset_plane_dialog import OffsetPlaneDialog
from UI.model.construction_geometry import OFFSET_TO_OBJECT
from UI.model.construction_size import fitted_plane_mesh
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_construction_axis import (
    SURFACE_OFFSET_ARCHIVE, SURFACE_OFFSET_DISTANCE, SURFACE_OFFSET_TO_OBJECT,
    planar_surface_selection, resolve_planar_surface,
)
import test_sketch_on_planar_surface as fixture
import test_offset_plane_to_object as target_fixture
import test_inline_spatial_surface_orientation as spatial_fixture


def add_target(graph):
    (_, target_plane, target, *_), _ = target_fixture.design()
    graph.set_parameters({'gap': -2., 'target_z': 26.})
    return graph.inserting(len(graph.features), [target_plane, target]), target


class NativeOffsetOnSurfaceTest(unittest.TestCase):
    def setUp(self):
        canvas = fixture.NativeSketchOnSurfaceTest()
        self.addCleanup(canvas.doCleanups)
        canvas.setUp()
        self.manager, self.view, self.scene = canvas.manager, canvas.view, canvas.scene
        self.graph, self.patch, self.face, self.aim = canvas.graph, canvas.patch, canvas.face, canvas.aim

    def drive(self, callback, open_panel):
        errors = []

        def see_dialog():
            dialog = self.view.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, OffsetPlaneDialog)
                self.assertTrue(self.manager.interaction_locked)
                callback(dialog)
            except Exception as exc:
                errors.append(exc)
                dialog.reject()

        QtCore.QTimer.singleShot(0, see_dialog)
        accepted = open_panel()
        if errors:
            raise errors[0]
        self.assertIsNone(self.manager.operation_scene_click)
        self.assertFalse(self.manager.interaction_locked)
        return accepted

    def test_viewport_distance_preview_cancel_and_single_undo(self):
        before = self.graph.to_data()
        source_actor = self.view.surface_body_scene.actors[self.patch.id]
        camera = self.scene.camera_position

        def place(dialog, accept):
            self.assertIsNone(self.manager.current_part)
            dialog.pick_base.click()
            self.aim(self.face.center())
            self.assertFalse(source_actor.GetPickable())
            self.assertTrue(self.manager.operation_scene_click(), dialog.message.text())
            self.assertFalse(source_actor.GetPickable())
            self.assertTrue(dialog.distance.apply_input('-2 mm'))
            dialog.update_preview()
            self.assertIsNotNone(dialog.preview, dialog.message.text())
            self.assertFalse(dialog.preview.GetPickable())
            self.assertFalse(dialog.preview.GetUseBounds())
            self.assertEqual(self.scene.camera_position, camera)
            offset = dialog.params()
            self.assertEqual(feature_dependencies(offset), {self.patch.id})
            self.assertEqual(offset.parameters['method'], SURFACE_OFFSET_DISTANCE)
            self.assertAlmostEqual((dialog.plane.origin - self.face.center()).dot(self.face.normal_at()), -2.)
            mesh = fitted_plane_mesh(self.graph, offset, dialog.plane)
            local = np.array([tuple(dialog.plane.to_local_coords(tuple(p))) for p in mesh.points])
            np.testing.assert_allclose(np.sort(np.ptp(local[:, :2], axis=0)), [8.8, 11.], atol=1e-8)
            np.testing.assert_allclose(local[:, 2], 0., atol=1e-8)
            self.assertIs(self.manager.parametric_graph, self.graph)
            if accept:
                dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            else:
                dialog.reject()

        self.assertFalse(self.drive(lambda dialog: place(dialog, False), self.view.open_offset_plane))
        self.assertEqual(self.manager.parametric_graph.to_data(), before)
        self.assertFalse(self.manager.graph_undo)
        self.assertTrue(self.drive(lambda dialog: place(dialog, True), self.view.open_offset_plane))
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), before)

    def test_preselected_browser_support_and_to_object_reopen_and_rebuild(self):
        graph, target = add_target(self.graph)
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        self.assertTrue(self.manager.project_selection.select((('surface_body', self.patch.id),)))
        self.manager.show_browser_sketch(target.id)

        def create(dialog):
            self.assertEqual(dialog.base.currentData()['reference']['feature_id'], self.patch.id)
            dialog.extent.setCurrentIndex(1)
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            dialog.pick_target.click()
            self.aim((21., 3., 26.))
            self.assertTrue(self.manager.operation_scene_click(), dialog.message.text())
            self.assertEqual(dialog.target.currentData(),
                             {'kind': 'sketch_point', 'feature_id': target.id, 'name': 'mark'})
            self.assertTrue(dialog.distance.apply_input('gap'))
            dialog.update_preview()
            self.assertAlmostEqual((dialog.plane.origin - (21., 3., 26.)).dot(dialog.plane.z_dir), -2.)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.scene.camera.parallel_scale = 24.
        self.scene.reset_camera_clipping_range()
        self.scene.render()
        self.assertTrue(self.drive(create, self.view.open_offset_plane))
        placed_graph = self.manager.parametric_graph
        feature = placed_graph.features[-1]
        self.assertEqual(feature.parameters['method'], SURFACE_OFFSET_TO_OBJECT)
        self.assertEqual(feature_dependencies(feature), {self.patch.id, target.id})

        def edit(dialog):
            self.assertEqual(dialog.extent.currentData(), OFFSET_TO_OBJECT)
            self.assertEqual(dialog.distance.stored_expression(), 'gap')
            self.assertEqual(dialog.base.currentData(), feature.parameters['references'][0])
            self.assertTrue(dialog.distance.apply_input('gap + 1 mm'))
            dialog.update_preview()
            self.assertAlmostEqual((dialog.plane.origin - (21., 3., 26.)).dot(dialog.plane.z_dir), -1.)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        editor = self.view.timeline_feature_editor(feature, placed_graph)
        self.assertIsNotNone(editor)
        self.assertTrue(self.drive(edit, editor))
        graph = self.manager.parametric_graph
        self.assertEqual(graph.features[-1].id, feature.id)
        self.assertEqual(graph.features[-1].parameters['offset'], 'gap + 1 mm')
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), placed_graph.to_data())

    def test_coincident_hidden_and_in_place_rebuild_require_safe_native_selection(self):
        graph, receiving, patch, duplicate, _ = spatial_fixture.project(duplicate=True)
        graph = graph.before(receiving.id)
        self.manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        for key in tuple(self.manager.visible_datum_planes):
            self.manager.set_datum_plane_visible(key, False)

        def checked(dialog):
            dialog.pick_base.click()
            self.aim(self.face.center())
            self.assertFalse(self.manager.operation_scene_click())
            self.assertEqual(dialog.message.text(), dialog.translate(
                'Coincident surfaces overlap at this pick. Select the intended surface in the Browser.'))
            self.assertFalse(self.view.surface_body_scene.actors[patch.id].GetPickable())
            self.assertFalse(self.view.surface_body_scene.actors[duplicate.id].GetPickable())
            self.assertTrue(self.view.set_surface_body_visibility(duplicate.id, False))
            self.aim(self.face.center())
            self.assertTrue(self.manager.operation_scene_click(), dialog.message.text())
            self.assertEqual(dialog.base.currentData()['reference']['feature_id'], patch.id)
            self.assertTrue(self.view.set_surface_body_visibility(patch.id, False))
            dialog.update_preview()
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.assertEqual(dialog.message.text(), dialog.translate(
                'The selected support surface changed or is hidden. Select it again.'))
            self.assertTrue(self.view.set_surface_body_visibility(patch.id, True))
            rim = graph.feature_step(patch.input_id)
            source = graph.feature_step(rim.input_id)
            graph.edit(source.id, parameters={**source.parameters, 'origin': [7., -4., 9.]})
            dialog.update_preview()
            self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
            self.assertEqual(dialog.message.text(), dialog.translate(
                'The selected support surface changed or is hidden. Select it again.'))
            dialog.reject()

        self.assertFalse(self.drive(checked, self.view.open_offset_plane))
        self.assertFalse(self.manager.graph_undo)


class SurfaceOffsetReplayTest(unittest.TestCase):
    def setUp(self):
        graph, receiving, self.patch, *_ = spatial_fixture.project()
        self.baseline, self.target = add_target(graph.before(receiving.id))
        self.ref = planar_surface_selection(SimpleNamespace(
            native=self.baseline.results[self.patch.id], identity=self.patch.id))
        self.target_ref = {'kind': 'sketch_point', 'feature_id': self.target.id, 'name': 'mark'}

    def test_both_recipes_keep_the_native_frame_and_drive_the_profile(self):
        for method, references in ((SURFACE_OFFSET_DISTANCE, [self.ref]),
                                   (SURFACE_OFFSET_TO_OBJECT, [self.ref, self.target_ref])):
            with self.subTest(method=method):
                step = Feature.create('Surface offset', 'datum_plane', {
                    'method': method, 'offset': 'gap', 'references': references})
                profile = Feature.create('Rectangle on the linked plane', 'rectangle_sketch',
                                         {'width': 4., 'height': 5.}, step.id)
                graph = self.baseline.inserting(len(self.baseline.features), [step, profile])
                rim = graph.feature_step(self.patch.input_id)
                source = graph.feature_step(rim.input_id)
                graph.edit(source.id, parameters={**source.parameters, 'origin': [7., -4., 9.],
                                                   'normal': [.6, 0., .8], 'x_dir': [0., 1., 0.]})
                graph.set_parameters({'gap': -3., 'target_z': 38.})
                base = resolve_planar_surface(self.ref, graph.results)
                plane = graph.results[step.id]
                np.testing.assert_allclose(tuple(plane.x_dir), tuple(base.x_dir), atol=1e-10)
                np.testing.assert_allclose(tuple(plane.z_dir), tuple(base.z_dir), atol=1e-10)
                witness = (21., 3., 38.) if method == SURFACE_OFFSET_TO_OBJECT else base.origin
                self.assertAlmostEqual((plane.origin - witness).dot(base.z_dir), -3.)
                rectangle = graph.results[profile.id]
                self.assertAlmostEqual(rectangle.area, 20.)
                self.assertAlmostEqual((rectangle.center() - plane.origin).dot(base.z_dir), 0.)
                parked = graph.with_suppression([self.patch.id], True)
                self.assertIn(step.id, parked.blocked)
                self.assertIn(profile.id, parked.blocked)
                target_absent = graph.with_suppression([self.target.id], True)
                self.assertEqual(step.id in target_absent.blocked, method == SURFACE_OFFSET_TO_OBJECT)
                with TemporaryDirectory() as root:
                    baseline = Path(root, 'baseline.fcad')
                    filename = Path(root, 'linked plane.fcad')
                    save_snapshot(baseline, None, [], [], feature_graph=self.baseline)
                    with ZipFile(baseline) as saved:
                        old_version = json.loads(saved.read('manifest.json'))['version']
                    save_snapshot(filename, None, [], [], feature_graph=self.baseline,
                                  graph_history={'undo': [graph.to_data()], 'redo': []})
                    loaded = load_snapshot(filename, include_feature_graph=True, include_graph_history=True)
                    self.assertEqual(loaded[-1]['undo'], [graph.to_data()])
                    with ZipFile(filename) as saved:
                        entries = {name: saved.read(name) for name in saved.namelist()}
                    manifest = json.loads(entries['manifest.json'])
                    self.assertEqual(manifest['version'], SURFACE_OFFSET_ARCHIVE)
                    entries['manifest.json'] = json.dumps({**manifest, 'version': old_version})
                    with ZipFile(filename, 'w') as saved:
                        for name, value in entries.items():
                            saved.writestr(name, value)
                    with self.assertRaisesRegex(ValueError, 'construction archive'):
                        load_snapshot(filename, include_feature_graph=True, include_graph_history=True)

    def test_rejects_coordinate_fallback_and_malformed_surface_support(self):
        feature = Feature.create('Surface offset', 'datum_plane', {
            'method': SURFACE_OFFSET_TO_OBJECT, 'offset': -2.,
            'references': [self.ref, self.target_ref],
        })
        references = (
            [self.ref, {'kind': 'coordinates', 'point': [0., 0., 0.]}],
            [{'kind': 'plane', 'feature_id': self.patch.id}, self.target_ref],
            [self.ref],
        )
        for refs in references:
            with self.subTest(refs=refs), self.assertRaises(ValueError):
                self.baseline.inserting(len(self.baseline.features),
                                       [replace(feature, parameters={**feature.parameters, 'references': refs})])
        legacy = replace(feature, parameters={**feature.parameters, 'method': OFFSET_TO_OBJECT})
        with self.assertRaisesRegex(ValueError, 'associative point'):
            self.baseline.inserting(len(self.baseline.features), [legacy])
