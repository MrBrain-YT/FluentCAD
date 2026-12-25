"""Plane at Angle can hinge on a live independently modeled planar support."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_construction_axis import SURFACE_ANGLE_ARCHIVE, SURFACE_ANGLE_PLANE, resolve_planar_surface
from test_surface_construction_axis import surface_ref
import test_sketch_on_planar_surface as fixture
import test_inline_spatial_surface_orientation as spatial_fixture


def add_hinge(graph, surface):
    hinge = Feature.create('Construction hinge', 'datum_axis', {
        'method': 'two_points',
        'references': [{'kind': 'sketch_point', 'feature_id': surface.input_id, 'name': name} for name in ('a', 'b')],
    })
    graph.set_parameters({'opening': 35., 'gap': -2.})
    return graph.inserting(len(graph.features), [hinge]), hinge


def new_plane(graph, surface, axis):
    return Feature.create('Angled patch guide', 'datum_plane', {
        'method': SURFACE_ANGLE_PLANE,
        'references': [{'kind': 'datum_axis', 'feature_id': axis.id}, surface_ref(graph, surface)],
        'angle': 'opening',
        'offset': 'gap',
    })


def expected_normal(base, axis, degrees):
    normal, along = np.array(tuple(base.z_dir)), np.array(tuple(axis.direction))
    theta = np.radians(degrees)
    return normal * np.cos(theta) + np.cross(along, normal) * np.sin(theta)


class SurfaceAnglePlaneTest(unittest.TestCase):
    def test_linked_angle_and_normal_offset_replay_after_tilt_and_translation(self):
        seed, receiving, patch, *_ = spatial_fixture.project()
        base, hinge = add_hinge(seed.before(receiving.id), patch)
        angled = new_plane(base, patch, hinge)
        rectangle = Feature.create('Section sketch', 'rectangle_sketch', {'width': 2., 'height': 3.}, angled.id)
        graph = base.inserting(len(base.features), [angled, rectangle])
        self.assertEqual(feature_dependencies(angled), {patch.id, hinge.id})
        self.assertIsNone(graph.latest_solid_id)
        rim = graph.feature_step(patch.input_id)
        station = graph.feature_step(rim.input_id)
        graph.edit(station.id, parameters={**station.parameters, 'origin': [7., -5., 8.],
                                            'normal': [.6, 0., .8], 'x_dir': [0., 1., 0.]})
        graph.set_parameters({'opening': -55., 'gap': 1.5})
        guide = graph.results[angled.id]
        axis = graph.results[hinge.id]
        support = resolve_planar_surface(angled.parameters['references'][1], graph.results)
        rotated = expected_normal(support, axis, -55.)
        np.testing.assert_allclose(tuple(guide.z_dir), rotated, atol=1e-9)
        np.testing.assert_allclose(tuple(guide.x_dir), tuple(axis.direction), atol=1e-9)
        np.testing.assert_allclose(tuple(guide.origin), np.array(tuple(axis.position)) + 1.5 * rotated, atol=1e-9)
        np.testing.assert_allclose(tuple(graph.results[rectangle.id].center()), tuple(guide.origin), atol=1e-8)
        parked = graph.with_suppression([patch.id], True)
        self.assertTrue({angled.id, rectangle.id}.issubset(parked.blocked))
        with TemporaryDirectory() as folder:
            old, new = (Path(folder, filename) for filename in ('base.fcad', 'angled.fcad'))
            save_snapshot(old, None, [], [], feature_graph=base)
            save_snapshot(new, None, [], [], feature_graph=graph)
            opened = load_snapshot(new, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            np.testing.assert_allclose(tuple(opened.results[angled.id].z_dir), rotated, atol=1e-9)
            with ZipFile(old) as saved:
                old_version = json.loads(saved.read('manifest.json'))['version']
            with ZipFile(new) as saved:
                entries = {name: saved.read(name) for name in saved.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], SURFACE_ANGLE_ARCHIVE)
            with ZipFile(new, 'w') as saved:
                for path, contents in entries.items():
                    saved.writestr(path, json.dumps({**manifest, 'version': old_version}) if path == 'manifest.json' else contents)
            with self.assertRaisesRegex(ValueError, 'construction archive'):
                load_snapshot(new, include_feature_graph=True)

    def test_rejects_off_support_and_legacy_schema_does_not_reinterpret_it(self):
        seed, receiving, patch, *_ = spatial_fixture.project()
        base, hinge = add_hinge(seed.before(receiving.id), patch)
        angled = new_plane(base, patch, hinge)
        surface = angled.parameters['references'][1]
        wrong_axes = (
            {'kind': 'coordinates', 'origin': [0, 0, 0], 'direction': [1, 0, 0]},
            {'kind': 'coordinates', 'origin': [7, -4, 5], 'direction': [0, 0, 1]},
        )
        for axis in wrong_axes:
            with self.subTest(axis=axis), self.assertRaisesRegex(ValueError, 'must contain'):
                base.inserting(len(base.features), [replace(angled, parameters={
                    **angled.parameters, 'references': [axis, surface]})])
        with self.assertRaisesRegex(ValueError, 'optional plane'):
            base.inserting(len(base.features), [replace(angled, parameters={**angled.parameters, 'method': 'native_angle_plane'})])


class NativeSurfaceAnglePlaneTest(unittest.TestCase):
    def test_live_patch_pick_preview_hide_cancel_and_timeline_edit(self):
        canvas = fixture.NativeSketchOnSurfaceTest()
        self.addCleanup(canvas.doCleanups)
        canvas.setUp()
        graph, hinge = add_hinge(canvas.graph, canvas.patch)
        manager, view, scene = canvas.manager, canvas.view, canvas.scene
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        for key in tuple(manager.visible_datum_planes):
            manager.set_datum_plane_visible(key, False)
        camera = scene.camera_position
        actor = view.surface_body_scene.actors[canvas.patch.id]
        hinge_ref = {'kind': 'datum_axis', 'feature_id': hinge.id}

        def run(action, driver):
            fail = []

            def dialog_ready():
                dialog = view.panel_inputs.active_dialog
                try:
                    self.assertTrue(manager.interaction_locked)
                    driver(dialog)
                except Exception as exc:
                    fail.append(exc)
                    dialog.reject()

            QtCore.QTimer.singleShot(0, dialog_ready)
            result = action()
            if fail:
                raise fail[0]
            self.assertIsNone(manager.operation_scene_click)
            return result

        def choose(dialog):
            dialog.axes.setCurrentIndex(dialog.axes.findData(hinge_ref))
            dialog.pickers['base'].click()
            canvas.aim(canvas.face.center())
            self.assertTrue(manager.operation_scene_click(), dialog.message.text())
            self.assertFalse(actor.GetPickable())
            self.assertEqual(dialog.authored().parameters['method'], SURFACE_ANGLE_PLANE)
            self.assertTrue(dialog.angle.apply_input('opening'))
            self.assertTrue(dialog.offset.apply_input('gap'))
            dialog.update_preview()
            self.assertIsNotNone(dialog.preview, dialog.message.text())
            self.assertEqual(scene.camera_position, camera)

        def cancel(dialog):
            choose(dialog)
            self.assertTrue(view.set_surface_body_visibility(canvas.patch.id, False))
            dialog.update_preview()
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertTrue(view.set_surface_body_visibility(canvas.patch.id, True))
            dialog.reject()

        self.assertFalse(run(view.open_plane_at_angle, cancel))
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)

        manager.set_datum_plane_visible(hinge.id, True)
        self.assertTrue(manager.project_selection.select((('surface_body', canvas.patch.id), ('datum', hinge.id))))

        def apply(dialog):
            self.assertEqual(dialog.axes.currentData(), hinge_ref)
            self.assertEqual(dialog.bases.currentData(), surface_ref(graph, canvas.patch))
            self.assertTrue(dialog.angle.apply_input('opening'))
            self.assertTrue(dialog.offset.apply_input('gap'))
            dialog.update_preview()
            self.assertIsNotNone(dialog.preview, dialog.message.text())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(run(view.open_plane_at_angle, apply))
        saved = manager.parametric_graph
        feature = saved.features[-1]
        self.assertEqual(feature.parameters['angle'], 'opening')
        self.assertEqual(feature.parameters['offset'], 'gap')
        self.assertEqual(len(manager.graph_undo), 1)

        def edit(dialog):
            self.assertEqual(dialog.bases.currentData(), feature.parameters['references'][1])
            self.assertEqual(dialog.angle.stored_expression(), 'opening')
            self.assertTrue(dialog.angle.apply_input('opening + 15'))
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()

        self.assertTrue(run(view.timeline_feature_editor(feature, saved), edit))
        self.assertEqual(manager.parametric_graph.features[-1].id, feature.id)
        self.assertEqual(manager.parametric_graph.features[-1].parameters['angle'], 'opening + 15')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), saved.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
